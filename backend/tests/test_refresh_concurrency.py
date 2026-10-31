from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models.user import AuthSession
from app.services.sessions import REFRESH_COOKIE_NAME, parse_refresh_token
from test_core_flows import create_user


@pytest.fixture
def refresh_clock(monkeypatch):
    monkeypatch.setattr(settings, "refresh_rotation_grace_seconds", 10)
    class Clock(datetime):
        current = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(import_module("app.services.sessions"), "datetime", Clock)
    return Clock


def db_context():
    return asynccontextmanager(app.dependency_overrides[get_db])()


async def refresh(client, token):
    return await client.post("/api/auth/refresh", headers={"Cookie": f"{REFRESH_COOKIE_NAME}={token}"})


async def test_fixed_grace_returns_same_successor_without_extending_window(client, email_sender, refresh_clock):
    await create_user(client, email_sender)
    original = client.cookies.get(REFRESH_COOKIE_NAME)
    first = await refresh(client, original)
    assert first.status_code == 200
    successor = first.cookies.get(REFRESH_COOKIE_NAME)
    assert successor != original
    session_id, _ = parse_refresh_token(original)
    async with db_context() as db:
        session = await db.get(AuthSession, session_id)
        original_deadline = session.previous_refresh_valid_until
        original_expiry = session.expires_at
        assert original not in (session.refresh_token_hash, session.previous_refresh_token_hash)
        assert successor not in (session.refresh_token_hash, session.previous_refresh_token_hash)
    for token in [original, successor, original, successor]:
        refresh_clock.current += timedelta(seconds=1)
        replay = await refresh(client, token)
        assert replay.status_code == 200
        assert replay.cookies.get(REFRESH_COOKIE_NAME) == successor
    async with db_context() as db:
        session = await db.get(AuthSession, session_id)
        assert session.previous_refresh_valid_until == original_deadline
        assert session.expires_at == original_expiry

    refresh_clock.current += timedelta(seconds=settings.refresh_rotation_grace_seconds - 4)
    expired = await refresh(client, original)
    assert expired.status_code == 401
    assert "set-cookie" not in expired.headers  # A delayed rejection cannot clear a good cookie.
    next_rotation = await refresh(client, successor)
    assert next_rotation.status_code == 200
    assert next_rotation.cookies.get(REFRESH_COOKIE_NAME) != successor
    assert (await refresh(client, original)).status_code == 401


async def test_random_secret_cannot_refresh_or_logout_known_session(client, email_sender):
    await create_user(client, email_sender)
    current = client.cookies.get(REFRESH_COOKIE_NAME)
    session_id, _ = parse_refresh_token(current)
    wrong = f"{session_id}.wrong-secret"
    assert (await refresh(client, wrong)).status_code == 401
    assert (await client.post("/api/auth/logout", headers={"Cookie": f"{REFRESH_COOKIE_NAME}={wrong}"})).status_code == 204
    assert (await refresh(client, current)).status_code == 200


async def test_logout_revokes_current_and_grace_tokens(client, email_sender):
    access = await create_user(client, email_sender)
    original = client.cookies.get(REFRESH_COOKIE_NAME)
    successor = (await refresh(client, original)).cookies.get(REFRESH_COOKIE_NAME)
    logged_out = await client.post("/api/auth/logout", headers={"Cookie": f"{REFRESH_COOKIE_NAME}={original}"})
    assert logged_out.status_code == 204
    for token in [original, successor]:
        assert (await refresh(client, token)).status_code == 401
    assert (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {access}"})).status_code == 401


@pytest.mark.parametrize("invalid_state", ["expired", "revoked", "version", "inactive"])
async def test_grace_never_bypasses_session_or_user_checks(client, email_sender, invalid_state):
    await create_user(client, email_sender)
    original = client.cookies.get(REFRESH_COOKIE_NAME)
    await refresh(client, original)
    session_id, _ = parse_refresh_token(original)
    async with db_context() as db:
        from app.models.user import User
        session = await db.get(AuthSession, session_id)
        user = await db.get(User, session.user_id)
        if invalid_state == "expired":
            session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        elif invalid_state == "revoked":
            session.revoked_at = datetime.now(timezone.utc)
        elif invalid_state == "version":
            user.auth_version += 1
        else:
            user.is_active = False
        await db.commit()
    assert (await refresh(client, original)).status_code == 401


async def test_deferred_logout_is_target_bound_and_cannot_erase_a_new_login_cookie(client, email_sender):
    await create_user(client, email_sender)
    original = client.cookies.get(REFRESH_COOKIE_NAME)
    original_id, _ = parse_refresh_token(original)
    payload = {"session_id": original_id, "clear_cookie": False}
    first = await client.post("/api/auth/logout", json=payload)
    assert first.status_code == 204 and "set-cookie" not in first.headers
    assert (await refresh(client, original)).status_code == 401
    login = await client.post("/api/auth/login", data={"username": "user@example.com", "password": "Password123!"})
    assert login.status_code == 200
    current = client.cookies.get(REFRESH_COOKIE_NAME)
    assert current != original
    # A stale retry arriving with a newer cookie must not revoke that newer session.
    stale = await client.post("/api/auth/logout", json=payload)
    assert stale.status_code == 204 and "set-cookie" not in stale.headers
    assert client.cookies.get(REFRESH_COOKIE_NAME) == current
    # An old request returning after login must not send a destructive Set-Cookie either.
    delayed = await client.post("/api/auth/logout", json=payload, headers={"Cookie": f"{REFRESH_COOKIE_NAME}={original}"})
    assert delayed.status_code == 204 and "set-cookie" not in delayed.headers
    assert client.cookies.get(REFRESH_COOKIE_NAME) == current
    assert (await refresh(client, current)).status_code == 200
