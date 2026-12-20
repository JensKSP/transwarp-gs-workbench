"""Unit coverage for the TWGS MCP Streamable HTTP transport.

The HTTP handler is driven directly with in-memory ``rfile``/``wfile`` buffers so
no socket is opened and nothing binds a port. ``run_mcp_http`` is covered with a
mocked server whose ``serve_forever`` raises ``KeyboardInterrupt``.
"""

from __future__ import annotations

import io
import json
import unittest
from http import HTTPStatus
from unittest import mock

from tools import twgs_mcp_server as mcp


class _FakeClient:
    base_url = "http://127.0.0.1:0"


def _make_handler(path: str = "/mcp", body: bytes = b"", headers: dict | None = None):
    handler = mcp.McpHttpHandler.__new__(mcp.McpHttpHandler)
    handler.path = path
    handler.headers = headers or {}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.client = _FakeClient()
    handler.allowed_origins = {"https://allowed.example"}
    handler.endpoint_path = "/mcp"
    handler.send_response = mock.Mock(name="send_response")
    handler.send_header = mock.Mock(name="send_header")
    handler.end_headers = mock.Mock(name="end_headers")
    return handler


def _written_json(handler):
    return json.loads(handler.wfile.getvalue().decode("utf-8"))


class OriginAllowedTest(unittest.TestCase):
    def test_origin_rules(self) -> None:
        self.assertTrue(_make_handler(headers={}).origin_allowed())
        self.assertTrue(
            _make_handler(headers={"Origin": "https://allowed.example"}).origin_allowed()
        )
        self.assertTrue(
            _make_handler(headers={"Origin": "http://localhost:1234"}).origin_allowed()
        )
        self.assertFalse(
            _make_handler(headers={"Origin": "https://evil.example"}).origin_allowed()
        )


class DoGetTest(unittest.TestCase):
    def test_wrong_path_returns_not_found(self) -> None:
        handler = _make_handler(path="/other")
        handler.do_GET()
        handler.send_response.assert_called_with(HTTPStatus.NOT_FOUND)
        self.assertEqual(_written_json(handler), {"error": "not found"})

    def test_correct_path_returns_method_not_allowed(self) -> None:
        handler = _make_handler(path="/mcp")
        handler.do_GET()
        handler.send_response.assert_called_with(HTTPStatus.METHOD_NOT_ALLOWED)
        handler.send_header.assert_any_call("Allow", "POST")


class DoPostTest(unittest.TestCase):
    def _post(self, body: bytes, headers: dict | None = None, path: str = "/mcp"):
        merged = {"Content-Length": str(len(body))}
        merged.update(headers or {})
        handler = _make_handler(path=path, body=body, headers=merged)
        handler.do_POST()
        return handler

    def test_wrong_path(self) -> None:
        handler = self._post(b"{}", path="/nope")
        handler.send_response.assert_called_with(HTTPStatus.NOT_FOUND)

    def test_origin_forbidden(self) -> None:
        handler = self._post(b"{}", headers={"Origin": "https://evil.example"})
        handler.send_response.assert_called_with(HTTPStatus.FORBIDDEN)

    def test_invalid_content_length(self) -> None:
        handler = _make_handler(body=b"{}", headers={"Content-Length": "abc"})
        handler.do_POST()
        handler.send_response.assert_called_with(HTTPStatus.BAD_REQUEST)
        self.assertIn("Invalid Content-Length", json.dumps(_written_json(handler)))

    def test_body_too_large(self) -> None:
        handler = _make_handler(
            body=b"{}", headers={"Content-Length": str(mcp.MAX_MCP_BODY_BYTES + 1)}
        )
        handler.do_POST()
        handler.send_response.assert_called_with(HTTPStatus.REQUEST_ENTITY_TOO_LARGE)

    def test_parse_error(self) -> None:
        handler = self._post(b"not-json")
        handler.send_response.assert_called_with(HTTPStatus.BAD_REQUEST)
        self.assertIn("Parse error", json.dumps(_written_json(handler)))

    def test_non_dict_message(self) -> None:
        handler = self._post(b"[1, 2]")
        handler.send_response.assert_called_with(HTTPStatus.BAD_REQUEST)
        self.assertIn("Invalid request", json.dumps(_written_json(handler)))

    def test_notification_returns_accepted(self) -> None:
        body = json.dumps(
            {"jsonrpc": "2.0", "method": "notifications/initialized"}
        ).encode("utf-8")
        handler = self._post(body)
        handler.send_response.assert_called_with(HTTPStatus.ACCEPTED)

    def test_request_returns_json_response(self) -> None:
        body = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "tools/list"}).encode("utf-8")
        handler = self._post(body)
        handler.send_response.assert_called_with(HTTPStatus.OK)
        payload = _written_json(handler)
        self.assertEqual(payload["id"], 7)
        self.assertIn("tools", payload["result"])


class RunMcpHttpTest(unittest.TestCase):
    def test_serve_forever_keyboard_interrupt_returns_130(self) -> None:
        server = mock.Mock()
        server.serve_forever.side_effect = KeyboardInterrupt
        with mock.patch.object(mcp, "ThreadingHTTPServer", return_value=server) as factory, \
            mock.patch("sys.stderr", new_callable=io.StringIO):
            result = mcp.run_mcp_http(
                _FakeClient(), "127.0.0.1", 0, "/mcp", {"https://allowed.example"}, quiet=True
            )
        self.assertEqual(result, 130)
        factory.assert_called_once()
        server.server_close.assert_called_once()

    def test_log_message_respects_quiet_flag(self) -> None:
        handler = _make_handler()
        handler.server = type("S", (), {"quiet": True})()
        # Quiet server suppresses logging; this should be a no-op, not an error.
        handler.log_message("%s", "ignored")


class MainServeHttpDispatchTest(unittest.TestCase):
    def test_main_dispatches_serve_http(self) -> None:
        with mock.patch.object(mcp, "run_mcp_http", return_value=0) as serve:
            self.assertEqual(mcp.main(["serve-http", "--host", "127.0.0.1", "--port", "0"]), 0)
            serve.assert_called_once()

    def test_main_dispatches_call(self) -> None:
        with mock.patch.object(mcp, "call_tool", return_value={"ok": True}), \
            mock.patch("sys.stdout", new_callable=io.StringIO) as stdout:
            self.assertEqual(mcp.main(["call", "get_api_help", "--args", "{}"]), 0)
        self.assertIn("ok", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
