"""MagnetoCompanionAdapter — extract full agent output from
GTM/Sales Companion traces (`deep_agent_v2` multi-tool structure).

The trace's `response` is JSON with top-level keys:
  messages: array of turn records (human | ai | tool)
  smol_agent_results: array (dashboard data when populated, else [])
  smol_agent_collections: array (referenced collection metadata)
  smol_agent_codes: array
  user_profile: multi-line string (user id, name, email, territory…)
  conversation_id: session id
  is_workflow: "True"/"False"

A single user turn produces 6-10+ messages: one human prompt, multiple
ai messages (each carrying tool_calls to `task`, `reflect_tool`,
`write_todos`, etc.), and the matching tool response messages. The
ACTUAL research lives in the `tool:task` response (msg content up to
25KB per trace); the `ai` final message is a short synthesis on top.

Prior extraction read only the final `ai` message (8KB synthesis),
dropping the `tool:task` content (18KB research) — judge saw the tip
of the iceberg and scored accordingly. This adapter captures the
whole iceberg, labels each piece, and lets the judge see what the
agent ACTUALLY delivered to the seller.
"""
from __future__ import annotations

import json
from typing import Any, Optional

from .base import AgentOutput, BaseTraceAdapter


def _is_human_message(m: dict) -> bool:
    return m.get("role") == "human" or m.get("type") == "human"


def _is_ai_message(m: dict) -> bool:
    return m.get("type") == "ai" or m.get("role") == "assistant"


def _is_tool_message(m: dict) -> bool:
    return m.get("type") == "tool" or m.get("role") == "tool"


def _human_question_from_messages(msgs: list) -> str:
    for m in msgs:
        if isinstance(m, dict) and _is_human_message(m):
            return _content_to_str(m.get("content"))
    return ""


def _extract_final_answer(msgs: list) -> str:
    for m in reversed(msgs):
        if not isinstance(m, dict):
            continue
        if _is_ai_message(m):
            content = _content_to_str(m.get("content"))
            if content:
                return content
    return ""


def _should_keep_tool(name: str, tool_keep: set, tool_drop: set) -> bool:
    if name in tool_drop:
        return False
    if tool_keep and name not in tool_keep and name not in ("", "unknown"):
        pass  # unknown tool — keep
    return True


def _extract_tool_messages(msgs: list, tool_keep: set, tool_drop: set) -> list:
    outputs: list = []
    for m in msgs:
        if not isinstance(m, dict) or not _is_tool_message(m):
            continue
        name = (m.get("name") or "").lower()
        if not _should_keep_tool(name, tool_keep, tool_drop):
            continue
        content = _content_to_str(m.get("content"))
        if content:
            outputs.append({
                "name": name or "tool",
                "content": content,
                "tool_call_id": m.get("tool_call_id"),
            })
    return outputs


def _tool_call_fn_name(tc: dict) -> str:
    return (tc.get("name")
            or (tc.get("function") or {}).get("name")
            or "").lower()


def _tool_call_args(tc: dict) -> Any:
    return (tc.get("args")
            or tc.get("arguments")
            or (tc.get("function") or {}).get("arguments"))


def _tool_call_output(tc: dict, tool_drop: set) -> Optional[dict]:
    if not isinstance(tc, dict):
        return None
    fn_name = _tool_call_fn_name(tc)
    if not fn_name or fn_name in tool_drop:
        return None
    args = _tool_call_args(tc)
    args_str = _content_to_str(args) if args else ""
    if not args_str:
        return None
    if fn_name == "reflect_tool":
        args_str = _reflect_tool_draft(args_str)
    return {
        "name": f"{fn_name}_call",
        "content": args_str,
        "tool_call_id": tc.get("id"),
    }


def _extract_tool_call_outputs(msgs: list, tool_drop: set) -> list:
    outputs: list = []
    for m in msgs:
        if not isinstance(m, dict) or not _is_ai_message(m):
            continue
        tcs = m.get("tool_calls") or []
        if not isinstance(tcs, list):
            continue
        for tc in tcs:
            output = _tool_call_output(tc, tool_drop)
            if output:
                outputs.append(output)
    return outputs


def _reflect_tool_draft(args_str: str) -> str:
    try:
        parsed_args = (
            json.loads(args_str) if isinstance(args_str, str) else args_str
        )
        draft = parsed_args.get("draft_response") if isinstance(parsed_args, dict) else None
        if draft:
            return draft
    except (json.JSONDecodeError, TypeError):
        pass
    return args_str


def _process_html_dashboards(out: AgentOutput) -> None:
    try:
        from services.html_dashboard_extractor import (
            is_html_dashboard, summarize_html_dashboard,
        )
    except ImportError:
        return
    candidates: list[str] = []
    if is_html_dashboard(out.final_answer):
        candidates.append(out.final_answer)
        out.final_answer = ""
    for to in list(out.tool_outputs):
        if is_html_dashboard(to.get("content", "")):
            candidates.append(to["content"])
            out.tool_outputs.remove(to)
    for html in candidates:
        summary = summarize_html_dashboard(html, max_chars=3500)
        if summary:
            out.html_dashboards.append(summary)
    if out.html_dashboards:
        out.notes.append(
            "One or more responses rendered as HTML dashboards whose "
            "data rows are webworker-loaded at render time and NOT "
            "captured in the trace — summaries below describe the "
            "dashboard structure + schema."
        )


def _extract_data_payloads(parsed: dict) -> dict:
    payloads: dict = {}
    for key in ("smol_agent_results", "smol_agent_collections", "smol_agent_codes"):
        val = parsed.get(key)
        if (isinstance(val, list) or isinstance(val, dict)) and val:
            payloads[key] = val
    return payloads


def _extract_attachments(msgs: list) -> list:
    attachments: list = []
    for m in msgs:
        if not isinstance(m, dict) or not _is_human_message(m):
            continue
        add_kw = m.get("additional_kwargs") or {}
        atts = add_kw.get("attachments")
        if not isinstance(atts, list):
            continue
        for a in atts:
            if isinstance(a, dict):
                attachments.append({
                    "name": a.get("name") or a.get("filename") or "attachment",
                    "preview": _content_to_str(a.get("content") or a.get("preview") or ""),
                })
    return attachments


def _compact_user_profile(profile: str) -> str:
    return profile.strip().replace("\n", " | ")[:400]


def _user_question_from_request(raw_request: str) -> str:
    parsed_req = _safe_parse(raw_request)
    if not parsed_req:
        return ""
    msgs = parsed_req.get("messages") or []
    for m in reversed(msgs if isinstance(msgs, list) else []):
        if isinstance(m, dict) and (
            m.get("role") in ("user", "human") or m.get("type") in ("user", "human")
        ):
            return _content_to_str(m.get("content"))
    return ""


class MagnetoCompanionAdapter(BaseTraceAdapter):
    name = "magneto_companion"

    # Tool-name → role-in-agent-output mapping. `task` carries the main
    # research payload; `reflect_tool` carries the agent's own quality
    # review; write_todos is bookkeeping noise the judge doesn't need.
    _TOOL_KEEP = {"task", "reflect_tool", "execute_code", "query_databricks", "search_knowledge"}
    _TOOL_DROP = {"write_todos"}

    def detect(self, raw_request: str, raw_response: str) -> bool:
        """Magneto-specific: top-level has smol_agent_* keys and at
        least one ai message with name `deep_agent_v2`."""
        if not raw_response:
            return False
        parsed = _safe_parse(raw_response)
        if not parsed:
            return False
        if "smol_agent_results" not in parsed and "smol_agent_collections" not in parsed:
            return False
        return _messages_contain_deep_agent(parsed.get("messages"))

    def extract_user_question(self, raw_request: str, raw_response: str) -> str:
        """Pull the human-role message content from response.messages;
        falls back to request's last user msg."""
        parsed = _safe_parse(raw_response)
        if parsed:
            msgs = parsed.get("messages") or []
            if isinstance(msgs, list):
                question = _human_question_from_messages(msgs)
                if question:
                    return question
        return _user_question_from_request(raw_request)

    def extract_agent_output(self, raw_request: str, raw_response: str) -> AgentOutput:
        out = AgentOutput()
        parsed = _safe_parse(raw_response)
        if not parsed:
            return out

        msgs = parsed.get("messages") or []
        if isinstance(msgs, list):
            out.final_answer = _extract_final_answer(msgs)
            out.tool_outputs.extend(
                _extract_tool_messages(msgs, self._TOOL_KEEP, self._TOOL_DROP)
            )
            out.tool_outputs.extend(
                _extract_tool_call_outputs(msgs, self._TOOL_DROP)
            )

        _process_html_dashboards(out)
        out.data_payloads.update(_extract_data_payloads(parsed))

        if isinstance(msgs, list):
            out.attachments.extend(_extract_attachments(msgs))

        profile = parsed.get("user_profile")
        if isinstance(profile, str) and profile.strip():
            out.user_context = _compact_user_profile(profile)

        return out


def _messages_contain_deep_agent(msgs: Any) -> bool:
    if not isinstance(msgs, list):
        return False
    for message in msgs:
        if not isinstance(message, dict):
            continue
        name = message.get("name") or ""
        if "deep_agent" in name or "magneto" in name.lower():
            return True
    return False


def _safe_parse(raw: str) -> dict | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _list_content_to_str(content: list) -> str:
    parts: list[str] = []
    for b in content:
        if isinstance(b, dict):
            if b.get("type") == "text" and "text" in b:
                parts.append(str(b["text"]))
            else:
                parts.append(json.dumps(b, default=str))
        else:
            parts.append(str(b))
    return "\n".join(parts)


def _content_to_str(content: Any) -> str:
    """LangChain message content can be string, list-of-blocks, or dict."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return _list_content_to_str(content)
    if isinstance(content, dict):
        return json.dumps(content, default=str)
    return str(content)
