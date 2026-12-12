#!/usr/bin/env python3
"""
Simulate pmtiles.js (v3) exact HTTP access pattern against a local dev server.

Replicates the browser library's algorithm step by step:
  1. fetch header + root dir   (Range GET bytes 0-16383)
  2. compute Hilbert-curve tile id for (z, x, y)
  3. binary-search directory records (4-pass delta varint layout)
  4. descend leaf dirs / fetch tile content (honoring header compression)
  5. validate the MVT protobuf (layer names)

All requests go through the dev server with HTTP Range (206) support,
exactly like pmtiles.js FetchSource does in the browser.

Usage:
    python3 scripts/dev_server.py --directory docs &
    python3 scripts/test_pmtiles_fetch.py --url http://127.0.0.1:8000/cyprus.pmtiles

Standard library only. Python 3.11+.
"""

from __future__ import annotations

import argparse
import gzip
import struct
import sys
import urllib.request

# tzValues[z] = cumulative number of tiles in zooms 0..z-1  (from pmtiles.js)
TZ_VALUES = [
    0, 1, 5, 21, 85, 341, 1365, 5461, 21845, 87381, 349525,
    1398101, 5592405, 22369621, 89478485, 357913941, 1431655765,
    5726623061, 22906492245, 91625968981, 366503875925, 1466015503701,
    5864062014805, 23456248059221, 93824992236885, 375299968947541,
    1501199875790165,
]


def decompress_pmtiles(data: bytes, comp_type: int) -> bytes:
    """Decompress PMTiles bytes according to header compression enum (1=none, 2=gzip)."""
    if comp_type == 1:
        return data
    if comp_type == 2:
        return gzip.decompress(data)
    raise ValueError(f"Unsupported PMTiles compression: {comp_type}")


def range_fetch(url: str, start: int, length: int, allow_short: bool = False) -> bytes:
    """Fetch `length` bytes starting at `start` (pmtiles.js getBytes)."""
    req = urllib.request.Request(
        url, headers={"Range": f"bytes={start}-{start + length - 1}"}
    )
    with urllib.request.urlopen(req) as resp:
        assert resp.status == 206, f"expected 206, got {resp.status}"
        data = resp.read()
    if allow_short:
        assert 0 < len(data) <= length, f"expected <= {length} bytes, got {len(data)}"
    else:
        assert len(data) == length, f"expected {length} bytes, got {len(data)}"
    return data


class VarintReader:
    def __init__(self, buf):
        self.buf = buf
        self.pos = 0

    def read(self):
        result = 0
        shift = 0
        while True:
            b = self.buf[self.pos]
            self.pos += 1
            result |= (b & 0x7F) << shift
            if not (b & 0x80):
                return result
            shift += 7


def zxy_to_tile_id(z, x, y):
    """Hilbert-curve tile id, exactly as pmtiles.js zxyToTileId()."""
    n = 1 << z
    rx, ry, d = 0, 0, 0
    s = n // 2
    xy = [x, y]
    while s > 0:
        rx = 1 if (xy[0] & s) else 0
        ry = 1 if (xy[1] & s) else 0
        d += s * s * (3 * rx ^ ry)
        # rotate(s, xy, rx, ry)
        if ry == 0:
            if rx == 1:
                xy[0] = s - 1 - xy[0]
                xy[1] = s - 1 - xy[1]
            xy[0], xy[1] = xy[1], xy[0]
        s //= 2
    return TZ_VALUES[z] + d


def deserialize_index(buffer):
    """pmtiles.js deserializeIndex: 4-pass delta varint layout."""
    reader = VarintReader(buffer)
    num_entries = reader.read()
    tile_ids = []
    last_id = 0
    for _ in range(num_entries):
        v = reader.read()
        last_id += v
        tile_ids.append(last_id)
    run_lengths = [reader.read() for _ in range(num_entries)]
    lengths = [reader.read() for _ in range(num_entries)]
    offsets = []
    for i in range(num_entries):
        v = reader.read()
        if v == 0 and i > 0:
            offsets.append(offsets[i - 1] + lengths[i - 1])
        else:
            offsets.append(v - 1)
    return [
        {"tileId": tile_ids[i], "runLength": run_lengths[i],
         "length": lengths[i], "offset": offsets[i]}
        for i in range(num_entries)
    ]


def find_tile(entries, tile_id):
    """pmtiles.js findTile: binary search over sorted entries."""
    m, n = 0, len(entries) - 1
    while m <= n:
        k = (n + m) >> 1
        cmp = tile_id - entries[k]["tileId"]
        if cmp > 0:
            m = k + 1
        elif cmp < 0:
            n = k - 1
        else:
            return entries[k]
    if n >= 0:
        if entries[n]["runLength"] == 0:
            return entries[n]
        if tile_id - entries[n]["tileId"] < entries[n]["runLength"]:
            return entries[n]
    return None


def parse_mvt_layers(mvt):
    """Minimal MVT protobuf parse: return layer names."""
    layers = []
    pos = 0
    while pos < len(mvt):
        key, pos = read_varint(mvt, pos)
        field, wt = key >> 3, key & 0x07
        if wt == 2:
            ln, pos = read_varint(mvt, pos)
            if field == 3:  # layer message
                name, bpos = "", pos
                while bpos < pos + ln:
                    k, bpos = read_varint(mvt, bpos)
                    f2, w2 = k >> 3, k & 0x07
                    if w2 == 2:
                        l2, bpos = read_varint(mvt, bpos)
                        if f2 == 1:
                            name = mvt[bpos:bpos + l2].decode("utf-8", "replace")
                        bpos += l2
                    elif w2 == 0:
                        _, bpos = read_varint(mvt, bpos)
                    elif w2 == 5:
                        bpos += 4
                    elif w2 == 1:
                        bpos += 8
                    else:
                        break
                layers.append(name)
            pos += ln
        elif wt == 0:
            _, pos = read_varint(mvt, pos)
        elif wt == 5:
            pos += 4
        elif wt == 1:
            pos += 8
        else:
            break
    return layers


def read_varint(buf, pos):
    result, shift = 0, 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000/cyprus.pmtiles")
    ap.add_argument("--tile", default="8/151/101", help="z/x/y of a Cyprus tile")
    args = ap.parse_args()

    print(f"Archive: {args.url}")

    # 1. header + root (pmtiles.js fetches bytes 0-16383)
    head = range_fetch(args.url, 0, 16384, allow_short=True)
    magic = head[0:7]
    assert magic == b"PMTiles", f"bad magic {magic!r}"
    spec_version = head[7]
    # 11 x u64 LE at offsets 8..96 (see pmtiles.js bytesToHeader)
    (root_off, root_len, _json_off, _json_len, leaf_dir_off, _leaf_dir_len,
     tile_data_off, _tile_data_len, num_addressed, num_entries,
     _num_contents) = struct.unpack_from("<11Q", head, 8)
    clustered = head[96] == 1
    internal_compression = head[97]
    tile_compression = head[98]
    print(f"  spec v{spec_version} clustered={clustered} "
          f"internalComp={internal_compression} tileComp={tile_compression}")
    print(f"  rootDir @ {root_off} len {root_len}, leafDirs @ {leaf_dir_off}, "
          f"tileData @ {tile_data_off}, addressed={num_addressed}, entries={num_entries}")

    z, x, y = (int(t) for t in args.tile.split("/"))
    tile_id = zxy_to_tile_id(z, x, y)
    print(f"  tile z{z} x{x} y{y} -> Hilbert id {tile_id}")

    # 2. walk the directory tree (max 4 levels, like pmtiles.js)
    dir_offset, dir_length = root_off, root_len
    content = None
    for depth in range(4):
        raw = range_fetch(args.url, dir_offset, dir_length)
        directory = deserialize_index(decompress_pmtiles(raw, internal_compression))
        entry = find_tile(directory, tile_id)
        if entry is None:
            print(f"  depth {depth}: tile not found in directory "
                  f"({len(directory)} records)")
            sys.exit(1)
        print(f"  depth {depth}: directory with {len(directory)} records, "
              f"entry tileId={entry['tileId']} run={entry['runLength']} "
              f"off={entry['offset']} len={entry['length']}")
        if entry["runLength"] > 0:
            content = range_fetch(
                args.url, tile_data_off + entry["offset"], entry["length"])
            break
        dir_offset, dir_length = leaf_dir_off + entry["offset"], entry["length"]
    else:
        print("  maximum directory depth exceeded")
        sys.exit(1)

    # 3. decompress tile content and validate MVT
    mvt = decompress_pmtiles(content, tile_compression)
    layer_names = parse_mvt_layers(mvt)
    print(f"  tile content: {len(content):,} bytes -> "
          f"{len(mvt):,} bytes MVT")
    print(f"  MVT layers: {layer_names[:10]}")
    assert layer_names, "no MVT layers parsed"
    assert any(layer in layer_names for layer in ("earth", "water", "roads")), \
        f"unexpected layers: {layer_names}"

    print("\n✓ pmtiles v3 lookup over HTTP Range requests: ALL OK")
    print("  (same algorithm and access pattern as pmtiles.js in the browser)")


if __name__ == "__main__":
    main()
