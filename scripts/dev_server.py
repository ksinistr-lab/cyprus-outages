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

import argparse
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer


class RangeHTTPRequestHandler(SimpleHTTPRequestHandler):
    """SimpleHTTPRequestHandler with HTTP Range (Byte Serving) support."""

    def send_head(self):  # noqa: N802 (http.server API)
        path = self.translate_path(self.path)
        if os.path.isdir(path):
            # Let the base class handle directory listings.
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
                # We only need to support "bytes=START-END" (single range),
                # which is all pmtiles.js sends.
                if not range_header.startswith("bytes="):
                    self.send_error(416, "Unsupported range unit")
                    f.close()
                    return None

                range_spec = range_header[len("bytes="):].split(",")[0].strip()
                start_str, _, end_str = range_spec.partition("-")
                try:
                    start = int(start_str) if start_str else 0
                    end = int(end_str) if end_str else fs_size - 1
                except ValueError:
                    self.send_error(416, "Malformed range")
                    f.close()
                    return None

                if start >= fs_size or start > end:
                    self.send_response(416, "Requested range not satisfiable")
                    self.send_header("Content-Range", f"bytes */{fs_size}")
                    self.end_headers()
                    f.close()
                    return None

                length = end - start + 1
                f.seek(start)

                self.send_response(206, "Partial Content")
                self.send_header(
                    "Content-Type",
                    self.guess_type(path),
                )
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

    os.chdir(os.path.abspath(args.directory))
    server = ThreadingHTTPServer((args.bind, args.port), RangeHTTPRequestHandler)
    print(f"Serving {args.directory!r} at http://{args.bind}:{args.port}/ (Range enabled)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
        server.server_close()


if __name__ == "__main__":
    main()
