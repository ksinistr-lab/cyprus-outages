#!/usr/bin/env python3
"""
scripts/fetch_weather.py - Incremental Open-Meteo hourly temperature archive.

Fetches hourly 2m air temperature (°C, UTC) for all 5 EAC districts of Cyprus
and merges observations into yearly-sharded JSON files under data/weather/<YYYY>.json.
On subsequent runs it only requests the missing delta (with a 1-day overlap)
so daily API traffic stays constant (~1-2 KB/day) even over many years.

Python 3.11+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DISTRICT_SPECS = [
    ("Lefkosia", "Nicosia", [33.3639, 35.1747]),
    ("Lemesos", "Limassol", [33.0333, 34.6853]),
    ("Larnaka", "Larnaca", [33.6236, 34.9236]),
    ("Pafos", "Paphos", [32.4232, 34.7744]),
    ("Ammochostos", "Famagusta", [33.9828, 35.0392]),
]

STEP_SEC = 3600
FORECAST_ENDPOINT = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_ENDPOINT = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_CUTOFF_DAYS = 85
USER_AGENT = "cyprus-outages-monitor/1.0 (+https://github.com/ksinistr-lab/cyprus-outages)"


def load_district_coords(
    locations_path: Path | None = None,
) -> list[tuple[str, float, float]]:
    """Return [(district_id, lon, lat), ...] in fixed EAC district order."""
    districts_data: dict[str, list[float]] = {}
    if locations_path is not None and locations_path.exists():
        with open(locations_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        districts_data = raw.get("districts", {})

    result: list[tuple[str, float, float]] = []
    for dist_id, en_name, default_coords in DISTRICT_SPECS:
        coords = districts_data.get(en_name, default_coords)
        lon = float(coords[0])
        lat = float(coords[1])
        result.append((dist_id, lon, lat))
    return result


def parse_open_meteo_response(
    payload: list[dict] | dict,
    district_ids: list[str],
    max_ts: int | None = None,
) -> dict[str, dict[int, float]]:
    """Parse Open-Meteo hourly JSON payload into {district_id: {ts: temp_c}}."""
    items = [payload] if isinstance(payload, dict) else list(payload)
    if len(items) != len(district_ids):
        raise ValueError(
            f"Expected {len(district_ids)} location responses from Open-Meteo, got {len(items)}"
        )

    observations: dict[str, dict[int, float]] = {d: {} for d in district_ids}
    for dist_id, item in zip(district_ids, items):
        hourly = item.get("hourly") or {}
        times = hourly.get("time") or []
        temps = hourly.get("temperature_2m") or []
        if len(times) != len(temps):
            raise ValueError(
                f"Mismatched hourly lengths for {dist_id}: {len(times)} times vs {len(temps)} temps"
            )
        dist_obs = observations[dist_id]
        for raw_ts, raw_temp in zip(times, temps):
            if raw_temp is None:
                continue
            ts = int(raw_ts)
            if max_ts is not None and ts > max_ts:
                continue
            aligned_ts = (ts // STEP_SEC) * STEP_SEC
            dist_obs[aligned_ts] = round(float(raw_temp), 1)
    return observations


def find_latest_stored_ts(weather_dir: Path) -> int | None:
    """Scan data/weather/*.json and return the latest non-null UTC hour timestamp."""
    if not weather_dir.exists():
        return None
    latest: int | None = None
    for path in sorted(weather_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        start_ts = data.get("start_ts")
        step_sec = data.get("step_sec", STEP_SEC)
        districts = data.get("districts") or {}
        if not isinstance(start_ts, int) or not isinstance(step_sec, int) or step_sec <= 0:
            continue
        for values in districts.values():
            if not isinstance(values, list):
                continue
            for idx in range(len(values) - 1, -1, -1):
                if values[idx] is not None:
                    ts = start_ts + idx * step_sec
                    if latest is None or ts > latest:
                        latest = ts
                    break
    return latest


def has_hour_for_all_districts(
    weather_dir: Path,
    target_ts: int,
    district_ids: list[str],
) -> bool:
    """Return True if all specified districts already have a non-null reading for target_ts hour."""
    aligned_ts = (target_ts // STEP_SEC) * STEP_SEC
    year = datetime.fromtimestamp(aligned_ts, tz=timezone.utc).year
    year_path = weather_dir / f"{year}.json"
    if not year_path.exists():
        return False

    try:
        data = json.loads(year_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False

    start_ts = data.get("start_ts")
    step_sec = data.get("step_sec", STEP_SEC)
    districts = data.get("districts") or {}
    if not isinstance(start_ts, int) or not isinstance(step_sec, int) or step_sec <= 0:
        return False

    offset = aligned_ts - start_ts
    if offset < 0 or offset % step_sec != 0:
        return False
    idx = offset // step_sec

    for dist_id in district_ids:
        vals = districts.get(dist_id)
        if not isinstance(vals, list) or idx >= len(vals) or vals[idx] is None:
            return False
    return True


def determine_fetch_range(
    weather_dir: Path,
    today_utc: date,
    start_date_override: date | None = None,
    end_date_override: date | None = None,
) -> tuple[date, date]:
    """Choose [start_date, end_date] (inclusive UTC dates) for incremental fetching."""
    end_date = end_date_override if end_date_override is not None else today_utc
    if start_date_override is not None:
        return min(start_date_override, end_date), end_date

    latest_ts = find_latest_stored_ts(weather_dir)
    if latest_ts is not None:
        latest_date = datetime.fromtimestamp(latest_ts, tz=timezone.utc).date()
        start_date = min(end_date, latest_date - timedelta(days=1))
    else:
        start_date = end_date - timedelta(days=2)
    return start_date, end_date


def _render_year_json(start_ts: int, district_ids: list[str], arrays: dict[str, list]) -> str:
    """Render deterministic compact-array JSON with one line per district."""
    lines = [
        "{",
        '  "source": "open-meteo",',
        '  "unit": "°C",',
        f'  "step_sec": {STEP_SEC},',
        f'  "start_ts": {start_ts},',
        '  "districts": {',
    ]
    for idx, dist_id in enumerate(district_ids):
        comma = "," if idx + 1 < len(district_ids) else ""
        arr_json = json.dumps(arrays[dist_id], ensure_ascii=False, separators=(",", ":"))
        lines.append(f'    "{dist_id}": {arr_json}{comma}')
    lines.extend(["  }", "}", ""])
    return "\n".join(lines)


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
            prefix=".weather.",
            suffix=".tmp",
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(text)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def merge_into_yearly_files(
    weather_dir: Path,
    observations: dict[str, dict[int, float]],
    district_ids: list[str],
) -> list[Path]:
    """Merge {district_id: {ts: temp}} into yearly files under weather_dir."""
    years: set[int] = set()
    for dist_obs in observations.values():
        for ts in dist_obs:
            years.add(datetime.fromtimestamp(ts, tz=timezone.utc).year)

    updated_files: list[Path] = []
    for year in sorted(years):
        year_path = weather_dir / f"{year}.json"
        merged: dict[str, dict[int, float]] = {d: {} for d in district_ids}

        if year_path.exists():
            existing = json.loads(year_path.read_text(encoding="utf-8"))
            ex_start = int(existing["start_ts"])
            ex_step = int(existing.get("step_sec", STEP_SEC))
            ex_districts = existing.get("districts") or {}
            for dist_id in district_ids:
                vals = ex_districts.get(dist_id) or []
                for idx, val in enumerate(vals):
                    if val is not None:
                        merged[dist_id][ex_start + idx * ex_step] = round(float(val), 1)

        for dist_id in district_ids:
            for ts, val in (observations.get(dist_id) or {}).items():
                if datetime.fromtimestamp(ts, tz=timezone.utc).year == year and val is not None:
                    merged[dist_id][ts] = round(float(val), 1)

        all_ts = [ts for dist_map in merged.values() for ts in dist_map]
        if not all_ts:
            continue
        min_ts = min(all_ts)
        max_ts = max(all_ts)
        n_steps = ((max_ts - min_ts) // STEP_SEC) + 1

        arrays: dict[str, list[float | None]] = {}
        for dist_id in district_ids:
            dist_map = merged[dist_id]
            arrays[dist_id] = [dist_map.get(min_ts + i * STEP_SEC) for i in range(n_steps)]

        rendered = _render_year_json(min_ts, district_ids, arrays)
        if year_path.exists() and year_path.read_text(encoding="utf-8") == rendered:
            continue

        _atomic_write_text(year_path, rendered)
        updated_files.append(year_path)

    return updated_files


def _request_open_meteo(
    endpoint: str,
    district_coords: list[tuple[str, float, float]],
    start_date: date,
    end_date: date,
    timeout: int = 20,
) -> list[dict]:
    lat_str = ",".join(f"{lat:.4f}" for _, _, lat in district_coords)
    lon_str = ",".join(f"{lon:.4f}" for _, lon, _ in district_coords)
    params = urllib.parse.urlencode(
        {
            "latitude": lat_str,
            "longitude": lon_str,
            "hourly": "temperature_2m",
            "timeformat": "unixtime",
            "timezone": "UTC",
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }
    )
    url = f"{endpoint}?{params}"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return [data] if isinstance(data, dict) else list(data)


def fetch_open_meteo_range(
    district_coords: list[tuple[str, float, float]],
    start_date: date,
    end_date: date,
    timeout: int = 20,
    today_utc: date | None = None,
) -> list[dict]:
    """Fetch hourly temperature for [start_date, end_date], splitting across archive/forecast if needed."""
    if today_utc is None:
        today_utc = datetime.now(timezone.utc).date()
    cutoff = today_utc - timedelta(days=ARCHIVE_CUTOFF_DAYS)

    if end_date < cutoff:
        return _request_open_meteo(
            ARCHIVE_ENDPOINT, district_coords, start_date, end_date, timeout=timeout
        )
    if start_date >= cutoff:
        return _request_open_meteo(
            FORECAST_ENDPOINT, district_coords, start_date, end_date, timeout=timeout
        )

    # Split across archive (< cutoff) and forecast (>= cutoff)
    older = _request_open_meteo(
        ARCHIVE_ENDPOINT,
        district_coords,
        start_date,
        cutoff - timedelta(days=1),
        timeout=timeout,
    )
    newer = _request_open_meteo(
        FORECAST_ENDPOINT, district_coords, cutoff, end_date, timeout=timeout
    )
    combined: list[dict] = []
    for old_item, new_item in zip(older, newer):
        oh = old_item.get("hourly") or {}
        nh = new_item.get("hourly") or {}
        combined.append(
            {
                "hourly": {
                    "time": list(oh.get("time") or []) + list(nh.get("time") or []),
                    "temperature_2m": list(oh.get("temperature_2m") or [])
                    + list(nh.get("temperature_2m") or []),
                }
            }
        )
    return combined


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--weather-dir",
        type=Path,
        default=repo_root / "data" / "weather",
        help="Directory for yearly weather JSON shards",
    )
    parser.add_argument(
        "--locations",
        type=Path,
        default=repo_root / "data" / "locations.json",
        help="Path to data/locations.json",
    )
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        default=None,
        help="Override start date (YYYY-MM-DD, UTC)",
    )
    parser.add_argument(
        "--end-date",
        type=date.fromisoformat,
        default=None,
        help="Override end date (YYYY-MM-DD, UTC)",
    )
    parser.add_argument(
        "--best-effort",
        action="store_true",
        help="Warn and exit 0 if Open-Meteo is unreachable",
    )
    parser.add_argument(
        "--skip-if-current",
        action="store_true",
        help="Skip Open-Meteo request if all districts already have the current UTC hour stored",
    )
    args = parser.parse_args(argv)

    now_utc = datetime.now(timezone.utc)
    today_utc = now_utc.date()
    max_ts = int(now_utc.timestamp())

    district_coords = load_district_coords(args.locations)
    district_ids = [d for d, _, _ in district_coords]

    current_hour_ts = (max_ts // STEP_SEC) * STEP_SEC
    if (
        args.skip_if_current
        and args.start_date is None
        and args.end_date is None
        and has_hour_for_all_districts(args.weather_dir, current_hour_ts, district_ids)
    ):
        hour_label = datetime.fromtimestamp(current_hour_ts, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        print(f"Weather archive already has current hour ({hour_label}); skipping Open-Meteo request")
        return 0

    start_date, end_date = determine_fetch_range(
        args.weather_dir,
        today_utc,
        start_date_override=args.start_date,
        end_date_override=args.end_date,
    )

    print(f"Fetching Open-Meteo hourly temperature ({start_date} .. {end_date}) for 5 districts...")
    try:
        payload = fetch_open_meteo_range(
            district_coords, start_date, end_date, today_utc=today_utc
        )
        observations = parse_open_meteo_response(payload, district_ids, max_ts=max_ts)
    except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
        msg = f"fetch_weather.py: failed to fetch/parse Open-Meteo data: {exc}"
        if args.best_effort:
            print(f"WARNING: {msg}", file=sys.stderr)
            return 0
        print(msg, file=sys.stderr)
        return 1

    updated = merge_into_yearly_files(args.weather_dir, observations, district_ids)
    total_obs = sum(len(v) for v in observations.values())
    if updated:
        names = ", ".join(str(p.relative_to(repo_root)) if p.is_relative_to(repo_root) else str(p) for p in updated)
        print(f"Updated {names} ({total_obs} district-hour points fetched)")
    else:
        print(f"Weather archive already up to date ({total_obs} district-hour points checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
