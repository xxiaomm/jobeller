from sync_helpers import complete_snapshot, sync_counts

from datetime import datetime, timedelta, timezone
from importlib import import_module

import pytest
from httpx import AsyncClient

from test_core_flows import SERVICE_HEADERS, job_payload


@pytest.fixture
def sync_clock(monkeypatch):
    class Clock(datetime):
        current = datetime(2026, 10, 27, 12, tzinfo=timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current if tz else cls.current.replace(tzinfo=None)

    monkeypatch.setattr(import_module("app.services.job_sync"), "datetime", Clock)
    return Clock


async def sync(client, jobs, *, company="Acme", allow_empty=False):
    response = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test", "source_scope": "acme", "company": company,
            "snapshot_at": "2026-10-27T12:00:00Z", "jobs": jobs,
            "allow_empty_snapshot": allow_empty,
        }),
        headers=SERVICE_HEADERS,
    )
    assert response.status_code == 200, response.text
    return sync_counts(response)


async def jobs_by_external_id(client):
    # Read both active and inactive rows, including timestamps, via the public API.
    active = (await client.get("/api/jobs")).json()["items"]
    inactive = (await client.get("/api/jobs", params={"is_active": "false"})).json()["items"]
    return {job["external_id"]: job for job in active + inactive}


async def test_repeated_and_mixed_snapshots_only_count_changes(client: AsyncClient, sync_clock):
    first_jobs = [job_payload("same"), job_payload("change"), job_payload("remove")]
    assert await sync(client, first_jobs) == {"created": 3, "updated": 0, "deactivated": 0}
    initial = await jobs_by_external_id(client)

    sync_clock.current += timedelta(hours=1)
    assert await sync(client, first_jobs) == {"created": 0, "updated": 0, "deactivated": 0}
    repeated = await jobs_by_external_id(client)
    for key in initial:
        assert repeated[key]["updated_at"] == initial[key]["updated_at"]
        assert repeated[key]["last_seen_at"] != initial[key]["last_seen_at"]
        assert repeated[key]["created_at"] == initial[key]["created_at"]
        assert repeated[key]["first_seen_at"] == initial[key]["first_seen_at"]

    sync_clock.current += timedelta(hours=1)
    mixed = [job_payload("same"), job_payload("change", salary_max=250_000), job_payload("new")]
    assert await sync(client, mixed) == {"created": 1, "updated": 1, "deactivated": 1}
    changed = await jobs_by_external_id(client)
    assert changed["same"]["updated_at"] == initial["same"]["updated_at"]
    assert changed["change"]["updated_at"] != initial["change"]["updated_at"]
    assert changed["remove"]["updated_at"] != initial["remove"]["updated_at"]
    assert changed["remove"]["last_seen_at"] == repeated["remove"]["last_seen_at"]
    assert changed["remove"]["is_active"] is False

    sync_clock.current += timedelta(hours=1)
    assert await sync(client, mixed + [job_payload("remove")]) == {
        "created": 0, "updated": 1, "deactivated": 0,
    }
    reactivated = await jobs_by_external_id(client)
    assert reactivated["remove"]["is_active"] is True
    assert reactivated["remove"]["updated_at"] != changed["remove"]["updated_at"]
    assert reactivated["remove"]["id"] == initial["remove"]["id"]
    assert reactivated["remove"]["first_seen_at"] == initial["remove"]["first_seen_at"]
    assert reactivated["change"]["updated_at"] == changed["change"]["updated_at"]


@pytest.mark.parametrize("field,value", [
    ("company", "Acme Renamed"), ("title", "Staff Engineer"), ("level", "Senior"),
    ("location", "London"), ("min_years_experience", 0), ("max_years_experience", 5),
    ("education", "Bachelor"), ("employment_type", "Full-time"),
    ("salary_min", 100_000), ("salary_max", 220_000), ("visa_type", "H1B"),
    ("url", "https://example.com/new-url"), ("description", "New description"),
    ("posted_at", "2026-10-01T10:00:00Z"),
])
async def test_each_content_field_change_and_repeat(client: AsyncClient, field, value):
    original = job_payload("job")
    await sync(client, [original])
    modified = {**original, field: value}
    company = modified["company"]
    assert await sync(client, [modified], company=company) == {
        "created": 0, "updated": 1, "deactivated": 0,
    }
    assert await sync(client, [modified], company=company) == {
        "created": 0, "updated": 0, "deactivated": 0,
    }
    # A full snapshot also counts removal of optional content (value -> null).
    assert await sync(client, [original]) == {"created": 0, "updated": 1, "deactivated": 0}


async def test_equivalent_posted_at_offsets_and_forced_active_do_not_count_as_changes(client: AsyncClient, sync_clock):
    job = {**job_payload("job"), "posted_at": "2026-10-01T12:00:00+02:00"}
    await sync(client, [job])
    initial = (await jobs_by_external_id(client))["job"]
    sync_clock.current += timedelta(hours=1)
    equivalent = {**job, "posted_at": "2026-10-01T10:00:00Z", "is_active": False}
    assert await sync(client, [equivalent]) == {"created": 0, "updated": 0, "deactivated": 0}
    repeated = (await jobs_by_external_id(client))["job"]
    assert repeated["updated_at"] == initial["updated_at"]
    assert repeated["last_seen_at"] != initial["last_seen_at"]
    assert repeated["is_active"] is True
