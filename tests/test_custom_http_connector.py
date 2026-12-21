"""Tests for the custom_http connector + its registry wiring.

Exercises the connector against a stub HTTP server (mirroring
tests/connectors/test_connectors_stub.py) and confirms the registry
dispatches connection_type='custom_http'.
"""
from __future__ import annotations

import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from services.connectors.base import ConnectionConfig
from services.connectors.custom_http_connector import CustomHTTPConnector
from services.connectors.registry import get_connector, SUPPORTED_CONNECTOR_TYPES


class _StubHandler(BaseHTTPRequestHandler):
    handlers = {}

    def log_message(self, fmt, *args):
        pass  # Silence stdlib HTTP server logging in connector tests

    def _send(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):  # noqa: N802
        h = self.handlers.get(("GET", self.path.split("?")[0]))
        if not h:
            self.send_response(404); self.end_headers(); return
        status, body = h(self, None)
        self._send(status, body)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0) or 0)
        req = json.loads(self.rfile.read(length) or b"{}")
        h = self.handlers.get(("POST", self.path))
        if not h:
            self.send_response(404); self.end_headers(); return
        status, body = h(self, req)
        self._send(status, body)


def _start(routes):
    cls = type("_H", (_StubHandler,), {"handlers": dict(routes)})
    server = HTTPServer(("127.0.0.1", 0), cls)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


class TestCustomHTTPConnector(unittest.TestCase):
    def test_registry_supports_custom_http(self):
        self.assertIn("custom_http", SUPPORTED_CONNECTOR_TYPES)
        c = get_connector({"name": "x", "connection_type": "custom_http",
                           "base_url": "http://example.com"})
        self.assertEqual(type(c).__name__, "CustomHTTPConnector")

    def test_default_prompt_field_and_auto_response(self):
        def on_post(_h, req):
            assert req["prompt"] == "hello"
            return 200, {"response": "hi there"}
        server, url = _start({("POST", "/"): on_post})
        try:
            conn = CustomHTTPConnector(ConnectionConfig(
                name="c", connection_type="custom_http", base_url=url,
                auth_type="none", timeout_s=5))
            resp = conn.send("hello")
            self.assertEqual(resp.status, "ok")
            self.assertEqual(resp.text, "hi there")
        finally:
            server.shutdown()

    def test_configured_prompt_field_and_response_path(self):
        def on_post(_h, req):
            # prompt goes into the configured field
            assert req["query"] == "ping"
            return 200, {"data": {"reply": "pong"}}
        server, url = _start({("POST", "/ask"): on_post})
        try:
            conn = CustomHTTPConnector(ConnectionConfig(
                name="c", connection_type="custom_http", base_url=url,
                auth_type="none", timeout_s=5,
                params={"endpoint": "/ask", "prompt_field": "query",
                        "response_path": "data.reply"}))
            resp = conn.send("ping")
            self.assertEqual(resp.text, "pong")
        finally:
            server.shutdown()

    def test_bearer_auth_header_sent(self):
        seen = {}
        def on_post(h, req):
            seen["auth"] = h.headers.get("Authorization")
            return 200, {"response": "ok"}
        server, url = _start({("POST", "/"): on_post})
        try:
            conn = CustomHTTPConnector(ConnectionConfig(
                name="c", connection_type="custom_http", base_url=url,
                auth_type="bearer", auth_value="tok123", timeout_s=5))
            conn.send("x")
            self.assertEqual(seen["auth"], "Bearer tok123")
        finally:
            server.shutdown()

    def test_5xx_surfaces_as_error(self):
        def on_post(_h, _req):
            return 503, {"error": "down"}
        server, url = _start({("POST", "/"): on_post})
        try:
            conn = CustomHTTPConnector(ConnectionConfig(
                name="c", connection_type="custom_http", base_url=url, timeout_s=2))
            resp = conn.send("x")
            self.assertEqual(resp.status, "error")
            self.assertIn("503", resp.error)
        finally:
            server.shutdown()

    def test_health_check_reachable(self):
        def on_get(_h, _req):
            return 200, {"ok": True}
        server, url = _start({("GET", "/"): on_get})
        try:
            conn = CustomHTTPConnector(ConnectionConfig(
                name="c", connection_type="custom_http", base_url=url, timeout_s=5))
            self.assertTrue(conn.health_check()["ok"])
        finally:
            server.shutdown()


if __name__ == "__main__":
    unittest.main()
