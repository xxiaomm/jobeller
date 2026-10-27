import unittest
from unittest.mock import Mock, patch

import httpx

from app import main
from app.sources import greenhouse


VALID_JOB = {"id": 123, "title": "Engineer", "absolute_url": "https://example.com/jobs/123"}


class SnapshotSafetyTests(unittest.TestCase):
    def response(self, data, status=200):
        return httpx.Response(status, json=data, request=httpx.Request("GET", "https://example.com"))

    def test_default_empty_snapshot_does_not_call_backend(self):
        with patch.object(main, "fetch_board_jobs", return_value=[]), patch.object(main.httpx, "post") as post:
            with self.assertRaisesRegex(ValueError, "Empty snapshot blocked"):
                main.run("board", "Company")
            post.assert_not_called()

    def test_confirmed_empty_snapshot_is_forwarded_with_scope_and_credentials(self):
        result = {"created": 0, "updated": 0, "deactivated": 3}
        with patch.object(main, "fetch_board_jobs", return_value=[]), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            self.assertEqual(main.run("board", "Company", allow_empty_snapshot=True)["deactivated"], 3)
            payload = post.call_args.kwargs["json"]
            self.assertEqual(payload["jobs"], [])
            self.assertIs(payload["allow_empty_snapshot"], True)
            self.assertEqual(payload["source_scope"], "board")
            self.assertIn("Authorization", post.call_args.kwargs["headers"])

    def test_nonempty_snapshot_still_syncs_normally(self):
        result = {"created": 1, "updated": 0, "deactivated": 0}
        with patch.object(main.httpx, "get", return_value=self.response({"jobs": [VALID_JOB]})), patch.object(
            main.httpx, "post", return_value=self.response(result)
        ) as post:
            self.assertEqual(main.run("board", "Company")["created"], 1)
            self.assertEqual(len(post.call_args.kwargs["json"]["jobs"]), 1)
            self.assertIs(post.call_args.kwargs["json"]["allow_empty_snapshot"], False)

    def test_malformed_upstream_never_submits_even_when_empty_is_allowed(self):
        invalid_payloads = [
            [], {}, {"jobs": None}, {"jobs": {}}, {"jobs": [None]},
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
                post.assert_not_called()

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
                post.assert_not_called()
        with patch.object(main.httpx, "get", side_effect=httpx.ConnectError("offline")), patch.object(
            main.httpx, "post"
        ) as post:
            with self.assertRaises(httpx.ConnectError):
                main.run("board", "Company")
            post.assert_not_called()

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
            run.assert_called_once_with([("board", "Company")], allow_empty_snapshot=True)

    def test_failed_single_company_command_exits_nonzero(self):
        with patch.object(main.sys, "argv", ["scraper", "board", "Company"]), patch.object(
            main, "run_companies", return_value=Mock(companies_failed=1)
        ):
            with self.assertRaises(SystemExit) as error:
                main.main()
            self.assertEqual(error.exception.code, 1)

    def test_empty_snapshot_failure_is_recorded_in_stats(self):
        with patch.object(main, "fetch_board_jobs", return_value=[]), patch.object(main, "save_run_stats", return_value="stats.json"), patch.object(
            main.httpx, "post"
        ) as post:
            stats = main.run_companies([("board", "Company")])
            self.assertEqual(stats.companies_failed, 1)
            self.assertFalse(stats.companies[0].success)
            self.assertIn("Empty snapshot blocked", stats.companies[0].error)
            post.assert_not_called()

    def test_batch_cannot_enable_empty_override(self):
        with self.assertRaises(ValueError):
            main.run_companies([("a", "A"), ("b", "B")], allow_empty_snapshot=True)


if __name__ == "__main__":
    unittest.main()
