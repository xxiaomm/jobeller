from app.core.boards import Board, get_configured_boards
from app.db.session import get_db
from app.main import app
from app.services.job_alerts import record_job_alert_heartbeat
from test_core_flows import SERVICE_HEADERS, job_payload
from test_job_alerts import snapshot, submit


async def test_health_reports_enabled_boards_that_have_never_applied(client):
    app.dependency_overrides[get_configured_boards] = lambda: [
        Board(source="test", token="acme", company="Acme"),
        Board(source="lever", token="waiting", company="Waiting"),
        Board(source="test", token="old", company="Disabled", enabled=False),
    ]
    async for db in app.dependency_overrides[get_db]():
        await record_job_alert_heartbeat(db)
    await submit(client, snapshot(job_payload("first")))
    response = await client.get("/health/job-alerts", headers=SERVICE_HEADERS)
    assert response.status_code == 503
    assert response.json()["issues"] == ["sources_never_applied"]
    assert response.json()["never_applied_sources"] == [
        {"source": "lever", "source_scope": "waiting", "company": "Waiting"},
    ]

    waiting_job = job_payload("waiting", source="lever", source_scope="waiting", company="Waiting")
    await submit(client, {**snapshot(waiting_job), "source": "lever", "source_scope": "waiting", "company": "Waiting"})
    response = await client.get("/health/job-alerts", headers=SERVICE_HEADERS)
    assert response.status_code == 200
    assert response.json()["never_applied_sources"] == []


async def test_directory_shows_enabled_companies_and_open_jobs(client):
    app.dependency_overrides[get_configured_boards] = lambda: [
        Board(source="test", token="acme", company="Acme"),
        Board(source="test", token="other", company="Acme"),
        Board(source="lever", token="awaiting", company="Awaiting"),
        Board(source="lever", token="disabled", company="Disabled", enabled=False),
    ]
    open_job = job_payload("open")
    closed_job = job_payload("closed")
    await submit(client, snapshot(open_job, closed_job, minutes=-3))
    await submit(client, snapshot(open_job, minutes=-2))
    other_job = job_payload("other-board", source_scope="other")
    await submit(client, {**snapshot(other_job, minutes=-1), "source_scope": "other"})

    response = await client.get("/api/companies")
    assert response.status_code == 200
    directory = response.json()
    assert [(item["name"], item["open_jobs"]) for item in directory] == [("Acme", 2), ("Awaiting", 0)]
    assert directory[0]["last_synced_at"] and directory[1]["last_synced_at"] is None
