from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from jwt import InvalidTokenError

from app.core.config import settings

ALGORITHM = "HS256"
OAUTH_STATE_EXPIRE_MINUTES = 10


def hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        return False
    return bcrypt.checkpw(encoded, hashed_password.encode("utf-8"))


def create_access_token(user_id: int, auth_version: int, session_id: str) -> str:
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload = {
        "sub": str(user_id),
        "ver": auth_version,
        "sid": session_id,
        "type": "access",
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> tuple[int, int, str]:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        if payload.get("type") != "access":
            raise ValueError("Invalid token type")
        return int(payload["sub"]), int(payload["ver"]), str(payload["sid"])
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid or expired token") from exc


def create_oauth_state(
    purpose: str = "oauth_login",
    user_id: int | None = None,
    auth_version: int | None = None,
) -> str:
    expire = datetime.now(timezone.utc) + timedelta(minutes=OAUTH_STATE_EXPIRE_MINUTES)
    payload = {"nonce": secrets.token_urlsafe(16), "exp": expire, "purpose": purpose}
    if user_id is not None:
        payload["user_id"] = user_id
    if auth_version is not None:
        payload["ver"] = auth_version
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def verify_oauth_state(state: str) -> dict:
    try:
        payload = jwt.decode(state, settings.secret_key, algorithms=[ALGORITHM])
    except InvalidTokenError as exc:
        raise ValueError("Invalid or expired OAuth state") from exc
    if payload.get("purpose") not in {"oauth_login", "oauth_link"}:
        raise ValueError("Invalid OAuth state")
    return payload


def create_email_verification_token(user_id: int, email: str, auth_version: int) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=settings.email_verification_expire_hours)
    payload = {
        "sub": str(user_id),
        "email": email,
        "ver": auth_version,
        "exp": expire,
        "purpose": "email_verification",
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_email_verification_token(token: str) -> tuple[int, str, int]:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
        if payload.get("purpose") != "email_verification":
            raise ValueError("Invalid verification token")
        return int(payload["sub"]), str(payload["email"]), int(payload["ver"])
    except (InvalidTokenError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Invalid or expired verification token") from exc
