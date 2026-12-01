from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from app.db.session import get_db
from app.main import app
from app.models.job import JobSnapshot, JobSyncState
from app.services.job_sync import approve_snapshot
from sync_helpers import complete_snapshot
from test_core_flows import SERVICE_HEADERS, job_payload
from test_sync_changes import sync_clock  # noqa: F401 -- shared deterministic clock fixture


def request(clock, ids, *, scope="acme", source="test", **overrides):
    return complete_snapshot({
        "source": source, "source_scope": scope, "company": "Acme",
        "snapshot_at": clock.current.isoformat(),
        "jobs": [job_payload(str(i), source=source, source_scope=scope) for i in ids],
        **overrides,
    })


async def submit(client, payload, status="applied"):
    response = await client.post("/api/jobs/sync", json=payload, headers=SERVICE_HEADERS)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == status, response.text
    return response.json()


def db_context():
    return asynccontextmanager(app.dependency_overrides[get_db])()


async def test_large_drop_is_isolated_until_independent_cycle(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    before = (await client.get("/api/jobs", params={"page_size": 100})).json()
    sync_clock.current += timedelta(minutes=1)
    candidate = request(sync_clock, range(3))
    first = await submit(client, candidate, "quarantined")
    assert first["deactivated"] == 0
    assert (await client.get("/api/jobs", params={"page_size": 100})).json() == before
    async with db_context() as db:
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.baseline_count == 100
        assert state.candidate_id == first["snapshot_id"]
        record = await db.get(JobSnapshot, first["snapshot_id"])
        assert record.raw_count == 3 and record.http_status == 200
        assert record.response_hash == candidate["response_hash"]
        assert len(record.payload["jobs"]) == 3
    assert await submit(client, candidate, "quarantined") == first  # Retry is idempotent.
    sync_clock.current += timedelta(minutes=59)
    # Only 59 minutes since first suspicious result: still quarantined.
    await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(minutes=1)
    applied = await submit(client, request(sync_clock, range(3)))
    assert applied["deactivated"] == 97
    assert (await client.get("/api/jobs")).json()["total"] == 3


async def test_id_replacement_is_suspicious_even_when_count_is_unchanged(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(100, 200)), "quarantined")
    assert (await client.get("/api/jobs")).json()["total"] == 100


async def test_recovery_cancels_candidate_and_approval_cannot_restore_it(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    pending = await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(100)))
    async with db_context() as db:
        with pytest.raises(ValueError, match="current quarantined"):
            await approve_snapshot(pending["snapshot_id"], "checked", db)
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")


@pytest.mark.parametrize("bad_metadata", [
    {"snapshot_complete": False}, {"raw_count": 101}, {"http_status": 503},
    {"response_hash": None}, {"scrape_error": "conversion failed"},
])
async def test_invalid_evidence_rejects_and_resets_pending_confirmation(client, sync_clock, bad_metadata):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(minutes=30)
    await submit(client, request(sync_clock, range(3), **bad_metadata), "rejected")
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    assert (await client.get("/api/jobs")).json()["total"] == 100


async def test_different_ids_and_expired_candidates_restart_confirmation(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(3, 6)), "quarantined")
    sync_clock.current += timedelta(hours=4)
    await submit(client, request(sync_clock, range(3, 6)), "quarantined")


async def test_replay_and_equal_timestamps_do_not_confirm(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    first = request(sync_clock, range(3))
    await submit(client, first, "quarantined")
    sync_clock.current += timedelta(hours=1)
    # New fetch_id with the same fetch timestamp is not an independent next cycle.
    await submit(client, request(sync_clock, range(3), snapshot_at=first["snapshot_at"]), "quarantined")
    # Changing the body under an existing fetch_id must fail.
    response = await client.post("/api/jobs/sync", headers=SERVICE_HEADERS,
                                 json={**first, "raw_count": 999})
    assert response.status_code == 409


async def test_server_interval_cannot_be_bypassed_by_fetch_timestamps(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    # The fetch times span an hour at the allowed skew boundary, but the
    # server has only seen 55 minutes pass since the first candidate.
    sync_clock.current += timedelta(minutes=55)
    future = sync_clock.current + timedelta(minutes=5)
    await submit(client, request(sync_clock, range(3), snapshot_at=future.isoformat()), "quarantined")


@pytest.mark.parametrize("snapshot_complete", [True, False])
async def test_future_snapshot_preserves_sync_state_and_next_snapshot_applies(
    client, sync_clock, snapshot_complete,
):
    await submit(client, request(sync_clock, range(10)))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    state_key = ("test", "acme")
    state_fields = (
        "latest_observed_at", "latest_snapshot_at", "baseline_count", "candidate_id",
        "candidate_first_seen_at", "candidate_first_snapshot_at",
    )
    async with db_context() as db:
        state = await db.get(JobSyncState, state_key)
        before = {field: getattr(state, field) for field in state_fields}

    future = request(
        sync_clock, range(12), snapshot_complete=snapshot_complete,
        snapshot_at=(sync_clock.current + timedelta(minutes=5, seconds=1)).isoformat(),
    )
    response = await client.post("/api/jobs/sync", json=future, headers=SERVICE_HEADERS)
    assert response.status_code == 422
    assert "ahead of server time" in response.json()["detail"]
    async with db_context() as db:
        state = await db.get(JobSyncState, state_key)
        assert {field: getattr(state, field) for field in state_fields} == before
        assert await db.get(JobSnapshot, future["fetch_id"]) is None
        candidate = await db.get(JobSnapshot, state.candidate_id)
        assert candidate.status == "quarantined"
    assert (await client.get("/api/jobs")).json()["total"] == 10

    # This valid fetch is newer than the last observation but earlier than
    # the rejected timestamp. It must still insert a new job.
    sync_clock.current += timedelta(minutes=1)
    applied = await submit(client, request(sync_clock, range(11)))
    assert applied["created"] == 1
    jobs = (await client.get("/api/jobs")).json()["items"]
    assert {job["external_id"] for job in jobs} == {str(i) for i in range(11)}


async def test_manual_approval_is_audited_and_only_current_candidate_is_allowed(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    old = await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(minutes=1)
    current = await submit(client, request(sync_clock, range(3)), "quarantined")
    async with db_context() as db:
        with pytest.raises(ValueError):
            await approve_snapshot(old["snapshot_id"], "checked", db)
        with pytest.raises(ValueError):
            await approve_snapshot(current["snapshot_id"], " ", db)
        result = await approve_snapshot(current["snapshot_id"], "Confirmed board manually", db)
        assert result.deactivated == 97
        record = await db.get(JobSnapshot, current["snapshot_id"])
        assert record.approved_at is not None
        assert record.approval_reason == "Confirmed board manually"
        with pytest.raises(ValueError):
            await approve_snapshot(current["snapshot_id"], "again", db)


async def test_scopes_remain_isolated_and_scope_policy_can_override_default(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    # Use distinct URLs to respect the currently global URL constraint.
    await submit(client, request(sync_clock, range(200, 300), scope="other"))
    async with db_context() as db:
        state = await db.get(JobSyncState, ("test", "other"))
        state.drop_threshold = 0.99
        await db.commit()
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    result = await submit(client, request(sync_clock, range(200, 203), scope="other"))
    assert result["deactivated"] == 97
    assert (await client.get("/api/jobs")).json()["total"] == 103


async def test_manually_approved_empty_can_close_jobs_and_old_snapshots_cannot_bypass_quarantine(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    old = request(sync_clock, range(100))
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(3)), "quarantined")
    assert (await client.post("/api/jobs/sync", json=old, headers=SERVICE_HEADERS)).status_code == 409
    empty = await submit(client, request(sync_clock, []), "quarantined")
    assert (await client.get("/api/jobs")).json()["total"] == 100
    async with db_context() as db:
        result = await approve_snapshot(empty["snapshot_id"], "Verified board is empty", db)
        assert result.deactivated == 100
        record = await db.get(JobSnapshot, empty["snapshot_id"])
        assert record.approval_reason == "Verified board is empty"


async def test_first_incomplete_fetch_can_be_followed_by_first_complete_fetch(client, sync_clock):
    await submit(client, request(sync_clock, [], snapshot_complete=False, http_status=0,
                                 response_hash=None, scrape_error="offline"), "rejected")
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, range(3)))


async def test_new_board_establishes_an_empty_baseline_only_after_confirmation(client, sync_clock):
    await submit(client, request(sync_clock, []), "quarantined")
    async with db_context() as db:
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.latest_snapshot_at is None
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, []))
    sync_clock.current += timedelta(minutes=1)
    await submit(client, request(sync_clock, []))


async def test_expired_candidate_cannot_be_manually_approved(client, sync_clock):
    await submit(client, request(sync_clock, range(100)))
    sync_clock.current += timedelta(minutes=1)
    pending = await submit(client, request(sync_clock, range(3)), "quarantined")
    sync_clock.current += timedelta(hours=4)
    async with db_context() as db:
        with pytest.raises(ValueError, match="expired"):
            await approve_snapshot(pending["snapshot_id"], "checked long ago", db)
