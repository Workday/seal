"""Custom HTTP connector — drive an arbitrary agent behind a plain HTTP
endpoint (not A2A, not MCP).

For agents that expose a simple "POST a prompt, get a response" HTTP API.
The request shape and where the reply text lives are configurable so one
connector covers most bespoke endpoints without new code per agent.

Config (in ``ConnectionConfig.params``):
  - ``method``: HTTP method, default ``POST``.
  - ``endpoint``: path appended to base_url, default ``""`` (base_url is
    the full URL).
  - ``prompt_field``: JSON body key the prompt goes into, default
    ``prompt``. Use dotted path for nesting (e.g. ``message.text``).
  - ``body_template``: optional dict merged into the request body (static
    fields the endpoint requires, e.g. ``{"stream": false}``). Any string
    value may contain the ``{{prompt}}`` placeholder, which is replaced by
    the question at send time. When the template uses the placeholder and
    no ``prompt_field`` is configured, the prompt is not also injected.
  - ``query_params``: optional dict sent as URL query parameters (values
    may also use ``{{prompt}}``). For ``GET`` the prompt is sent as the
    ``prompt_field`` query parameter.
  - ``response_path``: dotted path to the reply text in the JSON response;
    numeric segments index into lists (e.g. ``answers.0.text``).
    If unset, tries common keys in order: response, text, answer, output,
    message, content; falls back to the raw body string.

  - ``inject_prompt``: default ``True``. Set ``False`` to send
    ``body_template`` exactly as stored (no ``prompt`` key and no
    ``context`` added). Needed for Databricks Model Serving, which rejects
    unknown top-level keys.

Auth: bearer | header | basic (``user:password``) | databricks | none.
``databricks`` uses the Databricks SDK default auth of the running
identity (the app service principal in Databricks Apps), so no token is
stored in Mongo.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Dict, Optional

import requests

from services.connectors.base import AgentResponse, ConnectionConfig
from services.url_guard import UnsafeOutboundURL, validate_outbound_url


_RESPONSE_KEYS = ("response", "text", "answer", "output", "message", "content", "result")
APPLICATION_JSON = "application/json"
PROMPT_PLACEHOLDER = "{{prompt}}"


def _dig(obj: Any, path: str) -> Any:
    """Follow a dotted path into nested dicts/lists; None if any hop misses."""
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, list) and part.lstrip("-").isdigit() and -len(cur) <= int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return None
    return cur


def _render_template(value: Any, prompt: str) -> Any:
    """Deep-copy value, replacing ``{{prompt}}`` in every string."""
    if isinstance(value, str):
        return value.replace(PROMPT_PLACEHOLDER, prompt)
    if isinstance(value, dict):
        return {k: _render_template(v, prompt) for k, v in value.items()}
    if isinstance(value, list):
        return [_render_template(v, prompt) for v in value]
    return value


def _contains_placeholder(value: Any) -> bool:
    if isinstance(value, str):
        return PROMPT_PLACEHOLDER in value
    if isinstance(value, dict):
        return any(_contains_placeholder(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_placeholder(v) for v in value)
    return False


def _set_path(body: dict, path: str, value: Any) -> None:
    """Set a (possibly dotted) key in body, creating intermediate dicts."""
    parts = path.split(".")
    cur = body
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def _extract_string_from_dict(doc: dict) -> Optional[str]:
    for k in _RESPONSE_KEYS:
        v = doc.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if isinstance(v, dict):
            for kk in _RESPONSE_KEYS:
                vv = v.get(kk)
                if isinstance(vv, str) and vv.strip():
                    return vv.strip()
    return None


class CustomHTTPConnector:
    """Plain-HTTP agent connector. Implements :class:`Connector`."""

    def __init__(self, config: ConnectionConfig, *, http: Any = None) -> None:
        if config.connection_type != "custom_http":
            raise ValueError(
                f"CustomHTTPConnector got connection_type={config.connection_type!r}"
            )
        if not config.base_url:
            raise ValueError("CustomHTTPConnector requires base_url")
        self.config = config
        self._http = http or requests
        p = config.params or {}
        self._method = str(p.get("method") or "POST").upper()
        self._endpoint = str(p.get("endpoint") or "")
        self._body_template = dict(p.get("body_template") or {})
        self._query_params = dict(p.get("query_params") or {})
        uses_placeholder = _contains_placeholder(self._body_template) or _contains_placeholder(self._query_params)
        # Explicit prompt_field wins; otherwise default to "prompt" unless the
        # template already places the prompt via {{prompt}}.
        self._inject_prompt = p.get("inject_prompt", True) is not False
        if self._inject_prompt:
            self._prompt_field = str(p.get("prompt_field") or ("" if uses_placeholder else "prompt"))
        else:
            self._prompt_field = ""
        self._response_path = p.get("response_path") or None
        self._dbx_config = None

    # -- public API ------------------------------------------------------
    def send(self, prompt: str, *, context: Optional[Dict[str, Any]] = None) -> AgentResponse:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        url = self.config.base_url.rstrip("/") + self._endpoint
        try:
            validate_outbound_url(url)
        except UnsafeOutboundURL as exc:
            return AgentResponse(
                text="", raw=None, latency_ms=0.0,
                status="error", error=f"blocked url: {exc}",
            )
        query: Dict[str, Any] = _render_template(self._query_params, prompt)
        kwargs: Dict[str, Any] = {}
        if self._method == "GET":
            if self._prompt_field:
                query[self._prompt_field] = prompt
        else:
            body: Dict[str, Any] = _render_template(self._body_template, prompt)
            if self._prompt_field:
                _set_path(body, self._prompt_field, prompt)
            # Model Serving validates the body strictly, so never add a
            # free-form context key for Databricks endpoints.
            if context and self._inject_prompt and self.config.auth_type != "databricks":
                body.setdefault("context", dict(context))
            kwargs["json"] = body
        if query:
            kwargs["params"] = query

        started = time.monotonic()
        try:
            resp = self._http.request(
                self._method, url,
                headers=self._auth_headers(), timeout=self.config.timeout_s,
                **kwargs,
            )
            elapsed_ms = (time.monotonic() - started) * 1000.0
            if resp.status_code >= 400:
                raw = _safe_body(resp)
                detail = str(raw)[:300] if raw else ""
                return AgentResponse(
                    text="", raw=raw, latency_ms=elapsed_ms,
                    status="error",
                    error=f"HTTP {resp.status_code}" + (f": {detail}" if detail else ""),
                    metadata={"http_status": resp.status_code},
                )
            text = self._extract_text(resp)
            return AgentResponse(
                text=text, raw=_safe_body(resp), latency_ms=elapsed_ms,
                status="ok", metadata={"http_status": resp.status_code},
            )
        except requests.RequestException as exc:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            return AgentResponse(
                text="", raw=None, latency_ms=elapsed_ms,
                status="error", error=f"transport: {exc}",
            )

    def health_check(self) -> Dict[str, Any]:
        """Probe reachability. Prefer a GET to base_url; treat any
        non-5xx as reachable (auth/404 still means the host answered)."""
        url = self.config.base_url.rstrip("/") + self._endpoint
        try:
            validate_outbound_url(url)
        except UnsafeOutboundURL as exc:
            return {"ok": False, "detail": f"blocked url: {exc}"}
        try:
            resp = self._http.request(
                "GET", url, headers=self._auth_headers(), timeout=self.config.timeout_s,
            )
            reachable = resp.status_code < 500
            return {
                "ok": reachable,
                "status_code": resp.status_code,
                "detail": "endpoint reachable" if reachable else f"status {resp.status_code}",
            }
        except requests.RequestException as exc:
            return {"ok": False, "detail": f"transport: {exc}"}

    # -- internals -------------------------------------------------------
    def _auth_headers(self) -> Dict[str, str]:
        h = {"Content-Type": APPLICATION_JSON, "Accept": APPLICATION_JSON}
        h.update(self.config.headers or {})
        if self.config.auth_type == "bearer" and self.config.auth_value:
            h["Authorization"] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "header" and self.config.auth_value:
            if ":" in self.config.auth_value:
                k, _, v = self.config.auth_value.partition(":")
                h[k.strip()] = v.strip()
        elif self.config.auth_type == "basic" and self.config.auth_value:
            token = base64.b64encode(self.config.auth_value.encode()).decode()
            h["Authorization"] = f"Basic {token}"
        elif self.config.auth_type == "databricks":
            h.update(self._databricks_auth_headers())
        return h

    def _databricks_auth_headers(self) -> Dict[str, str]:
        """OAuth/PAT headers from the SDK's default credential chain."""
        if self._dbx_config is None:
            from databricks.sdk.core import Config
            self._dbx_config = Config()
        return dict(self._dbx_config.authenticate())

    def _extract_text(self, resp: Any) -> str:
        # Some gateways return JSON without a JSON Content-Type, so always
        # attempt a parse and fall back to the raw text.
        try:
            doc = resp.json()
        except ValueError:
            return (getattr(resp, "text", "") or "").strip()
        if isinstance(doc, str):
            return doc.strip()
        if self._response_path:
            val = _dig(doc, self._response_path)
            if isinstance(val, str):
                return val.strip()
            if val is not None:
                import json as _json
                return _json.dumps(val)[:4000]
        responses_text = _extract_responses_api_text(doc)
        if responses_text:
            return responses_text
        if isinstance(doc, dict):
            found = _extract_string_from_dict(doc)
            if found:
                return found
        # Last resort: stringify so nothing is silently lost.
        import json as _json
        return _json.dumps(doc)[:4000]


def _extract_responses_api_text(doc: Any) -> Optional[str]:
    """Join assistant text from a Responses-API style reply (Databricks
    ``agent/v1/responses`` endpoints): ``output[].content[].text``."""
    if not isinstance(doc, dict) or not isinstance(doc.get("output"), list):
        return None
    parts = []
    for item in doc["output"]:
        if not isinstance(item, dict):
            continue
        content = item.get("content")
        if isinstance(content, str) and content.strip():
            parts.append(content.strip())
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip():
                    parts.append(c["text"].strip())
    return "\n\n".join(parts) if parts else None


def _is_json(resp: Any) -> bool:
    ctype = (resp.headers or {}).get("Content-Type", "") if hasattr(resp, "headers") else ""
    return APPLICATION_JSON in (ctype or "").lower()


def _safe_body(resp: Any) -> Any:
    try:
        if _is_json(resp):
            return resp.json()
        return (getattr(resp, "text", "") or "")[:1000]
    except Exception:
        return None


__all__ = ["CustomHTTPConnector"]
