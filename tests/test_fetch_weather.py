from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_weather  # noqa: E402


class TestFetchWeather(unittest.TestCase):
    def test_parse_open_meteo_response_filters_future_and_rounds(self):
        districts = ["Lefkosia", "Lemesos"]
        payload = [
            {
                "hourly": {
                    "time": [1797040800, 1797044400, 1797048000, 1797051600],
                    "temperature_2m": [8.14, None, 9.66, 15.0],
                }
            },
            {
                "hourly": {
                    "time": [1797040800, 1797044400, 1797048000, 1797051600],
                    "temperature_2m": [13.21, 13.45, 14.09, 19.5],
                }
            },
        ]
        # Cut off future hour 1797051600
        obs = fetch_weather.parse_open_meteo_response(payload, districts, max_ts=1797048000)
        self.assertEqual(obs["Lefkosia"], {1797040800: 8.1, 1797048000: 9.7})
        self.assertEqual(
            obs["Lemesos"],
            {1797040800: 13.2, 1797044400: 13.4, 1797048000: 14.1},
        )

    def test_merge_into_yearly_files_incremental_gaps_and_year_split(self):
        districts = ["Lefkosia", "Lemesos"]
        ts_2026_22 = int(datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc).timestamp())
        ts_2026_23 = int(datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc).timestamp())
        ts_2027_00 = int(datetime(2027, 1, 1, 0, 0, tzinfo=timezone.utc).timestamp())
        ts_2027_02 = int(datetime(2027, 1, 1, 2, 0, tzinfo=timezone.utc).timestamp())

        with tempfile.TemporaryDirectory() as tmpdir:
            wdir = Path(tmpdir)
            # First write: Dec 31 22:00 UTC in 2026
            written1 = fetch_weather.merge_into_yearly_files(
                wdir,
                {
                    "Lefkosia": {ts_2026_22: 7.0},
                    "Lemesos": {ts_2026_22: 12.0},
                },
                districts,
            )
            self.assertEqual(written1, [wdir / "2026.json"])

            # Second incremental write across year boundary with an hour gap (01:00 missing)
            written2 = fetch_weather.merge_into_yearly_files(
                wdir,
                {
                    "Lefkosia": {ts_2026_23: 6.5, ts_2027_00: 6.2, ts_2027_02: 5.8},
                    "Lemesos": {ts_2026_23: 11.8, ts_2027_00: 11.5, ts_2027_02: 11.1},
                },
                districts,
            )
            self.assertEqual(written2, [wdir / "2026.json", wdir / "2027.json"])

            d2026 = json.loads((wdir / "2026.json").read_text(encoding="utf-8"))
            self.assertEqual(d2026["start_ts"], ts_2026_22)
            self.assertEqual(d2026["districts"]["Lefkosia"], [7.0, 6.5])

            d2027 = json.loads((wdir / "2027.json").read_text(encoding="utf-8"))
            self.assertEqual(d2027["start_ts"], ts_2027_00)
            self.assertEqual(d2027["districts"]["Lefkosia"], [6.2, None, 5.8])

            # Idempotent re-merge of identical data writes nothing
            written3 = fetch_weather.merge_into_yearly_files(
                wdir,
                {
                    "Lefkosia": {ts_2026_23: 6.5},
                    "Lemesos": {ts_2026_23: 11.8},
                },
                districts,
            )
            self.assertEqual(written3, [])

    def test_determine_fetch_range_fresh_and_incremental(self):
        districts = ["Lefkosia", "Lemesos"]
        today = date(2026, 12, 12)
        with tempfile.TemporaryDirectory() as tmpdir:
            wdir = Path(tmpdir)
            self.assertEqual(
                fetch_weather.determine_fetch_range(wdir, today),
                (date(2026, 12, 10), date(2026, 12, 12)),
            )

            ts = int(datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc).timestamp())
            fetch_weather.merge_into_yearly_files(
                wdir,
                {"Lefkosia": {ts: 10.0}, "Lemesos": {ts: 14.0}},
                districts,
            )
            self.assertEqual(fetch_weather.find_latest_stored_ts(wdir), ts)
            self.assertEqual(
                fetch_weather.determine_fetch_range(wdir, today),
                (date(2026, 12, 10), date(2026, 12, 12)),
            )

    def test_has_hour_for_all_districts(self):
        districts = ["Lefkosia", "Lemesos"]
        hour_h = int(datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc).timestamp())
        with tempfile.TemporaryDirectory() as tmpdir:
            wdir = Path(tmpdir)
            self.assertFalse(fetch_weather.has_hour_for_all_districts(wdir, hour_h, districts))

            fetch_weather.merge_into_yearly_files(
                wdir,
                {"Lefkosia": {hour_h: 15.2}, "Lemesos": {hour_h: 17.4}},
                districts,
            )
            self.assertTrue(fetch_weather.has_hour_for_all_districts(wdir, hour_h, districts))
            self.assertTrue(
                fetch_weather.has_hour_for_all_districts(wdir, hour_h + 1800, districts)
            )
            self.assertFalse(
                fetch_weather.has_hour_for_all_districts(wdir, hour_h - 3600, districts)
            )
            self.assertFalse(
                fetch_weather.has_hour_for_all_districts(wdir, hour_h + 3600, districts)
            )

            fetch_weather.merge_into_yearly_files(
                wdir,
                {"Lefkosia": {hour_h + 3600: 15.8}, "Lemesos": {}},
                districts,
            )
            self.assertFalse(
                fetch_weather.has_hour_for_all_districts(wdir, hour_h + 3600, districts)
            )

    def test_main_skip_if_current_avoids_network_call(self):
        district_ids = [d for d, _, _ in fetch_weather.DISTRICT_SPECS]
        current_hour_ts = (int(datetime.now(timezone.utc).timestamp()) // 3600) * 3600
        with tempfile.TemporaryDirectory() as tmpdir:
            wdir = Path(tmpdir)
            fetch_weather.merge_into_yearly_files(
                wdir,
                {d: {current_hour_ts: 16.0 + idx} for idx, d in enumerate(district_ids)},
                district_ids,
            )

            stub_payload = [
                {"hourly": {"time": [current_hour_ts], "temperature_2m": [16.0 + idx]}}
                for idx in range(len(district_ids))
            ]
            with patch.object(
                fetch_weather, "fetch_open_meteo_range", return_value=stub_payload
            ) as mock_fetch:
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = fetch_weather.main(
                        ["--weather-dir", str(wdir), "--skip-if-current"]
                    )
                self.assertEqual(rc, 0)
                mock_fetch.assert_not_called()

                buf2 = io.StringIO()
                with contextlib.redirect_stdout(buf2):
                    rc2 = fetch_weather.main(
                        [
                            "--weather-dir",
                            str(wdir),
                            "--skip-if-current",
                            "--start-date",
                            "2026-12-10",
                            "--end-date",
                            "2026-12-10",
                        ]
                    )
                self.assertEqual(rc2, 0)
                mock_fetch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
