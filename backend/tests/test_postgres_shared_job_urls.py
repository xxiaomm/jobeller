import pytest
from sqlalchemy import func, inspect, select
from sqlalchemy.exc import IntegrityError

from app.models.job import Job
from test_core_flows import job_payload
from test_postgres_job_validation import pg_client  # noqa: F401
from test_postgres_sync import pg_db  # noqa: F401
from test_shared_job_urls import verify_shared_urls

pytestmark = pytest.mark.postgres


async def test_postgres_shared_urls_create_and_sync(pg_client):
    client, _ = pg_client
    await verify_shared_urls(client)


async def test_postgres_url_migration_preserves_jobs_and_source_identity_constraint(pg_db):
    factory, migrate = pg_db
    await migrate("0010", downgrade=True)
    async with factory() as db:
        job = Job(**job_payload("before-migration"))
        db.add(job)
        await db.commit()
        before = {column.name: getattr(job, column.name) for column in Job.__table__.columns}
    await migrate("head")
    async with factory() as db:
        job = await db.get(Job, before["id"])
        assert {column.name: getattr(job, column.name) for column in Job.__table__.columns} == before
        connection = await db.connection()
        constraints = await connection.run_sync(lambda conn: inspect(conn).get_unique_constraints("jobs"))
        assert not any(constraint["column_names"] == ["url"] for constraint in constraints)
        assert any(constraint["column_names"] == ["source", "source_scope", "external_id"] for constraint in constraints)
        # The same identity is still rejected even if the URL changes.
        db.add(Job(**{**job_payload("before-migration"), "url": "https://example.com/different"}))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
    await migrate("0010", downgrade=True)
    await migrate("head")
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 1


async def test_postgres_downgrade_with_shared_urls_fails_without_deleting_data(pg_db):
    factory, migrate = pg_db
    async with factory() as db:
        db.add_all([Job(**{**job_payload(str(i)), "url": "https://example.com/shared"}) for i in range(2)])
        await db.commit()
    with pytest.raises(IntegrityError):
        await migrate("0010", downgrade=True)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Job)) == 2
    # A failed downgrade leaves the migration version/schema intact.
    await migrate("head")
    async with factory() as db:
        db.add(Job(**{**job_payload("third"), "url": "https://example.com/shared"}))
        await db.commit()
        assert await db.scalar(select(func.count()).select_from(Job)) == 3
