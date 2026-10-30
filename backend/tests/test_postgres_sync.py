"""Real PostgreSQL tests, isolated in a generated schema; never truncate public tables."""
import asyncio
import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.job import Job, JobSnapshot
from app.schemas.job import JobSyncRequest
from app.services.job_sync import acquire_sync_lock, approve_snapshot, sync_snapshot
from test_snapshot_integrity import request
from test_sync_changes import sync_clock  # noqa: F401


pytestmark = pytest.mark.postgres


@pytest_asyncio.fixture
async def pg_db():
    url = os.environ.get("POSTGRES_TEST_URL")
    if not url:
        pytest.skip("Set POSTGRES_TEST_URL to run real PostgreSQL integration tests")
    if not url.startswith("postgresql+asyncpg://"):
        pytest.fail("POSTGRES_TEST_URL must use postgresql+asyncpg://")
    schema = "jobeller_test_" + uuid4().hex
    admin = create_async_engine(url)
    engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "migrations"))

    async def migrate(revision, downgrade=False):
        async with engine.begin() as connection:
            def perform(sync_connection):
                config.attributes["connection"] = sync_connection
                if revision == "base" or downgrade:
                    command.downgrade(config, revision)
                else:
                    command.upgrade(config, revision)
            await connection.run_sync(perform)

    try:
        async with admin.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await migrate("head")
        yield async_sessionmaker(engine, expire_on_commit=False), migrate
    finally:
        await engine.dispose()
        async with admin.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.dispose()


async def apply(factory, payload):
    async with factory() as db:
        return await sync_snapshot(JobSyncRequest.model_validate(payload), db)


async def test_postgres_concurrent_retries_are_idempotent_and_scope_lock_blocks(pg_db, sync_clock):
    factory, _ = pg_db
    payload = request(sync_clock, range(10))
    async with factory() as blocker:
        await acquire_sync_lock(blocker, "test", "acme")
        first = asyncio.create_task(apply(factory, payload))
        try:
            # wait_for on a shield proves another connection cannot bypass the scope lock.
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(first), timeout=0.15)
        finally:
            await blocker.rollback()
        result = await first
    assert result.created == 10
    replay = await asyncio.gather(apply(factory, payload), apply(factory, payload))
    assert all(item.model_dump() == result.model_dump() for item in replay)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 10
        assert await db.scalar(select(func.count()).select_from(JobSnapshot)) == 1


async def test_postgres_quarantine_concurrent_confirmation_and_stale_snapshot(pg_db, sync_clock):
    factory, _ = pg_db
    await apply(factory, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    candidate = request(sync_clock, range(3))
    first = await apply(factory, candidate)
    assert first.status == "quarantined"
    # The same fetch repeated after an hour cannot confirm itself.
    sync_clock.current += timedelta(hours=1)
    assert (await apply(factory, candidate)).status == "quarantined"
    newer = request(sync_clock, range(3))
    results = await asyncio.gather(apply(factory, newer), apply(factory, newer))
    assert all(result.status == "applied" and result.deactivated == 97 for result in results)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job).where(Job.is_active.is_(True))) == 3
        with pytest.raises(ValueError):
            await approve_snapshot(first.snapshot_id, "too late", db)
    stale = request(sync_clock, range(100), snapshot_at="2026-10-26T00:00:00Z")
    with pytest.raises(HTTPException) as error:
        await apply(factory, stale)
    assert error.value.status_code == 409


async def test_postgres_unchanged_upsert_preserves_updated_at(pg_db, sync_clock):
    factory, _ = pg_db
    await apply(factory, request(sync_clock, range(3)))
    async with factory() as db:
        before = {job.external_id: (job.updated_at, job.last_seen_at) for job in (await db.execute(select(Job))).scalars()}
    sync_clock.current += timedelta(hours=1)
    repeated = await apply(factory, request(sync_clock, range(3)))
    assert repeated.updated == 0
    async with factory() as db:
        for job in (await db.execute(select(Job))).scalars():
            assert job.updated_at == before[job.external_id][0]
            assert job.last_seen_at > before[job.external_id][1]


async def test_postgres_migrations_round_trip(pg_db):
    _, migrate = pg_db
    await migrate("base")
    await migrate("head")


async def test_postgres_waiting_approval_rechecks_after_recovery(pg_db, sync_clock):
    factory, _ = pg_db
    await apply(factory, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    candidate = await apply(factory, request(sync_clock, range(3)))

    async def approve():
        async with factory() as db:
            return await approve_snapshot(candidate.snapshot_id, "manual check", db)

    async with factory() as recovery:
        await acquire_sync_lock(recovery, "test", "acme")
        approval = asyncio.create_task(approve())
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(approval), timeout=0.15)
            sync_clock.current += timedelta(minutes=1)
            await sync_snapshot(JobSyncRequest.model_validate(request(sync_clock, range(100))), recovery)
        finally:
            await recovery.rollback()
        with pytest.raises(ValueError, match="current quarantined"):
            await approval


async def test_postgres_upgrade_preserves_existing_jobs_and_bootstraps_baseline(pg_db, sync_clock):
    factory, migrate = pg_db
    await apply(factory, request(sync_clock, range(100)))
    # Reproduce an existing pre-integrity installation, then upgrade it again.
    await migrate("0008", downgrade=True)
    await migrate("head")
    sync_clock.current += timedelta(hours=1)
    result = await apply(factory, request(sync_clock, range(3)))
    assert result.status == "quarantined"
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job).where(Job.is_active.is_(True))) == 100


async def test_postgres_concurrent_cross_scope_fetch_id_reuse_returns_conflict(pg_db, sync_clock):
    factory, _ = pg_db
    first = request(sync_clock, [1])
    other = request(sync_clock, [1], source="other", fetch_id=first["fetch_id"])
    results = await asyncio.gather(apply(factory, first), apply(factory, other), return_exceptions=True)
    assert sum(not isinstance(result, Exception) for result in results) == 1
    conflicts = [result for result in results if isinstance(result, HTTPException)]
    assert len(conflicts) == 1 and conflicts[0].status_code == 409
