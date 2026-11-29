from httpx import AsyncClient

from test_core_flows import SERVICE_HEADERS, create_user, job_payload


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
