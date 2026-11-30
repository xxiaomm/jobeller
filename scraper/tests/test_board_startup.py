from contextlib import redirect_stderr
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import main
from app.companies import Board


class BoardStartupTests(unittest.TestCase):
    def test_scraper_starts_with_valid_board_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "boards.json"
            path.write_text('[{"source": "lever", "token": "acme", "company": "Acme"}]', encoding="utf-8")
            with patch.dict(os.environ, {"JOB_BOARD_MANIFEST": str(path)}), patch.object(
                main.sys, "argv", ["scraper", "--all"]
            ), patch.object(main, "run_companies") as run:
                main.main()
                run.assert_called_once_with([Board("lever", "acme", "Acme")])

    def test_scraper_rejects_missing_or_invalid_manifest(self):
        for contents, reason in [
            (None, "is missing"),
            ("[", "Invalid JSON"),
            ('[{"source": "other", "token": "acme", "company": "Acme"}]', "source must be greenhouse or lever"),
            ('[{"source": "lever", "token": "acme", "company": "Acme"},'
             '{"source": "lever", "token": "acme", "company": "Acme"}]', "duplicate source and token"),
        ]:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "boards.json"
                if contents is not None:
                    path.write_text(contents, encoding="utf-8")
                stderr = io.StringIO()
                with patch.dict(os.environ, {"JOB_BOARD_MANIFEST": str(path)}), patch.object(
                    main.sys, "argv", ["scraper", "--schedule"]
                ), patch.object(main, "run_on_schedule") as schedule, redirect_stderr(stderr):
                    with self.assertRaises(SystemExit) as error:
                        main.main()
                    self.assertEqual(error.exception.code, 1)
                    schedule.assert_not_called()
                self.assertIn("Cannot start scraper", stderr.getvalue())
                self.assertIn(f"JOB_BOARD_MANIFEST ({path})", stderr.getvalue())
                self.assertIn(reason, stderr.getvalue())
