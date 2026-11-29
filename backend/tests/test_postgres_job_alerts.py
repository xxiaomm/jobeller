import asyncio
from datetime import datetime, timezone
from hashlib import sha256
from json import dumps

import pytest
from sqlalchemy import func, select

from app.models.job import Job
from app.models.job_alert import JobAlert
from app.models.saved_search import SavedSearch
from app.models.user import User
from app.schemas.job import JobSyncRequest
from app.services.job_sync import sync_snapshot
from app.services.job_alerts import send_next_job_alert
from test_core_flows import job_payload
from test_job_alerts import configure_alert_mail, snapshot  # noqa: F401
from test_postgres_sync import pg_db  # noqa: F401

pytestmark = pytest.mark.postgres


async def test_concurrent_sync_and_workers_send_one_job_alert(pg_db, configure_alert_mail):
    factory, _ = pg_db
    async with factory.begin() as db:
        user = User(email="job-alerts@example.com", email_verified_at=datetime.now(timezone.utc))
        db.add(user)
        await db.flush()
        for filters in ({"title": "backend"}, {"location": "remote"}):
            db.add(SavedSearch(
                user_id=user.id, name="Matching search", filters=filters,
                filters_key=sha256(dumps(filters, sort_keys=True).encode()).hexdigest(),
            ))

    existing = job_payload("existing", source="lever", title="Backend Engineer")
    second_page = job_payload("second-page", source="lever", title="Backend Engineer")
    new = job_payload("new", source="lever", title="Backend Engineer")
    baseline = JobSyncRequest.model_validate({**snapshot(existing, second_page), "source": "lever"})
    failed_page = JobSyncRequest.model_validate({
        **snapshot(minutes=1), "source": "lever", "snapshot_complete": False,
        "http_status": 503, "raw_count": 1, "scrape_error": "Lever page skip=1 failed",
    })
    payload = JobSyncRequest.model_validate({**snapshot(existing, second_page, new, minutes=2), "source": "lever"})

    async def sync(request):
        async with factory() as db:
            return await sync_snapshot(request, db)

    first_runs = await asyncio.gather(sync(baseline), sync(baseline))
    assert all(result.created == 2 for result in first_runs)
    failed = await sync(failed_page)
    assert failed.status == "rejected" and failed.deactivated == 0
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 0
        active_ids = set(await db.scalars(select(Job.external_id).where(Job.is_active.is_(True))))
        assert active_ids == {"existing", "second-page"}

    results = await asyncio.gather(sync(payload), sync(payload))
    assert results[0] == results[1]
    assert results[0].created == 1

    entered = asyncio.Event()
    release = asyncio.Event()
    delivered = []

    async def send(message):
        entered.set()
        await release.wait()
        delivered.append(message)

    async def worker():
        async with factory() as db:
            return await send_next_job_alert(db, send)

    first = asyncio.create_task(worker())
    try:
        await asyncio.wait_for(entered.wait(), timeout=5)
        assert not await asyncio.wait_for(worker(), timeout=5)
    finally:
        release.set()
    assert await first
    assert not await worker()
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(JobAlert)) == 1
        alert = await db.scalar(select(JobAlert))
        assert alert.status == "sent" and alert.attempts == 1
    assert len(delivered) == 1
