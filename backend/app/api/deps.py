from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.user import AuthSession, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login")
service_scheme = HTTPBearer(auto_error=False)


async def require_service_auth(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(service_scheme),
) -> None:
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not secrets.compare_digest(credentials.credentials, settings.scraper_api_key)
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid service credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        user_id, auth_version, session_id = decode_access_token(token)
    except ValueError as exc:
        raise credentials_exception from exc

    session = await db.get(AuthSession, session_id)
    user = await db.get(User, user_id)
    session_expires_at = session.expires_at if session is not None else None
    if session_expires_at is not None and session_expires_at.tzinfo is None:
        session_expires_at = session_expires_at.replace(tzinfo=timezone.utc)
    if (
        user is None
        or not user.is_active
        or user.auth_version != auth_version
        or session is None
        or session.user_id != user_id
        or session.auth_version != auth_version
        or session.revoked_at is not None
        or session_expires_at is None
        or session_expires_at <= datetime.now(timezone.utc)
    ):
        raise credentials_exception
    return user
