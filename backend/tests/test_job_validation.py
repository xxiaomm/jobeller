from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select

from app.db.session import get_db
from app.main import app
from app.models.job import Job, JobSnapshot, JobSyncState
from sync_helpers import complete_snapshot
from test_core_flows import SERVICE_HEADERS, job_payload


INVALID_JOBS = [
    {"title": ""}, {"title": "  \t "}, {"title": "x" * 256},
    {"source": "s" * 51}, {"source_scope": "s" * 256}, {"external_id": "e" * 256},
    {"company": "c" * 256}, {"company": " "},
    {"level": "l" * 51}, {"location": "l" * 2049},
    {"education": "e" * 51}, {"employment_type": "e" * 51}, {"visa_type": "v" * 51},
    {"salary_min": -1}, {"salary_max": -1},
    {"min_years_experience": -1}, {"max_years_experience": -1},
    {"salary_min": 200_000, "salary_max": 100_000},
    {"min_years_experience": 10, "max_years_experience": 2},
    {"salary_max": 2_147_483_648}, {"min_years_experience": 2_147_483_648},
    {"max_years_experience": 2_147_483_648}, {"salary_min": 2_147_483_648},
    {"salary_max": True}, {"min_years_experience": 1.5}, {"salary_min": "100"},
    {"url": "not-a-url"}, {"url": "/relative/path"}, {"url": "https://"},
    {"url": "javascript:alert(1)"}, {"url": "ftp://example.com/job"},
    {"url": "https://example.com:99999/jobs"}, {"url": "https://example.com/" + "x" * 1024},
    {"url": "https://example.com/" + "中" * 200},
    {"title": "bad\x00title"}, {"description": "bad\x00description"},
    {"is_active": "false"},
]


async def database_state():
    async with asynccontextmanager(app.dependency_overrides[get_db])() as db:
        records = (await db.execute(select(JobSnapshot.id).order_by(JobSnapshot.id))).scalars().all()
        states = (await db.execute(select(JobSyncState))).scalars().all()
        return list(records), [
            (state.source, state.source_scope, state.latest_snapshot_at, state.latest_observed_at,
             state.baseline_count, state.candidate_id) for state in states
        ]


@pytest.mark.parametrize("invalid", INVALID_JOBS)
async def test_single_job_validation_returns_422_without_writes(client, invalid):
    response = await client.post("/api/jobs", json={**job_payload("invalid"), **invalid}, headers=SERVICE_HEADERS)
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["msg"]
    assert (await client.get("/api/jobs")).json()["total"] == 0


@pytest.mark.parametrize("invalid", INVALID_JOBS)
async def test_invalid_snapshot_record_cannot_partially_write_or_deactivate(client, invalid):
    seeded = complete_snapshot({
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-10-31T00:00:00Z",
        "jobs": [job_payload("keep"), job_payload("missing")],
    })
    response = await client.post("/api/jobs/sync", json=seeded, headers=SERVICE_HEADERS)
    assert response.status_code == 200 and response.json()["status"] == "applied"
    before = (await client.get("/api/jobs")).json()
    before_state = await database_state()
    batch = complete_snapshot({
        **{key: seeded[key] for key in ("source", "source_scope", "company")},
        "snapshot_at": "2026-10-31T01:00:00Z",
        "jobs": [job_payload("keep", title="Must not change"), job_payload("new"),
                 {**job_payload("invalid"), **invalid}],
    })
    rejected = await client.post("/api/jobs/sync", json=batch, headers=SERVICE_HEADERS)
    assert rejected.status_code == 422, rejected.text
    assert (await client.get("/api/jobs")).json() == before
    assert await database_state() == before_state


async def test_valid_boundaries_normalize_and_persist_as_plain_values(client):
    prefix = "https://example.com/"
    payload = {
        **job_payload("max"), "title": "中" * 255, "company": "c" * 255,
        "source": "s" * 50, "source_scope": "s" * 255, "external_id": "e" * 255,
        "level": "l" * 50, "location": "l" * 2048,
        "education": "e" * 50, "employment_type": "e" * 50, "visa_type": "v" * 50,
        "url": prefix + "a" * (1024 - len(prefix)),
        "salary_min": 0, "salary_max": 2_147_483_647,
        "min_years_experience": 0, "max_years_experience": 2_147_483_647,
        "posted_at": "2026-10-31T12:00:00", "is_active": False,
    }
    created = await client.post("/api/jobs", json=payload, headers=SERVICE_HEADERS)
    assert created.status_code == 201, created.text
    data = created.json()
    assert data["url"] == payload["url"] and len(data["url"]) == 1024
    assert data["salary_min"] == 0 and data["salary_max"] == 2_147_483_647
    assert (await client.get(f"/api/jobs/{data['id']}")).status_code == 200


@pytest.mark.parametrize("overrides", [
    {"salary_min": 100_000, "salary_max": None}, {"salary_min": None, "salary_max": 0},
    {"salary_min": 0, "salary_max": 0},
    {"min_years_experience": 10, "max_years_experience": None},
    {"min_years_experience": None, "max_years_experience": 0},
])
async def test_one_sided_and_equal_ranges_are_valid(client, overrides):
    response = await client.post("/api/jobs", json={**job_payload("job"), **overrides}, headers=SERVICE_HEADERS)
    assert response.status_code == 201, response.text


async def test_optional_blank_text_and_url_normalization(client):
    response = await client.post("/api/jobs", headers=SERVICE_HEADERS, json={
        **job_payload("normal"), "title": "  Engineer  ", "url": "  HTTPS://EXAMPLE.COM/jobs/normal  ",
        "level": "  ", "location": "\t ", "education": " ", "employment_type": " ", "visa_type": " ",
    })
    assert response.status_code == 201, response.text
    assert response.json()["title"] == "Engineer"
    assert response.json()["url"] == "https://example.com/jobs/normal"
    for field in ("level", "location", "education", "employment_type", "visa_type"):
        assert response.json()[field] is None


async def test_legacy_invalid_data_remains_readable(client):
    async with asynccontextmanager(app.dependency_overrides[get_db])() as db:
        legacy = Job(**{**job_payload("legacy"), "title": "x" * 300, "url": "legacy-url",
                        "company": "", "salary_min": -100, "salary_max": -200,
                        "min_years_experience": 10, "max_years_experience": 2})
        db.add(legacy)
        await db.commit()
        job_id = legacy.id
    listed = await client.get("/api/jobs")
    assert listed.status_code == 200
    detail = await client.get(f"/api/jobs/{job_id}")
    assert detail.status_code == 200
    assert detail.json()["url"] == "legacy-url"
    assert detail.json()["salary_min"] == -100


@pytest.mark.parametrize("field", ["source", "source_scope", "company", "scrape_error"])
async def test_snapshot_metadata_rejects_null_bytes(client, field):
    payload = complete_snapshot({
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-10-31T00:00:00Z", "jobs": [], "snapshot_complete": False,
        field: "bad\x00value",
    })
    response = await client.post("/api/jobs/sync", json=payload, headers=SERVICE_HEADERS)
    assert response.status_code == 422
    assert await database_state() == ([], [])


async def test_pre_normalization_snapshot_retries_remain_idempotent(client):
    job = {**job_payload("replay"), "url": "HTTPS://EXAMPLE.COM/jobs/replay",
           "posted_at": "2026-10-31T14:00:00+02:00"}
    payload = complete_snapshot({
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-10-31T00:00:00Z", "jobs": [job],
    })
    first = await client.post("/api/jobs/sync", json=payload, headers=SERVICE_HEADERS)
    assert first.status_code == 200
    async with asynccontextmanager(app.dependency_overrides[get_db])() as db:
        record = await db.get(JobSnapshot, first.json()["snapshot_id"])
        # Simulate the audit representation produced by the previous release.
        previous_payload = {**record.payload, "jobs": [
            {**record.payload["jobs"][0], "url": job["url"], "posted_at": job["posted_at"]},
        ]}
        record.payload = previous_payload
        await db.commit()
    before = (await client.get("/api/jobs")).json()
    replay = await client.post("/api/jobs/sync", json=payload, headers=SERVICE_HEADERS)
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert (await client.get("/api/jobs")).json() == before
