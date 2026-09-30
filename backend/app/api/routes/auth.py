from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncGenerator
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.core.security import (
    create_access_token,
    create_email_verification_token,
    create_oauth_state,
    decode_email_verification_token,
    hash_password,
    verify_oauth_state,
    verify_password,
)
from app.db.session import get_db
from app.models.user import AuthSession, User
from app.schemas.auth import EmailRequest, Message, OAuthStart, Token, UserCreate, UserRead
from app.services.email import EmailSender, get_email_sender
from app.services.sessions import (
    REFRESH_COOKIE_NAME,
    delete_refresh_cookie,
    hash_refresh_secret,
    issue_auth_session,
    new_refresh_token,
    parse_refresh_token,
    set_refresh_cookie,
)

logger = logging.getLogger(__name__)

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


def normalized_email(email: str) -> str:
    return email.strip().lower()


def google_authorization_url(state_value: str) -> str:
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state_value,
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTH_URL}?{urlencode(params)}"


def set_oauth_cookie(response: Response, state_value: str) -> None:
    response.set_cookie(
        OAUTH_STATE_COOKIE,
        state_value,
        max_age=OAUTH_STATE_MAX_AGE_SECONDS,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/api/auth/google",
    )


async def send_verification_email(user: User, sender: EmailSender) -> None:
    token = create_email_verification_token(user.id, user.email, user.auth_version)
    verification_url = f"{settings.backend_url}/api/auth/verify-email?{urlencode({'token': token})}"
    await sender.send_verification(user.email, verification_url)


@router.post("/signup", response_model=Message, status_code=status.HTTP_201_CREATED)
async def signup(
    payload: UserCreate,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),
    db: AsyncSession = Depends(get_db),
    sender: EmailSender = Depends(get_email_sender),
) -> Message:
    await limiter.check(
        "signup-ip",
        client_ip(request),
        settings.signup_rate_limit,
        settings.signup_rate_window_seconds,
    )
    email = normalized_email(str(payload.email))
    existing = await db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    user = User(
        email=email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    try:
        await send_verification_email(user, sender)
    except Exception as exc:
        logger.exception("Failed to send signup verification email")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Account created, but the verification email could not be sent. "
                "Use resend verification to try again."
            ),
        ) from exc
    return Message(message="Check your email to verify your account before logging in.")


@router.post("/resend-verification", response_model=Message)
async def resend_verification(
    payload: EmailRequest,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),
    db: AsyncSession = Depends(get_db),
    sender: EmailSender = Depends(get_email_sender),
) -> Message:
    await limiter.check(
        "verification-ip",
        client_ip(request),
        settings.signup_rate_limit,
        settings.signup_rate_window_seconds,
    )
    user = await db.scalar(
        select(User).where(User.email == normalized_email(str(payload.email)))
    )
    if user is not None and user.email_verified_at is None:
        try:
            await send_verification_email(user, sender)
        except Exception as exc:
            logger.exception("Failed to resend verification email")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Verification email could not be sent. Try again later.",
            ) from exc
    return Message(message="If the account needs verification, a new email has been sent.")


@router.get("/verify-email")
async def verify_email(token: str, db: AsyncSession = Depends(get_db)) -> RedirectResponse:
    try:
        user_id, email, auth_version = decode_email_verification_token(token)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    user = await db.get(User, user_id)
    if (
        user is None
        or user.email != normalized_email(email)
        or user.auth_version != auth_version
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification token",
        )
    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
        user.auth_version += 1
        await db.commit()
    return RedirectResponse(f"{settings.frontend_url}/login?verified=1")


@router.post("/login", response_model=Token)
async def login(
    request: Request,
    response: Response,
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
    email = normalized_email(form_data.username)
    user = await db.scalar(select(User).where(User.email == email))
    if user is None or user.hashed_password is None or not verify_password(
        form_data.password, user.hashed_password
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email not verified. Check your inbox or request a new verification email.",
        )

    await limiter.reset("login-email", email)
    return await issue_auth_session(user, db, response)


@router.post("/refresh", response_model=Token)
async def refresh_session(
    response: Response,
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> Token:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired session",
    )
    if refresh_token is None:
        raise credentials_exception
    try:
        session_id, secret = parse_refresh_token(refresh_token)
    except ValueError as exc:
        raise credentials_exception from exc

    session = await db.get(AuthSession, session_id)
    now = datetime.now(timezone.utc)
    if session is None:
        raise credentials_exception
    expires_at = session.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    user = await db.get(User, session.user_id)
    if (
        session.revoked_at is not None
        or expires_at <= now
        or user is None
        or not user.is_active
        or user.auth_version != session.auth_version
        or not secrets.compare_digest(
            session.refresh_token_hash,
            hash_refresh_secret(secret),
        )
    ):
        raise credentials_exception

    rotated_token, rotated_hash = new_refresh_token(session.id)
    session.refresh_token_hash = rotated_hash
    session.last_used_at = now
    await db.commit()
    set_refresh_cookie(response, rotated_token, expires_at)
    return Token(
        access_token=create_access_token(user.id, user.auth_version, session.id)
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    response: Response,
    refresh_token: Optional[str] = Cookie(None, alias=REFRESH_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> None:
    if refresh_token is not None:
        try:
            session_id, _ = parse_refresh_token(refresh_token)
        except ValueError:
            session_id = None
        if session_id is not None:
            session = await db.get(AuthSession, session_id)
            if session is not None and session.revoked_at is None:
                session.revoked_at = datetime.now(timezone.utc)
                await db.commit()
    delete_refresh_cookie(response)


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
    state_value = create_oauth_state("oauth_login")
    response = RedirectResponse(google_authorization_url(state_value))
    set_oauth_cookie(response, state_value)
    return response


@router.post("/google/link", response_model=OAuthStart)
async def google_link(
    current_user: User = Depends(get_current_user),
    limiter: RateLimiter = Depends(get_rate_limiter),
) -> OAuthStart:
    await limiter.check(
        "oauth-link-user",
        str(current_user.id),
        settings.oauth_rate_limit,
        settings.oauth_rate_window_seconds,
    )
    state_value = create_oauth_state(
        "oauth_link",
        current_user.id,
        current_user.auth_version,
    )
    continue_url = (
        f"{settings.backend_url}/api/auth/google/link/continue?"
        f"{urlencode({'state': state_value})}"
    )
    return OAuthStart(authorization_url=continue_url)


@router.get("/google/link/continue")
async def google_link_continue(state: str) -> RedirectResponse:
    try:
        state_payload = verify_oauth_state(state)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if state_payload.get("purpose") != "oauth_link":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid OAuth state")
    response = RedirectResponse(google_authorization_url(state))
    set_oauth_cookie(response, state)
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
        state_payload = verify_oauth_state(state)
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
    email = normalized_email(userinfo["email"])
    if userinfo.get("email_verified") is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google did not verify this email address",
        )

    if state_payload["purpose"] == "oauth_link":
        user = await db.get(User, int(state_payload["user_id"]))
        if (
            user is None
            or not user.is_active
            or user.email != email
            or user.auth_version != int(state_payload["ver"])
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Google account email must match the signed-in account",
            )
        google_owner = await db.scalar(select(User).where(User.google_sub == google_sub))
        if google_owner is not None and google_owner.id != user.id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Google account is already linked to another user",
            )
        if user.google_sub is not None and user.google_sub != google_sub:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This account is already linked to a different Google account",
            )
        user.google_sub = google_sub
        user.email_verified_at = user.email_verified_at or datetime.now(timezone.utc)
        await db.commit()
        response = RedirectResponse(f"{settings.frontend_url}/profile?google_linked=1")
        response.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
        return response

    user = await db.scalar(select(User).where(User.google_sub == google_sub))
    if user is None:
        user = await db.scalar(select(User).where(User.email == email))
        if user is not None:
            if user.email_verified_at is not None:
                response = RedirectResponse(
                    f"{settings.frontend_url}/login?oauth_error=account_exists"
                )
                response.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
                return response
            # A verified Google identity may safely reclaim an unverified
            # pre-registration, but the unknown password and old sessions must go.
            user.google_sub = google_sub
            user.hashed_password = None
            user.email_verified_at = datetime.now(timezone.utc)
            user.auth_version += 1
            if not user.full_name:
                user.full_name = userinfo.get("name")
        else:
            user = User(
                email=email,
                google_sub=google_sub,
                full_name=userinfo.get("name"),
                email_verified_at=datetime.now(timezone.utc),
            )
            db.add(user)
        await db.commit()
        await db.refresh(user)
    elif not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is disabled",
        )

    response = RedirectResponse(f"{settings.frontend_url}/auth/callback")
    await issue_auth_session(user, db, response)
    response.delete_cookie(OAUTH_STATE_COOKIE, path="/api/auth/google")
    return response


@router.get("/me", response_model=UserRead)
async def read_current_user(current_user: User = Depends(get_current_user)) -> UserRead:
    if current_user.google_sub and current_user.hashed_password:
        auth_provider = "email+google"
    elif current_user.google_sub:
        auth_provider = "google"
    else:
        auth_provider = "email"
    return UserRead(
        id=current_user.id,
        email=current_user.email,
        full_name=current_user.full_name,
        created_at=current_user.created_at,
        auth_provider=auth_provider,
        email_verified=current_user.email_verified_at is not None,
        google_linked=current_user.google_sub is not None,
        password_enabled=current_user.hashed_password is not None,
    )
