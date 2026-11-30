from datetime import datetime, timezone
from hashlib import sha256
from typing import Any
from urllib.parse import quote

import httpx

from app.sources.snapshot import FetchedJobs, InvalidSnapshot

BOARD_JOBS_URL = "https://api.lever.co/v0/postings/{board_token}"
PAGE_SIZE = 100
MAX_PAGES = 100


def fetch_board_jobs(board_token: str) -> FetchedJobs:
    url = BOARD_JOBS_URL.format(board_token=quote(board_token, safe=""))
    jobs = []
    seen_ids = set()
    digest = sha256()
    raw_count = 0
    for _ in range(MAX_PAGES):
        offset = len(jobs)
        try:
            response = httpx.get(url, params={"mode": "json", "skip": offset, "limit": PAGE_SIZE}, timeout=30)
        except httpx.RequestError as exc:
            raise InvalidSnapshot(
                f"Lever page skip={offset} failed: {exc}", 0, digest.hexdigest() if raw_count else None, raw_count,
            ) from exc
        # Length framing preserves the boundaries and order of all response bodies.
        digest.update(len(response.content).to_bytes(8, "big"))
        digest.update(response.content)
        try:
            response.raise_for_status()
            page = response.json()
            if not isinstance(page, list):
                raise ValueError("expected a JSON array")
            raw_count += len(page)
            if len(page) > PAGE_SIZE:
                raise ValueError("response contains more postings than requested")
            for job in page:
                validate_raw_job(job)
                if job["id"] in seen_ids:
                    raise ValueError(f"duplicate posting ID {job['id']}")
                seen_ids.add(job["id"])
        except (ValueError, httpx.HTTPStatusError) as exc:
            raise InvalidSnapshot(
                f"Lever page skip={offset} failed: {exc}", response.status_code, digest.hexdigest(), raw_count,
            ) from exc
        if not page:
            return FetchedJobs(jobs, response.status_code, digest.hexdigest())
        jobs.extend(page)

    raise InvalidSnapshot("Lever pagination limit reached before an empty page", 200, digest.hexdigest(), raw_count)


def validate_raw_job(job: Any) -> None:
    if not isinstance(job, dict):
        raise ValueError("expected a posting object")
    for field in ("id", "text", "hostedUrl"):
        if not isinstance(job.get(field), str) or not job[field].strip():
            raise ValueError(f"{field} must be a nonempty string")
    categories = job.get("categories")
    if categories is not None:
        if not isinstance(categories, dict):
            raise ValueError("categories must be an object")
        for field in ("location", "commitment"):
            if categories.get(field) is not None and not isinstance(categories[field], str):
                raise ValueError(f"categories.{field} must be a string")
    if job.get("descriptionPlain") is not None and not isinstance(job["descriptionPlain"], str):
        raise ValueError("descriptionPlain must be a string")
    if job.get("createdAt") is not None:
        if type(job["createdAt"]) is not int or job["createdAt"] < 0:
            raise ValueError("createdAt must be a nonnegative millisecond timestamp")
        # The database parser and datetime both require a representable date.
        try:
            datetime.fromtimestamp(job["createdAt"] / 1000, tz=timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise ValueError("createdAt is outside the supported date range") from exc


def to_job_payload(raw_job: dict[str, Any], company_name: str, board_token: str) -> dict[str, Any]:
    categories = raw_job.get("categories") or {}
    created_at = raw_job.get("createdAt")
    country = raw_job.get("country")
    workplace = raw_job.get("workplaceType")
    return {
        "source": "lever",
        "source_scope": board_token,
        "external_id": raw_job["id"],
        "company": company_name,
        "title": raw_job["text"],
        "location": categories.get("location"),
        **({"country_code": country.upper()} if isinstance(country, str) and len(country) == 2
           and country.isascii() and country.isalpha() else {}),
        **({"workplace_type": workplace} if workplace in ("remote", "hybrid", "on-site") else {}),
        "employment_type": categories.get("commitment"),
        "url": raw_job["hostedUrl"],
        "description": raw_job.get("descriptionPlain"),
        "posted_at": datetime.fromtimestamp(created_at / 1000, tz=timezone.utc).isoformat() if created_at is not None else None,
    }
