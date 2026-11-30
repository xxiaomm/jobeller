from __future__ import annotations

from sync_helpers import complete_snapshot, sync_counts

from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from sqlalchemy import update

from app.core.security import hash_password
from app.db.session import get_db
from app.main import app
from app.models.user import User


SERVICE_HEADERS = {"Authorization": "Bearer test-scraper-key-that-is-at-least-32-bytes"}
SNAPSHOT_AT = "2026-09-29T12:00:00Z"


def verification_token(email_sender, email: str) -> str:
    return parse_qs(urlparse(email_sender.verification_urls[email][-1]).fragment)["token"][0]


def job_payload(
    external_id: str,
    *,
    source: str = "test",
    source_scope: str = "acme",
    company: str = "Acme",
    title: str = "Software Engineer",
    location: str = "Remote",
    salary_max: int | None = 180_000,
) -> dict[str, Any]:
    return {
        "source": source,
        "source_scope": source_scope,
        "external_id": external_id,
        "company": company,
        "title": title,
        "location": location,
        "salary_max": salary_max,
        "url": f"https://example.com/jobs/{external_id}",
        "is_active": True,
    }


async def create_user(
    client: AsyncClient,
    email_sender,
    email: str = "user@example.com",
) -> str:
    response = await client.post(
        "/api/auth/signup",
        json={"email": email, "full_name": "Test User"},
    )
    assert response.status_code == 201
    assert "access_token" not in response.json()

    verified = await client.post("/api/auth/verify-email", json={
        "token": verification_token(email_sender, email), "password": "Password123!",
    })
    assert verified.status_code == 200

    login = await client.post(
        "/api/auth/login",
        data={"username": email, "password": "Password123!"},
    )
    assert login.status_code == 200
    return login.json()["access_token"]


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_pending_password", [False, True])
async def test_email_signup_requires_verification_before_login(
    client: AsyncClient, email_sender, legacy_pending_password: bool,
) -> None:
    signup = await client.post(
        "/api/auth/signup",
        json={"email": "user@example.com", "password": "Attacker123!", "full_name": "Test User"},
    )
    assert signup.status_code == 201
    assert "access_token" not in signup.json()
    if legacy_pending_password:
        async for db in app.dependency_overrides[get_db]():
            await db.execute(update(User).where(User.email == "user@example.com").values(
                hashed_password=hash_password("Attacker123!"),
            ))
            await db.commit()

    blocked = await client.post(
        "/api/auth/login",
        data={"username": "user@example.com", "password": "Attacker123!"},
    )
    assert blocked.status_code == (403 if legacy_pending_password else 401)

    token = verification_token(email_sender, "user@example.com")
    if legacy_pending_password:
        opened = await client.get("/api/auth/verify-email", params={"token": token})
        assert opened.status_code == 307
        assert opened.headers["location"] == email_sender.verification_urls["user@example.com"][-1]
        assert opened.headers["cache-control"] == "no-store"
        assert opened.headers["referrer-policy"] == "no-referrer"
    assert (await client.post("/api/auth/login", data={
        "username": "user@example.com", "password": "Attacker123!",
    })).status_code == (403 if legacy_pending_password else 401)
    assert (await client.post("/api/auth/verify-email", json={
        "token": token, "password": "Password123!",
    })).status_code == 200
    assert (await client.post("/api/auth/verify-email", json={
        "token": token, "password": "Attacker123!",
    })).status_code == 400

    login = await client.post(
        "/api/auth/login",
        data={"username": "user@example.com", "password": "Password123!"},
    )
    assert login.status_code == 200
    signup_token = login.json()["access_token"]

    me = await client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {signup_token}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "user@example.com"
    assert me.json()["auth_provider"] == "email"

    second_login = await client.post(
        "/api/auth/login",
        data={"username": "user@example.com", "password": "Password123!"},
    )
    assert second_login.status_code == 200
    assert second_login.json()["access_token"]

    rejected = await client.post(
        "/api/auth/login",
        data={"username": "user@example.com", "password": "Attacker123!"},
    )
    assert rejected.status_code == 401


@pytest.mark.asyncio
async def test_job_filters_return_only_matching_jobs(client: AsyncClient) -> None:
    jobs = [
        job_payload("1", company="Acme", title="Senior Backend Engineer", salary_max=220_000),
        job_payload(
            "2",
            source_scope="other",
            company="Other",
            title="Product Designer",
            salary_max=150_000,
        ),
    ]
    sync = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [jobs[0]],
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync.status_code == 200
    sync = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "other",
            "company": "Other",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [jobs[1]],
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync.status_code == 200

    response = await client.get(
        "/api/jobs",
        params={"title": "backend", "company": "acme", "location": "remote", "min_salary": 200_000},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 1
    assert body["items"][0]["external_id"] == "1"


@pytest.mark.asyncio
async def test_favorites_require_auth_and_can_be_added_and_removed(client: AsyncClient, email_sender) -> None:
    await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [job_payload("favorite")],
        }),
        headers=SERVICE_HEADERS,
    )
    job = (await client.get("/api/jobs")).json()["items"][0]

    unauthorized = await client.post(f"/api/favorites/{job['id']}")
    assert unauthorized.status_code == 401

    token = await create_user(client, email_sender)
    headers = {"Authorization": f"Bearer {token}"}
    added = await client.post(f"/api/favorites/{job['id']}", headers=headers)
    assert added.status_code == 200
    assert added.json() == {"job_id": job["id"], "favorited": True}
    repeated = await client.post(f"/api/favorites/{job['id']}", headers=headers)
    assert repeated.status_code == 200
    assert repeated.json() == added.json()
    assert (await client.post("/api/favorites/2147483647", headers=headers)).status_code == 404

    favorites = await client.get("/api/favorites", headers=headers)
    assert favorites.status_code == 200
    assert [item["id"] for item in favorites.json()] == [job["id"]]

    removed = await client.delete(f"/api/favorites/{job['id']}", headers=headers)
    assert removed.status_code == 204
    assert (await client.delete(f"/api/favorites/{job['id']}", headers=headers)).status_code == 204
    assert (await client.get("/api/favorites", headers=headers)).json() == []


@pytest.mark.asyncio
async def test_sync_creates_updates_deactivates_and_reactivates_jobs(client: AsyncClient) -> None:
    first = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [job_payload("1"), job_payload("2", title="Designer")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync_counts(first) == {"created": 2, "updated": 0, "deactivated": 0}

    second = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [job_payload("1", title="Staff Software Engineer")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync_counts(second) == {"created": 0, "updated": 1, "deactivated": 1}
    active_jobs = (await client.get("/api/jobs")).json()
    assert active_jobs["total"] == 1
    assert active_jobs["items"][0]["title"] == "Staff Software Engineer"

    third = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [job_payload("1", title="Staff Software Engineer"), job_payload("2", title="Designer")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync_counts(third) == {"created": 0, "updated": 1, "deactivated": 0}
    assert (await client.get("/api/jobs")).json()["total"] == 2


@pytest.mark.asyncio
async def test_job_writes_require_service_credentials(client: AsyncClient, email_sender) -> None:
    payload = {
        "source": "test",
        "source_scope": "acme",
        "company": "Acme",
        "snapshot_at": SNAPSHOT_AT,
        "jobs": [job_payload("protected")],
    }

    assert (await client.post("/api/jobs", json=job_payload("direct"))).status_code == 401
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(payload))).status_code == 401
    assert (
        await client.post(
            "/api/jobs/sync",
            json=complete_snapshot(payload),
            headers={"Authorization": "Bearer wrong-key"},
        )
    ).status_code == 401

    user_token = await create_user(client, email_sender)
    assert (
        await client.post(
            "/api/jobs/sync",
            json=complete_snapshot(payload),
            headers={"Authorization": f"Bearer {user_token}"},
        )
    ).status_code == 401

    direct_create = await client.post(
        "/api/jobs",
        json=job_payload("direct", source_scope="direct"),
        headers=SERVICE_HEADERS,
    )
    assert direct_create.status_code == 201

    authorized = await client.post("/api/jobs/sync", json=complete_snapshot(payload), headers=SERVICE_HEADERS)
    assert authorized.status_code == 200
    assert authorized.json()["created"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outer", "job"),
    [
        ({"company": "Acme"}, {"company": "Other"}),
        ({"source": "test"}, {"source": "other"}),
        ({"source_scope": "acme"}, {"source_scope": "other"}),
    ],
)
async def test_sync_rejects_inconsistent_snapshot_without_writes(
    client: AsyncClient,
    outer: dict[str, str],
    job: dict[str, str],
) -> None:
    initial = {
        "source": "test",
        "source_scope": "acme",
        "company": "Acme",
        "snapshot_at": SNAPSHOT_AT,
        "jobs": [job_payload("keep-1"), job_payload("keep-2")],
    }
    seeded = await client.post("/api/jobs/sync", json=complete_snapshot(initial), headers=SERVICE_HEADERS)
    assert seeded.status_code == 200

    inconsistent = {
        "source": "test",
        "source_scope": "acme",
        "company": "Acme",
        "snapshot_at": SNAPSHOT_AT,
        "jobs": [job_payload("foreign", **job)],
        **outer,
    }
    response = await client.post("/api/jobs/sync", json=complete_snapshot(inconsistent), headers=SERVICE_HEADERS)
    assert response.status_code == 422

    active = (await client.get("/api/jobs", params={"page_size": 100})).json()
    assert active["total"] == 2
    assert {item["external_id"] for item in active["items"]} == {"keep-1", "keep-2"}


@pytest.mark.asyncio
async def test_sync_rejects_duplicate_external_ids_without_writes(client: AsyncClient) -> None:
    response = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [job_payload("duplicate"), job_payload("duplicate", title="Other")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert response.status_code == 422
    assert (await client.get("/api/jobs")).json()["total"] == 0


@pytest.mark.asyncio
async def test_empty_sync_deactivates_only_matching_source_scope(client: AsyncClient) -> None:
    for source, scope, company, external_id in [
        ("test", "board-a", "Shared Name", "a"),
        ("test", "board-b", "Shared Name", "b"),
        ("other", "board-a", "Shared Name", "c"),
    ]:
        response = await client.post(
            "/api/jobs/sync",
            json=complete_snapshot({
                "source": source,
                "source_scope": scope,
                "company": company,
                "snapshot_at": SNAPSHOT_AT,
                "jobs": [job_payload(external_id, source=source, source_scope=scope, company=company)],
            }),
            headers=SERVICE_HEADERS,
        )
        assert response.status_code == 200

    emptied = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "board-a",
            "company": "Renamed Company",
            "snapshot_at": SNAPSHOT_AT,
            "jobs": [],
            "allow_empty_snapshot": True,
        }),
        headers=SERVICE_HEADERS,
    )
    assert sync_counts(emptied) == {"created": 0, "updated": 0, "deactivated": 1}
    active = (await client.get("/api/jobs")).json()
    assert {item["external_id"] for item in active["items"]} == {"b", "c"}


@pytest.mark.asyncio
async def test_stale_snapshot_cannot_overwrite_newer_snapshot(client: AsyncClient) -> None:
    newer = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": "2026-09-29T12:05:00Z",
            "jobs": [job_payload("1"), job_payload("new-job")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert newer.status_code == 200

    stale = await client.post(
        "/api/jobs/sync",
        json=complete_snapshot({
            "source": "test",
            "source_scope": "acme",
            "company": "Acme",
            "snapshot_at": "2026-09-29T12:00:00Z",
            "jobs": [job_payload("1", title="Stale title")],
        }),
        headers=SERVICE_HEADERS,
    )
    assert stale.status_code == 409

    active = (await client.get("/api/jobs", params={"page_size": 100})).json()
    assert active["total"] == 2
    assert {item["external_id"] for item in active["items"]} == {"1", "new-job"}
    assert next(item for item in active["items"] if item["external_id"] == "1")[
        "title"
    ] == "Software Engineer"


@pytest.mark.parametrize("allow", [None, False, "true", 1])
async def test_empty_snapshot_requires_explicit_boolean_and_does_not_advance_state(
    client: AsyncClient, allow,
) -> None:
    snapshot = {
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-09-29T12:00:00Z", "jobs": [job_payload("keep")],
    }
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(snapshot), headers=SERVICE_HEADERS)).status_code == 200
    before = (await client.get("/api/jobs")).json()
    empty = {**snapshot, "snapshot_at": "2026-09-29T12:10:00Z", "jobs": []}
    if allow is not None:
        empty["allow_empty_snapshot"] = allow
    rejected = await client.post("/api/jobs/sync", json=complete_snapshot(empty), headers=SERVICE_HEADERS)
    assert rejected.status_code == 422
    assert (await client.get("/api/jobs")).json() == before

    # A rejected newer empty snapshot must not block an intermediate valid snapshot.
    intermediate = {**snapshot, "snapshot_at": "2026-09-29T12:05:00Z"}
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(intermediate), headers=SERVICE_HEADERS)).status_code == 200


async def test_explicit_empty_snapshot_still_requires_auth_and_fresh_timestamp(client: AsyncClient) -> None:
    snapshot = {
        "source": "test", "source_scope": "acme", "company": "Acme",
        "snapshot_at": "2026-09-29T12:05:00Z", "jobs": [job_payload("keep")],
    }
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(snapshot), headers=SERVICE_HEADERS)).status_code == 200
    empty = {**snapshot, "jobs": [], "allow_empty_snapshot": True}
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(empty))).status_code == 401
    stale = {**empty, "snapshot_at": "2026-09-29T12:00:00Z"}
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(stale), headers=SERVICE_HEADERS)).status_code == 409
    assert (await client.get("/api/jobs")).json()["total"] == 1
    assert sync_counts(await client.post("/api/jobs/sync", json=complete_snapshot(empty), headers=SERVICE_HEADERS)) == {
        "created": 0, "updated": 0, "deactivated": 1,
    }
    # Repeated confirmed empty snapshots are safe.
    assert (await client.post("/api/jobs/sync", json=complete_snapshot(empty), headers=SERVICE_HEADERS)).json()["deactivated"] == 0
