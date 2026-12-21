"""Generic LangChain `{messages:[{role,content}]}` adapter — last-match
fallback when no specific adapter detects the trace shape.

Covers: OpenAI chat-completion traces, standard LangChain conversation
dumps, MLflow-GenAI traces without the smol_agent_* envelope.
"""
from __future__ import annotations

import json
from typing import Any

from .base import AgentOutput, BaseTraceAdapter


class GenericLangChainAdapter(BaseTraceAdapter):
    name = "langchain_generic"

    def detect(self, raw_request: str, raw_response: str) -> bool:
        """Any JSON response with a `messages` array qualifies."""
        if not raw_response:
            return False
        try:
            parsed = json.loads(raw_response)
        except json.JSONDecodeError:
            return False
        return isinstance(parsed, dict) and isinstance(parsed.get("messages"), list)

    def extract_user_question(self, raw_request: str, raw_response: str) -> str:
        for raw in (raw_response, raw_request):
            parsed = _safe_parse(raw)
            if not parsed:
                continue
            msgs = parsed.get("messages") or []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                role = (m.get("role") or m.get("type") or "").lower()
                if role in ("user", "human"):
                    return _content_to_str(m.get("content"))
        return ""

    def extract_agent_output(self, raw_request: str, raw_response: str) -> AgentOutput:
        out = AgentOutput()
        parsed = _safe_parse(raw_response)
        if not parsed:
            return out
        msgs = parsed.get("messages") or []
        if not isinstance(msgs, list):
            msgs = []
        out.final_answer = _last_assistant_content(msgs)
        out.tool_outputs.extend(_collect_tool_outputs(msgs))
        _maybe_summarize_html_dashboard(out)
        return out


def _message_role(m: dict) -> str:
    return (m.get("role") or m.get("type") or "").lower()


def _last_assistant_content(msgs: list) -> str:
    for m in reversed(msgs):
        if isinstance(m, dict) and _message_role(m) in ("assistant", "ai"):
            return _content_to_str(m.get("content"))
    return ""


def _collect_tool_outputs(msgs: list) -> list:
    outputs: list = []
    for m in msgs:
        if not isinstance(m, dict) or _message_role(m) != "tool":
            continue
        content = _content_to_str(m.get("content"))
        if content:
            outputs.append({"name": m.get("name", "tool"), "content": content})
    return outputs


def _maybe_summarize_html_dashboard(out: AgentOutput) -> None:
    try:
        from services.html_dashboard_extractor import (
            is_html_dashboard, summarize_html_dashboard,
        )
    except ImportError:
        return
    if is_html_dashboard(out.final_answer):
        summary = summarize_html_dashboard(out.final_answer, max_chars=3500)
        if summary:
            out.html_dashboards.append(summary)
            out.final_answer = ""


def _safe_parse(raw: str) -> dict | None:
    try:
        parsed = json.loads(raw) if raw else None
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _content_to_str(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text" and "text" in b:
                parts.append(str(b["text"]))
            else:
                parts.append(json.dumps(b, default=str) if isinstance(b, dict) else str(b))
        return "\n".join(parts)
    if isinstance(content, dict):
        return json.dumps(content, default=str)
    return str(content)
