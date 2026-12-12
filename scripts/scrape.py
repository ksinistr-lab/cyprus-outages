#!/usr/bin/env python3
"""
scripts/scrape.py - Parse the EAC faults page into outages.json.

Replaces the inline Python that used to live in .github/workflows/scrape.yml.

Design rules (the whole point of this file):
  * "Could not parse" is NEVER treated as "there are no outages".
    If anything is unexpected - the wiring changed, the site is down or
    serving an error page, the JSON is invalid, records are malformed -
    the script EXITS NON-ZERO and does NOT write outages.json. That keeps
    the last trusted snapshot in the repo intact and surfaces a workflow
    failure, instead of silently committing a fake [].
  * An honest empty list (EAC really returned `const faults = [];`) is still
    written - that's real data ("no active interruptions right now").
  * Output must be deterministic so git sees no change when data didn't
    change (json.dumps with sort_keys + fixed indent => byte-identical).

Usage:
    curl -sL <eac-page> > /tmp/page.html
    python3 scripts/scrape.py /tmp/page.html   # writes ./outages.json

It reads ONE argument: a path to a saved HTML file. It never fetches the
network itself (the workflow owns curl), keeping this testable offline.

Python 3.11+ standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime

FAULTS_PATTERN = re.compile(r"const faults = (\[.*?\]);", re.DOTALL)

# Fields whose TYPE (str) and non-empty check we enforce on every record.
# These are what downstream code / export_geojson.py relies on.
REQUIRED_STR_FIELDS = [
    "status",
    "category",
    "provinceEn",
    "villageEn",
    "areaEn",
    "sectionEn",
    "startingDateTimeRaw",
]

ALLOWED_CATEGORIES = {"Fault", "Scheduled Interruption"}
ALLOWED_STATUSES = {"Active"}  # EAC records all carry status "Active" today
ALLOWED_PROVINCES = {"Lefkosia", "Lemesos", "Larnaka", "Pafos", "Ammochostos"}

# startingDateTimeRaw appears as "YYYY-MM-DD HH:MM:SS"
RAW_DT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

MAX_RECORDS = 400  # sanity ceiling: EAC never publishes thousands at once


def parse_faults(html: str) -> list:
    """Extract and json-decode the faults array. Raises ValueError on any
    unexpected structure instead of returning []."""
    match = FAULTS_PATTERN.search(html)
    if not match:
        raise ValueError(
            "No 'const faults = [...]' block found in the page. The EAC page "
            "structure may have changed, or the site returned an error/empty "
            "page instead of real data. Refusing to overwrite outages.json."
        )
    raw = match.group(1)
    # Tolerate a trailing comma inside the JSON array (common in JS literals)
    raw = re.sub(r",\s*\]", "]", raw)
    data = json.loads(raw)  # raises json.JSONDecodeError on corrupt JSON
    if not isinstance(data, list):
        raise ValueError(f"Expected the 'faults' value to be a JSON array, "
                         f"got {type(data).__name__}.")
    return data


def validate_records(records: list) -> list:
    """Validate every record shape. Returns the validated list, also doing a
    defensive deep strip of only the whitelisted (known useful) keys so the
    committed file is small, stable and future-proof even if EAC adds fields."""
    if len(records) > MAX_RECORDS:
        raise ValueError(
            f"EAC returned {len(records)} records, which exceeds the sanity "
            f"cap of {MAX_RECORDS}. Refusing to trust this payload."
        )

    cleaned = []
    for idx, rec in enumerate(records):
        if not isinstance(rec, dict):
            raise ValueError(f"Record #{idx} is not a JSON object: {rec!r}")
        for field in REQUIRED_STR_FIELDS:
            val = rec.get(field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(
                    f"Record #{idx} is missing or has empty required field "
                    f"'{field}' (= {val!r})."
                )
        cat = rec["category"]
        if cat not in ALLOWED_CATEGORIES:
            raise ValueError(f"Record #{idx} has unexpected category "
                             f"{cat!r} (allowed: {sorted(ALLOWED_CATEGORIES)}).")
        status = rec["status"]
        if status not in ALLOWED_STATUSES:
            raise ValueError(f"Record #{idx} has unexpected status "
                             f"{status!r} (allowed: {sorted(ALLOWED_STATUSES)}).")
        prov = rec["provinceEn"]
        if prov not in ALLOWED_PROVINCES:
            raise ValueError(f"Record #{idx} has unexpected province "
                             f"{prov!r} (allowed: {sorted(ALLOWED_PROVINCES)}).")
        raw = rec["startingDateTimeRaw"]
        if not RAW_DT_PATTERN.match(raw):
            raise ValueError(f"Record #{idx} has malformed startingDateTimeRaw "
                             f"{raw!r} (expected 'YYYY-MM-DD HH:MM:SS').")
        # Confirm it is actually a valid calendar datetime, not e.g. Feb 30
        try:
            datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            raise ValueError(f"Record #{idx} has an impossible "
                             f"startingDateTimeRaw {raw!r}.")

        cleaned.append({
            # Order here (alphabetical-ish, stable) is what gets committed.
            "areaEl": rec.get("areaEl"),
            "areaEn": rec.get("areaEn"),
            "category": cat,
            "expectedRecoveryTime": rec.get("expectedRecoveryTime"),
            "expectedRecoveryTimeDisplay": rec.get("expectedRecoveryTimeDisplay"),
            "locationCombinedText": rec.get("locationCombinedText"),
            "locationDisplayText": rec.get("locationDisplayText"),
            "provinceEl": rec.get("provinceEl"),
            "provinceEn": prov,
            "recoveryHours": rec.get("recoveryHours"),
            "sectionEl": rec.get("sectionEl"),
            "sectionEn": rec.get("sectionEn"),
            "startingDateTime": rec.get("startingDateTime"),
            "startingDateTimeRaw": raw,
            "status": status,
            "villageEl": rec.get("villageEl"),
            "villageEn": rec["villageEn"],
        })
    return cleaned


def render(records: list) -> str:
    """Deterministic JSON text so identical input yields identical bytes."""
    return json.dumps(records, indent=2, ensure_ascii=False,
                      sort_keys=True) + "\n"


def main(argv: list) -> int:
    if len(argv) != 1:
        print("usage: scrape.py <path-to-eac-page.html>", file=sys.stderr)
        return 2
    page_path = argv[0]
    try:
        with open(page_path, "r", encoding="utf-8", errors="replace") as fh:
            html = fh.read()
    except OSError as exc:
        print(f"scrape.py: cannot read {page_path}: {exc}", file=sys.stderr)
        return 2

    try:
        records = validate_records(parse_faults(html))
    except (ValueError, json.JSONDecodeError) as exc:
        # Deliberately NOT writing outages.json - preserve last good snapshot.
        print(f"scrape.py: FAILED, leaving outages.json untouched: {exc}",
              file=sys.stderr)
        return 1

    with open("outages.json", "w", encoding="utf-8") as fh:
        fh.write(render(records))
    print(f"scrape.py: wrote {len(records)} outage(s) to outages.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))