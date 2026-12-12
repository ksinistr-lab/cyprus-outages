from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import export_geojson  # noqa: E402


class TestDateParsingAndIds(unittest.TestCase):
    def test_parse_outage_datetime_cyprus_winter_and_summer_dst(self):
        # Winter in Asia/Nicosia is EET (UTC+2)
        ts_winter = export_geojson.parse_outage_datetime("2026-12-12 07:00:00")
        self.assertEqual(
            datetime.fromtimestamp(ts_winter, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "2026-12-12 05:00:00",
        )

        # Summer in Asia/Nicosia is EEST (UTC+3)
        ts_summer = export_geojson.parse_outage_datetime("2026-07-15 07:00:00")
        self.assertEqual(
            datetime.fromtimestamp(ts_summer, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "2026-07-15 04:00:00",
        )

    def test_parse_outage_datetime_european_dmy(self):
        ts = export_geojson.parse_outage_datetime("13/12/2026 5:00 pm")
        self.assertIsNotNone(ts)
        self.assertEqual(
            datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M"),
            "2026-12-13 15:00",
        )

    def test_compute_unique_id_stable_and_discriminating(self):
        id1 = export_geojson.compute_unique_id(
            "Lefkosia", "Geri", "-", "Church area", "Fault", "2026-12-12 10:50:31"
        )
        id2 = export_geojson.compute_unique_id(
            "Lefkosia", "Geri", "-", "Church area", "Fault", "2026-12-12 10:50:31"
        )
        id_diff_sec = export_geojson.compute_unique_id(
            "Lefkosia", "Geri", "-", "Elementary school area B", "Fault", "2026-12-12 10:50:31"
        )
        id_diff_time = export_geojson.compute_unique_id(
            "Lefkosia", "Geri", "-", "Church area", "Fault", "2026-12-12 10:51:00"
        )
        self.assertEqual(id1, id2)
        self.assertNotEqual(id1, id_diff_sec)
        self.assertNotEqual(id1, id_diff_time)


class TestLocationResolution(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.locations = export_geojson.load_locations(REPO_ROOT / "data" / "locations.json")
        cls.index = export_geojson.LocationIndex(cls.locations)

    def test_greek_and_greeklish_and_pano_kato(self):
        livadia = self.index.resolve("Larnaka", "Leivadia", village_el="Λιβάδια Λάρνακας")
        self.assertAlmostEqual(livadia[0], 33.628, places=2)
        self.assertAlmostEqual(livadia[1], 34.949, places=2)

        agia_marina = self.index.resolve("Pafos", "Agia Marina Chrysochous")
        self.assertAlmostEqual(agia_marina[0], 32.515, places=2)
        self.assertAlmostEqual(agia_marina[1], 35.120, places=2)

        gialia = self.index.resolve("Pafos", "Gialia Kato")
        self.assertAlmostEqual(gialia[0], 32.521, places=2)
        self.assertAlmostEqual(gialia[1], 35.100, places=2)

    def test_homonym_disambiguation_by_district(self):
        kamares_larnaca = self.index.resolve("Larnaka", "Larnaka", area_en="Kamares")
        kamares_paphos = self.index.resolve("Pafos", "Kamares")
        self.assertAlmostEqual(kamares_larnaca[0], 33.599, places=2)
        self.assertAlmostEqual(kamares_larnaca[1], 34.917, places=2)
        self.assertAlmostEqual(kamares_paphos[0], 32.436, places=2)
        self.assertAlmostEqual(kamares_paphos[1], 34.845, places=2)

        agia_napa_fam = self.index.resolve("Ammochostos", "Agia Napa")
        agia_napa_lim = self.index.resolve("Lemesos", "Agia Napa")
        self.assertGreater(agia_napa_fam[0], 33.9)
        self.assertLess(agia_napa_lim[0], 33.1)

    def test_unknown_village_deterministic_nonzero_jitter(self):
        dc = self.locations["districts"]["Nicosia"]
        coords1 = export_geojson.get_coordinates(
            "Lefkosia", "Nonexistent Village XYZ", "Sec 1", self.locations, index=self.index
        )
        coords2 = export_geojson.get_coordinates(
            "Lefkosia", "Nonexistent Village XYZ", "Sec 1", self.locations, index=self.index
        )
        self.assertEqual(coords1, coords2)
        self.assertNotEqual(coords1, dc)
        self.assertLessEqual(abs(coords1[0] - dc[0]), 0.005)
        self.assertLessEqual(abs(coords1[1] - dc[1]), 0.005)
        self.assertTrue(math.isfinite(coords1[0]) and math.isfinite(coords1[1]))


class TestExportToGeojsonEndToEnd(unittest.TestCase):
    def _git(self, repo: Path, args: list[str], commit_iso: str | None = None) -> None:
        env = os.environ.copy()
        if commit_iso is not None:
            env["GIT_AUTHOR_DATE"] = commit_iso
            env["GIT_COMMITTER_DATE"] = commit_iso
        subprocess.run(["git", *args], cwd=repo, env=env, check=True, capture_output=True)

    def test_three_commit_lifecycle_deduplication_and_bounds(self):
        locations = export_geojson.load_locations(REPO_ROOT / "data" / "locations.json")

        outage_a = {
            "provinceEn": "Larnaka",
            "villageEn": "Leivadia",
            "villageEl": "Λιβάδια Λάρνακας",
            "areaEn": "-",
            "areaEl": "-",
            "sectionEn": "Village center",
            "category": "Scheduled Interruption",
            "startingDateTimeRaw": "2026-12-12 07:00:00",
            "expectedRecoveryTimeDisplay": "12/12/2026 5:00 pm",
        }
        outage_b = {
            "provinceEn": "Lefkosia",
            "villageEn": "Geri",
            "villageEl": "Γέρι",
            "areaEn": "-",
            "areaEl": "-",
            "sectionEn": "Church area",
            "category": "Fault",
            "startingDateTimeRaw": "2026-12-12 10:50:31",
            "expectedRecoveryTimeDisplay": "12/12/2026 1:00 pm",
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = Path(tmpdir)
            self._git(repo, ["init"])
            self._git(repo, ["config", "user.name", "Test User"])
            self._git(repo, ["config", "user.email", "test@example.com"])

            # Commit 1: 09:00 UTC -> outage A present
            c1_iso = "2026-12-12T09:00:00Z"
            (repo / "outages.json").write_text(json.dumps([outage_a]), encoding="utf-8")
            self._git(repo, ["add", "outages.json"])
            self._git(repo, ["commit", "-m", "Outages: 1 active interruptions"], c1_iso)

            # Commit 2: 11:00 UTC -> outage A + outage B present
            c2_iso = "2026-12-12T11:00:00Z"
            (repo / "outages.json").write_text(json.dumps([outage_a, outage_b]), encoding="utf-8")
            self._git(repo, ["add", "outages.json"])
            self._git(repo, ["commit", "-m", "Outages: 2 active interruptions"], c2_iso)

            # Commit 3: 12:00 UTC -> outage A disappeared, outage B still active
            c3_iso = "2026-12-12T12:00:00Z"
            c3_ts = int(datetime.fromisoformat(c3_iso).timestamp())
            (repo / "outages.json").write_text(json.dumps([outage_b]), encoding="utf-8")
            self._git(repo, ["add", "outages.json"])
            self._git(repo, ["commit", "-m", "Outages: 1 active interruptions"], c3_iso)

            geojson = export_geojson.export_to_geojson("outages.json", locations, repo_root=repo)
            self.assertIsNotNone(geojson)
            features = geojson["features"]
            self.assertEqual(len(features), 2)
            self.assertEqual(geojson["metadata"]["latest_commit_ts"], c3_ts)
            self.assertEqual(geojson["metadata"]["commit_count"], 3)

            by_village = {f["properties"]["village"]: f["properties"] for f in features}
            for props in by_village.values():
                self.assertLessEqual(props["start_ts"], props["end_ts"])

            a_props = by_village["Leivadia"]
            self.assertFalse(a_props["active"])
            self.assertEqual(a_props["end_ts"], c3_ts - 1)

            b_props = by_village["Geri"]
            self.assertTrue(b_props["active"])
            self.assertEqual(b_props["end_ts"], c3_ts)
            self.assertNotIn("weather", geojson)

            # With weather archive present, clipped hourly series and cyprus_avg are embedded
            wdir = repo / "data" / "weather"
            wdir.mkdir(parents=True)
            ts_04 = int(datetime(2026, 12, 12, 4, 0, tzinfo=timezone.utc).timestamp())
            (wdir / "2026.json").write_text(
                json.dumps(
                    {
                        "source": "open-meteo",
                        "unit": "°C",
                        "step_sec": 3600,
                        "start_ts": ts_04,
                        "districts": {
                            "Lefkosia": [8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0],
                            "Lemesos": [12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0],
                            "Larnaka": [10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0],
                            "Pafos": [14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0],
                            "Ammochostos": [11.0, 12.0, 13.0, 14.0, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0],
                        },
                    }
                ),
                encoding="utf-8",
            )
            geojson_w = export_geojson.export_to_geojson("outages.json", locations, repo_root=repo)
            self.assertIn("weather", geojson_w)
            w = geojson_w["weather"]
            self.assertEqual(w["start_ts"], ts_04)
            # First hour average: (8 + 12 + 10 + 14 + 11) / 5 = 11.0
            self.assertEqual(w["cyprus_avg"][0], 11.0)
            self.assertEqual(len(w["cyprus_avg"]), 10)


if __name__ == "__main__":
    unittest.main()
