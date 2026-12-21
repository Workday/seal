"""Trace adapters — pluggable extractors for different genai system shapes.

The agent-under-test produces trace payloads in idiosyncratic formats:
Magneto Companion emits a 9-message `{messages:[...]}` array where the
"answer" is split across tool-output messages + a final ai synthesis,
plus top-level `smol_agent_results` / `user_profile` / `conversation_id`
context. Other systems (raw LangChain, MLflow GenAI traces, OpenAI
Assistants) pack the same information differently.

A single hardcoded extractor that reads the last ai message drops 70%+
of the meaningful content on Magneto traces (measured: msg[3] task tool
output is 18KB of research, msg[8] final ai synthesis is 8KB — we were
sending only the 8KB to the judge). The pass-rate gap between our judge
(7%) and the user-thumbs-up-rate calibration (99% implicit acceptable)
is almost entirely explained by missing content, not criterion drift.

This package defines:
  - `AgentOutput`: dataclass the judge consumes — final_answer,
    tool_outputs, data_payloads, html_dashboards, attachments.
  - `TraceAdapter`: Protocol each adapter implements.
  - Registry: `detect_adapter(raw_request, raw_response)` returns the
    first adapter whose `detect()` matches; otherwise `GenericAdapter`.

Add a new agent's extractor by subclassing `BaseTraceAdapter`, defining
`detect()` + the extraction methods, and registering via `register()`.
"""
from .base import AgentOutput, BaseTraceAdapter, TraceAdapter
from .registry import detect_adapter, register
from .magneto_companion import MagnetoCompanionAdapter
from .agentforce_chat import AgentforceChatAdapter
from .langchain_generic import GenericLangChainAdapter

# Register adapters in priority order (most-specific first; Generic last).
# AgentforceChatAdapter sits before the generic LangChain fallback but
# after Magneto — both are specific, and their detect() shapes are
# disjoint (Magneto keys on smol_agent_* + deep_agent; Agentforce keys
# on the messaging-session envelope / chat-transcript shapes).
register(MagnetoCompanionAdapter())
register(AgentforceChatAdapter())
register(GenericLangChainAdapter())

__all__ = [
    "AgentOutput",
    "BaseTraceAdapter",
    "TraceAdapter",
    "detect_adapter",
    "register",
    "MagnetoCompanionAdapter",
    "AgentforceChatAdapter",
    "GenericLangChainAdapter",
]
