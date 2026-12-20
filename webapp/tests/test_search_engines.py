"""Search engines must not list the site or the links to other websites."""

from __future__ import annotations

import json
import re
import threading
import unittest
from http.client import HTTPConnection, HTTPResponse

from webapp import app

LINK_PATHS = (
    "/",
    "/api/v1",
    "/api/v1/components/U20",
    "/assets/THIRD_PARTY_NOTICES.md",
    "/assets/reference/gal/set2/able/Index.md",
    "/assets/reference/gal/set2/jed/Index.md",
    "/assets/reference/manuals/Index.md",
    "/assets/reference/rom/Index.md",
)
MCP_REQUEST = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})


class SearchEngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.WorkbenchHandler)
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def fetch(
        self, path: str, method: str = "GET", body: str | None = None
    ) -> tuple[HTTPResponse, str]:
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=20)
        try:
            headers = {"Content-Type": "application/json"} if body else {}
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response, response.read().decode("utf-8")
        finally:
            connection.close()

    def assert_hidden(self, response: HTTPResponse) -> None:
        rules = (response.getheader("X-Robots-Tag") or "").replace(" ", "").split(",")
        self.assertIn("noindex", rules)
        self.assertIn("nofollow", rules)

    def test_no_crawler_may_read_the_site(self) -> None:
        _, text = self.fetch("/robots.txt")
        self.assertEqual(text.split("\n"), ["User-agent: *", "Disallow: /", ""])

    def test_responses_with_links_are_not_listed_or_followed(self) -> None:
        for path in LINK_PATHS:
            with self.subTest(path=path):
                response, _ = self.fetch(path)
                self.assertEqual(response.status, 200)
                self.assert_hidden(response)
        response, _ = self.fetch("/mcp", "POST", MCP_REQUEST)
        self.assertEqual(response.status, 200)
        self.assert_hidden(response)
        response, _ = self.fetch("/no-such-page")
        self.assertEqual(response.status, 404)
        self.assert_hidden(response)

    def test_page_links_do_not_tell_other_sites_the_address(self) -> None:
        _, html = self.fetch("/")
        for name in ("robots", "googlebot", "bingbot"):
            self.assertRegex(html, rf'<meta name="{name}" content="noindex,nofollow,')
        links = [tag for tag in re.findall(r"<a\b[^>]*>", html) if 'target="_blank"' in tag]
        self.assertGreater(len(links), 20)
        self.assertEqual([tag for tag in links if "noreferrer" not in tag], [])
        outside = re.findall(r'<a\b[^>]*href="https?://[^>]*>', html)
        self.assertEqual([tag for tag in outside if "noreferrer" not in tag], [])


if __name__ == "__main__":
    unittest.main()
