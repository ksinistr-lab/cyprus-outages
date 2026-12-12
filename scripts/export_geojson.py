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

import json
import subprocess
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from collections import defaultdict
import hashlib
import csv


def load_locations():
    """Load coordinate reference data."""
    locations_path = Path(__file__).parent.parent / "data" / "locations.json"
    with open(locations_path, "r", encoding="utf-8") as f:
        return json.load(f)


def format_datetime(ts):
    """Format Unix timestamp to Asia/Nicosia datetime string."""
    dt = datetime.fromtimestamp(ts, tz=timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M UTC")


def get_coordinates(province, village, area, locations):
    """Get coordinates for a location with deterministic fallback."""
    province_map = {
        "Lefkosia": "Nicosia",
        "Lemesos": "Limassol",
        "Larnaka": "Larnaca",
        "Pafos": "Paphos",
        "Ammochostos": "Famagusta"
    }
    
    province_en = province_map.get(province, province)
    
    # Check areas dict for specific location
    area_key = f"{province_en}|{village}"
    if area_key in locations.get("areas", {}):
        return locations["areas"][area_key]
    
    # Try province only
    if province_en in locations.get("districts", {}):
        return locations["districts"][province_en]
    
    # Generate deterministic offset from hash
    hash_input = f"{province_en}|{village}|{area}"
    h = int(hashlib.md5(hash_input.encode()).hexdigest(), 16)
    base = locations.get("districts", {}).get(province_en, [33.0, 35.0])
    
    lon_offset = ((h % 1000) - 500) / 100000.0
    lat_offset = (((h // 1000) % 1000) - 500) / 100000.0
    
    return [base[0] + lon_offset, base[1] + lat_offset]


def compute_unique_id(province, village, area, category, start_time):
    """Generate deterministic unique ID for an outage."""
    hash_input = f"{province}|{village}|{area}|{category}|{start_time}"
    return hashlib.md5(hash_input.encode()).hexdigest()[:16]


def parse_outage_datetime(dt_str):
    """Parse various datetime formats to Unix timestamp."""
    if not dt_str:
        return None
    
    formats = [
        "%m/%d/%Y %I:%M %p",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
    ]
    
    for fmt in formats:
        try:
            dt = datetime.strptime(dt_str.strip(), fmt)
            return int(dt.replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    
    return None


def export_to_geojson(data_path, locations):
    """Export outage history to GeoJSON."""
    # Read git history using git log
    try:
        result = subprocess.run(
            ["git", "log", "--all", "--format=%H|%ct", "--", data_path],
            capture_output=True,
            text=True,
            check=True
        )
    except subprocess.CalledProcessError as e:
        print(f"Error running git log: {e}")
        print("Make sure the repository has a git history with the data file")
        return None
    
    commits = {}
    for line in result.stdout.strip().split('\n'):
        if line:
            parts = line.split('|')
            if len(parts) == 2:
                commit_hash, timestamp = parts
                commits[commit_hash] = int(timestamp)
    
    if not commits:
        print("No commits found for the data file!")
        return None
    
    print(f"Found {len(commits)} commits")
    
    # Get all historical versions of the data
    features = {}  # id -> {properties, commits}
    
    # Track when each outage appeared/disappeared
    outage_changes = defaultdict(list)  # id -> [(commit_hash, data, action)]
    
    for commit_hash in commits:
        try:
            # Get file content at this commit
            result = subprocess.run(
                ["git", "show", f"{commit_hash}:{data_path}"],
                capture_output=True,
                text=True,
                check=True
            )
            
            try:
                data = json.loads(result.stdout)
                if not isinstance(data, list):
                    data = [data]
            except json.JSONDecodeError:
                continue
            
            for outage in data:
                province = outage.get('provinceEn', 'Unknown')
                village = outage.get('villageEn', 'Unknown')
                area = outage.get('areaEn') or ''
                if area in ('-', ''):
                    # Fall back to section, then to a generic label
                    area = outage.get('sectionEn') or ''
                    if area in ('-', ''):
                        area = 'General'
                category = outage.get('category', 'Fault')
                
                unique_id = compute_unique_id(
                    province, village, area, category, 
                    commits[commit_hash]
                )
                
                start_ts = parse_outage_datetime(outage.get('startingDateTimeRaw'))
                
                outage_changes[(unique_id, province, village, area, category)].append(
                    (commit_hash, start_ts, commits[commit_hash])
                )
                
        except subprocess.CalledProcessError:
            continue
    
    # Build features from changes
    features = []
    for (unique_id, province, village, area, category), changes in outage_changes.items():
        if not changes:
            continue
        
        # Sort by commit timestamp
        changes.sort(key=lambda x: commits.get(x[0], 0))
        
        # Get start_ts from first change
        start_ts = changes[0][1] or commits.get(changes[0][0])
        
        # Get end_ts from last commit
        end_ts = commits.get(changes[-1][0])
        
        coordinates = get_coordinates(province, village, area, locations)
        
        feature = {
            "type": "Feature",
            "geometry": {
                "type": "Point",
                "coordinates": coordinates
            },
            "properties": {
                "id": unique_id,
                "district": province,
                "area": area.strip() if area else "General",
                "village": village,
                "type": category,
                "start_ts": start_ts,
                "end_ts": end_ts
            }
        }
        features.append(feature)
    
    # Sort features by start_ts
    features.sort(key=lambda f: f["properties"]["start_ts"] or 0)
    
    return {"type": "FeatureCollection", "features": features}


def main():
    """Main export function."""
    project_root = Path(__file__).parent.parent
    
    # Path to the data file in git
    data_path = "outages.json"
    output_path = project_root / "docs" / "timeline.geojson"
    
    print("Loading coordinate data...")
    locations = load_locations()
    
    print(f"Exporting git history from {data_path} to GeoJSON...")
    geojson = export_to_geojson(data_path, locations)
    
    if not geojson or not geojson.get("features"):
        print("No features to export!")
        print("Make sure:")
        print("  1. The repository has commits with outages.json")
        print("  2. outages.json contains a JSON array")
        return 1
    
    # Write output
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(geojson, f, indent=2, ensure_ascii=False)
    
    print(f"✓ Exported {len(geojson['features'])} features to {output_path}")
    
    if geojson["features"]:
        start_ts = min(
            f["properties"]["start_ts"] 
            for f in geojson["features"] if f["properties"]["start_ts"]
        )
        end_ts = max(
            f["properties"]["end_ts"] 
            for f in geojson["features"] if f["properties"]["end_ts"]
        )
        print(f"  Timeline: {format_datetime(start_ts)} to {format_datetime(end_ts)}")
        
        by_type = defaultdict(int)
        for f in geojson["features"]:
            by_type[f["properties"]["type"]] += 1
        for type_name, count in by_type.items():
            print(f"  {type_name}: {count}")
    
    return 0


if __name__ == "__main__":
    exit(main())
