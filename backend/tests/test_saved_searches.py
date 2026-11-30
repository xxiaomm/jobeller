import asyncio

import pytest
from httpx import AsyncClient

from app.db.session import get_db
from app.main import app
from test_core_flows import SERVICE_HEADERS, create_user, job_payload
from test_postgres_sync import pg_db  # noqa: F401


async def test_saved_search_management_is_scoped_to_its_owner(client: AsyncClient, email_sender):
    path = "/api/saved-searches"
    payload = {"name": "  Remote engineering  ", "filters": {"title": "  Engineer  ", "location": " "}}
    assert (await client.get(path)).status_code == 401
    assert (await client.post(path, json=payload)).status_code == 401

    owner_token = await create_user(client, email_sender)
    other_token = await create_user(client, email_sender, "other@example.com")
    owner = {"Authorization": f"Bearer {owner_token}"}
    other = {"Authorization": f"Bearer {other_token}"}

    created = await client.post(path, json=payload, headers=owner)
    assert created.status_code == 201
    search = created.json()
    assert search == {
        "id": search["id"], "name": "Remote engineering", "filters": {"title": "Engineer"}, "is_enabled": True,
    }
    item_path = f"{path}/{search['id']}"
    assert (await client.get(path, headers=owner)).json() == [search]
    assert (await client.get(path, headers=other)).json() == []
    assert (await client.patch(item_path, json={"is_enabled": False}, headers=other)).status_code == 404
    assert (await client.delete(item_path, headers=other)).status_code == 204
    assert (await client.get(path, headers=owner)).json() == [search]

    assert (await client.post(path, json=payload, headers=owner)).status_code == 409
    assert (await client.post(path, json=payload, headers=other)).status_code == 201
    another = await client.post(path, json={"name": "Acme", "filters": {"company": "Acme"}}, headers=owner)
    assert another.status_code == 201
    assert (await client.patch(item_path, json={"filters": {"company": "Acme"}}, headers=owner)).status_code == 409

    paused = await client.patch(item_path, json={"is_enabled": False}, headers=owner)
    assert paused.json() == {**search, "is_enabled": False}
    edited = await client.patch(item_path, json={"name": "Design", "filters": {"title": "Designer"}}, headers=owner)
    assert edited.json() == {**search, "name": "Design", "filters": {"title": "Designer"}, "is_enabled": False}
    assert (await client.patch(item_path, json={"is_enabled": True}, headers=owner)).json()["is_enabled"] is True
    assert (await client.delete(item_path, headers=owner)).status_code == 204
    assert (await client.delete(item_path, headers=owner)).status_code == 204
    assert (await client.get(path, headers=owner)).json() == [another.json()]


async def test_saved_search_round_trips_the_job_board_matching_rules(client: AsyncClient, email_sender):
    token = await create_user(client, email_sender)
    headers = {"Authorization": f"Bearer {token}"}
    path = "/api/saved-searches"
    criteria = {"title": "  100% Backend_ ", "company": " acme", "location": "remote "}
    created = await client.post(path, json={"name": "Backend", "filters": criteria}, headers=headers)
    assert created.status_code == 201
    saved = (await client.get(path, headers=headers)).json()[0]

    for external_id, title, active in (
        ("match", "Senior 100% Backend_ Engineer", True),
        ("not-literal", "Senior 100x BackendX Engineer", True),
        ("closed", "Senior 100% Backend_ Engineer", False),
    ):
        job = {**job_payload(external_id, title=title), "is_active": active}
        response = await client.post("/api/jobs", json=job, headers=SERVICE_HEADERS)
        assert response.status_code == 201

    original = await client.get("/api/jobs", params=criteria)
    restored = await client.get("/api/jobs", params=saved["filters"])
    assert original.status_code == restored.status_code == 200
    assert original.json() == restored.json()
    assert [job["external_id"] for job in restored.json()["items"]] == ["match"]

    for filters in ({}, {"title": " "}, {"title": "Backend", "min_years": 5}):
        response = await client.post(path, json={"name": "Invalid", "filters": filters}, headers=headers)
        assert response.status_code == 422
    for changes in ({}, {"filters": None}, {"is_enabled": "false"}, {"user_id": 1}):
        response = await client.patch(f"{path}/{saved['id']}", json=changes, headers=headers)
        assert response.status_code == 422

    assert (await client.get(path, headers=headers)).json() == [saved]


async def test_saved_search_limit_counts_paused_searches_and_deletion_releases_slot(client, email_sender):
    path = "/api/saved-searches"
    token = await create_user(client, email_sender)
    headers = {"Authorization": f"Bearer {token}"}
    for index in range(20):
        result = await client.post(path, headers=headers, json={
            "name": f"Search {index}", "filters": {"title": f"Role {index}"},
        })
        assert result.status_code == 201
    last_path = f"{path}/{result.json()['id']}"
    assert (await client.patch(last_path, headers=headers, json={"is_enabled": False})).status_code == 200

    extra = {"name": "Another search", "filters": {"title": "Designer"}}
    blocked = await client.post(path, headers=headers, json=extra)
    assert blocked.status_code == 409
    assert blocked.json()["detail"] == "You can save up to 20 searches. Delete one to add another."
    assert len((await client.get(path, headers=headers)).json()) == 20

    other_token = await create_user(client, email_sender, "quota-other@example.com")
    assert (await client.post(path, headers={"Authorization": f"Bearer {other_token}"}, json=extra)).status_code == 201

    assert (await client.delete(last_path, headers=headers)).status_code == 204
    assert (await client.post(path, headers=headers, json=extra)).status_code == 201
    assert len((await client.get(path, headers=headers)).json()) == 20


@pytest.mark.postgres
async def test_postgres_concurrent_saved_search_creates_share_last_slot(client, email_sender, pg_db, monkeypatch):
    factory, _ = pg_db

    async def database():
        async with factory() as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, database)
    token = await create_user(client, email_sender)
    headers = {"Authorization": f"Bearer {token}"}
    path = "/api/saved-searches"

    async def add_search(index):
        return await client.post(path, headers=headers, json={
            "name": f"Search {index}", "filters": {"title": f"Role {index}"},
        })

    for index in range(19):
        assert (await add_search(index)).status_code == 201

    responses = await asyncio.gather(*(add_search(index) for index in range(19, 23)))
    assert sorted(response.status_code for response in responses) == [201, 409, 409, 409]
    assert len((await client.get(path, headers=headers)).json()) == 20
