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
    change (sorted records + json.dumps with sort_keys + fixed indent).

Usage:
    curl -sL <eac-page> > /tmp/page.html
    python3 scripts/scrape.py /tmp/page.html              # writes ./outages.json
    python3 scripts/scrape.py /tmp/page.html -o out.json  # custom output path

Python 3.11+ standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from datetime import datetime
from pathlib import Path

FAULTS_ASSIGN_PATTERN = re.compile(r"\b(?:const|let|var)\s+faults\s*=\s*")

# Fields whose TYPE (str) and non-empty check we enforce on every record.
# These are what downstream code / export_geojson.py relies on.
REQUIRED_STR_FIELDS = [
    "status",
    "category",
    "provinceEn",
    "villageEn",
    "startingDateTimeRaw",
]

ALLOWED_CATEGORIES = {"Fault", "Scheduled Interruption"}
KNOWN_STATUSES = {"Active"}  # Warn if EAC introduces new status values
ALLOWED_PROVINCES = {"Lefkosia", "Lemesos", "Larnaka", "Pafos", "Ammochostos"}

# startingDateTimeRaw appears as "YYYY-MM-DD HH:MM:SS"
RAW_DT_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

MAX_RECORDS = 400  # sanity ceiling: EAC never publishes thousands at once


def _extract_array_slice(html: str, start: int) -> str | None:
    """Scan a JS array literal starting at `[` while respecting string escapes."""
    if start >= len(html) or html[start] != "[":
        return None
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(html)):
        ch = html[idx]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return html[start : idx + 1]
    return None


def _strip_trailing_commas_outside_strings(raw: str) -> str:
    """Remove JS trailing commas before `]` or `}` outside JSON string literals."""
    out: list[str] = []
    in_string = False
    escaped = False
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == ",":
            j = i + 1
            while j < n and raw[j].isspace():
                j += 1
            if j < n and raw[j] in ("]", "}"):
                i += 1
                continue

        out.append(ch)
        i += 1
    return "".join(out)


def parse_faults(html: str) -> list:
    """Extract and json-decode the faults array. Raises ValueError on any
    unexpected structure instead of returning []."""
    match = FAULTS_ASSIGN_PATTERN.search(html)
    if not match:
        raise ValueError(
            "No 'faults = [...]' block found in the page. The EAC page "
            "structure may have changed, or the site returned an error/empty "
            "page instead of real data. Refusing to overwrite outages.json."
        )

    pos = match.end()
    while pos < len(html) and html[pos].isspace():
        pos += 1

    if pos >= len(html) or html[pos] != "[":
        found = html[pos : pos + 20] if pos < len(html) else "<EOF>"
        raise ValueError(
            f"Expected '[' after 'faults =' assignment, got {found!r}."
        )

    decoder = json.JSONDecoder()
    try:
        data, _ = decoder.raw_decode(html, pos)
    except json.JSONDecodeError as orig_exc:
        sliced = _extract_array_slice(html, pos)
        if sliced is None:
            raise orig_exc
        cleaned = _strip_trailing_commas_outside_strings(sliced)
        data = json.loads(cleaned)

    if not isinstance(data, list):
        raise ValueError(
            f"Expected the 'faults' value to be a JSON array, "
            f"got {type(data).__name__}."
        )
    return data


def _normalize_optional_dash(rec: dict, field: str, idx: int) -> str:
    """Normalize optional string fields like areaEn/sectionEn (`None` or blank -> '-')."""
    val = rec.get(field)
    if val is None:
        return "-"
    if not isinstance(val, str):
        raise ValueError(
            f"Record #{idx} has non-string field '{field}' (= {val!r})."
        )
    return val if val.strip() else "-"


def validate_records(records: list) -> list:
    """Validate every record shape, normalize optional dash fields, and sort
    records deterministically."""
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
            raise ValueError(
                f"Record #{idx} has unexpected category "
                f"{cat!r} (allowed: {sorted(ALLOWED_CATEGORIES)})."
            )
        status = rec["status"]
        if status not in KNOWN_STATUSES:
            print(
                f"scrape.py: WARNING: record #{idx} has unexpected status {status!r}",
                file=sys.stderr,
            )
        prov = rec["provinceEn"]
        if prov not in ALLOWED_PROVINCES:
            raise ValueError(
                f"Record #{idx} has unexpected province "
                f"{prov!r} (allowed: {sorted(ALLOWED_PROVINCES)})."
            )
        raw = rec["startingDateTimeRaw"]
        if not RAW_DT_PATTERN.match(raw):
            raise ValueError(
                f"Record #{idx} has malformed startingDateTimeRaw "
                f"{raw!r} (expected 'YYYY-MM-DD HH:MM:SS')."
            )
        # Confirm it is actually a valid calendar datetime, not e.g. Feb 30
        try:
            datetime.strptime(raw, "%Y-%m-%d %H:%M:%S")
        except ValueError as exc:
            raise ValueError(
                f"Record #{idx} has an impossible startingDateTimeRaw {raw!r}."
            ) from exc

        area_en = _normalize_optional_dash(rec, "areaEn", idx)
        section_en = _normalize_optional_dash(rec, "sectionEn", idx)

        cleaned.append(
            {
                # Order here (alphabetical-ish, stable) is what gets committed.
                "areaEl": rec.get("areaEl"),
                "areaEn": area_en,
                "category": cat,
                "expectedRecoveryTime": rec.get("expectedRecoveryTime"),
                "expectedRecoveryTimeDisplay": rec.get("expectedRecoveryTimeDisplay"),
                "locationCombinedText": rec.get("locationCombinedText"),
                "locationDisplayText": rec.get("locationDisplayText"),
                "provinceEl": rec.get("provinceEl"),
                "provinceEn": prov,
                "recoveryHours": rec.get("recoveryHours"),
                "sectionEl": rec.get("sectionEl"),
                "sectionEn": section_en,
                "startingDateTime": rec.get("startingDateTime"),
                "startingDateTimeRaw": raw,
                "status": status,
                "villageEl": rec.get("villageEl"),
                "villageEn": rec["villageEn"],
            }
        )

    cleaned.sort(
        key=lambda r: (
            r["provinceEn"],
            r["villageEn"],
            r["areaEn"],
            r["sectionEn"],
            r["category"],
            r["startingDateTimeRaw"],
        )
    )
    return cleaned


def render(records: list) -> str:
    """Deterministic JSON text so identical input yields identical bytes."""
    return json.dumps(records, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def write_atomic(output_path: Path, content: str) -> None:
    """Write content to output_path atomically via a temp file + os.replace."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            delete=False,
            prefix=".outages.",
            suffix=".tmp",
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write(content)
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Parse a saved EAC faults HTML page into outages.json."
    )
    parser.add_argument("page", help="Path to saved EAC faults HTML file")
    parser.add_argument(
        "-o",
        "--output",
        default="outages.json",
        help="Output JSON path (default: outages.json)",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    page_path = Path(args.page)
    output_path = Path(args.output)

    try:
        html = page_path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        print(f"scrape.py: cannot read {page_path}: {exc}", file=sys.stderr)
        return 2

    try:
        records = validate_records(parse_faults(html))
    except (ValueError, json.JSONDecodeError) as exc:
        # Deliberately NOT writing output - preserve last good snapshot.
        print(
            f"scrape.py: FAILED, leaving {output_path} untouched: {exc}",
            file=sys.stderr,
        )
        return 1

    write_atomic(output_path, render(records))
    print(f"scrape.py: wrote {len(records)} outage(s) to {output_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))