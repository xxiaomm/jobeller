import hashlib
import json
from uuid import uuid4


def complete_snapshot(payload):
    """Evidence for a fresh successful test fetch; explicit overrides test failures."""
    return {
        "snapshot_complete": True,
        "raw_count": len(payload["jobs"]),
        "http_status": 200,
        "response_hash": hashlib.sha256(json.dumps(payload["jobs"], sort_keys=True).encode()).hexdigest(),
        "fetch_id": str(uuid4()),
        **payload,
    }


def sync_counts(response):
    assert response.json()["status"] == "applied", response.text
    return {key: response.json()[key] for key in ("created", "updated", "deactivated")}
