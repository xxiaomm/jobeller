from __future__ import annotations

from collections.abc import AsyncGenerator
import secrets
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.core.security import (
    create_access_token,
    create_oauth_state,
    hash_password,
    verify_oauth_state,
    verify_password,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import Token, UserCreate, UserRead

router = APIRouter(prefix="/api/auth", tags=["auth"])

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
OAUTH_STATE_COOKIE = "jobeller_oauth_state"
OAUTH_STATE_MAX_AGE_SECONDS = 10 * 60


async def get_oauth_client() -> AsyncGenerator[httpx.AsyncClient, None]:
    async with httpx.AsyncClient() as client:
        yield client


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.post("/signup", response_model=Token, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: UserCreate,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),
    db: AsyncSession = Depends(get_db),
) -> Token:
    await limiter.check(
        "signup-ip",
        client_ip(request),
        settings.signup_rate_limit,
        settings.signup_rate_window_seconds,
    )
    existing = await db.scalar(select(User).where(User.email == payload.email))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        email=payload.email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    return Token(access_token=create_access_token(user.id))


@router.post("/login", response_model=Token)
async def login(
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    limiter: RateLimiter = Depends(get_rate_limiter),
    db: AsyncSession = Depends(get_db),
) -> Token:
    await limiter.check(
        "login-ip",
        client_ip(request),
        settings.login_rate_limit,
        settings.login_rate_window_seconds,
    )
    await limiter.check(
        "login-email",
        form_data.username,
        settings.login_rate_limit,
        settings.login_rate_window_seconds,
    )
    user = await db.scalar(select(User).where(User.email == form_data.username))
    if user is None or user.hashed_password is None or not verify_password(
        form_data.password, user.hashed_password
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    await limiter.reset("login-email", form_data.username)
    return Token(access_token=create_access_token(user.id))


@router.get("/google/login")
async def google_login(
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> RedirectResponse:
    await limiter.check(
        "oauth-ip",
        client_ip(request),
        settings.oauth_rate_limit,
        settings.oauth_rate_window_seconds,
    )
    state_value = create_oauth_state()
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state_value,
        "access_type": "online",
        "prompt": "select_account",
    }
    response = RedirectResponse(f"{GOOGLE_AUTH_URL}?{urlencode(params)}")
    response.set_cookie(
        OAUTH_STATE_COOKIE,
        state_value,
        max_age=OAUTH_STATE_MAX_AGE_SECONDS,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/api/auth/google",
    )
    return response


@router.get("/google/callback")
async def google_callback(
    code: str,
    state: str,
    oauth_state_cookie: Optional[str] = Cookie(None, alias=OAUTH_STATE_COOKIE),
    db: AsyncSession = Depends(get_db),
    oauth_client: httpx.AsyncClient = Depends(get_oauth_client),
) -> RedirectResponse:
    if oauth_state_cookie is None or not secrets.compare_digest(oauth_state_cookie, state):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="OAuth state does not match this browser session",
        )
    try:
        verify_oauth_state(state)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    token_response = await oauth_client.post(
        GOOGLE_TOKEN_URL,
        data={
            "code": code,
            "client_id": settings.google_client_id,
            "client_secret": settings.google_client_secret,
            "redirect_uri": settings.google_redirect_uri,
            "grant_type": "authorization_code",
        },
    )
    if token_response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to exchange authorization code with Google",
        )
    google_access_token = token_response.json()["access_token"]

    userinfo_response = await oauth_client.get(
        GOOGLE_USERINFO_URL,
        headers={"Authorization": f"Bearer {google_access_token}"},
    )
    if userinfo_response.status_code != status.HTTP_200_OK:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to fetch user info from Google",
        )
    userinfo = userinfo_response.json()

    google_sub = userinfo["sub"]
    email = userinfo["email"]

    user = await db.scalar(select(User).where(User.google_sub == google_sub))
    if user is None:
        user = await db.scalar(select(User).where(User.email == email))
        if user is not None:
            user.google_sub = google_sub
        else:
            user = User(email=email, google_sub=google_sub, full_name=userinfo.get("name"))
            db.add(user)
        await db.commit()
        await db.refresh(user)

    token = create_access_token(user.id)
    fragment = urlencode({"access_token": token, "token_type": "bearer"})
    response = RedirectResponse(f"{settings.frontend_url}/auth/callback#{fragment}")
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
    return response


@router.get("/me", response_model=UserRead)
async def read_current_user(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        created_at=current_user.created_at,
        auth_provider="google" if current_user.google_sub else "email",
    )
