#!/usr/bin/env python3
"""
Range-request-capable static file server for local development.

Python's built-in ``http.server`` ignores Range headers and always answers
with 200 + the full file. pmtiles.js (v3) requires proper HTTP Byte Serving
(206 Partial Content) to stream PMTiles archives, so it throws
"Check that your storage backend supports HTTP Byte Serving" against the
stock server.

Usage:
    python3 scripts/dev_server.py --directory docs --port 8000

Then open http://127.0.0.1:8000/ in the browser.

Standard library only. Python 3.11+.
"""

from __future__ import annotations

import argparse
import functools
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class RangeHTTPRequestHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler with HTTP Range (Byte Serving) support."""

    def _send_416(self, fs_size: int, message: str) -> None:
        self.send_response(416, message)
        self.send_header("Content-Range", f"bytes */{fs_size}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def send_head(self):  # noqa: N802 (http.server API)
        self._range_length = None
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            # Let the base class handle directory listings / index.html.
            return super().send_head()

        try:
            f = open(path, "rb")
        except OSError:
            self.send_error(404, "File not found")
            return None

        try:
            fs_size = os.fstat(f.fileno()).st_size

            range_header = self.headers.get("Range")
            if range_header:
                if not range_header.startswith("bytes="):
                    f.close()
                    self._send_416(fs_size, "Unsupported range unit")
                    return None

                range_spec = range_header[len("bytes="):].split(",")[0].strip()
                if "-" not in range_spec:
                    f.close()
                    self._send_416(fs_size, "Malformed range")
                    return None

                if fs_size == 0:
                    f.close()
                    self._send_416(0, "Requested range not satisfiable")
                    return None

                start_str, _, end_str = range_spec.partition("-")
                start_str = start_str.strip()
                end_str = end_str.strip()
                if not start_str and not end_str:
                    f.close()
                    self._send_416(fs_size, "Malformed range")
                    return None

                try:
                    if start_str == "":
                        suffix = int(end_str)
                        if suffix <= 0:
                            f.close()
                            self._send_416(fs_size, "Requested range not satisfiable")
                            return None
                        start = max(0, fs_size - suffix)
                        end = fs_size - 1
                    else:
                        start = int(start_str)
                        end = int(end_str) if end_str else fs_size - 1
                        if start < 0 or end < 0:
                            f.close()
                            self._send_416(fs_size, "Malformed range")
                            return None
                except ValueError:
                    f.close()
                    self._send_416(fs_size, "Malformed range")
                    return None

                end = min(end, fs_size - 1)
                if start >= fs_size or start > end:
                    f.close()
                    self._send_416(fs_size, "Requested range not satisfiable")
                    return None

                length = end - start + 1
                f.seek(start)

                self.send_response(206, "Partial Content")
                self.send_header("Content-Type", self.guess_type(path))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{fs_size}")
                self.send_header("Content-Length", str(length))
                self.end_headers()
                # Stream only the requested range.
                self._range_length = length
            else:
                self.send_response(200, "OK")
                self.send_header("Content-Type", self.guess_type(path))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(fs_size))
                self.end_headers()
                self._range_length = fs_size

            return f
        except Exception:
            f.close()
            raise

    def copyfile(self, source, outputfile):  # noqa: N802
        """Copy at most the ranged number of bytes to the output file."""
        limit = getattr(self, "_range_length", None)
        if limit is None:
            return super().copyfile(source, outputfile)
        remaining = limit
        chunk = 1024 * 1024
        while remaining > 0:
            data = source.read(min(chunk, remaining))
            if not data:
                break
            outputfile.write(data)
            remaining -= len(data)

    def log_message(self, fmt, *args):  # keep output compact
        print("%s - %s" % (self.address_string(), fmt % args))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default="docs", help="Directory to serve")
    parser.add_argument("--port", type=int, default=8000, help="Port to bind")
    parser.add_argument("--bind", default="127.0.0.1", help="Address to bind")
    args = parser.parse_args()

    serve_dir = os.path.abspath(args.directory)
    handler = functools.partial(RangeHTTPRequestHandler, directory=serve_dir)
    server = ThreadingHTTPServer((args.bind, args.port), handler)
    print(f"Serving {args.directory!r} at http://{args.bind}:{args.port}/ (Range enabled)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
