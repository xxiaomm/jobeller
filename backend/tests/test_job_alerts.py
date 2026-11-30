from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import logging
import smtplib
from urllib.parse import urlsplit
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.core.config import settings
from app.db.session import get_db
from app.main import app
from app.models.job import Job
from app.models.job_alert import JobAlert, JobAlertHeartbeat
from app.models.saved_search import SavedSearch
from app.services.job_alerts import record_job_alert_heartbeat, send_next_job_alert, unsubscribe_token
from test_core_flows import SERVICE_HEADERS, create_user, job_payload
from test_postgres_sync import pg_db  # noqa: F401
from sync_helpers import complete_snapshot


async def save_search(client, token, name, **filters):
    result = await client.post("/api/saved-searches", headers={"Authorization": f"Bearer {token}"},
                               json={"name": name, "filters": filters})
    assert result.status_code == 201
    return result.json()["id"]


def snapshot(*jobs, minutes=0):
    return complete_snapshot({
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(),
        "jobs": list(jobs),
    })


async def submit(client, payload):
    result = await client.post("/api/jobs/sync", json=payload, headers=SERVICE_HEADERS)
    assert result.status_code == 200, result.text
    return result.json()


@pytest.fixture
def configure_alert_mail(monkeypatch):
    monkeypatch.setattr(settings, "smtp_from_email", "alerts@example.test")
    monkeypatch.setattr(settings, "backend_url", "https://api.example.test")


async def test_alerts_only_for_new_applied_matches_and_deduplicate_overlapping_searches(
    client, email_sender, configure_alert_mail,
):
    old = job_payload("old", title="Backend Engineer")
    token = await create_user(client, email_sender)
    await save_search(client, token, "Backend", title="backend")
    await save_search(client, token, "Remote", title="engineer", location="remote")
    other = await create_user(client, email_sender, "other@example.com")
    await save_search(client, other, "Completely different", title="Designer")

    new = job_payload("new", title="Backend Engineer")
    # Use a historical timeline to model successive fetches without future clock skew.
    rejected_first = {**snapshot(old, minutes=-9), "snapshot_complete": False, "scrape_error": "upstream timeout"}
    assert (await submit(client, rejected_first))["status"] == "rejected"
    assert (await submit(client, snapshot(old, minutes=-8)))["created"] == 1
    quarantine = snapshot(new, minutes=-7)
    assert (await submit(client, quarantine))["status"] == "quarantined"
    incomplete = {**snapshot(old, new, minutes=-6), "snapshot_complete": False, "scrape_error": "upstream timeout"}
    assert (await submit(client, incomplete))["status"] == "rejected"
    items = (await client.get("/api/jobs")).json()["items"]
    assert [item["external_id"] for item in items] == ["old"]
    async for db in app.dependency_overrides[get_db]():
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 0

    accepted = snapshot(old, new, minutes=-5)
    assert (await submit(client, accepted))["created"] == 1
    assert (await submit(client, accepted))["created"] == 1
    assert (await submit(client, snapshot(old, new, minutes=-4)))["created"] == 0
    updated = {**old, "title": "Senior Backend Engineer"}
    assert (await submit(client, snapshot(updated, new, minutes=-3)))["updated"] == 1
    assert (await submit(client, snapshot(new, minutes=-2)))["deactivated"] == 1
    assert (await submit(client, snapshot(updated, new, minutes=-1)))["created"] == 0

    emails: list[EmailMessage] = []

    async def deliver(email):
        emails.append(email)

    async for db in app.dependency_overrides[get_db]():
        assert await send_next_job_alert(db, deliver) is True
        assert await send_next_job_alert(db, deliver) is False
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 1
        alert = await db.scalar(select(JobAlert))
        assert alert.status == "sent" and alert.attempts == 1 and len(alert.search_ids) == 2
    assert len(emails) == 1
    assert str(emails[0]["To"]) == "user@example.com"
    assert str(emails[0]["List-Unsubscribe-Post"]) == "List-Unsubscribe=One-Click"
    raw_unsubscribe = next(line for line in emails[0].as_bytes().splitlines() if line.startswith(b"List-Unsubscribe:"))
    assert raw_unsubscribe == f"List-Unsubscribe: {emails[0]['List-Unsubscribe']}".encode()
    assert "/jobs/" in emails[0].get_content()


async def check_work_location_filters(client, email_sender):
    token = await create_user(client, email_sender)
    criteria = {"title": "PyTorch", "region": "us", "workplace_type": "remote"}
    saved_id = await save_search(client, token, "US remote", **criteria)
    headers = {"Authorization": f"Bearer {token}"}
    saved = (await client.get("/api/saved-searches", headers=headers)).json()
    assert saved[0]["filters"] == criteria
    assert saved[0]["id"] == saved_id
    await submit(client, {**snapshot(minutes=-1), "allow_empty_snapshot": True})

    jobs = [
        job_payload("us-text", location="United States - Remote", title="PyTorch Developer"),
        {**job_payload("us-structured", location=None, title="PyTorch Engineer"),
         "country_code": "US", "workplace_type": "remote"},
        job_payload("us-other-title", location="USA (Remote)"),
        {**job_payload("ca-hybrid", location="Toronto Remote"), "country_code": "CA", "workplace_type": "hybrid"},
        {**job_payload("europe-onsite", location="On-site"), "country_code": "DE"},
        job_payload("cn-onsite", location="Shanghai, China (On-site)"),
        job_payload("us-hybrid", location="Seattle (Hybrid / Remote days)"),
        job_payload("unknown-region", location="Remote"),
        job_payload("unknown-mode", location="United States"),
        job_payload("australia", location="Australia (Remote)"),
    ]
    assert (await submit(client, snapshot(*jobs)))["created"] == len(jobs)
    for region, workplace_type, expected in (
        ("us", "remote", {"us-text", "us-structured", "us-other-title"}),
        ("us", "hybrid", {"us-hybrid"}),
        ("ca", "hybrid", {"ca-hybrid"}),
        ("ca", "remote", set()),
        ("europe", "on-site", {"europe-onsite"}),
        ("cn", "on-site", {"cn-onsite"}),
    ):
        response = await client.get("/api/jobs", params={"region": region, "workplace_type": workplace_type})
        assert response.status_code == 200
        assert {item["external_id"] for item in response.json()["items"]} == expected
    response = await client.get("/api/jobs", params=saved[0]["filters"])
    assert response.status_code == 200
    assert {item["external_id"] for item in response.json()["items"]} == {"us-text", "us-structured"}

    sent = []

    async def deliver(message):
        sent.append(message)

    async for db in app.dependency_overrides[get_db]():
        assert await send_next_job_alert(db, deliver)
        assert await send_next_job_alert(db, deliver)
        assert not await send_next_job_alert(db, deliver)
        sent_jobs = await db.scalars(select(Job.external_id).join(JobAlert).where(JobAlert.status == "sent"))
        assert set(sent_jobs) == {"us-text", "us-structured"}
    assert len(sent) == 2


async def test_work_location_filters_match_in_search_and_alerts(client, email_sender, configure_alert_mail):
    await check_work_location_filters(client, email_sender)


@pytest.mark.postgres
async def test_postgres_work_location_filters(client, email_sender, configure_alert_mail, pg_db, monkeypatch):
    factory, _ = pg_db

    async def database():
        async with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    await check_work_location_filters(client, email_sender)


async def check_title_keyword_search(client, email_sender):
    token = await create_user(client, email_sender)
    criteria = {"title": "AI Engineer", "companies": ["Acme"]}
    await save_search(client, token, "AI titles", **criteria)
    headers = {"Authorization": f"Bearer {token}"}
    saved = (await client.get("/api/saved-searches", headers=headers)).json()[0]
    assert saved["filters"] == criteria

    await submit(client, {**snapshot(minutes=-1), "allow_empty_snapshot": True})
    jobs = [
        job_payload("engineer", title="Senior ML/AI Engineer"),
        job_payload("hyphen", title="AI-ML Engineer"),
        job_payload("developer", title="AI Developer"),
        job_payload("scientist", title="Senior AI Research Scientist"),
        job_payload("retail", title="Retail Engineer"),
        job_payload("ml-only", title="Machine Learning Engineer"),
        {**job_payload("description", title="Software Developer"), "description": "Work as an AI Engineer."},
        job_payload("cpp", title="C++ Developer"),
        job_payload("csharp", title="C# Developer"),
    ]
    assert (await submit(client, snapshot(*jobs)))["created"] == len(jobs)

    async def search(**params):
        response = await client.get("/api/jobs", params=params)
        assert response.status_code == 200, response.text
        return [item["external_id"] for item in response.json()["items"]]

    ranked = await search(**saved["filters"])
    assert set(ranked[:2]) == {"engineer", "hyphen"}
    assert set(ranked[2:]) == {"developer", "scientist"}
    assert set(await search(title="ai")) == set(ranked)
    assert set(await search(title="Engineer")) == {"engineer", "hyphen", "retail", "ml-only"}
    assert set(await search(title="Senior AI Engineer")) == {"engineer", "scientist"}
    assert await search(title="C++") == ["cpp"]

    async def deliver(_message):
        pass

    async for db in app.dependency_overrides[get_db]():
        for _ in ranked:
            assert await send_next_job_alert(db, deliver)
        assert not await send_next_job_alert(db, deliver)
        sent = await db.scalars(select(Job.external_id).join(JobAlert).where(JobAlert.status == "sent"))
        assert set(sent) == set(ranked)


async def test_title_keyword_search(client, email_sender, configure_alert_mail):
    await check_title_keyword_search(client, email_sender)


@pytest.mark.postgres
async def test_postgres_title_keyword_search(client, email_sender, configure_alert_mail, pg_db, monkeypatch):
    factory, _ = pg_db

    async def database():
        async with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    await check_title_keyword_search(client, email_sender)


async def test_retry_has_stable_message_id_then_terminal_failure_and_monitoring(
    client, email_sender, configure_alert_mail, monkeypatch,
):
    monkeypatch.setattr(settings, "job_alert_max_attempts", 2)
    token = await create_user(client, email_sender)
    await save_search(client, token, "Backend", title="backend")
    await submit(client, {**snapshot(minutes=-1), "allow_empty_snapshot": True})
    await submit(client, snapshot(job_payload("new", title="Backend Engineer")))
    calls = []

    async def fail(email):
        calls.append(str(email["Message-ID"]))
        raise smtplib.SMTPDataError(451, b"Temporary SMTP failure with private details")

    assert (await client.get("/health/job-alerts")).status_code == 401
    health = await client.get("/health/job-alerts", headers=SERVICE_HEADERS)
    assert health.status_code == 503 and "worker_stale" in health.json()["issues"]
    async for db in app.dependency_overrides[get_db]():
        await record_job_alert_heartbeat(db)
        assert await send_next_job_alert(db, fail)
        assert not await send_next_job_alert(db, fail)
        alert = await db.scalar(select(JobAlert))
        assert alert.status == "pending" and alert.attempts == 1 and alert.last_error == "SMTPDataError (451)"
        assert alert.next_attempt_at > datetime.now(timezone.utc).replace(tzinfo=None)
        await db.execute(update(JobAlert).values(next_attempt_at=func.now()))
        await db.commit()
        assert await send_next_job_alert(db, fail)
        assert not await send_next_job_alert(db, fail)
        await db.refresh(alert)
        assert alert.status == "failed" and alert.attempts == 2 and alert.finished_at is not None
    assert len(calls) == 2 and calls[0] == calls[1]
    health = await client.get("/health/job-alerts", headers=SERVICE_HEADERS)
    assert health.status_code == 503
    assert health.json()["issues"] == ["recent_delivery_failures"]
    assert health.json()["queue"]["failed"] == 1
    assert health.json()["sources"][0]["last_applied_snapshot_at"] is not None
    assert "private details" not in health.text


async def test_invalid_saved_search_fails_one_alert_and_next_alert_sends(
    client, email_sender, configure_alert_mail,
):
    token = await create_user(client, email_sender)
    bad_search = await save_search(client, token, "Backend", title="Backend")
    await save_search(client, token, "Design", title="Designer")
    await submit(client, {**snapshot(minutes=-1), "allow_empty_snapshot": True})
    await submit(client, snapshot(job_payload("backend", title="Backend Engineer"),
                                  job_payload("design", title="Product Designer")))
    sent = []

    async def deliver(message):
        sent.append(str(message["Subject"]))

    async for db in app.dependency_overrides[get_db]():
        await db.execute(update(SavedSearch).where(SavedSearch.id == bad_search).values(
            filters={"title": {"invalid": True}},
        ))
        await db.execute(update(JobAlert).where(JobAlert.job_id == 1).values(
            next_attempt_at=datetime.now(timezone.utc) - timedelta(minutes=1),
        ))
        await db.commit()

        assert await send_next_job_alert(db, deliver)
        assert sent == []
        failed = await db.scalar(select(JobAlert).where(JobAlert.job_id == 1))
        assert failed.status == "failed"
        assert failed.last_error == "Invalid saved search filters"
        await db.commit()
        assert await send_next_job_alert(db, deliver)
        assert sent == ["New job match: Product Designer at Acme"]


@pytest.mark.parametrize(("method", "status", "valid", "prefix", "suffix"), [
    ("GET", 200, True, "", ""),
    ("POST", 200, True, "", ""),
    ("GET", 404, False, "", ""),
    ("POST", 404, False, "", ""),
    ("POST", 422, True, "", ""),
    ("GET", 307, True, "/prefix", "/?token=private-query"),
])
def test_unsubscribe_access_logs_redact_credentials(caplog, monkeypatch, method, status, valid, prefix, suffix):
    logger = logging.getLogger("uvicorn.access")
    caplog.set_level(logging.INFO, logger=logger.name)
    # Alembic's logging configuration can disable existing loggers in this process.
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "propagate", False)
    alert_id = uuid4().hex
    token = unsubscribe_token(alert_id) if valid else f"{alert_id}.{'0' * 64}"
    route = f"{prefix}/api/job-alerts/unsubscribe/"
    logger.addHandler(caplog.handler)
    try:
        logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1234", method, f"{route}{token}{suffix}", "1.1", status)
    finally:
        logger.removeHandler(caplog.handler)

    assert f'"{method} {route}[redacted] HTTP/1.1" {status}' in caplog.text
    assert alert_id not in caplog.text
    assert token not in caplog.text
    assert "private-query" not in caplog.text


async def test_unsubscribe_get_is_safe_and_post_pauses_only_matching_searches(
    client, email_sender, configure_alert_mail,
):
    token = await create_user(client, email_sender)
    auth = {"Authorization": f"Bearer {token}"}
    backend = await save_search(client, token, "Backend", title="Backend")
    remote = await save_search(client, token, "Remote", location="Remote")
    design = await save_search(client, token, "Design", title="Designer")
    await submit(client, {**snapshot(minutes=-1), "allow_empty_snapshot": True})
    await submit(client, snapshot(job_payload("sent", title="Backend Engineer")))
    await submit(client, snapshot(job_payload("sent", title="Backend Engineer"),
                                  job_payload("queued", title="Backend Engineer"), minutes=1))

    emails = []

    async def deliver(email):
        emails.append(email)

    async for db in app.dependency_overrides[get_db]():
        # Make the first job's email deterministic even if both were queued in the same second.
        await db.execute(update(JobAlert).where(JobAlert.job_id == 2).values(
            next_attempt_at=datetime.now(timezone.utc) + timedelta(minutes=1)))
        await db.commit()
        assert await send_next_job_alert(db, deliver)

    assert len(emails) == 1
    link = urlsplit(str(emails[0]["List-Unsubscribe"]).removeprefix("<").removesuffix(">"))
    assert (link.scheme, link.netloc) == ("https", "api.example.test")
    unsubscribe = link.path
    assert str(emails[0]["List-Unsubscribe-Post"]) == "List-Unsubscribe=One-Click"

    assert (await client.get(unsubscribe)).status_code == 200
    searches = (await client.get("/api/saved-searches", headers=auth)).json()
    assert all(search["is_enabled"] for search in searches)
    assert (await client.post(unsubscribe)).status_code == 422
    invalid = f"/api/job-alerts/unsubscribe/{uuid4().hex}.{'0' * 64}"
    assert (await client.get(invalid)).status_code == 404
    assert (await client.post(invalid, data={"List-Unsubscribe": "One-Click"})).status_code == 404
    response = await client.post(unsubscribe, files={"List-Unsubscribe": (None, "One-Click")})
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    searches = (await client.get("/api/saved-searches", headers=auth)).json()
    assert {s["id"]: s["is_enabled"] for s in searches} == {backend: False, remote: False, design: True}

    async def must_not_deliver(_):
        pytest.fail("Unsubscribed job alert was sent")

    async for db in app.dependency_overrides[get_db]():
        await db.execute(update(JobAlert).where(JobAlert.status == "pending").values(next_attempt_at=func.now()))
        await db.commit()
        assert await send_next_job_alert(db, must_not_deliver)
        assert await db.scalar(select(func.count()).select_from(JobAlert).where(JobAlert.status == "cancelled")) == 1
    assert (await client.patch(f"/api/saved-searches/{backend}", json={"is_enabled": True}, headers=auth)).status_code == 200
    assert (await client.post(unsubscribe, data={"List-Unsubscribe": "One-Click"})).status_code == 200
    searches = (await client.get("/api/saved-searches", headers=auth)).json()
    assert {s["id"]: s["is_enabled"] for s in searches}[backend]


async def test_monitoring_reports_quarantine_staleness_and_queue_delay(client, email_sender):
    token = await create_user(client, email_sender)
    await save_search(client, token, "Acme", company="Acme")
    await submit(client, {**snapshot(minutes=-201), "allow_empty_snapshot": True})
    accepted = snapshot(job_payload("one"), job_payload("two"), minutes=-200)
    await submit(client, accepted)
    assert (await submit(client, snapshot(job_payload("unexpected"), minutes=-100)))["status"] == "quarantined"
    async for db in app.dependency_overrides[get_db]():
        await record_job_alert_heartbeat(db)
        await db.execute(update(JobAlert).values(next_attempt_at=datetime.now(timezone.utc) - timedelta(minutes=6)))
        await db.execute(update(JobAlertHeartbeat).values(last_polled_at=datetime.now(timezone.utc) - timedelta(minutes=4)))
        await db.commit()
    health = await client.get("/health/job-alerts", headers=SERVICE_HEADERS)
    assert health.status_code == 503
    assert set(health.json()["issues"]) == {"worker_stale", "queue_overdue", "sources_stale", "sources_quarantined"}
    assert health.json()["sources"][0]["unsuccessful_since_last_apply"] == 1
