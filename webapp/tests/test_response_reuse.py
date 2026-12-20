"""Compression and browser caching of successful responses."""

from __future__ import annotations

import gzip
import io
import json
import threading
import unittest
from http.client import HTTPConnection
from unittest import mock

from webapp import app

SCHEMATIC_TEXT = "/assets/schematic/TWGS_schematic.runtime.text.svg"


class Response:
    def __init__(self, path: str, headers: dict[str, str] | None = None, method: str = "GET"):
        handler = mock.Mock(spec=app.WorkbenchHandler)
        handler.server = mock.Mock(startup_responses=None)
        handler.request_timing_path.return_value = ""
        handler.db_path = app.DEFAULT_DB
        handler.path = path
        handler.headers = headers or {}
        handler.wfile = io.BytesIO()
        getattr(app.WorkbenchHandler, f"do_{method}")(handler)
        self.status = int(handler.send_response.call_args.args[0])
        self.headers = dict(call.args for call in handler.send_header.call_args_list)
        self.body = handler.wfile.getvalue()


class ResponseReuseTest(unittest.TestCase):
    def test_text_is_compressed_only_for_browsers_that_ask(self) -> None:
        for path in ("/", "/api/component-pins", SCHEMATIC_TEXT):
            with self.subTest(path=path):
                plain = Response(path)
                packed = Response(path, {"Accept-Encoding": "gzip, deflate"})
                self.assertEqual((plain.status, packed.status), (200, 200))
                self.assertNotIn("Content-Encoding", plain.headers)
                self.assertEqual(packed.headers["Content-Encoding"], "gzip")
                self.assertEqual(gzip.decompress(packed.body), plain.body)
                self.assertLess(len(packed.body) * 4, len(plain.body))
                for response in (plain, packed):
                    self.assertEqual(response.headers["Content-Length"], str(len(response.body)))
                    self.assertEqual(response.headers["Vary"], "Accept-Encoding")
                    self.assertIn("noindex", response.headers["X-Robots-Tag"])
                self.assertEqual(plain.headers["ETag"], packed.headers["ETag"])

    def test_refused_gzip_is_respected(self) -> None:
        for header, expected in (
            ("gzip;q=0", False),
            ("gzip; q=0.0, br", False),
            ("br", False),
            ("", False),
            ("br, GZIP;q=0.5", True),
            ("*", True),
        ):
            with self.subTest(header=header):
                handler = mock.Mock(headers={"Accept-Encoding": header})
                self.assertEqual(app.accepts_gzip(handler), expected)

    def test_photos_are_sent_as_they_are(self) -> None:
        photo = Response("/assets/photos/cache_board.png", {"Accept-Encoding": "gzip"})
        self.assertNotIn("Content-Encoding", photo.headers)
        self.assertTrue(photo.body.startswith(b"\x89PNG"))

    def test_browser_keeps_its_copy_until_the_content_changes(self) -> None:
        for path in ("/", "/api/component-pins", SCHEMATIC_TEXT, "/assets/photos/cache_board.png"):
            with self.subTest(path=path):
                first = Response(path)
                self.assertEqual(first.headers["Cache-Control"], "no-cache")
                etag = first.headers["ETag"]
                for known in (etag, etag.removeprefix("W/"), f'"older", {etag}'):
                    again = Response(path, {"If-None-Match": known})
                    self.assertEqual((again.status, again.body), (304, b""))
                    self.assertEqual(again.headers["ETag"], etag)
                    self.assertNotIn("Content-Type", again.headers)
                changed = Response(path, {"If-None-Match": '"older"'})
                self.assertEqual((changed.status, changed.body), (200, first.body))

    def test_head_describes_the_same_asset(self) -> None:
        get = Response(SCHEMATIC_TEXT)
        head = Response(SCHEMATIC_TEXT, method="HEAD")
        self.assertEqual(head.body, b"")
        for name in ("ETag", "Content-Length", "Content-Type", "Cache-Control"):
            self.assertEqual(head.headers[name], get.headers[name])

    def test_connection_survives_everything_but_a_post(self) -> None:
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.WorkbenchHandler)
        server.quiet = True  # type: ignore[attr-defined]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        try:
            connection.connect()
            first_socket = connection.sock
            page = "/assets/css/photo-markers.css"
            etag = None
            for method, path, expected in (
                ("GET", page, 200),
                ("GET", page, 304),
                ("HEAD", page, 200),
                ("GET", "/assets/no-such-file.js", 404),
                ("OPTIONS", page, 204),
            ):
                headers = {"If-None-Match": etag} if expected == 304 else {}
                connection.request(method, path, headers=headers)
                response = connection.getresponse()
                response.read()
                self.assertEqual((response.version, response.status), (11, expected))
                self.assertIs(connection.sock, first_socket)
                etag = response.getheader("ETag") or etag
            # The server refuses this without reading the body.
            connection.request("POST", "/api/components", body="GET / HTTP/1.1\r\n\r\n")
            response = connection.getresponse()
            self.assertEqual((response.status, response.getheader("Connection")), (405, "close"))
        finally:
            connection.close()
            server.shutdown()
            server.server_close()
            thread.join()

    def test_errors_are_never_kept(self) -> None:
        missing = Response("/assets/no-such-file.js", {"Accept-Encoding": "gzip"})
        self.assertEqual(missing.status, 404)
        self.assertIn("no-store", missing.headers["Cache-Control"])
        self.assertNotIn("ETag", missing.headers)
        self.assertEqual(json.loads(missing.body)["error"], "not found")


if __name__ == "__main__":
    unittest.main()
