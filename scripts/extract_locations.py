#!/usr/bin/env python3
"""
scripts/extract_locations.py - Extract a Cyprus place-name gazetteer from docs/cyprus.pmtiles.

Reads the Protomaps PMTiles v3 archive (MVT `places` layer at zooms 13 and 12)
and writes data/locations.json with district centers and populated settlements
in Cyprus.

Python 3.11+ standard library only.
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import struct
import sys
import tempfile
import unicodedata
from pathlib import Path

# tzValues[z] = cumulative number of tiles in zooms 0..z-1 (PMTiles v3 Hilbert pyramid)
TZ_VALUES = [
    0, 1, 5, 21, 85, 341, 1365, 5461, 21845, 87381, 349525,
    1398101, 5592405, 22369621, 89478485, 357913941, 1431655765,
    5726623061, 22906492245, 91625968981, 366503875925, 1466015503701,
    5864062014805, 23456248059221, 93824992236885, 375299968947541,
    1501199875790165,
]

DISTRICTS = {
    "Nicosia": [33.3639, 35.1747],
    "Limassol": [33.0333, 34.6853],
    "Larnaca": [33.6236, 34.9236],
    "Paphos": [32.4232, 34.7744],
    "Famagusta": [33.9828, 35.0392],
}

CYPRUS_LON_MIN = 32.20
CYPRUS_LON_MAX = 34.65
CYPRUS_LAT_MIN = 34.55
CYPRUS_LAT_MAX = 35.72

KEEP_KINDS = {
    "city",
    "town",
    "village",
    "suburb",
    "quarter",
    "hamlet",
    "neighbourhood",
}


def decompress_pmtiles(data: bytes, comp_type: int) -> bytes:
    """Decompress PMTiles directory or tile bytes (1=none, 2=gzip)."""
    if comp_type == 1:
        return data
    if comp_type == 2:
        return gzip.decompress(data)
    raise ValueError(f"Unsupported PMTiles compression type: {comp_type}")


def read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    """Read an unsigned protobuf/PMTiles base-128 varint starting at pos."""
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def zigzag(n: int) -> int:
    """Decode MVT ZigZag-encoded signed integer."""
    return (n >> 1) ^ -(n & 1)


def deserialize_index(buffer: bytes) -> list[dict]:
    """Decode a PMTiles v3 directory buffer (4-pass delta varint layout)."""
    pos = 0
    num_entries, pos = read_varint(buffer, pos)
    tile_ids: list[int] = []
    last_id = 0
    for _ in range(num_entries):
        v, pos = read_varint(buffer, pos)
        last_id += v
        tile_ids.append(last_id)
    run_lengths = []
    for _ in range(num_entries):
        v, pos = read_varint(buffer, pos)
        run_lengths.append(v)
    lengths = []
    for _ in range(num_entries):
        v, pos = read_varint(buffer, pos)
        lengths.append(v)
    offsets: list[int] = []
    for i in range(num_entries):
        v, pos = read_varint(buffer, pos)
        if v == 0 and i > 0:
            offsets.append(offsets[i - 1] + lengths[i - 1])
        else:
            offsets.append(v - 1)
    return [
        {
            "tileId": tile_ids[i],
            "runLength": run_lengths[i],
            "length": lengths[i],
            "offset": offsets[i],
        }
        for i in range(num_entries)
    ]


def tile_id_to_zxy(tile_id: int) -> tuple[int, int, int]:
    """Convert PMTiles v3 Hilbert-curve tile ID back into (z, x, y)."""
    z = 0
    while z + 1 < len(TZ_VALUES) and TZ_VALUES[z + 1] <= tile_id:
        z += 1
    d = tile_id - TZ_VALUES[z]
    n = 1 << z
    x = 0
    y = 0
    t = d
    s = 1
    while s < n:
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        if ry == 0:
            if rx == 1:
                x = s - 1 - x
                y = s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        t //= 4
        s *= 2
    return z, x, y


def tile_xy_to_lonlat(
    z: int, tx: int, ty: int, px: int, py: int, extent: int = 4096
) -> tuple[float, float]:
    """Convert MVT tile pixel coordinates to WGS84 (lon, lat)."""
    n = 1 << z
    lon = (tx + px / extent) / n * 360.0 - 180.0
    lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * (ty + py / extent) / n)))
    lat = math.degrees(lat_rad)
    return round(lon, 5), round(lat, 5)


def _decode_mvt_value(chunk: bytes):
    """Decode an MVT Value message."""
    pos = 0
    val = None
    while pos < len(chunk):
        key, pos = read_varint(chunk, pos)
        field, wt = key >> 3, key & 0x07
        if wt == 2:
            ln, pos = read_varint(chunk, pos)
            val = chunk[pos : pos + ln].decode("utf-8", "replace")
            pos += ln
        elif wt == 0:
            raw_v, pos = read_varint(chunk, pos)
            if field == 4:
                val = raw_v
            elif field == 5:
                val = -raw_v if raw_v >= 0 else raw_v
            elif field == 6:
                val = zigzag(raw_v)
            elif field == 7:
                val = bool(raw_v)
            else:
                val = raw_v
        elif wt == 5:
            val = struct.unpack_from("<f", chunk, pos)[0]
            pos += 4
        elif wt == 1:
            val = struct.unpack_from("<d", chunk, pos)[0]
            pos += 8
        else:
            break
    return val


def parse_places_from_mvt(
    mvt: bytes, z: int, tx: int, ty: int
) -> list[tuple[float, float, dict]]:
    """Extract point features from the MVT `places` layer."""
    places: list[tuple[float, float, dict]] = []
    pos = 0
    while pos < len(mvt):
        key, pos = read_varint(mvt, pos)
        field, wt = key >> 3, key & 0x07
        if wt == 2:
            ln, pos = read_varint(mvt, pos)
            end = pos + ln
            if field == 3:  # Layer message
                name = ""
                extent = 4096
                keys: list[str] = []
                vals: list = []
                raw_feats: list[bytes] = []
                p = pos
                while p < end:
                    k, p = read_varint(mvt, p)
                    f2, w2 = k >> 3, k & 0x07
                    if w2 == 2:
                        l2, p = read_varint(mvt, p)
                        chunk = mvt[p : p + l2]
                        p += l2
                        if f2 == 1:
                            name = chunk.decode("utf-8", "replace")
                        elif f2 == 2:
                            raw_feats.append(chunk)
                        elif f2 == 3:
                            keys.append(chunk.decode("utf-8", "replace"))
                        elif f2 == 4:
                            vals.append(_decode_mvt_value(chunk))
                    elif w2 == 0:
                        v, p = read_varint(mvt, p)
                        if f2 == 5:
                            extent = v
                    elif w2 == 5:
                        p += 4
                    elif w2 == 1:
                        p += 8
                    else:
                        break

                if name == "places":
                    for fc in raw_feats:
                        fp = 0
                        tags: list[int] = []
                        geom: list[int] = []
                        gtype = 0
                        while fp < len(fc):
                            fk, fp = read_varint(fc, fp)
                            ff, fw = fk >> 3, fk & 0x07
                            if fw == 2:
                                fl, fp = read_varint(fc, fp)
                                sub = fc[fp : fp + fl]
                                fp += fl
                                sp = 0
                                if ff == 2:
                                    while sp < len(sub):
                                        t, sp = read_varint(sub, sp)
                                        tags.append(t)
                                elif ff == 4:
                                    while sp < len(sub):
                                        g, sp = read_varint(sub, sp)
                                        geom.append(g)
                            elif fw == 0:
                                v, fp = read_varint(fc, fp)
                                if ff == 3:
                                    gtype = v
                            elif fw == 5:
                                fp += 4
                            elif fw == 1:
                                fp += 8
                            else:
                                break

                        if gtype == 1 and len(geom) >= 3:
                            px = zigzag(geom[1])
                            py = zigzag(geom[2])
                            lon, lat = tile_xy_to_lonlat(z, tx, ty, px, py, extent)
                            props = {}
                            for i in range(0, len(tags) - 1, 2):
                                k_idx, v_idx = tags[i], tags[i + 1]
                                if k_idx < len(keys) and v_idx < len(vals):
                                    props[keys[k_idx]] = vals[v_idx]
                            places.append((lon, lat, props))
            pos = end
        elif wt == 0:
            _, pos = read_varint(mvt, pos)
        elif wt == 5:
            pos += 4
        elif wt == 1:
            pos += 8
        else:
            break
    return places


def _norm_dedup(s: str) -> str:
    """Normalize a name for spatial deduplication across adjacent tile buffers."""
    nfd = unicodedata.normalize("NFD", s or "")
    stripped = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    return stripped.lower().replace("ς", "σ").strip()


def extract_places_from_pmtiles(pmtiles_path: Path) -> list[dict]:
    """Extract and deduplicate populated Cyprus places from a PMTiles v3 archive."""
    with open(pmtiles_path, "rb") as fh:
        head = fh.read(127)
        if len(head) < 127 or head[0:7] != b"PMTiles":
            raise ValueError(f"{pmtiles_path} is not a valid PMTiles v3 archive")
        (
            root_off,
            root_len,
            _json_off,
            _json_len,
            leaf_off,
            _leaf_len,
            tile_off,
            _tile_len,
            _n_addr,
            _n_ent,
            _n_cont,
        ) = struct.unpack_from("<11Q", head, 8)
        int_comp = head[97]
        tile_comp = head[98]

        def walk(offset: int, length: int):
            fh.seek(offset)
            raw_dir = decompress_pmtiles(fh.read(length), int_comp)
            for entry in deserialize_index(raw_dir):
                if entry["runLength"] == 0:
                    yield from walk(leaf_off + entry["offset"], entry["length"])
                else:
                    for r in range(entry["runLength"]):
                        yield entry["tileId"] + r, entry["offset"], entry["length"]

        by_zoom: dict[int, list[tuple[int, int, int, int]]] = {13: [], 12: []}
        for tid, toff, tlen in walk(root_off, root_len):
            z, x, y = tile_id_to_zxy(tid)
            if z in by_zoom:
                by_zoom[z].append((x, y, toff, tlen))

        kept: list[dict] = []
        # Index kept coordinates by normalized (en, el) and normalized el for fast O(1) lookup
        by_pair: dict[tuple[str, str], list[tuple[float, float]]] = {}
        by_el: dict[str, list[tuple[float, float]]] = {}

        # Process zoom 13 before zoom 12 so higher-precision coordinates win
        for z in (13, 12):
            for tx, ty, toff, tlen in by_zoom[z]:
                fh.seek(tile_off + toff)
                mvt = decompress_pmtiles(fh.read(tlen), tile_comp)
                for lon, lat, props in parse_places_from_mvt(mvt, z, tx, ty):
                    if not (
                        CYPRUS_LON_MIN <= lon <= CYPRUS_LON_MAX
                        and CYPRUS_LAT_MIN <= lat <= CYPRUS_LAT_MAX
                    ):
                        continue
                    kind = props.get("kind_detail") or props.get("kind") or ""
                    if kind not in KEEP_KINDS:
                        continue

                    en = str(props.get("name:en") or props.get("name") or "").strip()
                    el = str(props.get("name:el") or props.get("name") or "").strip()
                    if not (en or el):
                        continue

                    n_en = _norm_dedup(en)
                    n_el = _norm_dedup(el)

                    duplicate = False
                    for kx, ky in by_pair.get((n_en, n_el), ()):
                        if math.hypot(lon - kx, lat - ky) <= 0.02:
                            duplicate = True
                            break
                    if not duplicate and n_el:
                        for kx, ky in by_el.get(n_el, ()):
                            if math.hypot(lon - kx, lat - ky) <= 0.02:
                                duplicate = True
                                break
                    if duplicate:
                        continue

                    by_pair.setdefault((n_en, n_el), []).append((lon, lat))
                    if n_el:
                        by_el.setdefault(n_el, []).append((lon, lat))

                    kept.append(
                        {
                            "en": en,
                            "el": el,
                            "kind": str(kind),
                            "coords": [lon, lat],
                        }
                    )

    kept.sort(key=lambda p: (p["en"], p["el"], p["coords"][0], p["coords"][1]))
    return kept


def write_locations_json(output_path: Path, places: list[dict]) -> None:
    """Atomically write data/locations.json."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=output_path.parent,
            delete=False,
            prefix=".locations.",
            suffix=".tmp",
        ) as tmp:
            tmp_path = Path(tmp.name)
            tmp.write("{\n")
            tmp.write(
                '  "districts": '
                + json.dumps(DISTRICTS, ensure_ascii=False, indent=2).replace(
                    "\n", "\n  "
                )
                + ",\n"
            )
            tmp.write('  "places": [\n')
            for idx, place in enumerate(places):
                comma = "," if idx + 1 < len(places) else ""
                tmp.write(
                    "    "
                    + json.dumps(place, ensure_ascii=False, separators=(",", ":"))
                    + f"{comma}\n"
                )
            tmp.write("  ]\n}\n")
        os.chmod(tmp_path, 0o644)
        os.replace(tmp_path, output_path)
    except Exception:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def main(argv: list[str] | None = None) -> int:
    repo_root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pmtiles",
        type=Path,
        default=repo_root / "docs" / "cyprus.pmtiles",
        help="Path to Cyprus PMTiles archive",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=repo_root / "data" / "locations.json",
        help="Output path for locations.json",
    )
    args = parser.parse_args(argv)

    places = extract_places_from_pmtiles(args.pmtiles)
    write_locations_json(args.output, places)
    print(f"Extracted {len(places)} Cyprus places to {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
