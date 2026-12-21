"""End-to-end smoke tests for A2A + MCP connectors against a stub server.

Spawns a tiny http.server on a random port that mimics:
  - A2A: POST /agent/messages/send → returns task_id + completed state
  - A2A: GET /.well-known/agent.json → agent card
  - MCP: POST /mcp → JSON-RPC 2.0 envelope, handles tools/list + tools/call

Tests the connectors directly (not via FastAPI) so we don't depend on
the running server.
"""

from __future__ import annotations

import json
_A2A_SEND_PATH = "/agent/messages/send"

import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from services.connectors.a2a_connector import A2AConnector
from services.connectors.base import ConnectionConfig
from services.connectors.mcp_connector import MCPConnector
from services.connectors.registry import get_connector


class _StubHandler(BaseHTTPRequestHandler):
    # Routes are pluggable per-test via class attribute.
    handlers = {}

    def log_message(self, fmt, *args):
        pass  # Silence stdlib HTTP server logging in connector tests

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        h = self.handlers.get(("GET", path))
        if not h:
            self.send_response(404); self.end_headers(); return
        try:
            status, body = h(self)
        except Exception as exc:  # surface as a 500 with detail
            status, body = 500, {"error": str(exc)}
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        payload = json.dumps(body).encode("utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            req = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            req = {}
        h = self.handlers.get(("POST", self.path))
        if not h:
            self.send_response(404); self.end_headers(); return
        try:
            status, body = h(self, req)
        except Exception as exc:
            status, body = 500, {"error": str(exc)}
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        payload = json.dumps(body).encode("utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _start_stub(routes):
    """Start a stub HTTP server on a free port; return (server, base_url)."""
    handler_cls = type("_H", (_StubHandler,), {"handlers": dict(routes)})
    server = HTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_port}"


class TestA2AConnector(unittest.TestCase):
    def test_round_trip_completed(self):
        # Stub returns terminal state on the first POST so no polling needed.
        def on_send(_h, req):
            assert req["message"]["parts"][0]["text"] == "What is the HR platform?"
            return 200, {
                "task_id": "t-1",
                "state": "completed",
                "response": {
                    "message": {
                        "role": "assistant",
                        "parts": [{"type": "text", "text": "The HR platform is a cloud HR system."}],
                    }
                },
            }

        def on_card(_h):
            return 200, {"name": "stub-agent", "capabilities": {"streaming": False}}

        server, url = _start_stub({
            ("POST", _A2A_SEND_PATH): on_send,
            ("GET", "/.well-known/agent.json"): on_card,
        })
        try:
            conn = A2AConnector(ConnectionConfig(
                name="stub-a2a",
                connection_type="a2a",
                base_url=url,
                auth_type="bearer",
                auth_value="t",
                timeout_s=5,
            ))
            self.assertTrue(conn.health_check()["ok"])
            resp = conn.send("What is the HR platform?")
            self.assertEqual(resp.status, "ok")
            self.assertEqual(resp.text, "The HR platform is a cloud HR system.")
            self.assertGreater(resp.latency_ms, 0)
        finally:
            server.shutdown()

    def test_polling_then_completion(self):
        # First send returns a non-terminal state; first poll still pending;
        # second poll terminal. Connector must survive the wait.
        polls = {"n": 0}

        def on_send(_h, _req):
            return 200, {"task_id": "t-2", "state": "pending"}

        def on_get(_h):
            polls["n"] += 1
            if polls["n"] < 2:
                return 200, {"task_id": "t-2", "state": "running"}
            return 200, {
                "task_id": "t-2",
                "state": "completed",
                "task": {
                    "message": {
                        "role": "assistant",
                        "parts": [{"type": "text", "text": "polled answer"}],
                    }
                },
            }

        server, url = _start_stub({
            ("POST", _A2A_SEND_PATH): on_send,
            ("GET", "/agent/tasks/get"): on_get,
        })
        try:
            conn = A2AConnector(ConnectionConfig(
                name="stub-poll", connection_type="a2a", base_url=url,
                auth_type="none", timeout_s=10,
            ))
            resp = conn.send("hi")
            self.assertEqual(resp.status, "ok")
            self.assertEqual(resp.text, "polled answer")
            self.assertGreaterEqual(polls["n"], 2)
        finally:
            server.shutdown()

    def test_5xx_surfaces_as_error(self):
        def on_send(_h, _req):
            return 503, {"error": "down"}

        server, url = _start_stub({("POST", _A2A_SEND_PATH): on_send})
        try:
            conn = A2AConnector(ConnectionConfig(
                name="stub-503", connection_type="a2a", base_url=url, timeout_s=2,
            ))
            with self.assertRaises(Exception):
                conn.send("hi")
        finally:
            server.shutdown()


class TestMCPConnector(unittest.TestCase):
    def test_tools_call_round_trip(self):
        def on_rpc(_h, req):
            method = req.get("method")
            if method == "tools/list":
                return 200, {
                    "jsonrpc": "2.0", "id": req.get("id"),
                    "result": {"tools": [{"name": "ask_gtm", "description": "ask the agent"}]},
                }
            if method == "tools/call":
                params = req.get("params") or {}
                if params.get("name") != "ask_gtm":
                    return 200, {
                        "jsonrpc": "2.0", "id": req.get("id"),
                        "error": {"code": -32601, "message": "unknown tool"},
                    }
                args = params.get("arguments") or {}
                q = args.get("query") or args.get("prompt") or ""
                return 200, {
                    "jsonrpc": "2.0", "id": req.get("id"),
                    "result": {
                        "content": [
                            {"type": "text", "text": f"echo: {q}"},
                        ],
                    },
                }
            return 200, {"jsonrpc": "2.0", "id": req.get("id"), "error": {"code": -32601}}

        server, url = _start_stub({("POST", "/mcp"): on_rpc})
        try:
            conn = MCPConnector(ConnectionConfig(
                name="stub-mcp",
                connection_type="mcp",
                base_url=url,
                auth_type="none",
                params={"tool_name": "ask_gtm", "arg_name": "query"},
                timeout_s=5,
            ))
            self.assertTrue(conn.health_check()["ok"])
            resp = conn.send("ping")
            self.assertEqual(resp.status, "ok")
            self.assertEqual(resp.text, "echo: ping")
        finally:
            server.shutdown()

    def test_unknown_tool_health_fails(self):
        def on_rpc(_h, req):
            if req.get("method") == "tools/list":
                return 200, {"jsonrpc": "2.0", "id": req.get("id"),
                              "result": {"tools": [{"name": "other_tool"}]}}
            return 200, {"jsonrpc": "2.0", "id": req.get("id"),
                          "error": {"code": -32601, "message": "unknown"}}

        server, url = _start_stub({("POST", "/mcp"): on_rpc})
        try:
            conn = MCPConnector(ConnectionConfig(
                name="stub-mcp-miss", connection_type="mcp", base_url=url,
                params={"tool_name": "ask_gtm"}, timeout_s=2,
            ))
            health = conn.health_check()
            self.assertFalse(health["ok"])
            self.assertIn("ask_gtm", health["detail"])
        finally:
            server.shutdown()


class TestRegistry(unittest.TestCase):
    def test_dispatches_by_type(self):
        a2a = get_connector({
            "name": "x", "connection_type": "a2a", "base_url": "http://example.com",
        })
        mcp = get_connector({
            "name": "y", "connection_type": "mcp", "base_url": "http://example.com",
        })
        self.assertEqual(type(a2a).__name__, "A2AConnector")
        self.assertEqual(type(mcp).__name__, "MCPConnector")

    def test_unknown_raises(self):
        with self.assertRaises(ValueError):
            get_connector({"name": "z", "connection_type": "saml", "base_url": "x"})


if __name__ == "__main__":
    unittest.main()
