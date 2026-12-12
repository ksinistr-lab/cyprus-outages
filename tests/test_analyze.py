from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import analyze  # noqa: E402


class TestAnalyze(unittest.TestCase):
    def test_extract_commit_count_on_import(self):
        self.assertEqual(
            analyze.extract_commit_count("Outages: 0 active interruptions (2026-12-12 18:00:00 UTC)"),
            0,
        )
        self.assertEqual(
            analyze.extract_commit_count("Outages: 14 active interruptions (2026-12-12 09:40:40 UTC)"),
            14,
        )
        self.assertIsNone(analyze.extract_commit_count("feat: harden scraper against broken/empty EAC pages"))

    def test_analyze_current_outages_dmy_and_under_assessment(self):
        sample = [
            {
                "category": "Scheduled Interruption",
                "provinceEn": "Larnaka",
                "villageEn": "Leivadia",
                "expectedRecoveryTime": "13/12/2026 5:00 pm",
            },
            {
                "category": "Fault",
                "provinceEn": "Pafos",
                "villageEn": "Miliou",
                "expectedRecoveryTime": "Under assessment",
            },
        ]
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            analyze.analyze_current_outages(sample)
        out = buf.getvalue()
        self.assertIn("Total Active Outages: 2", out)
        self.assertIn("17:00: 1", out)
        self.assertIn("Under assessment", out)


if __name__ == "__main__":
    unittest.main()
