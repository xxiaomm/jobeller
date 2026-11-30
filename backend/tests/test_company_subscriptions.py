from app.core.boards import Board, get_configured_boards
from app.db.session import get_db
from app.main import app
from app.services.job_alerts import send_next_job_alert
from test_core_flows import create_user, job_payload
from test_job_alerts import configure_alert_mail, snapshot, submit  # noqa: F401


async def test_company_subscription_matches_directory_jobs_and_alerts_once(client, email_sender, configure_alert_mail):
    app.dependency_overrides[get_configured_boards] = lambda: [
        Board(source="test", token="acme", company="Acme"),
        Board(source="test", token="other", company="Acme Labs"),
    ]
    existing = job_payload("existing")
    other = job_payload("other", source_scope="other", company="Acme Labs")
    await submit(client, snapshot(existing, minutes=-5))
    await submit(client, {**snapshot(other, minutes=-5), "source_scope": "other", "company": "Acme Labs"})

    directory = (await client.get("/api/companies")).json()
    criteria = {"companies": [directory[0]["name"]]}
    jobs = await client.get("/api/jobs", params=criteria)
    assert [job["external_id"] for job in jobs.json()["items"]] == ["existing"]
    auth = {"Authorization": f"Bearer {await create_user(client, email_sender)}"}
    saved = await client.post("/api/saved-searches", headers=auth, json={"name": "Acme", "filters": criteria})
    assert saved.status_code == 201
    assert saved.json()["filters"] == criteria

    new = job_payload("new", title="New Platform Engineer")
    other_new = job_payload("other-new", source_scope="other", company="Acme Labs")
    await submit(client, {**snapshot(other, other_new, minutes=-4), "source_scope": "other", "company": "Acme Labs"})
    accepted = snapshot(existing, new, minutes=-4)
    assert (await submit(client, accepted))["created"] == 1
    assert (await submit(client, accepted))["created"] == 1
    assert (await submit(client, snapshot(existing, new, minutes=-3)))["created"] == 0

    messages = []

    async def collect(message):
        messages.append(str(message["Subject"]))

    async for db in app.dependency_overrides[get_db]():
        assert await send_next_job_alert(db, collect)
        assert not await send_next_job_alert(db, collect)
    assert messages == ["New job match: New Platform Engineer at Acme"]

    opened = await client.get("/api/jobs", params=criteria)
    job_id = next(job["id"] for job in opened.json()["items"] if job["external_id"] == "new")
    assert (await submit(client, snapshot(existing, minutes=-2)))["deactivated"] == 1
    closed = await client.get(f"/api/jobs/{job_id}")
    assert closed.json()["is_active"] is False
    jobs = await client.get("/api/jobs", params=criteria)
    assert [job["external_id"] for job in jobs.json()["items"]] == ["existing"]
    directory = (await client.get("/api/companies")).json()
    assert directory[0]["open_jobs"] == 1
