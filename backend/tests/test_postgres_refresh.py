import asyncio
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

from app.core.config import settings
from app.models.user import AuthSession, User
from app.services.sessions import (
    REFRESH_COOKIE_NAME, hash_refresh_secret, lock_auth_session,
    new_refresh_token, parse_refresh_token, revoke_auth_session, rotate_auth_session,
)
from test_postgres_sync import pg_db  # noqa: F401
from test_refresh_concurrency import refresh_clock  # noqa: F401

pytestmark = pytest.mark.postgres


@pytest.fixture(autouse=True)
def refresh_test_settings(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "postgres-refresh-test-secret-at-least-32-bytes")


def cookie(response):
    parsed = SimpleCookie()
    parsed.load(response.headers["set-cookie"])
    return parsed[REFRESH_COOKIE_NAME].value


async def seed(factory):
    original, token_hash = new_refresh_token("concurrent-session")
    async with factory() as db:
        user = User(email="parallel@example.com", email_verified_at=datetime.now(timezone.utc), auth_version=0)
        db.add(user)
        await db.flush()
        db.add(AuthSession(id="concurrent-session", user_id=user.id, auth_version=0,
                           refresh_token_hash=token_hash, expires_at=datetime.now(timezone.utc) + timedelta(days=1)))
        await db.commit()
    return original


async def rotate(factory, token):
    response = Response()
    async with factory() as db:
        result = await rotate_auth_session(token, db, response)
        return cookie(response), result.access_token


async def test_postgres_concurrent_refreshes_share_one_successor_and_it_stays_usable(pg_db, refresh_clock):
    factory, _ = pg_db
    original = await seed(factory)
    results = await asyncio.gather(*(rotate(factory, original) for _ in range(8)))
    successors = {item[0] for item in results}
    assert len(successors) == 1
    successor = successors.pop()
    assert successor != original
    mixed = await asyncio.gather(rotate(factory, original), rotate(factory, successor), rotate(factory, original))
    assert {item[0] for item in mixed} == {successor}
    async with factory() as db:
        session = await db.get(AuthSession, "concurrent-session")
        _, secret = parse_refresh_token(successor)
        assert session.refresh_token_hash == hash_refresh_secret(secret)
    refresh_clock.current += timedelta(seconds=settings.refresh_rotation_grace_seconds + 1)
    with pytest.raises(HTTPException) as error:
        await rotate(factory, original)
    assert error.value.status_code == 401
    assert (await rotate(factory, successor))[0] != successor


async def test_postgres_refresh_waits_for_row_lock_and_sees_revocation(pg_db):
    factory, _ = pg_db
    original = await seed(factory)
    async with factory() as blocker:
        session = await lock_auth_session(blocker, "concurrent-session")
        waiting = asyncio.create_task(rotate(factory, original))
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(waiting), timeout=0.15)
            session.revoked_at = datetime.now(timezone.utc)
            await blocker.commit()
            with pytest.raises(HTTPException) as error:
                await waiting
            assert error.value.status_code == 401
        finally:
            await blocker.rollback()


async def test_postgres_waiting_logout_revokes_rotation_without_resurrecting_session(pg_db):
    factory, _ = pg_db
    original = await seed(factory)

    async def logout():
        async with factory() as db:
            await revoke_auth_session(original, db)

    async with factory() as rotator:
        await lock_auth_session(rotator, "concurrent-session")
        waiting = asyncio.create_task(logout())
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(waiting), timeout=0.15)
            response = Response()
            await rotate_auth_session(original, rotator, response)
            successor = cookie(response)
            await waiting
        finally:
            await rotator.rollback()
    for token in [original, successor]:
        with pytest.raises(HTTPException) as error:
            await rotate(factory, token)
        assert error.value.status_code == 401
    async with factory() as db:
        session = await db.scalar(select(AuthSession))
        assert session.revoked_at is not None
        assert session.previous_refresh_token_hash is None


async def test_postgres_grace_migration_preserves_existing_sessions(pg_db):
    factory, migrate = pg_db
    original = await seed(factory)
    await migrate("0009", downgrade=True)
    await migrate("head")
    successor, _ = await rotate(factory, original)
    assert successor != original
