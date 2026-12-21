"""MCP (Model Context Protocol) connector.

Speaks MCP over an HTTP/SSE transport. The MCP server exposes tools;
this connector calls a configured tool with ``{"prompt": <text>}`` (or
a configured arg name) and returns whatever text the server replies.

This is the thinnest possible MCP client: enough for SEAL to drive an
agent that's been wrapped behind an MCP tool, without dragging in the
official SDK. If the project later adopts ``mcp`` python-sdk, swap
``_call_tool`` for the SDK's session-managed equivalent.

Config (in ``ConnectionConfig.params``):
  - ``transport``: ``http`` (only one supported today; stdio/sse stubs)
  - ``tool_name``: name of the tool to invoke (e.g. ``ask_agent``)
  - ``arg_name``: argument key for the prompt (default ``prompt``)
  - ``protocol_version``: MCP version string (default ``2024-11-05``)

Endpoints (overridable):
  - POST {base_url}/mcp        → JSON-RPC 2.0 message envelope
  - GET  {base_url}/mcp/tools  → optional tool list (for health probe)
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, Optional

import requests

from services.connectors.base import (
    AgentResponse,
    ConnectionConfig,
    Connector,
    ConnectorError,
)

_DEFAULT_PROTOCOL_VERSION = "2024-11-05"
_CONTENT_TYPE_JSON = "application/json"
_DEFAULT_ENDPOINTS = {
    "rpc": "/mcp",
    "tools": "/mcp/tools",
}


class MCPConnector:
    """MCP-over-HTTP connector. Implements :class:`Connector`."""

    def __init__(self, config: ConnectionConfig, *, http: Any = None) -> None:
        if config.connection_type != "mcp":
            raise ValueError(f"MCPConnector got connection_type={config.connection_type!r}")
        if not config.base_url:
            raise ValueError("MCPConnector requires base_url")
        self.config = config
        self._http = http or requests
        endpoints = dict(_DEFAULT_ENDPOINTS)
        endpoints.update(config.params.get("endpoints") or {})
        self._endpoints = endpoints
        self._tool_name = str(config.params.get("tool_name") or "ask_agent")
        self._arg_name = str(config.params.get("arg_name") or "prompt")
        self._protocol_version = str(
            config.params.get("protocol_version") or _DEFAULT_PROTOCOL_VERSION
        )
        self._transport = str(config.params.get("transport") or "http").lower()
        if self._transport not in {"http"}:
            raise ValueError(
                f"MCPConnector transport={self._transport!r} not supported; only 'http' for now"
            )

    # -- public API ------------------------------------------------------

    def send(
        self,
        prompt: str,
        *,
        context: Optional[Dict[str, Any]] = None,
    ) -> AgentResponse:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        started = time.monotonic()
        try:
            args: Dict[str, Any] = {self._arg_name: prompt}
            if context:
                args["context"] = dict(context)
            result = self._call_tool(self._tool_name, args)
            elapsed_ms = (time.monotonic() - started) * 1000.0
            text = _extract_text_from_tool_result(result)
            return AgentResponse(
                text=text,
                raw=result,
                latency_ms=elapsed_ms,
                status="ok",
                metadata={"tool_name": self._tool_name, "mcp_version": self._protocol_version},
            )
        except ConnectorError:
            raise
        except requests.RequestException as exc:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            return AgentResponse(
                text="",
                raw=None,
                latency_ms=elapsed_ms,
                status="error",
                error=f"transport: {exc}",
            )

    def health_check(self) -> Dict[str, Any]:
        # Prefer MCP's tools/list RPC; fall back to GET /mcp/tools if exposed.
        try:
            result = self._rpc("tools/list", {})
            tools = (result or {}).get("tools") or []
            present = any(t.get("name") == self._tool_name for t in tools)
            return {
                "ok": present,
                "detail": (
                    f"tool {self._tool_name!r} present"
                    if present
                    else f"tool {self._tool_name!r} not found among {len(tools)} tools"
                ),
                "tools": [t.get("name") for t in tools],
            }
        except (ConnectorError, requests.RequestException) as exc:
            return {"ok": False, "detail": f"tools/list failed: {exc}"}

    # -- internals -------------------------------------------------------

    def _auth_headers(self) -> Dict[str, str]:
        h = {"Content-Type": _CONTENT_TYPE_JSON, "Accept": _CONTENT_TYPE_JSON}
        h.update(self.config.headers or {})
        if self.config.auth_type == "bearer" and self.config.auth_value:
            h["Authorization"] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "header" and self.config.auth_value:
            if ":" in self.config.auth_value:
                k, _, v = self.config.auth_value.partition(":")
                h[k.strip()] = v.strip()
        return h

    def _rpc(self, method: str, params: Dict[str, Any]) -> Any:
        url = self.config.base_url.rstrip("/") + self._endpoints["rpc"]
        body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
            "params": params,
        }
        resp = self._http.post(
            url,
            json=body,
            headers=self._auth_headers(),
            timeout=self.config.timeout_s,
        )
        if resp.status_code >= 400:
            raise ConnectorError(
                f"MCP {method} HTTP {resp.status_code}",
                status=resp.status_code,
                body=_safe_body(resp),
            )
        try:
            doc = resp.json()
        except ValueError as exc:
            raise ConnectorError(
                f"MCP {method} returned non-JSON", body=_safe_body(resp)
            ) from exc
        if "error" in doc and doc["error"]:
            err = doc["error"]
            raise ConnectorError(
                f"MCP {method} error: {err.get('message') or err}",
                body=err,
            )
        return doc.get("result")

    def _call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self._rpc("tools/call", {"name": name, "arguments": arguments}) or {}


def _texts_from_mcp_content(content: Any) -> str:
    if not isinstance(content, list):
        return ""
    texts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            t = block.get("text")
            if isinstance(t, str):
                texts.append(t)
    return "\n".join(texts).strip() if texts else ""


def _text_from_structured_content(sc: Any) -> str:
    if not isinstance(sc, dict):
        return ""
    for k in ("text", "response", "answer", "output"):
        v = sc.get(k)
        if isinstance(v, str) and v.strip():
            return v
    return ""


def _extract_text_from_tool_result(result: Any) -> str:
    """Pull the assistant text out of an MCP tools/call result.

    MCP results are typically ``{"content": [{"type": "text", "text": "..."}]}``.
    """
    if not isinstance(result, dict):
        return ""
    text = _texts_from_mcp_content(result.get("content") or [])
    if text:
        return text
    text = _text_from_structured_content(result.get("structuredContent"))
    if text:
        return text
    if isinstance(result.get("text"), str):
        return result["text"]
    return ""


def _safe_body(resp: Any) -> Any:
    try:
        ctype = (resp.headers or {}).get("Content-Type", "") if hasattr(resp, "headers") else ""
        if _CONTENT_TYPE_JSON in (ctype or "").lower():
            return resp.json()
        return (resp.text or "")[:1000]
    except Exception:
        return None


__all__ = ["MCPConnector"]
