"""Exercise favorites through HTTP with independent PostgreSQL transactions."""
import asyncio

import pytest
import pytest_asyncio
from fastapi import Header, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.api.deps import get_current_user
from app.db.session import get_db
from app.main import app
from app.models.favorite import Favorite
from app.models.job import Job
from app.models.user import User
from test_core_flows import job_payload
from test_postgres_sync import pg_db  # noqa: F401

pytestmark = pytest.mark.postgres


@pytest_asyncio.fixture
async def favorites_client(pg_db):
    factory, _ = pg_db
    async with factory() as db:
        users = [User(email=f"favorites-{i}@example.com") for i in range(2)]
        job = Job(**job_payload("concurrent-favorite"))
        db.add_all([*users, job])
        await db.commit()
        user_ids = [user.id for user in users]
        job_id = job.id

    async def database():
        async with factory() as db:
            yield db

    # Isolate the concurrent write tests from session authentication, which has
    # separate integration coverage. Requests still pass through Depends.
    async def user(x_test_user: int = Header(default=None)):
        if x_test_user not in user_ids:
            raise HTTPException(status_code=401)
        return users[user_ids.index(x_test_user)]

    original = app.dependency_overrides.copy()
    app.dependency_overrides[get_db] = database
    app.dependency_overrides[get_current_user] = user
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client, factory, user_ids, job_id
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original)


def headers(user_id):
    return {"X-Test-User": str(user_id)}


async def test_postgres_concurrent_adds_wait_for_unique_conflict_and_all_succeed(favorites_client):
    client, factory, users, job_id = favorites_client
    path = f"/api/favorites/{job_id}"
    async with factory() as blocker:
        # An uncommitted insert is invisible to SELECT but must be honored by
        # uniqueness checking: this deterministically recreates the old race.
        await blocker.execute(insert(Favorite).values(user_id=users[0], job_id=job_id))
        requests = asyncio.gather(*(client.post(path, headers=headers(users[0])) for _ in range(8)))
        try:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(asyncio.shield(requests), timeout=0.2)
        finally:
            await blocker.commit()
        responses = await requests
    assert all(response.status_code == 200 for response in responses)
    assert all(response.json() == {"job_id": job_id, "favorited": True} for response in responses)
    async with factory() as db:
        row = await db.scalar(select(Favorite))
        identity = (row.id, row.created_at)
        assert await db.scalar(select(func.count()).select_from(Favorite)) == 1
    assert (await client.post(path, headers=headers(users[0]))).status_code == 200
    async with factory() as db:
        row = await db.scalar(select(Favorite))
        assert (row.id, row.created_at) == identity


async def test_postgres_concurrent_deletes_are_idempotent_and_can_be_added_again(favorites_client):
    client, factory, users, job_id = favorites_client
    path = f"/api/favorites/{job_id}"
    assert (await client.post(path, headers=headers(users[0]))).status_code == 200
    responses = await asyncio.gather(*(client.delete(path, headers=headers(users[0])) for _ in range(8)))
    assert all(response.status_code == 204 for response in responses)
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Favorite)) == 0
    assert (await client.post(path, headers=headers(users[0]))).status_code == 200
    assert [job["id"] for job in (await client.get("/api/favorites", headers=headers(users[0]))).json()] == [job_id]


async def test_postgres_favorites_are_isolated_between_users(favorites_client):
    client, factory, users, job_id = favorites_client
    path = f"/api/favorites/{job_id}"
    responses = await asyncio.gather(*(client.post(path, headers=headers(user)) for user in users))
    assert all(response.status_code == 200 for response in responses)
    assert (await client.delete(path, headers=headers(users[0]))).status_code == 204
    assert (await client.get("/api/favorites", headers=headers(users[0]))).json() == []
    assert len((await client.get("/api/favorites", headers=headers(users[1]))).json()) == 1
    async with factory() as db:
        assert await db.scalar(select(Favorite.user_id)) == users[1]


async def test_postgres_favorites_reject_unauthorized_and_missing_job(favorites_client):
    client, factory, users, job_id = favorites_client
    for method in [client.post, client.delete]:
        assert (await method(f"/api/favorites/{job_id}")).status_code == 401
    assert (await client.post("/api/favorites/2147483647", headers=headers(users[0]))).status_code == 404
    assert (await client.delete("/api/favorites/2147483647", headers=headers(users[0]))).status_code == 204
    async with factory() as db:
        assert await db.scalar(select(func.count()).select_from(Favorite)) == 0
