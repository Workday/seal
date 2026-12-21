"""A2A (Agent-to-Agent) connector.

Speaks the Google A2A protocol over HTTP+JSON.

Default endpoints (overridable via ``params.endpoints``):
  - POST {base_url}/agent/messages/send  → returns {task_id, state, ...}
  - GET  {base_url}/agent/tasks/get?task_id=<id>  → polls until terminal
  - GET  {base_url}/.well-known/agent.json  → agent card (capabilities)

A2A flow:
  1. POST a message; receive a task_id and initial state.
  2. If state is terminal (completed/failed/cancelled), return the
     final message.
  3. Else poll get_task until terminal or timeout.

Auth: defaults to bearer token via ``Authorization: Bearer <token>``.
``auth_type=none`` is supported for local dev.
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

_CONTENT_TYPE_JSON = "application/json"
_TERMINAL_STATES = {"completed", "succeeded", "failed", "cancelled", "rejected"}
_POLL_INTERVAL_S = 0.75
_DEFAULT_ENDPOINTS = {
    "send": "/agent/messages/send",
    "get": "/agent/tasks/get",
    "agent_card": "/.well-known/agent.json",
}


def _a2a_message_candidates(doc: Dict[str, Any]) -> list:
    candidates = []
    msg = (
        (doc.get("response") or {}).get("message")
        or (doc.get("task") or {}).get("message")
        or doc.get("message")
    )
    if isinstance(msg, dict):
        candidates.append(msg)
    for art in doc.get("artifacts") or []:
        if isinstance(art, dict):
            candidates.append(art)
    for m in doc.get("messages") or []:
        if isinstance(m, dict) and m.get("role") in {"assistant", "agent"}:
            candidates.append(m)
    return candidates


def _text_from_message_parts(cand: dict) -> str:
    parts = cand.get("parts") or []
    return " ".join(
        str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("text")
    ).strip()


class A2AConnector:
    """A2A protocol connector. Implements :class:`Connector`."""

    def __init__(self, config: ConnectionConfig, *, http: Any = None) -> None:
        if config.connection_type != "a2a":
            raise ValueError(f"A2AConnector got connection_type={config.connection_type!r}")
        if not config.base_url:
            raise ValueError("A2AConnector requires base_url")
        self.config = config
        self._http = http or requests
        endpoints = dict(_DEFAULT_ENDPOINTS)
        endpoints.update(config.params.get("endpoints") or {})
        self._endpoints = endpoints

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
            initial = self._post_message(prompt, context=context or {})
            task_id = initial.get("task_id") or initial.get("id")
            state = self._read_state(initial)
            final = initial
            if task_id and state not in _TERMINAL_STATES:
                final = self._poll_task(task_id)
            elapsed_ms = (time.monotonic() - started) * 1000.0
            return self._render_response(final, latency_ms=elapsed_ms)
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
        url = self.config.base_url.rstrip("/") + self._endpoints["agent_card"]
        try:
            resp = self._http.get(url, headers=self._auth_headers(), timeout=self.config.timeout_s)
            ok = 200 <= resp.status_code < 300
            return {
                "ok": ok,
                "status_code": resp.status_code,
                "detail": "agent card reachable" if ok else f"status {resp.status_code}",
                "agent_card": resp.json() if ok and _is_json(resp) else None,
            }
        except requests.RequestException as exc:
            return {"ok": False, "detail": f"transport: {exc}"}

    # -- internals -------------------------------------------------------

    def _auth_headers(self) -> Dict[str, str]:
        h = {"Content-Type": _CONTENT_TYPE_JSON, "Accept": _CONTENT_TYPE_JSON}
        h.update(self.config.headers or {})
        if self.config.auth_type == "bearer" and self.config.auth_value:
            h["Authorization"] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "header" and self.config.auth_value:
            # auth_value carries the full "Header-Name: value" pair.
            if ":" in self.config.auth_value:
                k, _, v = self.config.auth_value.partition(":")
                h[k.strip()] = v.strip()
        return h

    def _post_message(self, prompt: str, *, context: Dict[str, Any]) -> Dict[str, Any]:
        url = self.config.base_url.rstrip("/") + self._endpoints["send"]
        agent_id = self.config.params.get("agent_id")
        message_id = str(uuid.uuid4())
        body = {
            "message": {
                "messageId": message_id,
                "role": "user",
                "parts": [{"type": "text", "text": prompt}],
            },
            "metadata": dict(context),
        }
        if agent_id:
            body["agent_id"] = agent_id
        resp = self._http.post(
            url,
            json=body,
            headers=self._auth_headers(),
            timeout=self.config.timeout_s,
        )
        if resp.status_code >= 400:
            raise ConnectorError(
                f"A2A send failed: {resp.status_code}",
                status=resp.status_code,
                body=_safe_body(resp),
            )
        try:
            return resp.json()
        except ValueError as exc:
            raise ConnectorError("A2A send returned non-JSON body", body=_safe_body(resp)) from exc

    def _poll_task(self, task_id: str) -> Dict[str, Any]:
        url = self.config.base_url.rstrip("/") + self._endpoints["get"]
        deadline = time.monotonic() + self.config.timeout_s
        last_doc: Dict[str, Any] = {}
        while time.monotonic() < deadline:
            resp = self._http.get(
                url,
                params={"task_id": task_id},
                headers=self._auth_headers(),
                timeout=self.config.timeout_s,
            )
            if resp.status_code >= 400:
                raise ConnectorError(
                    f"A2A poll failed: {resp.status_code}",
                    status=resp.status_code,
                    body=_safe_body(resp),
                )
            doc = resp.json() if _is_json(resp) else {}
            last_doc = doc
            state = self._read_state(doc)
            if state in _TERMINAL_STATES:
                return doc
            time.sleep(_POLL_INTERVAL_S)
        # timed out — return last seen state with a synthetic status.
        last_doc.setdefault("__timeout__", True)
        return last_doc

    @staticmethod
    def _read_state(doc: Dict[str, Any]) -> str:
        if not isinstance(doc, dict):
            return ""
        return str(
            doc.get("state")
            or doc.get("status")
            or doc.get("task", {}).get("state", "")
            or ""
        ).lower()

    @staticmethod
    def _extract_text(doc: Dict[str, Any]) -> str:
        """Reach into the A2A response shape and pull the final text."""
        if not isinstance(doc, dict):
            return ""
        for cand in _a2a_message_candidates(doc):
            text = _text_from_message_parts(cand)
            if text:
                return text
        return ""

    def _render_response(self, doc: Dict[str, Any], *, latency_ms: float) -> AgentResponse:
        text = self._extract_text(doc)
        timed_out = bool(isinstance(doc, dict) and doc.get("__timeout__"))
        state = self._read_state(doc)
        if timed_out:
            return AgentResponse(
                text=text,
                raw=doc,
                latency_ms=latency_ms,
                status="timeout",
                error=f"polled to timeout in state={state or 'unknown'}",
            )
        if state and state not in _TERMINAL_STATES.intersection({"completed", "succeeded"}):
            return AgentResponse(
                text=text,
                raw=doc,
                latency_ms=latency_ms,
                status="error",
                error=f"terminal state was {state}",
            )
        return AgentResponse(
            text=text,
            raw=doc,
            latency_ms=latency_ms,
            status="ok",
            metadata={"a2a_state": state} if state else {},
        )


def _is_json(resp: Any) -> bool:
    ctype = (resp.headers or {}).get("Content-Type", "") if hasattr(resp, "headers") else ""
    return _CONTENT_TYPE_JSON in (ctype or "").lower()


def _safe_body(resp: Any) -> Any:
    try:
        if _is_json(resp):
            return resp.json()
        return (resp.text or "")[:1000]
    except Exception:
        return None


# Re-export so registry can import the class directly.
__all__ = ["A2AConnector"]
