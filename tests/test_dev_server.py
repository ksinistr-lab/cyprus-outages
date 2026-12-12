from __future__ import annotations

import functools
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from dev_server import RangeHTTPRequestHandler  # noqa: E402


class _SilentHandler(RangeHTTPRequestHandler):
    def log_message(self, fmt, *args):  # suppress test output noise
        pass


class TestRangeDevServer(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmpdir.name)
        self.payload = bytes(range(100))  # 100 bytes
        (self.root / "sample.bin").write_bytes(self.payload)
        (self.root / "empty.bin").write_bytes(b"")
        (self.root / "index.html").write_text("<h1>Hello Cyprus</h1>", encoding="utf-8")

        handler = functools.partial(_SilentHandler, directory=str(self.root))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.tmpdir.cleanup()

    def _get(self, path: str, headers: dict[str, str] | None = None):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", headers=headers or {}
        )
        return urllib.request.urlopen(req)

    def test_full_200_and_directory_index(self):
        with self._get("/sample.bin") as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Accept-Ranges"), "bytes")
            self.assertEqual(resp.headers.get("Content-Length"), "100")
            self.assertEqual(resp.read(), self.payload)

        with self._get("/") as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn(b"Hello Cyprus", resp.read())

    def test_206_normal_clamped_and_suffix_ranges(self):
        with self._get("/sample.bin", {"Range": "bytes=10-24"}) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers.get("Content-Range"), "bytes 10-24/100")
            self.assertEqual(resp.headers.get("Content-Length"), "15")
            self.assertEqual(resp.read(), self.payload[10:25])

        # Clamped range beyond EOF (e.g. pmtiles.js initial 16 KB read on small file)
        with self._get("/sample.bin", {"Range": "bytes=0-16383"}) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers.get("Content-Range"), "bytes 0-99/100")
            self.assertEqual(resp.headers.get("Content-Length"), "100")
            self.assertEqual(resp.read(), self.payload)

        # Suffix range
        with self._get("/sample.bin", {"Range": "bytes=-10"}) as resp:
            self.assertEqual(resp.status, 206)
            self.assertEqual(resp.headers.get("Content-Range"), "bytes 90-99/100")
            self.assertEqual(resp.headers.get("Content-Length"), "10")
            self.assertEqual(resp.read(), self.payload[-10:])

    def test_416_on_invalid_or_unsatisfiable_ranges(self):
        bad_ranges = [
            ("sample.bin", "items=0-5"),
            ("sample.bin", "bytes=100"),
            ("sample.bin", "bytes=-"),
            ("sample.bin", "bytes=-0"),
            ("sample.bin", "bytes=50-10"),
            ("sample.bin", "bytes=100-120"),
            ("sample.bin", "bytes=abc-def"),
            ("empty.bin", "bytes=0-10"),
        ]
        for filename, range_val in bad_ranges:
            with self.subTest(filename=filename, range=range_val):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._get(f"/{filename}", {"Range": range_val})
                self.assertEqual(ctx.exception.code, 416)
                ctx.exception.close()


if __name__ == "__main__":
    unittest.main()
