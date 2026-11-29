import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models.job import Job, JobSnapshot, JobSyncState
from sync_helpers import complete_snapshot
from test_core_flows import SERVICE_HEADERS, job_payload
from test_job_validation import INVALID_JOBS
from test_postgres_sync import pg_db  # noqa: F401

pytestmark = pytest.mark.postgres


@pytest_asyncio.fixture
async def pg_client(pg_db, monkeypatch):
    factory, _ = pg_db
    monkeypatch.setattr(settings, "scraper_api_key", "test-scraper-key-that-is-at-least-32-bytes")
    original_overrides = app.dependency_overrides.copy()

    async def get_test_db():
        async with factory() as db:
            yield db

    app.dependency_overrides[get_db] = get_test_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, factory
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


async def test_postgres_invalid_records_return_422_and_leave_entire_snapshot_unchanged(pg_client):
    client, factory = pg_client
    seed = complete_snapshot({
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-10-31T00:00:00Z", "jobs": [job_payload("keep"), job_payload("missing")],
    })
    assert (await client.post("/api/jobs/sync", json=seed, headers=SERVICE_HEADERS)).json()["status"] == "applied"
    before = (await client.get("/api/jobs")).json()
    for invalid in INVALID_JOBS:
        rejected = await client.post("/api/jobs", json={**job_payload("invalid"), **invalid}, headers=SERVICE_HEADERS)
        assert rejected.status_code == 422, rejected.text
        snapshot = complete_snapshot({
            "source": "test", "source_scope": "acme", "company": "Acme",
            "snapshot_at": "2026-10-31T01:00:00Z",
            "jobs": [job_payload("keep", title="Should not change"), job_payload("new"),
                     {**job_payload("invalid"), **invalid}],
        })
        rejected = await client.post("/api/jobs/sync", json=snapshot, headers=SERVICE_HEADERS)
        assert rejected.status_code == 422, rejected.text
        assert (await client.get("/api/jobs")).json() == before
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 2
        assert await db.scalar(select(func.count()).select_from(JobSnapshot)) == 1
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.latest_snapshot_at.hour == 0 and state.latest_observed_at.hour == 0


async def test_postgres_valid_maximum_values_and_naive_posting_date_persist(pg_client):
    client, _ = pg_client
    prefix = "https://example.com/"
    payload = {
        **job_payload("boundary"), "title": "中" * 255,
        "url": prefix + "a" * (1024 - len(prefix)),
        "salary_min": 0, "salary_max": 2_147_483_647,
        "min_years_experience": 0, "max_years_experience": 2_147_483_647,
        "level": "l" * 50, "location": "l" * 2048, "education": "e" * 50,
        "employment_type": "e" * 50, "visa_type": "v" * 50,
        "posted_at": "2026-10-31T12:00:00",
    }
    created = await client.post("/api/jobs", json=payload, headers=SERVICE_HEADERS)
    assert created.status_code == 201, created.text
    assert len(created.json()["url"]) == 1024
    assert created.json()["title"] == payload["title"]
    assert created.json()["posted_at"] == "2026-10-31T12:00:00Z"


async def test_postgres_historic_invalid_values_remain_readable(pg_client):
    client, factory = pg_client
    async with factory() as db:
        legacy = Job(**{**job_payload("legacy"), "url": "old-invalid-url", "salary_min": -100,
                        "salary_max": -200, "min_years_experience": 10, "max_years_experience": 2})
        db.add(legacy)
        await db.commit()
        job_id = legacy.id
    assert (await client.get("/api/jobs")).status_code == 200
    detail = await client.get(f"/api/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["salary_min"] == -100
    assert detail.json()["url"] == "old-invalid-url"
