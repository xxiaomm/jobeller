import json
from datetime import timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app import main
from app.core.boards import get_configured_boards
from app.core.config import settings
from app.db.session import get_db
from app.models.job import Job, JobSyncState
from app.models.job_alert import JobAlert
from app.services.job_alerts import send_next_job_alert
from test_core_flows import SERVICE_HEADERS, create_user, job_payload
from test_job_alerts import configure_alert_mail, save_search, submit  # noqa: F401
from test_postgres_sync import pg_db  # noqa: F401
from test_snapshot_integrity import request
from test_sync_changes import sync_clock  # noqa: F401


@pytest.mark.postgres
async def test_suspend_one_company_source_until_a_fresh_snapshot_is_applied(
    client, email_sender, configure_alert_mail, pg_db, sync_clock, monkeypatch, tmp_path,
):
    factory, _ = pg_db
    app = main.app

    async def database():
        async with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    monkeypatch.delitem(app.dependency_overrides, get_configured_boards, raising=False)
    monkeypatch.setattr(main, "async_session_factory", factory)

    async def start_with_manifest(name, lever_enabled, revision):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps([
            {"source": "greenhouse", "token": "acme", "company": "Acme"},
            {"source": "lever", "token": "acme", "company": "Acme", "enabled": lever_enabled},
        ]), encoding="utf-8")
        monkeypatch.setattr(settings, "job_board_manifest", path)
        monkeypatch.setattr(settings, "job_board_policy_revision", revision)
        async with app.router.lifespan_context(app):
            pass

    async def check_open_jobs(expected_ids):
        jobs = await client.get("/api/jobs", params={"companies": "Acme"})
        assert jobs.status_code == 200
        assert {job["external_id"] for job in jobs.json()["items"]} == expected_ids
        directory = await client.get("/api/companies")
        assert directory.status_code == 200
        assert [(company["name"], company["open_jobs"]) for company in directory.json()] == [("Acme", len(expected_ids))]
        options = await client.get("/api/companies/options", params={"q": "Acme"})
        assert options.json() == [{"name": "Acme", "open_jobs": len(expected_ids)}]

    await start_with_manifest("enabled", True, 1)
    token = await create_user(client, email_sender)
    await save_search(client, token, "Acme", companies=["Acme"])
    auth = {"Authorization": f"Bearer {token}"}

    greenhouse = job_payload("greenhouse-existing", source="greenhouse", title="Greenhouse Existing")
    greenhouse_new = job_payload("greenhouse-new", source="greenhouse", title="Greenhouse New")
    lever = job_payload("lever-existing", source="lever", title="Lever Existing")
    lever_new = job_payload("lever-new", source="lever", title="Lever New")
    await submit(client, request(sync_clock, [], source="greenhouse", jobs=[greenhouse]))
    await submit(client, request(sync_clock, [], source="lever", jobs=[lever]))
    sync_clock.current += timedelta(hours=1)
    await submit(client, request(sync_clock, [], source="greenhouse", jobs=[greenhouse, greenhouse_new]))
    old_snapshot = request(sync_clock, [], source="lever", jobs=[lever, lever_new])
    accepted = await submit(client, old_snapshot)
    captured_before_pause = request(sync_clock, [], source="lever", jobs=[lever, lever_new])
    greenhouse_ids = {"greenhouse-existing", "greenhouse-new"}
    await check_open_jobs(greenhouse_ids | {"lever-existing", "lever-new"})
    async with factory() as db:
        lever_id = await db.scalar(select(Job.id).where(Job.external_id == "lever-new"))
        assert set(await db.scalars(select(JobAlert.status))) == {"pending"}
    assert (await client.post(f"/api/favorites/{lever_id}", headers=auth)).status_code == 200

    sync_clock.current += timedelta(hours=1)
    await start_with_manifest("disabled", False, 2)
    await check_open_jobs(greenhouse_ids)
    health = (await client.get("/health/job-alerts", headers=SERVICE_HEADERS)).json()
    assert {entry["source"] for entry in health["sources"]} == {"greenhouse"}
    detail = (await client.get(f"/api/jobs/{lever_id}")).json()
    assert detail["is_active"] is True and detail["source_suspended"] is True
    favorites = (await client.get("/api/favorites", headers=auth)).json()
    assert [(job["id"], job["source_suspended"]) for job in favorites] == [(lever_id, True)]
    blocked = await client.post("/api/jobs/sync", headers=SERVICE_HEADERS,
                                json=request(sync_clock, [], source="lever", jobs=[lever, lever_new]))
    assert blocked.status_code == 409 and blocked.json()["detail"] == "Job source is disabled"

    sync_clock.current += timedelta(hours=1)
    await start_with_manifest("stale-instance", True, 1)
    await check_open_jobs(greenhouse_ids)
    captured_during_pause = request(sync_clock, [], source="lever", jobs=[lever, lever_new])
    blocked = await client.post("/api/jobs/sync", headers=SERVICE_HEADERS, json=captured_during_pause)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "Job source is disabled"
    blocked = await client.post("/api/jobs", headers=SERVICE_HEADERS, json=lever)
    assert blocked.status_code == 409 and blocked.json()["detail"] == "Job source is disabled"
    async with factory() as db:
        state = await db.get(JobSyncState, ("lever", "acme"))
        assert state.source_disabled is True and state.board_policy_revision == 2
        with pytest.raises(IntegrityError, match="ck_job_source_disabled_is_suspended"):
            await db.execute(text(
                "UPDATE job_sync_states SET suspended_at = NULL WHERE source = 'lever' AND source_scope = 'acme'"
            ))

    sync_clock.current += timedelta(hours=1)
    await start_with_manifest("reenabled", True, 3)
    await start_with_manifest("stale-disabled-instance", False, 2)
    async with factory() as db:
        state = await db.get(JobSyncState, ("lever", "acme"))
        assert state.source_disabled is False and state.board_policy_revision == 3
        assert state.suspended_at == sync_clock.current
    await check_open_jobs(greenhouse_ids)
    health = (await client.get("/health/job-alerts", headers=SERVICE_HEADERS)).json()
    assert "sources_awaiting_sync" in health["issues"]
    assert await submit(client, old_snapshot) == accepted
    for stale_snapshot in (captured_before_pause, captured_during_pause):
        stale = await client.post("/api/jobs/sync", headers=SERVICE_HEADERS, json=stale_snapshot)
        assert stale.status_code == 409 and "after the source was re-enabled" in stale.json()["detail"]
    await check_open_jobs(greenhouse_ids)
    sync_clock.current += timedelta(minutes=1)
    rejected = await submit(client, request(
        sync_clock, [], source="lever", jobs=[lever, lever_new], snapshot_complete=False, scrape_error="timeout",
    ))
    assert rejected["status"] == "rejected"
    await check_open_jobs(greenhouse_ids)

    sync_clock.current += timedelta(hours=1)
    restored = job_payload("lever-restored", source="lever", title="Lever Restored")
    recovered = await submit(client, request(sync_clock, [], source="lever", jobs=[lever_new, restored]))
    assert (recovered["created"], recovered["deactivated"]) == (1, 1)
    await check_open_jobs(greenhouse_ids | {"lever-new", "lever-restored"})
    health = (await client.get("/health/job-alerts", headers=SERVICE_HEADERS)).json()
    assert "sources_awaiting_sync" not in health["issues"]
    detail = (await client.get(f"/api/jobs/{lever_id}")).json()
    assert detail["is_active"] is True and detail["source_suspended"] is False

    delivered = []

    async def deliver(message):
        delivered.append(str(message["Subject"]))

    async with factory() as db:
        state = await db.get(JobSyncState, ("lever", "acme"))
        assert state.source_disabled is False and state.suspended_at is None
        await db.rollback()
        assert await send_next_job_alert(db, deliver)
        assert await send_next_job_alert(db, deliver)
        assert not await send_next_job_alert(db, deliver)
        alerts = (await db.execute(select(Job.external_id, JobAlert.status, JobAlert.attempts).join(JobAlert))).all()
        assert set(alerts) == {
            ("greenhouse-new", "sent", 1), ("lever-restored", "sent", 1), ("lever-new", "cancelled", 0),
        }
    assert set(delivered) == {"New job match: Greenhouse New at Acme", "New job match: Lever Restored at Acme"}
