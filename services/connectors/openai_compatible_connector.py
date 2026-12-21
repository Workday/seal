"""Connector for OpenAI-compatible agent gateways, including Intel EAT."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

import requests

from services.connectors.base import AgentResponse, ConnectionConfig


class OpenAICompatibleConnector:
    """Send chat-completions requests to an OpenAI-compatible gateway."""

    def __init__(self, config: ConnectionConfig, *, http: Any = None) -> None:
        if config.connection_type != "openai_compatible":
            raise ValueError(
                "OpenAICompatibleConnector got "
                f"connection_type={config.connection_type!r}"
            )
        if not config.base_url:
            raise ValueError("OpenAICompatibleConnector requires base_url")
        self.config = config
        self._http = http or requests
        params = config.params or {}
        self._endpoint = str(params.get("endpoint") or "/v1/chat/completions")
        self._health_endpoint = str(params.get("health_endpoint") or "/v1/models")
        self._model = str(params.get("model") or "")
        self._system_prompt = str(params.get("system_prompt") or "")
        self._temperature = params.get("temperature")
        self._max_tokens = params.get("max_tokens")

    def send(
        self, prompt: str, *, context: Optional[Dict[str, Any]] = None
    ) -> AgentResponse:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        if not self._model:
            raise ValueError("openai_compatible connection requires params.model")

        messages = []
        if self._system_prompt:
            messages.append({"role": "system", "content": self._system_prompt})
        if context:
            messages.append({
                "role": "system",
                "content": f"Request context:\n{context}",
            })
        messages.append({"role": "user", "content": prompt})
        body: Dict[str, Any] = {"model": self._model, "messages": messages}
        if self._temperature is not None:
            body["temperature"] = self._temperature
        if self._max_tokens is not None:
            body["max_tokens"] = self._max_tokens

        started = time.monotonic()
        try:
            response = self._http.post(
                self._url(self._endpoint),
                json=body,
                headers=self._headers(),
                timeout=self.config.timeout_s,
            )
            elapsed_ms = (time.monotonic() - started) * 1000.0
            raw = _safe_json(response)
            if response.status_code >= 400:
                return AgentResponse(
                    text="",
                    raw=raw,
                    latency_ms=elapsed_ms,
                    status="error",
                    error=f"HTTP {response.status_code}",
                )
            text = _completion_text(raw)
            if not text:
                return AgentResponse(
                    text="",
                    raw=raw,
                    latency_ms=elapsed_ms,
                    status="error",
                    error="OpenAI-compatible response contained no message content",
                )
            usage = raw.get("usage") if isinstance(raw, dict) else None
            return AgentResponse(
                text=text,
                raw=raw,
                latency_ms=elapsed_ms,
                status="ok",
                metadata={
                    "http_status": response.status_code,
                    "model": raw.get("model", self._model) if isinstance(raw, dict) else self._model,
                    "usage": usage or {},
                },
            )
        except requests.RequestException as exc:
            elapsed_ms = (time.monotonic() - started) * 1000.0
            return AgentResponse(
                text="",
                latency_ms=elapsed_ms,
                status="error",
                error=f"transport: {exc}",
            )

    def health_check(self) -> Dict[str, Any]:
        try:
            response = self._http.get(
                self._url(self._health_endpoint),
                headers=self._headers(),
                timeout=self.config.timeout_s,
            )
            return {
                "ok": response.status_code < 400,
                "status_code": response.status_code,
                "detail": "endpoint healthy"
                if response.status_code < 400
                else f"status {response.status_code}",
            }
        except requests.RequestException as exc:
            return {"ok": False, "detail": f"transport: {exc}"}

    def _url(self, endpoint: str) -> str:
        return self.config.base_url.rstrip("/") + "/" + endpoint.lstrip("/")

    def _headers(self) -> Dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        headers.update(self.config.headers or {})
        if self.config.auth_type == "bearer" and self.config.auth_value:
            headers["Authorization"] = f"Bearer {self.config.auth_value}"
        elif self.config.auth_type == "header" and self.config.auth_value:
            if ":" in self.config.auth_value:
                key, _, value = self.config.auth_value.partition(":")
                headers[key.strip()] = value.strip()
        return headers


def _safe_json(response: Any) -> Any:
    try:
        return response.json()
    except (TypeError, ValueError):
        return getattr(response, "text", "") or ""


def _completion_text(payload: Any) -> str:
    if not isinstance(payload, dict):
        return str(payload).strip() if payload else ""
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "".join(
            block.get("text", "")
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        ).strip()
    return ""


__all__ = ["OpenAICompatibleConnector"]
