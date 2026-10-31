from sync_helpers import complete_snapshot, sync_counts
from test_core_flows import SERVICE_HEADERS, job_payload


async def verify_shared_urls(client):
    url = "https://example.com/jobs/shared"
    identities = [("test", "acme"), ("other", "acme"), ("test", "other-board")]
    external_ids = {}
    for source, scope in identities:
        job = {**job_payload("same-id", source=source, source_scope=scope), "url": url}
        response = await client.post("/api/jobs", json=job, headers=SERVICE_HEADERS)
        assert response.status_code == 201, response.text
        external_ids[(source, scope)] = response.json()["id"]

    def snapshot(timestamp, changed=False):
        return complete_snapshot({
            "source": "test", "source_scope": "acme", "company": "Acme",
            "snapshot_at": timestamp,
            "jobs": [
                {**job_payload("same-id", title="Changed" if changed else "Software Engineer"), "url": url},
                {**job_payload("second-id"), "url": url},
            ],
        })

    first = await client.post("/api/jobs/sync", json=snapshot("2026-10-31T01:00:00Z"), headers=SERVICE_HEADERS)
    assert sync_counts(first) == {"created": 1, "updated": 0, "deactivated": 0}
    repeated = await client.post("/api/jobs/sync", json=snapshot("2026-10-31T02:00:00Z"), headers=SERVICE_HEADERS)
    assert sync_counts(repeated) == {"created": 0, "updated": 0, "deactivated": 0}
    changed = await client.post("/api/jobs/sync", json=snapshot("2026-10-31T03:00:00Z", True), headers=SERVICE_HEADERS)
    assert sync_counts(changed) == {"created": 0, "updated": 1, "deactivated": 0}

    jobs = (await client.get("/api/jobs")).json()["items"]
    assert len(jobs) == 4
    assert {job["url"] for job in jobs} == {url}
    assert all(job["is_active"] for job in jobs)
    for job in jobs:
        if job["external_id"] == "same-id":
            identity = (job["source"], job["source_scope"])
            assert job["id"] == external_ids[identity]
            assert job["title"] == ("Changed" if identity == ("test", "acme") else "Software Engineer")


async def test_shared_urls_create_and_sync_with_sqlite_metadata(client):
    await verify_shared_urls(client)
