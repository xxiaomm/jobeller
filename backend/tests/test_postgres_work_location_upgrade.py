from datetime import datetime, timezone

import pytest
from sqlalchemy import MetaData, Table, text

from app.api.routes.saved_searches import filters_key
from app.models.job import Job, JobSyncState
from app.models.saved_search import SavedSearch
from app.models.user import User
from test_core_flows import job_payload
from test_postgres_sync import pg_db  # noqa: F401


@pytest.mark.postgres
async def test_upgrade_previous_head_preserves_jobs_subscriptions_and_suspension(pg_db):
    factory, migrate = pg_db
    await migrate("0016", downgrade=True)
    suspended_at = datetime.now(timezone.utc)
    async with factory.begin() as db:
        connection = await db.connection()
        historical_jobs = await connection.run_sync(lambda conn: Table("jobs", MetaData(), autoload_with=conn))
        historical_states = await connection.run_sync(lambda conn: Table("job_sync_states", MetaData(), autoload_with=conn))
        result = await db.execute(historical_jobs.insert().values(
            **job_payload("before-work-location", location="Toronto, Canada (Hybrid)")
        ).returning(historical_jobs.c.id))
        job_id = result.scalar_one()
        user = User(email="work-location-upgrade@example.com", email_verified_at=suspended_at)
        db.add(user)
        await db.flush()
        criteria = {"companies": ["Acme"]}
        search = SavedSearch(user_id=user.id, name="Acme", filters=criteria, filters_key=filters_key(criteria))
        db.add(search)
        await db.execute(historical_states.insert().values(source="test", source_scope="acme", suspended_at=suspended_at))
        await db.flush()
        search_id = search.id

    await migrate("head")
    async with factory() as db:
        assert list(await db.scalars(text("SELECT version_num FROM alembic_version"))) == ["0018"]
        job = await db.get(Job, job_id)
        assert job.location == "Toronto, Canada (Hybrid)"
        assert job.country_code is None and job.workplace_type is None
        assert (await db.get(SavedSearch, search_id)).filters == criteria
        state = await db.get(JobSyncState, ("test", "acme"))
        assert state.suspended_at == suspended_at
        assert state.source_disabled is True and state.board_policy_revision is None
