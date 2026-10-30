from __future__ import annotations

import html
import hashlib
import re
from html.parser import HTMLParser
from typing import Any

import httpx

BOARD_JOBS_URL = "https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs"

_BLOCK_TAGS = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol"}


class FetchedJobs(list):
    def __init__(self, jobs, http_status: int, response_hash: str):
        super().__init__(jobs)
        self.http_status = http_status
        self.response_hash = response_hash
        self.raw_count = len(jobs)


class InvalidSnapshot(ValueError):
    def __init__(self, message, http_status, response_hash, raw_count):
        super().__init__(message)
        self.http_status = http_status
        self.response_hash = response_hash
        self.raw_count = raw_count


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")


def strip_html(html_content: str) -> str:
    parser = _TextExtractor()
    parser.feed(html.unescape(html_content))
    text = " ".join(parser.parts)
    text = re.sub(r"\s*\n\s*", "\n", text)
    text = re.sub(r"\n{2,}", "\n\n", text)
    return text.strip()


def fetch_board_jobs(board_token: str) -> FetchedJobs:
    url = BOARD_JOBS_URL.format(board_token=board_token)
    response = httpx.get(url, params={"content": "true"}, timeout=30)
    response_hash = hashlib.sha256(response.content).hexdigest()
    raw_count = 0
    try:
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ValueError("Invalid Greenhouse response: expected an object with a jobs array")
        jobs = data["jobs"]
        raw_count = len(jobs)
        metadata = data.get("meta")
        if isinstance(metadata, dict) and "total" in metadata:
            total = metadata["total"]
            if type(total) is not int or total != raw_count:
                raise ValueError(f"Incomplete Greenhouse response: declared total={total}, received={raw_count}")
        for job in jobs:
            validate_raw_job(job)
    except (ValueError, httpx.HTTPStatusError) as exc:
        raise InvalidSnapshot(str(exc), response.status_code, response_hash, raw_count) from exc
    return FetchedJobs(jobs, response.status_code, response_hash)


def validate_raw_job(job: Any) -> None:
    if not isinstance(job, dict):
        raise ValueError("Invalid Greenhouse job: expected an object")
    if type(job.get("id")) is not int or job["id"] <= 0:
        raise ValueError("Invalid Greenhouse job: id must be a positive integer")
    for field in ("title", "absolute_url"):
        if not isinstance(job.get(field), str) or not job[field].strip():
            raise ValueError(f"Invalid Greenhouse job: {field} must be a nonempty string")
    location = job.get("location")
    if location is not None and (
        not isinstance(location, dict)
        or (location.get("name") is not None and not isinstance(location["name"], str))
    ):
        raise ValueError("Invalid Greenhouse job: location must be an object with a string name")
    for field in ("content", "first_published"):
        if job.get(field) is not None and not isinstance(job[field], str):
            raise ValueError(f"Invalid Greenhouse job: {field} must be a string or null")


def to_job_payload(
    raw_job: dict[str, Any], company_name: str, board_token: str
) -> dict[str, Any]:
    return {
        "source": "greenhouse",
        "source_scope": board_token,
        "external_id": str(raw_job["id"]),
        "company": company_name,
        "title": raw_job["title"],
        "level": None,
        "location": (raw_job.get("location") or {}).get("name"),
        "min_years_experience": None,
        "max_years_experience": None,
        "education": None,
        "employment_type": None,
        "url": raw_job["absolute_url"],
        "description": strip_html(raw_job["content"]) if raw_job.get("content") else None,
        "posted_at": raw_job.get("first_published"),
        "is_active": True,
    }
