from hashlib import sha256
import unittest
from unittest.mock import patch

import httpx

from app import main
from app.sources import lever
from app.sources.snapshot import InvalidSnapshot


def posting(posting_id):
    return {
        "id": posting_id,
        "text": "Software Engineer",
        "hostedUrl": f"https://jobs.lever.co/acme/{posting_id}",
        "categories": {"location": "New York, NY", "commitment": "Full-time"},
        "descriptionPlain": "Build software.",
        "createdAt": 1_700_000_000_000,
    }


def response(data, *, status=200):
    return httpx.Response(status, json=data, request=httpx.Request("GET", "https://api.lever.co"))


class LeverTests(unittest.TestCase):
    def test_normalizes_structured_country_and_workplace_when_known(self):
        payload = lever.to_job_payload({**posting("a"), "country": "ca", "workplaceType": "hybrid"}, "Acme", "acme")
        self.assertEqual(payload["country_code"], "CA")
        self.assertEqual(payload["workplace_type"], "hybrid")
        unspecified = lever.to_job_payload({**posting("a"), "workplaceType": "unspecified"}, "Acme", "acme")
        self.assertNotIn("workplace_type", unspecified)

    def test_only_submits_after_all_pages_including_empty_terminator(self):
        pages = [response([posting("a"), posting("b")]), response([posting("c")]), response([])]
        accepted = response({"status": "applied", "created": 3, "updated": 0, "deactivated": 0})
        with patch.object(lever, "PAGE_SIZE", 2), patch.object(lever.httpx, "get", side_effect=pages) as get, patch.object(
            main.httpx, "post", return_value=accepted,
        ) as post:
            assert main.run("acme", "Acme", source="lever")["created"] == 3

        self.assertEqual([call.kwargs["params"]["skip"] for call in get.call_args_list], [0, 2, 3])
        post.assert_called_once()
        payload = post.call_args.kwargs["json"]
        self.assertTrue(payload["snapshot_complete"])
        self.assertEqual((payload["source"], payload["source_scope"], payload["raw_count"]), ("lever", "acme", 3))
        expected_hash = sha256(b"".join(len(page.content).to_bytes(8, "big") + page.content for page in pages))
        self.assertEqual(payload["response_hash"], expected_hash.hexdigest())
        self.assertEqual([job["external_id"] for job in payload["jobs"]], ["a", "b", "c"])
        self.assertEqual(payload["jobs"][0], {
            "source": "lever", "source_scope": "acme", "company": "Acme",
            "external_id": "a", "title": "Software Engineer", "location": "New York, NY",
            "employment_type": "Full-time", "url": "https://jobs.lever.co/acme/a",
            "description": "Build software.", "posted_at": "2023-11-14T22:13:20+00:00",
        })

    def test_later_page_failures_never_submit_a_partial_board(self):
        failures = [
            (response({"unavailable": True}, status=503), 503),
            (response({"jobs": []}), 200),
            (response([posting("a")]), 200),
            (response([{**posting("b"), "createdAt": 10 ** 30}]), 200),
            (httpx.ReadTimeout("page timed out"), 0),
        ]
        for failure, status in failures:
            with self.subTest(failure=failure), patch.object(
                lever.httpx, "get", side_effect=[response([posting("a")]), failure],
            ), patch.object(main.httpx, "post", return_value=response({"status": "rejected"})) as post:
                with self.assertRaisesRegex(InvalidSnapshot, "skip=1"):
                    main.run("acme", "Acme", source="lever", allow_empty_snapshot=True)
                post.assert_called_once()
                payload = post.call_args.kwargs["json"]
                self.assertFalse(payload["snapshot_complete"])
                self.assertEqual(payload["jobs"], [])
                self.assertEqual(payload["http_status"], status)
                self.assertEqual(len(payload["response_hash"]), 64)

    def test_missing_terminal_page_rejects_snapshot_on_pagination_limit(self):
        with patch.object(lever, "MAX_PAGES", 2), patch.object(
            lever.httpx, "get", side_effect=[response([posting("a")]), response([posting("b")])],
        ):
            with self.assertRaisesRegex(InvalidSnapshot, "pagination limit"):
                lever.fetch_board_jobs("acme")
