from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import scrape  # noqa: E402


def _make_record(**overrides) -> dict:
    rec = {
        "areaEl": "-",
        "areaEn": "-",
        "category": "Fault",
        "expectedRecoveryTime": "12/12/2026 5:00 pm",
        "expectedRecoveryTimeDisplay": "12/12/2026 5:00 pm",
        "locationCombinedText": "Lefkosia, Geri, Church area",
        "locationDisplayText": "Lefkosia, Geri, Church area",
        "provinceEl": "Λευκωσία",
        "provinceEn": "Lefkosia",
        "recoveryHours": "2",
        "sectionEl": "Περιοχή Εκκλησίας",
        "sectionEn": "Church area",
        "startingDateTime": "12/12/2026 10:50 am",
        "startingDateTimeRaw": "2026-12-12 10:50:00",
        "status": "Active",
        "villageEl": "Γέρι",
        "villageEn": "Geri",
    }
    rec.update(overrides)
    return rec


class TestParseFaults(unittest.TestCase):
    def test_valid_array_and_empty_array(self):
        html = "<script>const faults = [" + json.dumps(_make_record()) + "];</script>"
        parsed = scrape.parse_faults(html)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["villageEn"], "Geri")

        empty_html = "<script>const faults = [];</script>"
        self.assertEqual(scrape.parse_faults(empty_html), [])

    def test_string_containing_bracket_semicolon_and_let_var(self):
        rec = _make_record(sectionEn="Near street ]; test", areaEn="Zone ]; 1")
        for kw in ("let", "var"):
            html = f"<script>{kw} faults = [{json.dumps(rec)}]\nconsole.log(1);</script>"
            parsed = scrape.parse_faults(html)
            self.assertEqual(len(parsed), 1)
            self.assertEqual(parsed[0]["sectionEn"], "Near street ]; test")

    def test_trailing_comma_before_closing_bracket(self):
        rec = _make_record(sectionEn="foo, ] bar")
        html = f"<script>const faults = [\n{json.dumps(rec)},\n];</script>"
        parsed = scrape.parse_faults(html)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["sectionEn"], "foo, ] bar")

    def test_missing_marker_or_malformed_json_raises(self):
        with self.assertRaises(ValueError):
            scrape.parse_faults("<html><body>Service Unavailable</body></html>")

        with self.assertRaises(ValueError):
            scrape.parse_faults("<script>const faults = 'oops';</script>")

        with self.assertRaises(json.JSONDecodeError):
            scrape.parse_faults("<script>const faults = [{bad json}];</script>")


class TestValidateRecords(unittest.TestCase):
    def test_deterministic_sorting_regardless_of_input_order(self):
        r1 = _make_record(provinceEn="Pafos", villageEn="Polis", startingDateTimeRaw="2026-12-12 09:00:00")
        r2 = _make_record(provinceEn="Larnaka", villageEn="Aradippou", startingDateTimeRaw="2026-12-12 08:00:00")
        r3 = _make_record(provinceEn="Larnaka", villageEn="Aradippou", startingDateTimeRaw="2026-12-12 07:00:00")

        out_a = scrape.validate_records([r1, r2, r3])
        out_b = scrape.validate_records([r3, r1, r2])
        self.assertEqual(scrape.render(out_a), scrape.render(out_b))
        self.assertEqual(
            [(r["provinceEn"], r["startingDateTimeRaw"]) for r in out_a],
            [
                ("Larnaka", "2026-12-12 07:00:00"),
                ("Larnaka", "2026-12-12 08:00:00"),
                ("Pafos", "2026-12-12 09:00:00"),
            ],
        )

    def test_normalizes_blank_and_none_area_section(self):
        rec = _make_record(areaEn="", sectionEn=None)
        cleaned = scrape.validate_records([rec])
        self.assertEqual(cleaned[0]["areaEn"], "-")
        self.assertEqual(cleaned[0]["sectionEn"], "-")

        rec_ws = _make_record(areaEn="   ", sectionEn="\t")
        cleaned_ws = scrape.validate_records([rec_ws])
        self.assertEqual(cleaned_ws[0]["areaEn"], "-")
        self.assertEqual(cleaned_ws[0]["sectionEn"], "-")

    def test_warns_not_fails_on_unexpected_status(self):
        rec = _make_record(status="Restored")
        stderr_buf = io.StringIO()
        with contextlib.redirect_stderr(stderr_buf):
            cleaned = scrape.validate_records([rec])
        self.assertEqual(len(cleaned), 1)
        self.assertEqual(cleaned[0]["status"], "Restored")
        self.assertIn("WARNING", stderr_buf.getvalue())

    def test_rejects_invalid_province_category_date_and_max_records(self):
        with self.assertRaises(ValueError):
            scrape.validate_records([_make_record(provinceEn="Kyrenia")])

        with self.assertRaises(ValueError):
            scrape.validate_records([_make_record(category="Maintenance")])

        with self.assertRaises(ValueError):
            scrape.validate_records([_make_record(startingDateTimeRaw="2026-02-30 10:00:00")])

        too_many = [_make_record() for _ in range(scrape.MAX_RECORDS + 1)]
        with self.assertRaises(ValueError):
            scrape.validate_records(too_many)


class TestScrapeMain(unittest.TestCase):
    def test_atomic_write_and_failure_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            out_path = tmp / "outages.json"
            out_path.write_text('[{"sentinel": true}]\n', encoding="utf-8")

            bad_html = tmp / "bad.html"
            bad_html.write_text("<html>502 Bad Gateway</html>", encoding="utf-8")

            stderr_buf = io.StringIO()
            with contextlib.redirect_stderr(stderr_buf):
                rc_fail = scrape.main([str(bad_html), "-o", str(out_path)])
            self.assertEqual(rc_fail, 1)
            self.assertEqual(out_path.read_text(encoding="utf-8"), '[{"sentinel": true}]\n')

            good_html = tmp / "good.html"
            good_html.write_text(
                f"<script>const faults = [{json.dumps(_make_record())}];</script>",
                encoding="utf-8",
            )
            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                rc_ok = scrape.main([str(good_html), "-o", str(out_path)])
            self.assertEqual(rc_ok, 0)
            written = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(written), 1)
            self.assertEqual(written[0]["villageEn"], "Geri")


if __name__ == "__main__":
    unittest.main()
