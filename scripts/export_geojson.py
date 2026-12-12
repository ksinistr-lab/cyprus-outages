#!/usr/bin/env python3
"""
Export outage history to GeoJSON from git history.

Reads outages.json from git history and creates docs/timeline.geojson
with time-based features for MapLibre GL JS.

Requirements:
    - Python 3.11+
    - Standard library only (no external dependencies)
    - data/locations.json with coordinate reference

Usage:
    python3 scripts/export_geojson.py
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

CYPRUS_TZ = ZoneInfo("Asia/Nicosia")

PROVINCE_MAP = {
    "Lefkosia": "Nicosia",
    "Lemesos": "Limassol",
    "Larnaka": "Larnaca",
    "Pafos": "Paphos",
    "Ammochostos": "Famagusta",
}

DEFAULT_DISTRICT_CENTERS = {
    "Nicosia": [33.3639, 35.1747],
    "Limassol": [33.0333, 34.6853],
    "Larnaca": [33.6236, 34.9236],
    "Paphos": [32.4232, 34.7744],
    "Famagusta": [33.9828, 35.0392],
}

KIND_RANK = {
    "city": 0,
    "town": 1,
    "village": 2,
    "suburb": 3,
    "hamlet": 4,
    "quarter": 5,
    "neighbourhood": 6,
}

GREEK_DISTRICT_GENITIVES = {
    "λαρνακασ",
    "λεμεσου",
    "λευκωσιασ",
    "παφου",
    "αμμοχωστου",
}

GREEK_MODIFIERS = ("πανω", "κατω")
ENGLISH_MODIFIERS = ("pano", "kato")


def load_locations(locations_path: Path | None = None) -> dict:
    """Load coordinate reference data."""
    if locations_path is None:
        locations_path = Path(__file__).resolve().parent.parent / "data" / "locations.json"
    with open(locations_path, "r", encoding="utf-8") as f:
        return json.load(f)


def format_datetime(ts: int) -> str:
    """Format Unix timestamp to Asia/Nicosia datetime string."""
    dt = datetime.fromtimestamp(ts, tz=CYPRUS_TZ)
    return dt.strftime("%Y-%m-%d %H:%M %Z")


def normalize_text(s: str | None) -> str:
    """Normalize Greek/Latin text by stripping diacritics, lowercasing, and collapsing punctuation."""
    if not s:
        return ""
    nfd = unicodedata.normalize("NFD", str(s))
    stripped = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    lowered = stripped.lower().replace("ς", "σ")
    return re.sub(r"[^a-zα-ω0-9]+", " ", lowered).strip()


def normalize_en(s: str | None) -> str:
    """Normalize English/Greeklish Cyprus place names."""
    norm = normalize_text(s)
    if not norm:
        return ""
    norm = re.sub(r"\bayia\b", "agia", norm)
    norm = re.sub(r"\bayios\b", "agios", norm)
    norm = re.sub(r"\bdh", "d", norm)
    return (
        norm.replace("ei", "i")
        .replace("ou", "u")
        .replace("ph", "f")
        .replace("ch", "h")
        .replace("c", "k")
        .replace("y", "i")
    )


class LocationIndex:
    """Spatial + multilingual gazetteer index built from data/locations.json."""

    def __init__(self, locations: dict):
        self.locations = locations
        self.districts: dict[str, list[float]] = {
            **DEFAULT_DISTRICT_CENTERS,
            **locations.get("districts", {}),
        }
        self.areas: dict[str, list[float]] = locations.get("areas", {})
        self.by_el: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
        self.by_en: dict[str, list[tuple[float, float, str]]] = defaultdict(list)

        for place in locations.get("places", []):
            coords = place.get("coords")
            if not isinstance(coords, list) or len(coords) != 2:
                continue
            lon, lat = float(coords[0]), float(coords[1])
            kind = str(place.get("kind") or "")
            el_key = normalize_text(place.get("el"))
            en_key = normalize_en(place.get("en"))
            if el_key:
                self.by_el[el_key].append((lon, lat, kind))
            if en_key:
                self.by_en[en_key].append((lon, lat, kind))

    @staticmethod
    def pick_best(
        candidates: list[tuple[float, float, str]],
        district_center: list[float],
        max_dist: float | None = None,
    ) -> list[float] | None:
        """Choose the candidate closest to district_center, weighted by settlement hierarchy."""
        dlon, dlat = district_center
        best: list[float] | None = None
        best_score: float | None = None
        for lon, lat, kind in candidates:
            dist = math.hypot(lon - dlon, lat - dlat)
            if max_dist is not None and dist > max_dist:
                continue
            score = dist + 0.01 * KIND_RANK.get(kind, 7)
            if best_score is None or score < best_score:
                best_score = score
                best = [lon, lat]
        return best

    def _lookup_el(
        self, name_el: str, district_center: list[float], max_dist: float | None = None
    ) -> list[float] | None:
        key = normalize_text(name_el)
        if not key:
            return None
        variants = [key]
        words = key.split()
        if len(words) > 1 and words[-1] in GREEK_DISTRICT_GENITIVES:
            words = words[:-1]
            variants.append(" ".join(words))
        if len(words) >= 2:
            if words[0] in GREEK_MODIFIERS:
                variants.append(" ".join(words[1:] + [words[0]]))
                variants.append(" ".join(words[1:]))
            elif words[-1] in GREEK_MODIFIERS:
                variants.append(" ".join([words[-1]] + words[:-1]))
                variants.append(" ".join(words[:-1]))
        for variant in variants:
            cands = self.by_el.get(variant)
            if cands:
                picked = self.pick_best(cands, district_center, max_dist=max_dist)
                if picked is not None:
                    return picked
        return None

    def _lookup_en(
        self, name_en: str, district_center: list[float], max_dist: float | None = None
    ) -> list[float] | None:
        key = normalize_en(name_en)
        if not key:
            return None
        variants = [key]
        words = key.split()
        if len(words) >= 2:
            if words[-1] in ENGLISH_MODIFIERS:
                variants.append(" ".join([words[-1]] + words[:-1]))
                variants.append(" ".join(words[:-1]))
            elif words[0] in ENGLISH_MODIFIERS:
                variants.append(" ".join(words[1:] + [words[0]]))
                variants.append(" ".join(words[1:]))
        for variant in variants:
            cands = self.by_en.get(variant)
            if cands:
                picked = self.pick_best(cands, district_center, max_dist=max_dist)
                if picked is not None:
                    return picked
        return None

    def resolve(
        self,
        province: str,
        village_en: str,
        village_el: str = "",
        area_en: str = "",
        area_el: str = "",
    ) -> list[float]:
        """Resolve coordinates with multilingual gazetteer + deterministic fallback jitter."""
        province_en = PROVINCE_MAP.get(province, province)
        district_center = self.districts.get(province_en, DEFAULT_DISTRICT_CENTERS["Nicosia"])

        # 1. Try specific sub-area (if provided and not "-") within district radius
        if area_el and area_el.strip() not in ("", "-"):
            hit = self._lookup_el(area_el, district_center, max_dist=0.35)
            if hit is not None:
                return hit
        if area_en and area_en.strip() not in ("", "-"):
            hit = self._lookup_en(area_en, district_center, max_dist=0.35)
            if hit is not None:
                return hit

        # 2. Try Greek village name (exact, stripped district genitive, Pano/Kato variants)
        if village_el and village_el.strip() not in ("", "-"):
            hit = self._lookup_el(village_el, district_center)
            if hit is not None:
                return hit

        # 3. Try English / Greeklish village name
        if village_en and village_en.strip() not in ("", "-"):
            hit = self._lookup_en(village_en, district_center)
            if hit is not None:
                return hit

        # 4. Legacy areas dict fallback (for backwards compatibility)
        area_key = f"{province_en}|{village_en}"
        if area_key in self.areas:
            return list(self.areas[area_key])

        # 5. Deterministic jitter around district center (+/-0.005 deg)
        hash_input = f"{province_en}|{village_en}|{area_en}"
        h = int(hashlib.md5(hash_input.encode("utf-8")).hexdigest(), 16)
        lon_offset = ((h % 1001) - 500) / 100000.0
        lat_offset = (((h // 1001) % 1001) - 500) / 100000.0
        if lon_offset == 0.0 and lat_offset == 0.0:
            lon_offset = 0.001
        return [
            round(district_center[0] + lon_offset, 5),
            round(district_center[1] + lat_offset, 5),
        ]


def get_coordinates(
    province: str,
    village: str,
    area: str,
    locations: dict,
    village_el: str = "",
    area_el: str = "",
    index: LocationIndex | None = None,
) -> list[float]:
    """Get coordinates for a location with deterministic fallback."""
    idx = index if index is not None else LocationIndex(locations)
    return idx.resolve(
        province=province,
        village_en=village,
        village_el=village_el,
        area_en=area,
        area_el=area_el,
    )


def compute_unique_id(
    province: str,
    village: str,
    area_en: str,
    section_en: str,
    category: str,
    start_raw: str,
) -> str:
    """Generate deterministic unique ID for an outage across commits."""
    hash_input = f"{province}|{village}|{area_en}|{section_en}|{category}|{start_raw}"
    return hashlib.md5(hash_input.encode("utf-8")).hexdigest()[:16]


def format_area_label(area_en: str, section_en: str) -> str:
    """Build a readable area label from areaEn and sectionEn."""
    clean_area = "" if not area_en or area_en.strip() in ("", "-") else area_en.strip()
    clean_section = "" if not section_en or section_en.strip() in ("", "-") else section_en.strip()
    if clean_area and clean_section and clean_area != clean_section:
        return f"{clean_area} — {clean_section}"
    return clean_area or clean_section or "General"


def parse_outage_datetime(dt_str: str | None) -> int | None:
    """Parse EAC naive datetime string (Asia/Nicosia local time) to Unix timestamp."""
    if not dt_str or not isinstance(dt_str, str):
        return None
    cleaned = dt_str.strip()
    if not cleaned:
        return None

    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%d/%m/%Y %I:%M %p",
        "%m/%d/%Y %I:%M %p",
    )
    for fmt in formats:
        try:
            dt = datetime.strptime(cleaned, fmt)
            return int(dt.replace(tzinfo=CYPRUS_TZ).timestamp())
        except ValueError:
            continue
    return None


def _read_git_blobs_batch(
    commits: list[tuple[str, int]], data_path: str, repo_root: Path
) -> list[str | None]:
    """Fetch file contents for all commits using a single `git cat-file --batch` call."""
    batch_input = "".join(f"{commit_hash}:{data_path}\n" for commit_hash, _ in commits).encode("utf-8")
    proc = subprocess.run(
        ["git", "cat-file", "--batch"],
        input=batch_input,
        capture_output=True,
        cwd=repo_root,
        check=True,
    )
    raw = proc.stdout
    pos = 0
    contents: list[str | None] = []
    for _ in commits:
        nl = raw.find(b"\n", pos)
        if nl == -1:
            break
        header = raw[pos:nl].decode("utf-8", errors="replace")
        pos = nl + 1
        if header.endswith(" missing"):
            contents.append(None)
            continue
        parts = header.split()
        if len(parts) < 3:
            contents.append(None)
            continue
        size = int(parts[2])
        blob = raw[pos : pos + size]
        pos += size
        if pos < len(raw) and raw[pos : pos + 1] == b"\n":
            pos += 1
        contents.append(blob.decode("utf-8", errors="replace"))
    return contents


def load_weather_series(weather_dir: Path, min_ts: int, max_ts: int) -> dict | None:
    """Load hourly temperature series from data/weather/<YYYY>.json clipped to [min_ts, max_ts]."""
    if not weather_dir.exists():
        return None

    step_sec = 3600
    grid_start = ((min_ts // step_sec) - 1) * step_sec
    grid_end = ((max_ts // step_sec) + 1) * step_sec

    min_year = datetime.fromtimestamp(grid_start, tz=timezone.utc).year
    max_year = datetime.fromtimestamp(grid_end, tz=timezone.utc).year

    district_keys = list(PROVINCE_MAP.keys())
    by_dist: dict[str, dict[int, float]] = {k: {} for k in district_keys}
    avail_min: int | None = None
    avail_max: int | None = None

    for year in range(min_year, max_year + 1):
        year_path = weather_dir / f"{year}.json"
        if not year_path.exists():
            continue
        try:
            raw = json.loads(year_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        raw_start = raw.get("start_ts")
        raw_step = raw.get("step_sec", step_sec)
        raw_districts = raw.get("districts") or {}
        if not isinstance(raw_start, int) or not isinstance(raw_step, int) or raw_step <= 0:
            continue

        for dist_id in district_keys:
            vals = raw_districts.get(dist_id)
            if not isinstance(vals, list):
                continue
            for idx, val in enumerate(vals):
                if val is None:
                    continue
                ts = raw_start + idx * raw_step
                if grid_start <= ts <= grid_end:
                    by_dist[dist_id][ts] = round(float(val), 1)
                    if avail_min is None or ts < avail_min:
                        avail_min = ts
                    if avail_max is None or ts > avail_max:
                        avail_max = ts

    if avail_min is None or avail_max is None:
        return None

    clip_start = (avail_min // step_sec) * step_sec
    clip_end = (avail_max // step_sec) * step_sec
    n_steps = ((clip_end - clip_start) // step_sec) + 1

    districts_out: dict[str, list[float | None]] = {
        dist_id: [by_dist[dist_id].get(clip_start + i * step_sec) for i in range(n_steps)]
        for dist_id in district_keys
    }

    cyprus_avg: list[float | None] = []
    for i in range(n_steps):
        vals = [
            districts_out[dist_id][i]
            for dist_id in district_keys
            if districts_out[dist_id][i] is not None
        ]
        cyprus_avg.append(round(sum(vals) / len(vals), 1) if vals else None)

    return {
        "unit": "°C",
        "step_sec": step_sec,
        "start_ts": clip_start,
        "districts": districts_out,
        "cyprus_avg": cyprus_avg,
    }


def export_to_geojson(
    data_path: str,
    locations: dict,
    repo_root: Path | None = None,
    weather_dir: Path | None = None,
) -> dict | None:
    """Export outage history to GeoJSON from first-parent git history."""
    if repo_root is None:
        repo_root = Path(__file__).resolve().parent.parent
    if weather_dir is None:
        weather_dir = repo_root / "data" / "weather"

    try:
        result = subprocess.run(
            ["git", "log", "--first-parent", "--reverse", "--format=%H|%ct", "--", data_path],
            capture_output=True,
            text=True,
            cwd=repo_root,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        print(f"Error running git log: {e}", file=sys.stderr)
        print("Make sure the repository has a git history with the data file", file=sys.stderr)
        return None

    commits: list[tuple[str, int]] = []
    for line in result.stdout.strip().splitlines():
        if not line:
            continue
        parts = line.split("|", 1)
        if len(parts) == 2:
            commits.append((parts[0], int(parts[1])))

    if not commits:
        print("No commits found for the data file!", file=sys.stderr)
        return None

    print(f"Found {len(commits)} commits")

    blobs = _read_git_blobs_batch(commits, data_path, repo_root)
    outages: dict[str, dict] = {}

    for commit_idx, ((_commit_hash, _commit_ts), blob_text) in enumerate(zip(commits, blobs)):
        if blob_text is None:
            continue
        try:
            data = json.loads(blob_text)
        except json.JSONDecodeError:
            continue

        if isinstance(data, dict):
            data = [data]
        elif not isinstance(data, list):
            continue

        for outage in data:
            if not isinstance(outage, dict):
                continue
            province = str(outage.get("provinceEn") or "Unknown")
            village_en = str(outage.get("villageEn") or "Unknown")
            village_el = str(outage.get("villageEl") or "")
            area_en = str(outage.get("areaEn") or "")
            area_el = str(outage.get("areaEl") or "")
            section_en = str(outage.get("sectionEn") or "")
            category = str(outage.get("category") or "Fault")
            start_raw = str(outage.get("startingDateTimeRaw") or outage.get("startingDateTime") or "")
            expected_recovery = str(
                outage.get("expectedRecoveryTimeDisplay")
                or outage.get("expectedRecoveryTime")
                or ""
            )

            uid = compute_unique_id(
                province, village_en, area_en, section_en, category, start_raw
            )

            existing = outages.get(uid)
            if existing is None:
                outages[uid] = {
                    "first_seen_idx": commit_idx,
                    "last_seen_idx": commit_idx,
                    "start_raw": start_raw,
                    "expected_recovery": expected_recovery,
                    "province": province,
                    "village_en": village_en,
                    "village_el": village_el,
                    "area_en": area_en,
                    "area_el": area_el,
                    "section_en": section_en,
                    "category": category,
                }
            else:
                existing["last_seen_idx"] = commit_idx
                if expected_recovery:
                    existing["expected_recovery"] = expected_recovery

    loc_index = LocationIndex(locations)
    last_idx = len(commits) - 1
    latest_commit_ts = commits[-1][1]
    features: list[dict] = []

    for uid, rec in outages.items():
        first_commit_ts = commits[rec["first_seen_idx"]][1]
        parsed_start = parse_outage_datetime(rec["start_raw"])
        start_ts = parsed_start if parsed_start is not None else first_commit_ts

        is_active = rec["last_seen_idx"] == last_idx
        if is_active:
            end_ts = max(start_ts, latest_commit_ts)
        else:
            next_commit_ts = commits[rec["last_seen_idx"] + 1][1]
            end_ts = next_commit_ts - 1
            if end_ts < start_ts:
                start_ts = min(start_ts, first_commit_ts)
                end_ts = max(end_ts, start_ts)

        coordinates = get_coordinates(
            province=rec["province"],
            village=rec["village_en"],
            area=rec["area_en"],
            locations=locations,
            village_el=rec["village_el"],
            area_el=rec["area_el"],
            index=loc_index,
        )

        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": coordinates,
                },
                "properties": {
                    "id": uid,
                    "district": rec["province"],
                    "village": rec["village_en"],
                    "area": format_area_label(rec["area_en"], rec["section_en"]),
                    "type": rec["category"],
                    "start_ts": start_ts,
                    "end_ts": end_ts,
                    "active": is_active,
                    "expected_recovery": rec["expected_recovery"],
                },
            }
        )

    features.sort(key=lambda f: (f["properties"]["start_ts"], f["properties"]["id"]))

    if features:
        t_min = min(f["properties"]["start_ts"] for f in features)
        t_max = max(latest_commit_ts, max(f["properties"]["end_ts"] for f in features))
    else:
        t_min = latest_commit_ts
        t_max = latest_commit_ts
    weather = load_weather_series(weather_dir, t_min, t_max)

    payload: dict = {
        "type": "FeatureCollection",
        "metadata": {
            "latest_commit_ts": latest_commit_ts,
            "commit_count": len(commits),
            "feature_count": len(features),
        },
        "features": features,
    }
    if weather is not None:
        payload["weather"] = weather
    return payload


def _atomic_write_json(output_path: Path, payload: dict) -> None:
    """Write compact JSON atomically via temp file + os.replace."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            delete=False,
            prefix=".timeline.",
            suffix=".tmp",
        ) as tmp:
            tmp_path = Path(tmp.name)
            json.dump(payload, tmp, ensure_ascii=False, separators=(",", ":"))
            tmp.write("\n")
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main() -> int:
    """Main export function."""
    project_root = Path(__file__).resolve().parent.parent
    data_path = "outages.json"
    output_path = project_root / "docs" / "timeline.geojson"

    print("Loading coordinate data...")
    locations = load_locations(project_root / "data" / "locations.json")

    print(f"Exporting git history from {data_path} to GeoJSON...")
    geojson = export_to_geojson(data_path, locations, repo_root=project_root)

    if geojson is None:
        print("Failed to export git history!", file=sys.stderr)
        print("Make sure:", file=sys.stderr)
        print("  1. The repository has commits with outages.json", file=sys.stderr)
        print("  2. outages.json contains a JSON array", file=sys.stderr)
        return 1

    _atomic_write_json(output_path, geojson)
    features = geojson["features"]
    print(f"✓ Exported {len(features)} features to {output_path}")

    if features:
        start_ts = min(f["properties"]["start_ts"] for f in features)
        end_ts = max(f["properties"]["end_ts"] for f in features)
        print(f"  Timeline: {format_datetime(start_ts)} to {format_datetime(end_ts)}")

        by_type: dict[str, int] = defaultdict(int)
        for f in features:
            by_type[f["properties"]["type"]] += 1
        for type_name, count in sorted(by_type.items()):
            print(f"  {type_name}: {count}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
