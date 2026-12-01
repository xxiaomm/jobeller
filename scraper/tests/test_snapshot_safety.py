import unittest
from unittest.mock import Mock, patch

import httpx

from app import main
from app.companies import Board
from jobeller_boards import read_board_manifest
from app.sources import greenhouse


VALID_JOB = {"id": 123, "title": "Engineer", "absolute_url": "https://example.com/jobs/123"}


class SnapshotSafetyTests(unittest.TestCase):
    def assert_failure_only(self, post):
        post.assert_called_once()
        for call in post.call_args_list:
            self.assertIs(call.kwargs["json"]["snapshot_complete"], False)
            self.assertEqual(call.kwargs["json"]["jobs"], [])

    def response(self, data, status=200):
        return httpx.Response(status, json=data, request=httpx.Request("GET", "https://example.com"))

    def test_default_empty_snapshot_sends_complete_evidence_for_confirmation(self):
        from hashlib import sha256

        upstream = self.response({"jobs": [], "meta": {"total": 0}})
        result = {"status": "quarantined", "snapshot_id": "pending", "reason": "Empty snapshot"}
        with patch.object(main.httpx, "get", return_value=upstream), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            with self.assertRaisesRegex(ValueError, "pending quarantined: Empty snapshot"):
                main.run("board", "Company")
            post.assert_called_once()
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["jobs"], [])
            self.assertIs(payload["allow_empty_snapshot"], False)
            self.assertIs(payload["snapshot_complete"], True)
            self.assertEqual(payload["raw_count"], 0)
            self.assertEqual(payload["http_status"], 200)
            self.assertEqual(payload["response_hash"], sha256(upstream.content).hexdigest())
            self.assertNotIn("scrape_error", payload)

    def test_confirmed_empty_snapshot_is_forwarded_with_scope_and_credentials(self):
        result = {"status": "applied", "created": 0, "updated": 0, "deactivated": 3}
        with patch.object(greenhouse, "fetch_board_jobs", return_value=greenhouse.FetchedJobs([], 200, "a" * 64)), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            self.assertEqual(main.run("board", "Company", allow_empty_snapshot=True)["deactivated"], 3)
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["jobs"], [])
            self.assertIs(payload["allow_empty_snapshot"], True)
            self.assertEqual(payload["source_scope"], "board")
            self.assertIn("Authorization", post.call_args.kwargs["headers"])

    def test_nonempty_snapshot_still_syncs_normally(self):
        result = {"status": "applied", "created": 1, "updated": 0, "deactivated": 0}
        with patch.object(main.httpx, "get", return_value=self.response({"jobs": [VALID_JOB]})), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            self.assertEqual(main.run("board", "Company")["created"], 1)
            self.assertEqual(len(post.call_args.kwargs["json"]["jobs"]), 1)
            self.assertIs(post.call_args.kwargs["json"]["allow_empty_snapshot"], False)
            payload = post.call_args.kwargs["json"]
            self.assertTrue(payload["snapshot_complete"])
            self.assertEqual(payload["raw_count"], 1)
            self.assertEqual(payload["http_status"], 200)
            self.assertEqual(len(payload["response_hash"]), 64)
            self.assertIn("fetch_id", payload)

    def test_quarantined_snapshot_is_not_reported_as_success(self):
        result = {"status": "quarantined", "snapshot_id": "pending-id", "reason": "97% drop",
                  "created": 0, "updated": 0, "deactivated": 0}
        with patch.object(main.httpx, "get", return_value=self.response({"jobs": [VALID_JOB]})), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ):
            with self.assertRaisesRegex(ValueError, "pending-id quarantined"):
                main.run("board", "Company")

    def test_failure_reports_original_http_status_and_hash(self):
        import hashlib
        response = self.response({"error": "unavailable"}, status=503)
        with patch.object(main.httpx, "get", return_value=response), patch.object(
            main.httpx, "post", return_value=self.response({"status": "rejected"})
        ) as post:
            with self.assertRaises(ValueError):
                main.run("board", "Company")
            payload = post.call_args.kwargs["json"]
            self.assertFalse(payload["snapshot_complete"])
            self.assertEqual(payload["http_status"], 503)
            self.assertEqual(payload["response_hash"], hashlib.sha256(response.content).hexdigest())

    def test_malformed_upstream_never_submits_even_when_empty_is_allowed(self):
        invalid_payloads = [
            [], {}, {"jobs": None}, {"jobs": {}}, {"jobs": [None]},
            {"jobs": [VALID_JOB], "meta": {"total": 100}},
            {"jobs": [VALID_JOB, {}]}, {"jobs": [{**VALID_JOB, "id": None}]},
            {"jobs": [{**VALID_JOB, "title": ""}]},
            {"jobs": [{**VALID_JOB, "absolute_url": None}]},
            {"jobs": [{**VALID_JOB, "location": []}]},
            {"jobs": [{**VALID_JOB, "content": 12}]},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload), patch.object(
                main.httpx, "get", return_value=self.response(payload)
            ), patch.object(main.httpx, "post") as post:
                with self.assertRaises(ValueError):
                    main.run("board", "Company", allow_empty_snapshot=True)
                self.assert_failure_only(post)

    def test_http_and_invalid_json_errors_never_submit(self):
        responses = [self.response({}, status=503), httpx.Response(
            200, text="not json", request=httpx.Request("GET", "https://example.com")
        )]
        for response in responses:
            with self.subTest(response=response), patch.object(main.httpx, "get", return_value=response), patch.object(
                main.httpx, "post"
            ) as post:
                with self.assertRaises((ValueError, httpx.HTTPStatusError)):
                    main.run("board", "Company", allow_empty_snapshot=True)
                self.assert_failure_only(post)
        with patch.object(main.httpx, "get", side_effect=httpx.ConnectError("offline")), patch.object(
            main.httpx, "post"
        ) as post:
            with self.assertRaises(httpx.ConnectError):
                main.run("board", "Company")
            self.assert_failure_only(post)

    def test_cli_only_allows_override_for_single_company(self):
        for mode in ["--all", "--schedule", "--stats"]:
            with self.subTest(mode=mode), patch.object(main.sys, "argv", ["scraper", mode, "--allow-empty-snapshot"]), patch.object(
                main, "run_companies"
            ) as run, patch("sys.stderr"):
                with self.assertRaises(SystemExit) as error:
                    main.main()
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()
        with patch.object(main.sys, "argv", ["scraper", "board", "Company", "--allow-empty-snapshot"]), patch.object(
            main, "run_companies", return_value=Mock(companies_failed=0)
        ) as run:
            main.main()
            run.assert_called_once_with([Board("greenhouse", "board", "Company")], allow_empty_snapshot=True)

    def test_source_option_selects_lever_for_single_board(self):
        with patch.object(main.sys, "argv", ["scraper", "--source", "lever", "zoox", "Zoox"]), patch.object(
            main, "run_companies", return_value=Mock(companies_failed=0)
        ) as run:
            main.main()
            run.assert_called_once_with([Board("lever", "zoox", "Zoox")], allow_empty_snapshot=False)

    def test_bulk_runs_enabled_boards_from_both_sources(self):
        boards = read_board_manifest()
        self.assertEqual(sum(board.enabled and board.source == "greenhouse" for board in boards), 15)
        self.assertEqual(sum(board.enabled and board.source == "lever" for board in boards), 5)
        self.assertEqual(len({(board.source, board.token) for board in boards}), len(boards))
        with patch.object(main, "run_companies") as run:
            main.run_all(boards + (Board("lever", "disabled", "Disabled", enabled=False),))
            run.assert_called_once_with(list(boards))

    def test_failed_single_company_command_exits_nonzero(self):
        with patch.object(main.sys, "argv", ["scraper", "board", "Company"]), patch.object(
            main, "run_companies", return_value=Mock(companies_failed=1)
        ):
            with self.assertRaises(SystemExit) as error:
                main.main()
            self.assertEqual(error.exception.code, 1)

    def test_empty_snapshot_waiting_for_confirmation_is_recorded_in_stats(self):
        result = {"status": "quarantined", "snapshot_id": "pending", "reason": "Empty snapshot; awaiting independent confirmation"}
        with patch.object(greenhouse, "fetch_board_jobs", return_value=greenhouse.FetchedJobs([], 200, "a" * 64)), patch.object(main, "save_run_stats", return_value="stats.json"), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            stats = main.run_companies([Board("greenhouse", "board", "Company")])
            self.assertEqual(stats.companies_failed, 1)
            self.assertFalse(stats.companies[0].success)
            self.assertIn("awaiting independent confirmation", stats.companies[0].error)
            post.assert_called_once()

    def test_batch_cannot_enable_empty_override(self):
        with self.assertRaises(ValueError):
            main.run_companies([Board("greenhouse", "a", "A"), Board("lever", "b", "B")], allow_empty_snapshot=True)


if __name__ == "__main__":
    unittest.main()
