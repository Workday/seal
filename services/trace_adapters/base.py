"""TraceAdapter protocol + base class + AgentOutput dataclass."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

# Separator between rendered sections / HTML dashboards in judge input.
_SECTION_SEPARATOR = "\n\n---\n\n"


@dataclass
class AgentOutput:
    """Everything the judge needs to score an agent response.

    Composed by adapters from whatever their source format provides.
    `render_for_judge()` collapses the bundle into a single text block
    the judge's scoring prompt expects, with section labels so the
    judge can reason about structure (final answer vs. tool evidence).
    """
    final_answer: str = ""
    tool_outputs: list[dict] = field(default_factory=list)
    data_payloads: dict = field(default_factory=dict)
    html_dashboards: list[str] = field(default_factory=list)
    attachments: list[dict] = field(default_factory=list)
    user_context: str = ""
    # Free-form notes from the adapter, e.g. "data rows webworker-loaded"
    notes: list[str] = field(default_factory=list)

    def render_for_judge(self, max_chars: int = 12000) -> str:
        """Serialize the bundle into a judge-ready block.

        ORDERING MATTERS: the final agent answer goes FIRST so that
        downstream code reading `response_preview` (first 500 chars
        of this render) reads the answer, not metadata. The earlier
        attempt with [USER CONTEXT] at the top caused the judge to
        score the seller's territory list as if it were the agent's
        response — fail rate jumped to 87.7% in iter-187 before the
        fix. Context, notes, and supporting evidence come after,
        wrapped in explicit section markers so the judge can still
        read them but doesn't mistake them for the answer.

        Cap is deliberately high (12K chars ~= 3K tokens) because the
        Magneto tool:task output alone runs 18K chars. Over-truncating
        is the exact bug this adapter exists to fix; the judge model's
        context window is the real ceiling.
        """
        parts: list[str] = []
        if self.final_answer:
            parts.append(f"[AGENT ANSWER]\n{self.final_answer}")
        if self.html_dashboards:
            parts.append(
                "[HTML DASHBOARDS RENDERED]\n"
                + _SECTION_SEPARATOR.join(self.html_dashboards)
            )
        if self.tool_outputs:
            tool_block = []
            for t in self.tool_outputs:
                name = t.get("name", "tool")
                content = t.get("content", "")
                if content:
                    tool_block.append(f"[TOOL EVIDENCE: {name}]\n{content}")
            if tool_block:
                parts.append("\n\n".join(tool_block))
        if self.data_payloads:
            import json as _json
            parts.append(
                "[STRUCTURED DATA PAYLOADS]\n"
                + _json.dumps(self.data_payloads, default=str, indent=2)[:3000]
            )
        if self.attachments:
            parts.append(
                f"[ATTACHMENTS ({len(self.attachments)})]\n"
                + "\n".join(f"- {a.get('name','?')}: {str(a.get('preview',''))[:200]}" for a in self.attachments[:10])
            )
        if self.user_context:
            parts.append(f"[USER CONTEXT]\n{self.user_context}")
        if self.notes:
            parts.append("[EXTRACTION NOTES]\n" + "\n".join(f"- {n}" for n in self.notes))
        full = "\n\n".join(parts)
        if len(full) > max_chars:
            full = full[:max_chars - 40] + "\n\n... [render_for_judge truncated]"
        return full

    def render_retrieval_context(self, max_chars: int = 8000) -> str:
        """Grounding text for faithfulness/hallucination/context precision.

        Tool evidence and structured payloads only — never the final answer,
        which is the text being judged against this context.
        """
        parts: list[str] = []
        if self.tool_outputs:
            tool_block = []
            for t in self.tool_outputs:
                name = t.get("name", "tool")
                content = t.get("content", "")
                if content:
                    tool_block.append(f"[TOOL EVIDENCE: {name}]\n{content}")
            if tool_block:
                parts.append("\n\n".join(tool_block))
        if self.data_payloads:
            import json as _json
            parts.append(
                "[STRUCTURED DATA PAYLOADS]\n"
                + _json.dumps(self.data_payloads, default=str, indent=2)[:3000]
            )
        if self.html_dashboards:
            parts.append(
                "[HTML DASHBOARDS RENDERED]\n"
                + _SECTION_SEPARATOR.join(self.html_dashboards)
            )
        if self.user_context:
            parts.append(f"[USER CONTEXT]\n{self.user_context}")
        full = _SECTION_SEPARATOR.join(parts)
        if len(full) > max_chars:
            full = full[:max_chars]
        return full


@runtime_checkable
class TraceAdapter(Protocol):
    """Each adapter converts a raw trace (request + response strings)
    into an `AgentOutput` the judge can score uniformly."""

    name: str

    def detect(self, raw_request: str, raw_response: str) -> bool:
        """Return True if this adapter recognizes the trace's shape.
        Registry tries adapters in priority order, first match wins."""
        ...

    def extract_user_question(self, raw_request: str, raw_response: str) -> str:
        """What did the user actually ask?"""
        ...

    def extract_agent_output(self, raw_request: str, raw_response: str) -> AgentOutput:
        """Full agent output — not just the final message."""
        ...


class BaseTraceAdapter:
    """Convenience base — subclasses override `detect` and
    `extract_agent_output`; `extract_user_question` has a sane default."""

    name: str = "base"

    def detect(self, raw_request: str, raw_response: str) -> bool:
        raise NotImplementedError

    def extract_user_question(self, raw_request: str, raw_response: str) -> str:
        raise NotImplementedError

    def extract_agent_output(self, raw_request: str, raw_response: str) -> AgentOutput:
        raise NotImplementedError
