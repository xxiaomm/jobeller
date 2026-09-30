from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token
from app.models.user import AuthSession, User
from app.schemas.auth import Token

REFRESH_COOKIE_NAME = "jobeller_refresh_token"


def hash_refresh_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def parse_refresh_token(token: str) -> tuple[str, str]:
    try:
        session_id, secret = token.split(".", 1)
    except ValueError as exc:
        raise ValueError("Invalid refresh token") from exc
    if not session_id or not secret:
        raise ValueError("Invalid refresh token")
    return session_id, secret


def new_refresh_token(session_id: str) -> tuple[str, str]:
    secret = secrets.token_urlsafe(48)
    return f"{session_id}.{secret}", hash_refresh_secret(secret)


def set_refresh_cookie(response: Response, token: str, expires_at: datetime) -> None:
    remaining_seconds = max(
        0,
        int((expires_at - datetime.now(timezone.utc)).total_seconds()),
    )
    response.set_cookie(
        REFRESH_COOKIE_NAME,
        token,
        max_age=remaining_seconds,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/api/auth",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"


def delete_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        REFRESH_COOKIE_NAME,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        path="/api/auth",
    )
    response.headers["Cache-Control"] = "no-store"


async def issue_auth_session(
    user: User,
    db: AsyncSession,
    response: Response,
) -> Token:
    session_id = secrets.token_urlsafe(32)
    refresh_token, refresh_hash = new_refresh_token(session_id)
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    db.add(
        AuthSession(
            id=session_id,
            user_id=user.id,
            auth_version=user.auth_version,
            refresh_token_hash=refresh_hash,
            expires_at=expires_at,
        )
    )
    await db.commit()
    set_refresh_cookie(response, refresh_token, expires_at)
    return Token(
        access_token=create_access_token(user.id, user.auth_version, session_id)
    )
