from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Response
from sqlalchemy import select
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


def successor_refresh_token(session_id: str, secret: str) -> tuple[str, str]:
    # Reconstruct the same successor for a concurrent predecessor retry without
    # storing plaintext refresh credentials in the database.
    successor = hmac.new(
        settings.secret_key.encode("utf-8"),
        f"jobeller:refresh:v1:{session_id}:{secret}".encode("utf-8"),
        hashlib.sha384,
    ).hexdigest()
    return f"{session_id}.{successor}", hash_refresh_secret(successor)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def matches_previous(session: AuthSession, secret_hash: str, now: datetime) -> bool:
    return (
        session.previous_refresh_token_hash is not None
        and session.previous_refresh_valid_until is not None
        and aware(session.previous_refresh_valid_until) > now
        and secrets.compare_digest(session.previous_refresh_token_hash, secret_hash)
    )


async def lock_auth_session(db: AsyncSession, session_id: str) -> AuthSession | None:
    return await db.scalar(
        select(AuthSession).where(AuthSession.id == session_id).with_for_update()
        .execution_options(populate_existing=True)
    )


async def rotate_auth_session(
    refresh_token: str | None, db: AsyncSession, response: Response,
) -> Token:
    unauthorized = HTTPException(401, "Invalid or expired session")
    if refresh_token is None:
        raise unauthorized
    try:
        session_id, secret = parse_refresh_token(refresh_token)
    except ValueError as exc:
        raise unauthorized from exc
    session = await lock_auth_session(db, session_id)
    now = datetime.now(timezone.utc)  # Measure grace after waiting for the row lock.
    if session is None:
        raise unauthorized
    user = await db.get(User, session.user_id)
    if (
        session.revoked_at is not None or aware(session.expires_at) <= now
        or user is None or not user.is_active or user.auth_version != session.auth_version
    ):
        raise unauthorized

    secret_hash = hash_refresh_secret(secret)
    if secrets.compare_digest(session.refresh_token_hash, secret_hash):
        if session.previous_refresh_valid_until is not None and aware(session.previous_refresh_valid_until) > now:
            # Freeze rotation for this fixed grace window. New/current-cookie
            # requests must not invalidate the successor returned to other tabs.
            rotated_token = refresh_token
        else:
            rotated_token, rotated_hash = successor_refresh_token(session.id, secret)
            session.previous_refresh_token_hash = session.refresh_token_hash
            session.previous_refresh_valid_until = now + timedelta(seconds=settings.refresh_rotation_grace_seconds)
            session.refresh_token_hash = rotated_hash
    elif matches_previous(session, secret_hash, now):
        rotated_token, rotated_hash = successor_refresh_token(session.id, secret)
        if not secrets.compare_digest(rotated_hash, session.refresh_token_hash):
            raise unauthorized
    else:
        raise unauthorized

    session.last_used_at = now
    await db.commit()
    set_refresh_cookie(response, rotated_token, aware(session.expires_at))
    return Token(access_token=create_access_token(user.id, user.auth_version, session.id))


async def revoke_auth_session(
    refresh_token: str | None, db: AsyncSession, expected_session_id: str | None = None,
) -> None:
    if refresh_token is None:
        return
    try:
        session_id, secret = parse_refresh_token(refresh_token)
    except ValueError:
        return
    if expected_session_id is not None and session_id != expected_session_id:
        return
    session = await lock_auth_session(db, session_id)
    now = datetime.now(timezone.utc)
    if session is not None and session.revoked_at is None:
        secret_hash = hash_refresh_secret(secret)
        if secrets.compare_digest(session.refresh_token_hash, secret_hash) or matches_previous(session, secret_hash, now):
            session.revoked_at = now
            session.previous_refresh_token_hash = None
            session.previous_refresh_valid_until = None
            await db.commit()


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
