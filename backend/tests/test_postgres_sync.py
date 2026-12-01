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
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes.saved_searches import filters_key
from app.core.config import settings
from app.models.job import Job, JobSnapshot, JobSyncState
from app.models.job_alert import JobAlert
from app.models.saved_search import SavedSearch
from app.models.user import User
from app.schemas.job import JobSyncRequest
from app.services.job_alerts import send_next_job_alert
from app.services.job_sync import acquire_sync_lock, approve_snapshot, sync_snapshot
from test_core_flows import job_payload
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


async def test_postgres_empty_requires_distinct_fetches_one_cycle_apart(pg_db, sync_clock):
    factory, _ = pg_db
    await apply(factory, request(sync_clock, [1, 2]))
    await apply(factory, request(sync_clock, [3], scope="other"))
    sync_clock.current += timedelta(minutes=1)
    first = request(sync_clock, [])
    pending = await apply(factory, first)
    assert pending.status == "quarantined" and pending.deactivated == 0
    assert pending.reason == "Empty snapshot; awaiting independent confirmation"

    sync_clock.current += timedelta(minutes=30)
    assert await apply(factory, first) == pending
    early = request(sync_clock, [])
    early_result = await apply(factory, early)
    assert early_result.status == "quarantined" and early_result.deactivated == 0

    sync_clock.current += timedelta(minutes=30)
    assert await apply(factory, early) == early_result
    same_fetch_time = await apply(factory, request(sync_clock, [], snapshot_at=early["snapshot_at"]))
    assert same_fetch_time.status == "quarantined" and same_fetch_time.deactivated == 0
    async with factory() as db:
        assert set(await db.scalars(select(Job.external_id).where(Job.is_active.is_(True)))) == {"1", "2", "3"}
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.baseline_count == 2
        assert state.latest_snapshot_at < state.candidate_first_snapshot_at

    final = request(sync_clock, [])
    applied = await apply(factory, final)
    assert applied.status == "applied" and applied.deactivated == 2
    assert await apply(factory, final) == applied
    async with factory() as db:
        assert set(await db.scalars(select(Job.external_id).where(Job.is_active.is_(True)))) == {"3"}
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.candidate_id is None and state.baseline_count == 0


@pytest.mark.parametrize("interruption", ["failed fetch", "nonempty recovery"])
async def test_postgres_empty_confirmation_resets_after_an_interruption(pg_db, sync_clock, interruption):
    factory, _ = pg_db
    await apply(factory, request(sync_clock, [1, 2]))
    sync_clock.current += timedelta(minutes=1)
    first = await apply(factory, request(sync_clock, []))
    assert first.status == "quarantined"
    sync_clock.current += timedelta(minutes=30)
    if interruption == "failed fetch":
        reset = await apply(factory, request(
            sync_clock, [], snapshot_complete=False, http_status=503, response_hash=None, scrape_error="unavailable",
        ))
        assert reset.status == "rejected"
    else:
        reset = await apply(factory, request(sync_clock, [1, 2]))
        assert reset.status == "applied"
    async with factory() as db:
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.candidate_id is None
        assert (await db.get(JobSnapshot, first.snapshot_id)).status == "superseded"

    # A full hour has elapsed since the old candidate, but this starts a new pair.
    sync_clock.current += timedelta(minutes=30)
    pending = await apply(factory, request(sync_clock, []))
    assert pending.status == "quarantined" and pending.deactivated == 0
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job).where(Job.is_active.is_(True))) == 2
    sync_clock.current += timedelta(hours=1)
    applied = await apply(factory, request(sync_clock, []))
    assert applied.status == "applied" and applied.deactivated == 2


@pytest_asyncio.fixture
async def bulk_sync_factory(pg_db, sync_clock, monkeypatch):
    factory, _ = pg_db
    monkeypatch.setattr(settings, "smtp_from_email", "alerts@example.test")
    async with factory.begin() as db:
        user = User(email="bulk-alerts@example.test", email_verified_at=sync_clock.current)
        db.add(user)
        await db.flush()
        filters = {"title": "Alert Engineer"}
        db.add(SavedSearch(user_id=user.id, name="Bulk alerts", filters=filters, filters_key=filters_key(filters)))
    return factory


async def test_postgres_2000_jobs_sync_and_retry_send_each_match_once(bulk_sync_factory, sync_clock):
    factory = bulk_sync_factory
    baseline = await apply(factory, request(sync_clock, [0, 1, 2000]))
    assert baseline.created == 3
    sync_clock.current += timedelta(hours=1)
    jobs = [job_payload(str(i)) for i in range(2000)]
    jobs[0]["title"] = "Senior Software Engineer"
    jobs[2]["title"] = "Alert Engineer"
    jobs[-1]["title"] = "Senior Alert Engineer"
    payload = request(sync_clock, [], jobs=jobs)
    result = await apply(factory, payload)
    assert result.status == "applied"
    assert (result.created, result.updated, result.deactivated) == (1998, 1, 1)
    assert await apply(factory, payload) == result

    sync_clock.current += timedelta(hours=1)
    repeat = await apply(factory, request(sync_clock, [], jobs=jobs))
    assert (repeat.created, repeat.updated, repeat.deactivated) == (0, 0, 0)

    delivered = []

    async def send(message):
        delivered.append(message)

    async with factory() as db:
        assert await send_next_job_alert(db, send)
        assert await send_next_job_alert(db, send)
        assert not await send_next_job_alert(db, send)
        active_ids = set(await db.scalars(select(Job.external_id).where(Job.is_active.is_(True))))
        assert active_ids == {str(i) for i in range(2000)}
        alerts = (await db.execute(select(Job.external_id, JobAlert.status, JobAlert.attempts).join(JobAlert))).all()
        assert set(alerts) == {("2", "sent", 1), ("1999", "sent", 1)}
    assert len(delivered) == 2


async def test_postgres_large_sync_rolls_back_after_a_later_batch_fails(bulk_sync_factory, sync_clock):
    factory = bulk_sync_factory
    baseline_at = sync_clock.current
    baseline = await apply(factory, request(sync_clock, [0, 1, 2000]))
    async with factory.begin() as db:
        await db.execute(text(
            "ALTER TABLE jobs ADD CONSTRAINT test_block_job CHECK (title <> 'Blocked Alert Engineer')"
        ))

    sync_clock.current += timedelta(hours=1)
    jobs = [job_payload(str(i)) for i in range(2000)]
    jobs[0]["title"] = "Senior Software Engineer"
    jobs[2]["title"] = "Alert Engineer"
    jobs[-1]["title"] = "Blocked Alert Engineer"
    payload = request(sync_clock, [], jobs=jobs)
    with pytest.raises(IntegrityError, match="test_block_job"):
        await apply(factory, payload)

    async with factory.begin() as db:
        rows = (await db.scalars(select(Job))).all()
        assert {job.external_id for job in rows} == {"0", "1", "2000"}
        assert all(job.is_active and job.title == "Software Engineer" for job in rows)
        assert all(job.last_seen_at == job.updated_at == baseline_at for job in rows)
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 0
        assert list(await db.scalars(select(JobSnapshot.id))) == [baseline.snapshot_id]
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.latest_snapshot_at == state.latest_observed_at == baseline_at
        assert state.baseline_count == 3
        await db.execute(text("ALTER TABLE jobs DROP CONSTRAINT test_block_job"))

    retry = await apply(factory, payload)
    assert retry.status == "applied"
    assert retry.snapshot_id == payload["fetch_id"]
    assert (retry.created, retry.updated, retry.deactivated) == (1998, 1, 1)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 2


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
