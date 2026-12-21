"""MLflow trace import service — pulls experiment traces from Databricks Unity Catalog.

Connects to Databricks MLflow tracking server, searches experiment traces,
and imports them into SEAL's MongoDB for use as:
  - Ground truth Q&A pairs (evaluation pipeline)
  - Test scenarios (IntellAgent dialog simulation)
  - Browsable production trace analysis
"""

import os
import random
from datetime import datetime
from core.time_utils import utc_now
from typing import Any, Dict, List, Optional
from urllib.parse import unquote

import mlflow
from mlflow.tracking import MlflowClient

from core import config
from core.mongo_db import MongoDB

TRACES_COLLECTION = "imported_traces"
SESSIONS_COLLECTION = "agent_sessions"
MONTHLY_IMPORT_JOBS_COLLECTION = "monthly_import_jobs"

OTEL_SPAN_KIND_ATTR = "openinference.span.kind"
ISO_TZ_SUFFIX = "+00:00"
MONGO_FIRST = "$first"
MONGO_SET = "$set"
MAX_DOC_BYTES = 15_000_000


def _truncate_trace_field(value, max_chars=10_000):
    """Truncate large string/dict fields to stay within MongoDB's 16MB BSON limit."""
    if value is None:
        return value
    if isinstance(value, str):
        return value[:max_chars] + "... [truncated]" if len(value) > max_chars else value
    if isinstance(value, dict):
        import json
        serialized = json.dumps(value, default=str)
        if len(serialized) > max_chars:
            return {"_truncated": True, "preview": serialized[:max_chars]}
        return value
    if isinstance(value, list):
        import json
        serialized = json.dumps(value, default=str)
        if len(serialized) > max_chars:
            return {"_truncated": True, "preview": serialized[:max_chars]}
        return value
    return value


def _has_lc_run_type(node, depth=0):
    if depth > 3 or not isinstance(node, dict):
        return False
    if node.get("run_type"):
        return True
    for child in node.get("child_runs") or []:
        if _has_lc_run_type(child, depth + 1):
            return True
    return False


def _has_openinference_span(node):
    if not isinstance(node, dict):
        return False
    attrs = node.get("attributes") or {}
    if isinstance(attrs, dict) and attrs.get(OTEL_SPAN_KIND_ATTR):
        return True
    if isinstance(attrs, list):
        for kv in attrs:
            if isinstance(kv, dict) and kv.get("key") == OTEL_SPAN_KIND_ATTR:
                return True
    return False


def _detect_trace_candidates(payload) -> List:
    """Normalise an uploaded payload to a short list of nodes to sniff."""
    if isinstance(payload, list):
        return payload[:5]
    if not isinstance(payload, dict):
        return []
    for key in ("runs", "run", "trace", "traces", "spans"):
        val = payload.get(key)
        if isinstance(val, list) and val:
            return val[:5]
        if isinstance(val, dict):
            return [val]
    return [payload]


def _detect_format_from_candidates(candidates: List) -> str:
    for node in candidates:
        if _has_lc_run_type(node):
            return "langchain"
        if _has_openinference_span(node):
            return "openinference"
    for node in candidates:
        if isinstance(node, dict) and node.get("spans") and node.get("trace_id"):
            return "mlflow"
    return "unknown"


def _lc_unwrap_run_node(node: dict) -> dict:
    if "run_type" in node:
        return node
    for key in ("run", "trace"):
        inner = node.get(key)
        if isinstance(inner, dict) and inner.get("run_type"):
            return inner
    return node


def _lc_walk_run_node(node, runs: List[dict], parent_id=None) -> None:
    """Depth-first append of a LangChain run node and its child_runs."""
    if not isinstance(node, dict):
        return
    node = _lc_unwrap_run_node(node)
    if "run_type" not in node:
        return
    node_copy = dict(node)
    node_copy.setdefault("parent_run_id", parent_id)
    children = node_copy.pop("child_runs", None) or []
    runs.append(node_copy)
    run_id = node_copy.get("id") or node_copy.get("run_id")
    for child in children:
        _lc_walk_run_node(child, runs, run_id)


def _lc_walk_payload_dict(payload_dict: dict, runs: List[dict]) -> None:
    """Walk the first of the runs/trace/run wrapper keys that carries runs."""
    for key in ("runs", "trace", "run"):
        val = payload_dict.get(key)
        if isinstance(val, list):
            for item in val:
                _lc_walk_run_node(item, runs)
            return
        if isinstance(val, dict):
            _lc_walk_run_node(val, runs)
            return
    _lc_walk_run_node(payload_dict, runs)


def _strip_question_topic_prefix(text: str) -> str:
    for prefix in (
        "tell me about ", "what is ", "what are ", "how to ",
        "how do i ", "how can i ", "give me ", "find ", "show me ",
        "explain ", "describe ", "can you ", "please ",
    ):
        if text.startswith(prefix):
            return text[len(prefix):]
    return text


def _content_from_output_string(parsed: str) -> Optional[str]:
    import re
    cleaned = re.sub(
        r'^\[\[\s*##\s*reasoning\s*##\s*\]\]\s*', '', parsed, flags=re.IGNORECASE,
    )
    if cleaned == parsed:
        return parsed
    lines = cleaned.split('\n')
    for i, line in enumerate(lines):
        if line.strip() and not line.strip().startswith(
            ('The user', 'I need to', 'Let me', 'They want')
        ):
            return '\n'.join(lines[i:]).strip()
    return cleaned.strip()


def _content_from_output_list(parsed: list) -> Optional[str]:
    import re
    text_parts = []
    for block in parsed:
        if isinstance(block, dict) and block.get("type") == "text":
            text_parts.append(block.get("text", ""))
        elif isinstance(block, str):
            cleaned = re.sub(
                r'^\[\[\s*##\s*reasoning\s*##\s*\]\].*?\n\n',
                '', block, flags=re.DOTALL | re.IGNORECASE,
            )
            if cleaned.strip():
                text_parts.append(cleaned.strip())
    return "\n".join(text_parts) if text_parts else None


def _content_from_lc_generations(parsed: dict, extract_fn) -> Optional[str]:
    gens = parsed.get("generations")
    if not isinstance(gens, list) or not gens:
        return None
    first_gen = gens[0]
    if not isinstance(first_gen, list) or not first_gen:
        return None
    text = first_gen[0].get("text", "")
    if not text:
        return None
    return extract_fn(text)


def _content_from_openai_choices(parsed: dict, extract_fn) -> Optional[str]:
    choices = parsed.get("choices")
    if not choices or not isinstance(choices[0], dict):
        return None
    msg = choices[0].get("message", {})
    content = msg.get("content", "")
    if not content:
        return None
    return extract_fn(content)


def _content_from_known_output_keys(parsed: dict) -> Optional[str]:
    for key in ("content", "output", "answer", "text", "response"):
        if key in parsed and parsed[key]:
            return str(parsed[key])
    return None


def _content_from_output_dict(parsed: dict, extract_fn) -> Optional[str]:
    from_generations = _content_from_lc_generations(parsed, extract_fn)
    if from_generations is not None:
        return from_generations
    if "messages" in parsed:
        content = TraceImportService._extract_last_message(
            parsed["messages"], {"assistant", "ai"},
        )
        if content:
            return content
    from_choices = _content_from_openai_choices(parsed, extract_fn)
    if from_choices is not None:
        return from_choices
    return _content_from_known_output_keys(parsed)


def _extract_content_from_output_value(out):
    """Extract text content from various LLM output formats."""
    parsed = TraceImportService._parse_json_field(out)
    if isinstance(parsed, str):
        return _content_from_output_string(parsed)
    if isinstance(parsed, list):
        return _content_from_output_list(parsed)
    if isinstance(parsed, dict):
        return _content_from_output_dict(parsed, _extract_content_from_output_value)
    return None


def _score_trace_qa_entry(
    entry: dict,
    idx: int,
    trace_tokens: set,
    min_score: float,
    score_fn,
) -> Optional[tuple]:
    if not isinstance(entry, dict):
        return None
    q = entry.get("question")
    if not isinstance(q, str) or not q.strip():
        return None
    cand_tokens = _tokenize_trace_input(q)
    try:
        raw_score = score_fn(trace_tokens, cand_tokens)
        score = float(raw_score)
    except (TypeError, ValueError):
        return None
    except Exception:
        return None
    if score < float(min_score):
        return None
    return (score, idx, entry)


def _build_trace_match_row(rank: int, score: float, entry: dict) -> Dict:
    entry_id = entry.get("_id") or entry.get("id")
    return {
        "question_set_entry_id": str(entry_id) if entry_id is not None else None,
        "question": entry.get("question", ""),
        "groundtruth": entry.get("groundtruth") or entry.get("response"),
        "score": round(score, 6),
        "rank": rank,
    }


def _shrink_doc_to_bson_limit(doc: dict, max_chars: int = 5000) -> None:
    """Aggressively truncate span fields so a doc fits under BSON limit."""
    for span in doc.get("spans", []):
        span["inputs"] = _truncate_trace_field(span.get("inputs"), 2000)
        span["outputs"] = _truncate_trace_field(span.get("outputs"), 2000)
        span["attributes"] = _truncate_trace_field(span.get("attributes"), 1000)
    doc["request"] = _truncate_trace_field(doc.get("request"), max_chars)
    doc["response"] = _truncate_trace_field(doc.get("response"), max_chars)


def _ensure_docs_under_bson_limit(docs: list) -> list:
    import json as _json
    safe_docs = []
    for doc in docs:
        if len(_json.dumps(doc, default=str).encode()) > MAX_DOC_BYTES:
            _shrink_doc_to_bson_limit(doc)
        safe_docs.append(doc)
    return safe_docs


def _recent_full_months(n: int) -> list[str]:
    """Return the last N fully-completed calendar months as YYYY-MM,
    newest-first. "Fully completed" excludes the current month so the
    trajectory doesn't show a half-populated final bucket.
    """
    today = utc_now()
    year, month = today.year, today.month - 1
    if month == 0:
        year -= 1
        month = 12
    out: list[str] = []
    for _ in range(n):
        out.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            year -= 1
            month = 12
    return out


def _register_collection_marker(db, *, collection_id: str, import_id: str,
                                source_tag: str = "", user_name: str = "") -> None:
    """Upsert an `input_documents` marker so a trace import shows up in the
    Collections screen as a folder holding this dataset.

    Idempotent on (collection_id, file_id) — the same key convert_to_ground_truth
    uses, so a later convert upserts this same doc rather than duplicating it.
    Collection = meta unit; multiple imports/files can share a collection_id.
    """
    docs_col = db.get_collection(config.input_documents_collection)
    marker_id = f"trace:{import_id}"
    docs_col.update_one(
        {"collection_id": collection_id, "file_id": marker_id},
        {MONGO_SET: {
            "collection_id": collection_id,
            "file_id": marker_id,
            "file_name": f"{import_id} (traces)",
            "folder_name": marker_id,
            "source": "trace_import",
            "source_tag": source_tag,
            "user_name": user_name,
            "file_timestamp": utc_now().isoformat(),
        }},
        upsert=True,
    )


def _is_retrieval_span(span: dict) -> bool:
    span_type = (span.get("span_type") or "").upper()
    span_name = span.get("name") or ""
    if span_type == "RETRIEVER":
        return True
    return (
        span_type in ("TOOL", "UNKNOWN")
        and span_name.lower().startswith(("retrie", "retrie"))
    )


def _stringify_trace_blob(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict) and value.get("preview"):
        return str(value.get("preview") or "")
    import json as _json
    try:
        return _json.dumps(value, default=str)
    except (TypeError, ValueError):
        return str(value)


def _messages_from_trace_doc(doc: dict) -> list:
    """Parse LangChain/Magneto `messages` from request/response, including truncated JSON."""
    raw_response = _stringify_trace_blob(doc.get("response"))
    msgs = _parse_complete_messages(raw_response)
    if msgs:
        return msgs
    raw_request = _stringify_trace_blob(doc.get("request"))
    msgs = _parse_complete_messages(raw_request)
    if msgs:
        return msgs
    import json as _json
    for raw in (raw_response, raw_request):
        if not raw:
            continue
        try:
            parsed = _json.loads(raw)
        except (TypeError, ValueError, _json.JSONDecodeError):
            continue
        if isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
            return [m for m in parsed["messages"] if isinstance(m, dict)]
    return []


def _span_msg_role(message: dict) -> str:
    return (message.get("type") or message.get("role") or "").lower()


def _clip_span_io(value, max_chars: int = 4000):
    if value is None:
        return ""
    if not isinstance(value, str):
        import json as _json
        try:
            value = _json.dumps(value, default=str)
        except (TypeError, ValueError):
            value = str(value)
    if len(value) > max_chars:
        return value[:max_chars] + "\n... [truncated]"
    return value


def synthesize_spans_from_messages(doc: dict) -> list:
    """Build SEAL span dicts from Magneto/LangChain messages when MLflow spans are empty.

    UC/SQL imports store `include_spans=False`, so SPAN TREE has nothing to
    render unless we reconstruct TOOL / AGENT / CHAT_MODEL spans from the
    conversation payload.
    """
    msgs = _messages_from_trace_doc(doc)
    if not msgs:
        return []

    ts_ms = int(doc.get("timestamp") or 0)
    duration_ms = int(doc.get("execution_duration_ms") or max(len(msgs), 1) * 50)
    start_ns = ts_ms * 1_000_000 if ts_ms else 0
    end_ns_total = start_ns + max(duration_ms, 1) * 1_000_000
    step_ns = max((end_ns_total - start_ns) // max(len(msgs) + 1, 1), 1_000_000)

    root_id = "span-agent"
    spans: List[dict] = [{
        "span_id": root_id,
        "parent_id": None,
        "name": "agent",
        "span_type": "AGENT",
        "status": "OK",
        "start_time_ns": start_ns,
        "end_time_ns": end_ns_total,
        "inputs": _clip_span_io(doc.get("extracted_input") or doc.get("request_preview")),
        "outputs": _clip_span_io(doc.get("extracted_response") or doc.get("response_preview")),
        "attributes": {"synthetic": True, "source": "trace_messages"},
    }]

    last_ai_id = root_id
    tool_parent_by_id: dict = {}
    cursor_ns = start_ns

    for i, message in enumerate(msgs):
        if not isinstance(message, dict):
            continue
        role = _span_msg_role(message)
        span_id = f"span-msg-{i}"
        span_start = cursor_ns
        span_end = cursor_ns + step_ns
        cursor_ns = span_end
        content = message.get("content")
        name = message.get("name") or role or "span"

        if role in ("human", "user"):
            spans.append({
                "span_id": span_id,
                "parent_id": root_id,
                "name": "user",
                "span_type": "CHAIN",
                "status": "OK",
                "start_time_ns": span_start,
                "end_time_ns": span_end,
                "inputs": _clip_span_io(content),
                "outputs": "",
                "attributes": {"synthetic": True, "role": role},
            })
            continue

        if role in ("ai", "assistant"):
            tool_calls = message.get("tool_calls") or []
            if not isinstance(tool_calls, list):
                tool_calls = []
            span_type = "AGENT" if tool_calls else "CHAT_MODEL"
            spans.append({
                "span_id": span_id,
                "parent_id": root_id,
                "name": name or "assistant",
                "span_type": span_type,
                "status": "OK",
                "start_time_ns": span_start,
                "end_time_ns": span_end,
                "inputs": _clip_span_io(message.get("tool_calls") or ""),
                "outputs": _clip_span_io(content),
                "attributes": {
                    "synthetic": True,
                    "role": role,
                    "tool_call_count": len(tool_calls),
                },
            })
            last_ai_id = span_id
            for tc in tool_calls:
                if isinstance(tc, dict) and tc.get("id"):
                    tool_parent_by_id[str(tc["id"])] = span_id
            continue

        if role == "tool":
            call_id = message.get("tool_call_id") or message.get("id")
            parent_id = tool_parent_by_id.get(str(call_id) if call_id else "", last_ai_id)
            spans.append({
                "span_id": span_id,
                "parent_id": parent_id,
                "name": name or "tool",
                "span_type": "TOOL",
                "status": "OK",
                "start_time_ns": span_start,
                "end_time_ns": span_end,
                "inputs": _clip_span_io(message.get("args") or message.get("tool_call_id")),
                "outputs": _clip_span_io(content),
                "attributes": {
                    "synthetic": True,
                    "role": "tool",
                    "tool_call_id": call_id,
                },
            })

    return spans


def ensure_trace_spans(doc: Optional[dict]) -> Optional[dict]:
    """If a stored import has empty `spans`, attach a synthetic span tree."""
    if not doc:
        return doc
    if doc.get("spans"):
        return doc
    synthesized = synthesize_spans_from_messages(doc)
    if synthesized:
        doc["spans"] = synthesized
    return doc


def _parse_complete_messages(raw: str) -> list:
    """Collect fully-parsed message objects from a possibly truncated JSON blob.

    UC / SQL imports cap `response` (~50k) with a `trace-size guard` suffix,
    which breaks json.loads and made detect_adapter return None.
    """
    import json as _json
    if not isinstance(raw, str) or not raw:
        return []
    idx = raw.find('"messages"')
    if idx < 0:
        return []
    bracket = raw.find("[", idx)
    if bracket < 0:
        return []
    decoder = _json.JSONDecoder()
    msgs: List[dict] = []
    i = bracket + 1
    n = len(raw)
    while i < n:
        while i < n and raw[i] in " \n\r\t,":
            i += 1
        if i >= n or raw[i] == "]":
            break
        try:
            obj, end = decoder.raw_decode(raw, i)
        except _json.JSONDecodeError:
            break
        if isinstance(obj, dict):
            msgs.append(obj)
        i = end
    return msgs


def _adapter_envelope_from_messages(msgs: list) -> str:
    import json as _json
    return _json.dumps({
        "messages": msgs,
        "smol_agent_results": [],
        "smol_agent_collections": [],
    })


def _adapter_retrieval_fallback(doc: dict, max_chars: int) -> tuple:
    """When spans are empty, recover grounding context from the trace adapter."""
    raw_request = _stringify_trace_blob(doc.get("request"))
    raw_response = _stringify_trace_blob(doc.get("response"))
    if not raw_response:
        return "", ""
    try:
        from services.trace_adapters import detect_adapter
        adapter = detect_adapter(raw_request, raw_response)
        if adapter is None:
            msgs = _parse_complete_messages(raw_response)
            if not msgs:
                return "", ""
            raw_response = _adapter_envelope_from_messages(msgs)
            adapter = detect_adapter(raw_request, raw_response)
        if adapter is None:
            return "", ""
        agent_out = adapter.extract_agent_output(raw_request, raw_response)
        return (
            agent_out.render_retrieval_context(max_chars=max_chars),
            agent_out.final_answer or "",
        )
    except Exception:
        return "", ""


def _parse_retriever_output_docs(outputs) -> List[dict]:
    """Parse retriever/tool span outputs into document dicts."""
    import json
    import re

    if not outputs:
        return []
    if isinstance(outputs, str):
        try:
            parsed = json.loads(outputs)
            if isinstance(parsed, list):
                return [p for p in parsed if isinstance(p, dict)]
            if isinstance(parsed, dict):
                return [parsed]
        except json.JSONDecodeError:
            m = re.search(r'"(?:content|page_content|text)"\s*:\s*"', outputs)
            if m:
                tail = outputs[m.end():]
                tail = re.sub(r'\s*\[truncated\]\s*$', '', tail)
                tail = re.sub(r'"\s*\}\s*$', '', tail)
                tail = (
                    tail.replace('\\n', '\n')
                    .replace('\\t', '\t')
                    .replace('\\"', '"')
                    .replace('\\\\', '\\')
                )
                return [{"page_content": tail}]
            return [{"page_content": outputs}]
        return []
    if isinstance(outputs, list):
        return [o for o in outputs if isinstance(o, dict)]
    if isinstance(outputs, dict):
        return [outputs]
    return []


def _append_unique_retrieval_docs(
    docs: List[dict],
    seen: set,
    parts: List[str],
    total_chars: int,
    max_chars: int,
) -> tuple:
    """Append deduplicated page_content chunks; return (span_chars, total_chars, limit_hit)."""
    span_chars = 0
    limit_hit = False
    for d in docs:
        content = d.get("page_content") or d.get("content") or d.get("text") or ""
        if not isinstance(content, str):
            content = str(content)
        content = content.strip()
        if not content:
            continue
        key = content[:200]
        if key in seen:
            continue
        seen.add(key)
        parts.append(content)
        span_chars += len(content)
        total_chars += len(content)
        if total_chars >= max_chars:
            limit_hit = True
            break
    return span_chars, total_chars, limit_hit


def _resolve_convert_ids(params: dict) -> tuple:
    """Derive question_set_id and collection_id from convert params."""
    import_id = params.get("import_id")
    trace_ids = params.get("trace_ids")
    source_tag = params.get("source_tag")
    question_set_id = params.get("question_set_id")
    collection_id = params.get("collection_id")
    if not question_set_id:
        base = import_id or source_tag or (trace_ids[0] if trace_ids else "traces")
        question_set_id = f"qs-{base}"
    if not collection_id:
        collection_id = import_id or source_tag or question_set_id
    return question_set_id, collection_id


def _load_traces_for_convert(
    col,
    import_id: Optional[str],
    source_tag: Optional[str],
    trace_ids: Optional[list],
) -> tuple:
    """Load traces for ground-truth conversion; return (traces, error_dict)."""
    if import_id:
        return list(col.find({"import_id": import_id})), None
    if source_tag:
        return list(col.find({"tags.source_tag": source_tag})), None
    if trace_ids:
        return list(col.find({"trace_id": {"$in": trace_ids}})), None
    return [], {"error": "import_id, source_tag or trace_ids is required"}


def _build_qa_pair_doc(
    item: dict,
    index: int,
    *,
    blank_gt: bool,
    groundtruth_mode: str,
    collection_id: str,
    question_set_id: str,
    topic_name: str,
    user_name: str,
) -> dict:
    return {
        "question": item["question"],
        "groundtruth": "" if blank_gt else item["response"],
        "collection_id": collection_id,
        "question_set_id": question_set_id,
        "question_number": index + 1,
        "topic_name": topic_name,
        "hierarchical_topics": {},
        "quality": 1.0,
        "coverage": 1.0,
        "gramatical_accuracy": 1.0,
        "source": "mlflow_trace",
        "groundtruth_mode": groundtruth_mode,
        "needs_review": blank_gt,
        "source_trace_id": item["trace_id"],
        "source_import_id": item["import_id"],
        "creation_date": utc_now(),
        "user_name": user_name,
    }


def _unwrap_otel_attr_value(v: Any) -> Any:
    if isinstance(v, dict):
        for typed in ("stringValue", "intValue", "doubleValue", "boolValue", "arrayValue"):
            if typed in v:
                return v[typed]
    return v


def _trace_id_lookup_candidates(trace_id: str) -> List[str]:
    """IDs users click in the UI often include a `trace:` prefix and slashes.

    Databricks stores `trace:/catalog.schema.table/<hex>`; some imports store
    only the hex (or the path without `trace:`). Agent-eval 404s when the
    POST body uses one form and Mongo has the other.
    """
    raw = (trace_id or "").strip()
    if not raw:
        return []
    decoded = unquote(raw)
    candidates: List[str] = []
    for tid in (raw, decoded):
        if tid and tid not in candidates:
            candidates.append(tid)
        stripped = tid[6:] if tid.startswith("trace:") else tid
        if stripped.startswith("/"):
            stripped = stripped[1:]
        if stripped and stripped not in candidates:
            candidates.append(stripped)
        if "/" in stripped:
            tail = stripped.rsplit("/", 1)[-1]
            if tail and tail not in candidates:
                candidates.append(tail)
    return candidates


class TraceImportService:
    """Import and manage MLflow experiment traces from Databricks Unity Catalog."""

    def __init__(self):
        self.db = MongoDB()
        self._client = None

    @property
    def client(self) -> MlflowClient:
        """Lazy-init MLflow client pointing at Databricks tracking server."""
        if self._client is None:
            tracking_uri = f"databricks"
            os.environ.setdefault("DATABRICKS_HOST", config.databricks_hostname)
            if config.mlflow_tracing_sql_warehouse_id:
                os.environ.setdefault(
                    "MLFLOW_TRACING_SQL_WAREHOUSE_ID",
                    config.mlflow_tracing_sql_warehouse_id,
                )
            if config.api_key:
                # MLflow reads DATABRICKS_TOKEN; always derive from DATABRICKS_API_KEY
                # so a stale shell-level DATABRICKS_TOKEN cannot shadow .env.
                os.environ["DATABRICKS_TOKEN"] = config.api_key
                # search_traces() spins up WorkspaceClient() internally to verify the
                # SQL warehouse; with GTM OAuth creds also in .env that client sees
                # both PAT and OAuth and raises. Force PAT when we have one.
                os.environ["DATABRICKS_AUTH_TYPE"] = "pat"
            mlflow.set_tracking_uri(tracking_uri)
            self._client = MlflowClient(tracking_uri=tracking_uri)
        return self._client

    # ------------------------------------------------------------------
    # Experiment discovery
    # ------------------------------------------------------------------

    def list_experiments(self) -> List[dict]:
        """List MLflow experiments visible to the configured Databricks workspace."""
        experiments = self.client.search_experiments()
        return [
            {
                "experiment_id": exp.experiment_id,
                "name": exp.name,
                "artifact_location": exp.artifact_location,
                "lifecycle_stage": exp.lifecycle_stage,
                "tags": dict(exp.tags) if exp.tags else {},
            }
            for exp in experiments
        ]

    # ------------------------------------------------------------------
    # Trace search & preview
    # ------------------------------------------------------------------

    def search_traces(
        self,
        experiment_ids: List[str],
        filter_string: str = None,
        max_results: int = 50,
        duration_min_ms: int = None,
        duration_max_ms: int = None,
        time_from: str = None,
        time_to: str = None,
        sample_size: int = None,
        sample_seed: int = None,
    ) -> List[dict]:
        """Search traces with optional duration/time filters and random sampling."""
        # Fetch more than needed when post-filtering, so we have enough to sample from
        fetch_limit = max_results * 3 if (duration_min_ms or duration_max_ms or time_from or time_to) else max_results
        traces = self.client.search_traces(
            experiment_ids=experiment_ids,
            filter_string=filter_string,
            max_results=min(fetch_limit, 1000),
            include_spans=False,
        )
        results = [self._trace_info_to_dict(t) for t in traces]
        results = self._apply_filters(results, duration_min_ms, duration_max_ms, time_from, time_to)
        results = self._apply_sampling(results, sample_size, sample_seed)
        return results[:max_results]

    def get_trace_detail(self, trace_id: str) -> dict:
        """Get full trace with all spans."""
        trace = self.client.get_trace(trace_id, display=False)
        return self._trace_to_dict(trace)

    # ------------------------------------------------------------------
    # Import traces into MongoDB
    # ------------------------------------------------------------------

    def import_traces(self, params: dict) -> dict:
        """Import traces from MLflow experiments into SEAL MongoDB.

        Args:
            params: {
                experiment_ids: list[str],
                filter_string: str (optional MLflow filter),
                max_results: int (default 100),
                import_name: str (label for this import batch),
                user_name: str,
            }

        Returns:
            dict with import_id, count, status
        """
        experiment_ids = params.get("experiment_ids", [])
        if not experiment_ids:
            return {"error": "experiment_ids is required"}

        filter_string = params.get("filter_string")
        max_results = params.get("max_results", 100)
        import_name = params.get("import_name", f"import-{utc_now().isoformat()}")
        user_name = params.get("user_name", "")
        duration_min_ms = params.get("duration_min_ms")
        duration_max_ms = params.get("duration_max_ms")
        time_from = params.get("time_from")
        time_to = params.get("time_to")
        sample_size = params.get("sample_size")
        sample_seed = params.get("sample_seed")

        # Step 1: Fetch trace metadata WITHOUT spans to avoid Databricks inline byte limit
        fetch_limit = max_results * 3 if (duration_min_ms or duration_max_ms or time_from or time_to) else max_results
        traces = self.client.search_traces(
            experiment_ids=experiment_ids,
            filter_string=filter_string,
            max_results=min(fetch_limit, 1000),
            include_spans=False,
        )

        # Post-filter and sample using trace info dicts for uniform logic
        if traces and (duration_min_ms or duration_max_ms or time_from or time_to or sample_size):
            info_dicts = [self._trace_info_to_dict(t) for t in traces]
            info_dicts = self._apply_filters(info_dicts, duration_min_ms, duration_max_ms, time_from, time_to)
            info_dicts = self._apply_sampling(info_dicts, sample_size, sample_seed)
            info_dicts = info_dicts[:max_results]
            keep_ids = {d["trace_id"] for d in info_dicts}
            traces = [t for t in traces if t.info.request_id in keep_ids]
        else:
            traces = traces[:max_results]

        if not traces:
            return {"status": "empty", "count": 0, "message": "No traces found matching criteria"}

        import_id = f"imp-{utc_now().strftime('%Y%m%d%H%M%S')}"
        col = self.db.get_collection(TRACES_COLLECTION)
        docs = [
            self._prepare_import_doc(
                trace, import_id, import_name, user_name, experiment_ids,
            )
            for trace in traces
        ]
        safe_docs = _ensure_docs_under_bson_limit(docs)
        col.insert_many(safe_docs)

        return {
            "status": "imported",
            "import_id": import_id,
            "import_name": import_name,
            "count": len(safe_docs),
        }

    def _prepare_import_doc(
        self,
        trace,
        import_id: str,
        import_name: str,
        user_name: str,
        experiment_ids: list,
    ) -> dict:
        """Fetch full trace, extract text, truncate, and attach import metadata."""
        try:
            full_trace = self.client.get_trace(trace.info.request_id, display=False)
            doc = self._trace_to_dict_raw(full_trace)
        except Exception:
            doc = self._trace_to_dict_raw(trace)
        doc["request_preview"] = trace.info.request_preview
        doc["response_preview"] = trace.info.response_preview
        doc["extracted_input"] = self._extract_user_input(doc)
        doc["extracted_response"] = self._extract_agent_response(doc)
        doc["request"] = self._truncate_field(doc.get("request"))
        doc["response"] = self._truncate_field(doc.get("response"))
        for span in doc.get("spans", []):
            span["inputs"] = self._truncate_field(span.get("inputs"))
            span["outputs"] = self._truncate_field(span.get("outputs"))
            span["attributes"] = self._truncate_field(span.get("attributes"))
        doc["import_id"] = import_id
        doc["import_name"] = import_name
        doc["imported_at"] = utc_now()
        doc["imported_by"] = user_name
        doc["experiment_ids"] = experiment_ids
        return doc

    # ------------------------------------------------------------------
    # ADR-030: prod-validation monthly reservoir sampling
    # ------------------------------------------------------------------

    def begin_monthly_import_job(self, params: dict) -> dict:
        """Register a monthly-import job (synchronous) and return the
        projected month list + job_id. The actual fetch happens in
        `run_monthly_import_job()` scheduled via BackgroundTasks so the
        HTTP caller gets an immediate 202.
        """
        import uuid
        samples_per_month = int(params.get("samples_per_month", 1500))
        months_back = int(params.get("months_back", 12))
        seed = int(params.get("seed", 42))
        source_tag = params.get("source_tag", "magneto-prod")
        # collection_id = folder the dataset lives in; default to source_tag.
        collection_id = params.get("collection_id") or source_tag
        user_name = params.get("user_name", "")
        http_path = params.get("warehouse_http_path") or None

        months = _recent_full_months(months_back)
        job_id = f"mimp-{utc_now().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"

        progress = {m: "pending" for m in months}
        self.db.get_collection(MONTHLY_IMPORT_JOBS_COLLECTION).insert_one({
            "job_id": job_id,
            "status": "queued",
            "months": months,
            "samples_per_month": samples_per_month,
            "seed": seed,
            "source_tag": source_tag,
            "collection_id": collection_id,
            "user_name": user_name,
            "warehouse_http_path": http_path,
            "started_at": utc_now(),
            "finished_at": None,
            "progress": progress,
            "counts": {},
            "errors": {},
        })
        return {"job_id": job_id, "projected_imports": months,
                "source_tag": source_tag, "collection_id": collection_id}

    def run_monthly_import_job(self, job_id: str) -> None:
        """Execute a previously-registered monthly-import job. Runs inline
        in the current process (invoked via BackgroundTasks or directly
        for testing). Safe to retry — individual monthly batches are
        idempotent via the deterministic `imp-YYYYMM-prod-<source_tag>`
        import_id.
        """
        jobs_col = self.db.get_collection(MONTHLY_IMPORT_JOBS_COLLECTION)
        traces_col = self.db.get_collection(TRACES_COLLECTION)

        job = jobs_col.find_one({"job_id": job_id})
        if not job:
            return

        jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {"status": "running"}})

        try:
            from services.databricks_query_service import DatabricksQueryService
        except ImportError as exc:
            jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {
                "status": "failed",
                "finished_at": utc_now(),
                "errors": {"setup": f"databricks-sql-connector not installed: {exc}"},
            }})
            return

        dbx = DatabricksQueryService(http_path=job.get("warehouse_http_path"))
        months = job["months"]
        samples_per_month = job["samples_per_month"]
        seed = job["seed"]
        source_tag = job.get("source_tag", "magneto-prod")
        collection_id = job.get("collection_id") or source_tag
        user_name = job.get("user_name", "")

        try:
            for year_month in months:
                self._import_monthly_batch(
                    job_id=job_id,
                    year_month=year_month,
                    jobs_col=jobs_col,
                    traces_col=traces_col,
                    dbx=dbx,
                    samples_per_month=samples_per_month,
                    seed=seed,
                    source_tag=source_tag,
                    collection_id=collection_id,
                    user_name=user_name,
                )

            jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {
                "status": "done",
                "finished_at": utc_now(),
            }})
        finally:
            dbx.close()

    def _import_monthly_batch(
        self,
        *,
        job_id: str,
        year_month: str,
        jobs_col,
        traces_col,
        dbx,
        samples_per_month: int,
        seed: int,
        source_tag: str,
        collection_id: str,
        user_name: str,
    ) -> None:
        """Import one calendar month of prod traces (idempotent per import_id)."""
        jobs_col.update_one(
            {"job_id": job_id},
            {MONGO_SET: {f"progress.{year_month}": "importing"}},
        )
        try:
            human_labels = dbx.fetch_human_labels_for_month(year_month)
            jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {
                f"label_lookup_size.{year_month}": len(human_labels),
            }})
        except Exception as exc:
            human_labels = {}
            jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {
                f"label_lookup_errors.{year_month}": f"{type(exc).__name__}: {exc}",
            }})

        try:
            rows = dbx.sample_traces_by_month(year_month, samples_per_month, seed)
        except Exception as exc:
            jobs_col.update_one({"job_id": job_id}, {MONGO_SET: {
                f"progress.{year_month}": "failed",
                f"errors.{year_month}": f"{type(exc).__name__}: {exc}",
            }})
            return

        import_id = f"imp-{year_month}-prod-{source_tag}"
        traces_col.delete_many({"import_id": import_id})

        docs = []
        for row in rows:
            doc = self._build_monthly_trace_doc(
                row,
                human_labels=human_labels,
                import_id=import_id,
                year_month=year_month,
                seed=seed,
                source_tag=source_tag,
                collection_id=collection_id,
            )
            docs.append(doc)

        if docs:
            import json as _json
            for doc in docs:
                if len(_json.dumps(doc, default=str).encode()) > MAX_DOC_BYTES:
                    _shrink_doc_to_bson_limit(doc)
            traces_col.insert_many(docs)
            _register_collection_marker(
                self.db,
                collection_id=collection_id,
                import_id=import_id,
                source_tag=source_tag,
                user_name=user_name,
            )

        jobs_col.update_one(
            {"job_id": job_id},
            {MONGO_SET: {
                f"progress.{year_month}": "done",
                f"counts.{year_month}": len(docs),
            }},
        )

    def _build_monthly_trace_doc(
        self,
        row: dict,
        *,
        human_labels: dict,
        import_id: str,
        year_month: str,
        seed: int,
        source_tag: str,
        collection_id: str,
    ) -> dict:
        """Shape one Databricks SQL row into a Mongo trace document."""
        from services.databricks_query_service import DatabricksQueryService

        doc = DatabricksQueryService._sql_row_to_trace_doc(row, human_labels=human_labels)
        if not doc.get("extracted_input"):
            doc["extracted_input"] = self._extract_user_input(doc)
        if not doc.get("extracted_response"):
            doc["extracted_response"] = self._extract_agent_response(doc)
        doc["request"] = self._truncate_field(doc.get("request"), max_chars=2_000_000)
        doc["response"] = self._truncate_field(doc.get("response"), max_chars=2_000_000)
        for span in doc.get("spans", []):
            span["inputs"] = self._truncate_field(span.get("inputs"))
            span["outputs"] = self._truncate_field(span.get("outputs"))
            span["attributes"] = self._truncate_field(span.get("attributes"))
        doc["import_id"] = import_id
        doc["import_name"] = f"prod-trajectory-{year_month}"
        doc["imported_at"] = utc_now()
        doc["imported_by"] = "monthly-sampler"
        doc["experiment_ids"] = [f"databricks_sql_unified:{source_tag}"]
        doc["collection_id"] = collection_id
        existing_tags = doc.get("tags") or {}
        existing_tags.update({
            "source": "databricks_sql",
            "month_bucket": year_month,
            "sampling_seed": str(seed),
            "source_tag": source_tag,
            "collection_id": collection_id,
        })
        doc["tags"] = existing_tags
        return doc

    def get_monthly_import_job(self, job_id: str) -> Optional[dict]:
        doc = self.db.get_collection(MONTHLY_IMPORT_JOBS_COLLECTION).find_one(
            {"job_id": job_id}, {"_id": 0}
        )
        if not doc:
            return None
        for key in ("started_at", "finished_at"):
            if doc.get(key) and hasattr(doc[key], "isoformat"):
                doc[key] = doc[key].isoformat()
        return doc

    # ------------------------------------------------------------------
    # Upload + auto-detect external trace formats (ADR-021 Phase 3)
    # ------------------------------------------------------------------

    def detect_trace_format(self, payload) -> str:
        """Sniff the shape of an uploaded trace payload.

        Returns one of: "langchain" | "openinference" | "mlflow" | "unknown".

        Detection is structural, not by filename or Content-Type:
        - **langchain/langsmith**: presence of `run_type` on any sampled node
          (flat list, dict with `runs`, or nested `child_runs` tree). This
          covers both LangSmith export JSON and LangChain callback dumps.
        - **openinference**: presence of `attributes["openinference.span.kind"]`,
          or OTLP-shaped `resourceSpans` / `scopeSpans` wrappers.
        - **mlflow**: already-SEAL-shaped doc with `spans[*].span_type` plus a
          `trace_id` that looks like MLflow (starts with `trace:/` or `tr-`).
        """
        if not payload:
            return "unknown"
        if isinstance(payload, dict) and (
            "resourceSpans" in payload or "scopeSpans" in payload
        ):
            return "openinference"
        candidates = _detect_trace_candidates(payload)
        if not candidates:
            return "unknown"
        return _detect_format_from_candidates(candidates)

    def import_uploaded_traces(self, params: dict) -> dict:
        """Persist an uploaded trace payload (LangChain / OpenInference / MLflow)
        into the `imported_traces` collection.

        Args:
            params: {
                payload: list | dict — the raw trace JSON as uploaded,
                format: str (optional) — override detection
                        ("langchain" | "openinference" | "mlflow"),
                import_name: str,
                user_name: str,
            }

        Returns: {status, import_id, count, format, skipped}.
        """
        payload = params.get("payload")
        if payload is None:
            return {"error": "payload is required"}

        fmt = params.get("format") or self.detect_trace_format(payload)
        if fmt == "unknown":
            return {
                "error": (
                    "Could not detect trace format. Expected LangChain/LangSmith "
                    "run JSON, OpenInference/OpenTelemetry spans, or a SEAL "
                    "MLflow-shaped export."
                )
            }

        import_name = params.get("import_name") or (
            f"uploaded-{fmt}-{utc_now().strftime('%Y%m%d%H%M%S')}"
        )
        user_name = params.get("user_name", "")
        import_id = f"imp-{utc_now().strftime('%Y%m%d%H%M%S')}"

        trace_docs = self._convert_upload_payload(payload, fmt)
        if isinstance(trace_docs, dict):
            return trace_docs

        if not trace_docs:
            return {"status": "empty", "count": 0, "message": "No convertible traces in payload"}

        col = self.db.get_collection(TRACES_COLLECTION)
        now = utc_now()
        skipped = 0
        docs = []
        for doc in trace_docs:
            prepared = self._prepare_uploaded_trace_doc(
                doc, import_id=import_id, import_name=import_name,
                user_name=user_name, fmt=fmt, now=now,
            )
            if prepared is None:
                skipped += 1
                continue
            docs.append(prepared)

        if docs:
            col.insert_many(docs)

        return {
            "status": "imported",
            "import_id": import_id,
            "import_name": import_name,
            "count": len(docs),
            "skipped": skipped,
            "format": fmt,
        }

    def _convert_upload_payload(self, payload, fmt: str):
        converters = {
            "langchain": self._convert_langchain_payload,
            "openinference": self._convert_openinference_payload,
            "mlflow": self._normalise_mlflow_payload,
        }
        convert = converters.get(fmt)
        if convert is None:
            return {"error": f"Unsupported format: {fmt}"}
        return convert(payload)

    def _prepare_uploaded_trace_doc(
        self, doc: dict, *, import_id: str, import_name: str,
        user_name: str, fmt: str, now: datetime,
    ) -> Optional[dict]:
        if not doc.get("trace_id"):
            return None
        doc.setdefault("extracted_input", self._extract_user_input(doc))
        doc.setdefault("extracted_response", self._extract_agent_response(doc))
        doc["request"] = self._truncate_field(doc.get("request"))
        doc["response"] = self._truncate_field(doc.get("response"))
        for span in doc.get("spans") or []:
            span["inputs"] = self._truncate_field(span.get("inputs"))
            span["outputs"] = self._truncate_field(span.get("outputs"))
            span["attributes"] = self._truncate_field(span.get("attributes"))
        doc["import_id"] = import_id
        doc["import_name"] = import_name
        doc["imported_at"] = now
        doc["imported_by"] = user_name
        doc["experiment_ids"] = []
        doc.setdefault("source_format", fmt)
        tags = doc.setdefault("tags", {})
        if isinstance(tags, dict):
            tags.setdefault("source_format", fmt)
            tags.setdefault("upload_origin", "file_upload")
        return doc

    # ----- LangChain / LangSmith conversion -----

    _LC_RUN_TYPE_TO_SPAN_TYPE = {
        "llm": "LLM",
        "chat_model": "CHAT_MODEL",
        "chain": "CHAIN",
        "tool": "TOOL",
        "retriever": "RETRIEVER",
        "parser": "PARSER",
        "prompt": "PROMPT",
        "embedding": "EMBEDDING",
        "agent": "AGENT",
    }

    @staticmethod
    def _iso_to_ns(value) -> Optional[int]:
        """Parse ISO-8601 / numeric timestamps into nanoseconds since epoch."""
        if value is None:
            return None
        if isinstance(value, (int, float)):
            # Heuristic: treat as ms if < 10^13, else ns
            v = int(value)
            return v * 1_000_000 if v < 10**13 else v
        if isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value.replace("Z", ISO_TZ_SUFFIX))
                return int(dt.timestamp() * 1_000_000_000)
            except ValueError:
                return None
        return None

    def _flatten_lc_runs(self, payload) -> List[dict]:
        """Flatten a LangChain payload (list / dict / nested child_runs) into a
        list of runs in depth-first order, linking parent_run_id when absent."""
        runs: List[dict] = []
        if isinstance(payload, list):
            for item in payload:
                _lc_walk_run_node(item, runs)
        elif isinstance(payload, dict):
            _lc_walk_payload_dict(payload, runs)
        return runs

    def _lc_resolve_root_key(self, run, by_id):
        tid = run.get("trace_id") or run.get("session_id")
        if tid:
            return tid
        current = run
        seen = set()
        while current and current.get("parent_run_id") and current.get("parent_run_id") in by_id:
            if current.get("id") in seen:
                break
            seen.add(current.get("id"))
            current = by_id[current["parent_run_id"]]
        return current.get("id") or current.get("run_id") or "anon"

    def _lc_langgraph_attributes(self, extra):
        attributes = {}
        md = (extra.get("metadata") or {}) if isinstance(extra, dict) else {}
        if not isinstance(md, dict):
            return attributes
        for src_key, dest_key in (
            ("langgraph_node", "langgraph_node"),
            ("langgraph_triggers", "langgraph_triggers"),
            ("thread_id", "thread_id"),
        ):
            if md.get(src_key):
                attributes[dest_key] = md[src_key]
        return attributes

    def _lc_run_to_span(self, run, by_id):
        rid = run.get("id") or run.get("run_id")
        run_type = (run.get("run_type") or "").lower()
        span_type = self._LC_RUN_TYPE_TO_SPAN_TYPE.get(run_type, run_type.upper() or "UNKNOWN")
        extra = run.get("extra") or {}
        serialized = run.get("serialized") or {}
        invocation = extra.get("invocation_params") or {}
        model_name = (
            invocation.get("model_name")
            or invocation.get("model")
            or (serialized.get("kwargs") or {}).get("model")
            or (serialized.get("kwargs") or {}).get("model_name")
        )
        attributes = {
            "langchain_run_type": run_type,
            "extra": extra,
            "serialized": serialized,
            **self._lc_langgraph_attributes(extra),
        }
        err = run.get("error")
        if err:
            attributes["error"] = err
        return {
            "span_id": rid,
            "parent_id": run.get("parent_run_id") if run.get("parent_run_id") in by_id else None,
            "name": run.get("name") or run_type,
            "span_type": span_type,
            "status": "ERROR" if err else "OK",
            "start_time_ns": self._iso_to_ns(run.get("start_time")),
            "end_time_ns": self._iso_to_ns(run.get("end_time")),
            "inputs": run.get("inputs"),
            "outputs": run.get("outputs"),
            "attributes": attributes,
            "model_name": model_name,
        }

    def _lc_build_trace_doc(self, trace_id, runs, by_id):
        spans = [self._lc_run_to_span(r, by_id) for r in runs]
        spans.sort(key=lambda s: s.get("start_time_ns") or 0)
        root_run = next(
            (r for r in runs if not r.get("parent_run_id") or r.get("parent_run_id") not in by_id),
            runs[0],
        )
        root = root_run or runs[0]
        start_ns = self._iso_to_ns(root.get("start_time"))
        end_ns = self._iso_to_ns(root.get("end_time"))
        timestamp_ms = (start_ns // 1_000_000) if start_ns else None
        duration_ms = None
        if start_ns is not None and end_ns is not None:
            duration_ms = max(0, int((end_ns - start_ns) / 1_000_000))
        return {
            "trace_id": str(trace_id),
            "experiment_id": None,
            "status": "ERROR" if root.get("error") else "OK",
            "timestamp": timestamp_ms,
            "execution_duration_ms": duration_ms,
            "request": root.get("inputs"),
            "response": root.get("outputs"),
            "request_preview": None,
            "response_preview": None,
            "token_usage": None,
            "cost": None,
            "tags": {"source_format": "langchain"},
            "spans": spans,
        }

    def _convert_langchain_payload(self, payload) -> List[dict]:
        """Group flattened LangChain runs by their top-level trace_id (falling
        back to per-root grouping) and produce SEAL-shaped trace documents."""
        flat = self._flatten_lc_runs(payload)
        if not flat:
            return []

        # Index runs by id → so we can resolve a top-level trace root per group
        by_id = {(r.get("id") or r.get("run_id")): r for r in flat if (r.get("id") or r.get("run_id"))}

        groups: Dict[str, List[dict]] = {}
        for run in flat:
            key = self._lc_resolve_root_key(run, by_id)
            groups.setdefault(key, []).append(run)

        return [self._lc_build_trace_doc(trace_id, runs, by_id) for trace_id, runs in groups.items()]

    # ----- OpenInference / OpenTelemetry conversion -----

    _OI_KIND_TO_SPAN_TYPE = {
        "LLM": "LLM",
        "CHAIN": "CHAIN",
        "TOOL": "TOOL",
        "RETRIEVER": "RETRIEVER",
        "EMBEDDING": "EMBEDDING",
        "AGENT": "AGENT",
        "RERANKER": "RERANKER",
        "GUARDRAIL": "GUARDRAIL",
    }

    @staticmethod
    def _oi_attrs_to_dict(attrs) -> dict:
        """OpenTelemetry attributes can arrive either as a dict or as the OTLP
        list-of-{key,value} shape. Normalise to a flat dict."""
        if isinstance(attrs, dict):
            return attrs
        if not isinstance(attrs, list):
            return {}
        out = {}
        for kv in attrs:
            if not isinstance(kv, dict):
                continue
            k = kv.get("key")
            v = _unwrap_otel_attr_value(kv.get("value"))
            if k:
                out[k] = v
        return out

    def _iter_openinference_spans(self, payload):
        """Yield raw span dicts from OTLP wrappers or a flat list."""
        if isinstance(payload, list):
            for s in payload:
                if isinstance(s, dict):
                    yield s
            return
        if not isinstance(payload, dict):
            return
        if isinstance(payload.get("spans"), list):
            for s in payload["spans"]:
                if isinstance(s, dict):
                    yield s
            return
        yield from self._iter_otlp_resource_spans(payload)

    def _iter_otlp_resource_spans(self, payload: dict):
        for rs in payload.get("resourceSpans") or []:
            for ss in rs.get("scopeSpans") or rs.get("instrumentationLibrarySpans") or []:
                for s in ss.get("spans") or []:
                    if isinstance(s, dict):
                        yield s

    def _oi_parse_span_times(self, span: dict) -> tuple:
        start_ns = span.get("start_time_unix_nano") or span.get("startTimeUnixNano") or span.get("start_time_ns")
        end_ns = span.get("end_time_unix_nano") or span.get("endTimeUnixNano") or span.get("end_time_ns")
        if isinstance(start_ns, str) and start_ns.isdigit():
            start_ns = int(start_ns)
        if isinstance(end_ns, str) and end_ns.isdigit():
            end_ns = int(end_ns)
        return start_ns, end_ns

    def _oi_raw_span_to_converted(self, span: dict) -> dict:
        attrs = self._oi_attrs_to_dict(span.get("attributes"))
        kind_raw = (attrs.get(OTEL_SPAN_KIND_ATTR) or "").upper()
        span_type = self._OI_KIND_TO_SPAN_TYPE.get(kind_raw, kind_raw or "UNKNOWN")
        start_ns, end_ns = self._oi_parse_span_times(span)
        status = span.get("status") or {}
        status_code = status.get("code") if isinstance(status, dict) else status
        return {
            "span_id": span.get("span_id") or span.get("spanId"),
            "parent_id": span.get("parent_id") or span.get("parent_span_id") or span.get("parentSpanId"),
            "name": span.get("name"),
            "span_type": span_type,
            "status": "ERROR" if status_code in (2, "ERROR", "STATUS_CODE_ERROR") else "OK",
            "start_time_ns": start_ns,
            "end_time_ns": end_ns,
            "inputs": attrs.get("input.value") or attrs.get("input") or attrs.get("llm.input_messages"),
            "outputs": attrs.get("output.value") or attrs.get("output") or attrs.get("llm.output_messages"),
            "attributes": attrs,
            "model_name": attrs.get("llm.model_name") or attrs.get("model_name"),
        }

    def _oi_build_trace_doc(self, trace_id: str, converted: List[dict]) -> dict:
        converted.sort(key=lambda s: s.get("start_time_ns") or 0)
        root = next((s for s in converted if s["parent_id"] is None), converted[0] if converted else None)
        start_ns = root.get("start_time_ns") if root else None
        end_ns = root.get("end_time_ns") if root else None
        timestamp_ms = (start_ns // 1_000_000) if start_ns else None
        duration_ms = (
            max(0, int((end_ns - start_ns) / 1_000_000))
            if (start_ns is not None and end_ns is not None)
            else None
        )
        return {
            "trace_id": str(trace_id),
            "experiment_id": None,
            "status": (root or {}).get("status") or "OK",
            "timestamp": timestamp_ms,
            "execution_duration_ms": duration_ms,
            "request": (root or {}).get("inputs"),
            "response": (root or {}).get("outputs"),
            "request_preview": None,
            "response_preview": None,
            "token_usage": None,
            "cost": None,
            "tags": {"source_format": "openinference"},
            "spans": converted,
        }

    def _convert_openinference_payload(self, payload) -> List[dict]:
        raw_spans = list(self._iter_openinference_spans(payload))
        if not raw_spans:
            return []

        # Group by trace_id
        groups: Dict[str, List[dict]] = {}
        for s in raw_spans:
            tid = s.get("trace_id") or s.get("traceId") or "anon"
            groups.setdefault(tid, []).append(s)

        return [
            self._oi_build_trace_doc(trace_id, [self._oi_raw_span_to_converted(s) for s in spans])
            for trace_id, spans in groups.items()
        ]

    # ----- Normalise SEAL MLflow-shaped upload (pass-through with guards) -----

    @staticmethod
    def _normalise_mlflow_payload(payload) -> List[dict]:
        if isinstance(payload, dict) and isinstance(payload.get("traces"), list):
            return [t for t in payload["traces"] if isinstance(t, dict) and t.get("trace_id")]
        if isinstance(payload, list):
            return [t for t in payload if isinstance(t, dict) and t.get("trace_id")]
        if isinstance(payload, dict) and payload.get("trace_id"):
            return [payload]
        return []

    # ------------------------------------------------------------------
    # Browse imported traces
    # ------------------------------------------------------------------

    def list_imports(self) -> List[dict]:
        """List all trace import batches."""
        col = self.db.get_collection(TRACES_COLLECTION)
        pipeline = [
            {"$group": {
                "_id": "$import_id",
                "import_name": {MONGO_FIRST: "$import_name"},
                "imported_at": {MONGO_FIRST: "$imported_at"},
                "imported_by": {MONGO_FIRST: "$imported_by"},
                "experiment_ids": {MONGO_FIRST: "$experiment_ids"},
                "count": {"$sum": 1},
            }},
            {"$sort": {"imported_at": -1}},
        ]
        return list(col.aggregate(pipeline))

    def list_traces(self, import_id: str = None, limit: int = 100) -> List[dict]:
        """List imported traces, optionally filtered by import batch."""
        col = self.db.get_collection(TRACES_COLLECTION)
        query = {}
        if import_id:
            query["import_id"] = import_id
        # Return summaries without full spans for performance
        projection = {
            "_id": 0,
            "trace_id": 1, "import_id": 1, "import_name": 1,
            "experiment_id": 1, "status": 1, "execution_duration_ms": 1,
            "timestamp": 1, "request_preview": 1, "response_preview": 1,
            "token_usage": 1, "cost": 1, "tags": 1, "imported_at": 1,
        }
        return list(col.find(query, projection).sort("timestamp", -1).limit(limit))

    def get_imported_trace(self, trace_id: str) -> Optional[dict]:
        """Get a single imported trace with full span details."""
        col = self.db.get_collection(TRACES_COLLECTION)
        candidates = _trace_id_lookup_candidates(trace_id)
        doc = col.find_one({"trace_id": {"$in": candidates}}) if candidates else None
        if not doc and candidates:
            doc = col.find_one({"trace_id": trace_id})
        if doc and "_id" in doc:
            doc["_id"] = str(doc["_id"])
        return ensure_trace_spans(doc)

    def resolve_trace_for_eval(self, trace_id: str) -> Optional[dict]:
        """Imported Mongo doc first, then live MLflow — same fallback as the viewer."""
        doc = self.get_imported_trace(trace_id)
        if doc:
            return doc
        for tid in _trace_id_lookup_candidates(trace_id):
            try:
                live = self.get_trace_detail(tid)
            except Exception:
                continue
            if live:
                return live
        return None

    # ------------------------------------------------------------------
    # ADR-021 Phase 3 — Agent session recording & replay
    # ------------------------------------------------------------------
    # Sessions are human-review bookmarks on top of `imported_traces`:
    # marking a trace as a session freezes an ordered span sequence + per-step
    # annotations so reviewers can replay the agent step-by-step and capture
    # verdicts (correct / incorrect / ambiguous / flagged) plus free-text notes.
    #
    # Why a separate `agent_sessions` collection (not a field on the trace
    # doc): one trace can be the subject of multiple review sessions by
    # different annotators — embedding annotations on the trace would force
    # all reviewers to share a single annotation bag and lose attribution.
    # A separate collection also keeps re-imports clean: refreshing a trace
    # shouldn't wipe human review work.

    def mark_trace_as_session(
        self,
        trace_id: str,
        session_name: str,
        notes: str = "",
        user_name: str = "1",
    ) -> dict:
        """Create a replayable review session for an imported trace.

        Returns the created session doc. Raises ValueError if the trace is
        not present in `imported_traces`."""
        if not trace_id:
            raise ValueError("trace_id is required")
        if not session_name:
            session_name = f"Session {utc_now().isoformat()}"

        trace_col = self.db.get_collection(TRACES_COLLECTION)
        trace = trace_col.find_one({"trace_id": trace_id})
        if not trace:
            raise ValueError(f"Trace {trace_id} not found in imported_traces")

        # Freeze the span order at mark time so replay is deterministic even
        # if the trace doc is later re-imported or the underlying spans shift.
        spans = trace.get("spans") or []
        if not spans:
            spans = synthesize_spans_from_messages(trace)
            if spans:
                trace["spans"] = spans
        step_order = []
        for s in spans:
            sid = s.get("span_id") or s.get("id")
            if sid is not None:
                step_order.append(str(sid))

        session_id = f"session_{trace_id}_{int(utc_now().timestamp() * 1000)}"
        now_iso = utc_now().isoformat()
        doc = {
            "session_id": session_id,
            "trace_id": trace_id,
            "session_name": session_name,
            "notes": notes or "",
            "created_at": now_iso,
            "created_by": user_name,
            "updated_at": now_iso,
            "step_order": step_order,
            "annotations": {},  # span_id -> {note, verdict, annotated_at, annotated_by}
            "status": "in_review",  # in_review | complete | abandoned
        }
        sessions_col = self.db.get_collection(SESSIONS_COLLECTION)
        sessions_col.insert_one(doc)
        doc.pop("_id", None)
        return doc

    def list_agent_sessions(self) -> List[dict]:
        """Return all sessions with summary fields suitable for a list view."""
        col = self.db.get_collection(SESSIONS_COLLECTION)
        projection = {
            "_id": 0,
            "session_id": 1,
            "trace_id": 1,
            "session_name": 1,
            "notes": 1,
            "created_at": 1,
            "created_by": 1,
            "updated_at": 1,
            "status": 1,
            "step_order": 1,
            "annotations": 1,
        }
        sessions = list(col.find({}, projection).sort("created_at", -1))
        # Surface annotation progress on the list so users can see at-a-glance
        # which sessions are complete vs. still in review.
        for s in sessions:
            steps = s.get("step_order") or []
            ann = s.get("annotations") or {}
            s["total_steps"] = len(steps)
            s["annotated_steps"] = sum(
                1 for k in steps if ann.get(k) and (ann[k].get("verdict") or ann[k].get("note"))
            )
            # Remove heavy annotation map from the list response; detail
            # endpoint returns it. Keep step_order so the UI can show a
            # progress bar without a second fetch.
            s.pop("annotations", None)
        return sessions

    def get_agent_session(self, session_id: str) -> Optional[dict]:
        """Return a session doc hydrated with its trace for replay."""
        sessions_col = self.db.get_collection(SESSIONS_COLLECTION)
        session = sessions_col.find_one({"session_id": session_id})
        if not session:
            return None
        session.pop("_id", None)
        trace = self.get_imported_trace(session["trace_id"])
        session["trace"] = trace
        return session

    def annotate_session_step(
        self,
        session_id: str,
        span_id: str,
        note: str = "",
        verdict: Optional[str] = None,
        user_name: str = "1",
    ) -> dict:
        """Upsert a per-step annotation on a session. Returns the updated annotation."""
        if not span_id:
            raise ValueError("span_id is required")
        allowed_verdicts = {None, "", "correct", "incorrect", "ambiguous", "flagged"}
        if verdict not in allowed_verdicts:
            raise ValueError(
                f"verdict must be one of correct/incorrect/ambiguous/flagged (got {verdict!r})"
            )
        sessions_col = self.db.get_collection(SESSIONS_COLLECTION)
        session = sessions_col.find_one({"session_id": session_id})
        if not session:
            raise ValueError(f"Session {session_id} not found")

        now_iso = utc_now().isoformat()
        entry = {
            "note": note or "",
            "verdict": verdict or None,
            "annotated_at": now_iso,
            "annotated_by": user_name,
        }
        sessions_col.update_one(
            {"session_id": session_id},
            {
                "$set": {
                    f"annotations.{span_id}": entry,
                    "updated_at": now_iso,
                },
            },
        )
        return {"session_id": session_id, "span_id": span_id, "annotation": entry}

    def update_session_status(
        self, session_id: str, status: str, _user_name: str = "1"
    ) -> dict:
        """Flip session status (in_review → complete / abandoned)."""
        allowed = {"in_review", "complete", "abandoned"}
        if status not in allowed:
            raise ValueError(f"status must be one of {allowed} (got {status!r})")
        sessions_col = self.db.get_collection(SESSIONS_COLLECTION)
        now_iso = utc_now().isoformat()
        result = sessions_col.update_one(
            {"session_id": session_id},
            {"$set": {"status": status, "updated_at": now_iso}},
        )
        if result.matched_count == 0:
            raise ValueError(f"Session {session_id} not found")
        return {"session_id": session_id, "status": status, "updated_at": now_iso}

    def delete_agent_session(self, session_id: str) -> dict:
        """Remove a session marker. The underlying trace is untouched."""
        sessions_col = self.db.get_collection(SESSIONS_COLLECTION)
        result = sessions_col.delete_one({"session_id": session_id})
        return {"session_id": session_id, "deleted": result.deleted_count}

    def extract_retrieval_context(
        self, trace_id: str, *, max_chars: int = 8000
    ) -> dict:
        """Extract retrieval context from a trace's RETRIEVER/TOOL spans.

        MLflow RETRIEVER spans output a JSON-serialized list of documents in
        LangChain shape: `[{"page_content": "...", "metadata": {...}}, ...]`.
        We concatenate the `page_content` fields (deduplicated, newline-separated)
        so the result is pasteable into the faithfulness/hallucination judge
        (ADR-019).

        Also picks up TOOL spans whose name starts with "retrie" (e.g.
        `retrieve_document`, `retriver_customer_stories`) — many of our
        agents route retrieval through tool calls rather than LC retrievers.

        Args:
            trace_id: MongoDB trace ID.
            max_chars: cap total length so we don't blow up the judge prompt.

        Returns:
            {trace_id, context (str), sources (list of {span_name, span_type, chars}),
             truncated (bool), final_answer (str)}.
            `context == ""` if the trace has no retrieval spans and no adapter
            tool evidence. `final_answer` is set when the adapter fallback runs.
        """
        empty = {
            "trace_id": trace_id,
            "context": "",
            "sources": [],
            "truncated": False,
            "final_answer": "",
        }
        doc = self.get_imported_trace(trace_id)
        if not doc:
            return empty

        spans = doc.get("spans") or []
        parts: List[str] = []
        sources: List[dict] = []
        seen: set = set()
        total_chars = 0

        for span in spans:
            if not isinstance(span, dict) or not _is_retrieval_span(span):
                continue
            outputs = span.get("outputs")
            if not outputs:
                continue

            docs = _parse_retriever_output_docs(outputs)
            span_chars, total_chars, limit_hit = _append_unique_retrieval_docs(
                docs, seen, parts, total_chars, max_chars,
            )
            if span_chars > 0:
                sources.append({
                    "span_name": span.get("name") or "",
                    "span_type": (span.get("span_type") or "").upper(),
                    "chars": span_chars,
                })
            if limit_hit:
                break

        context = "\n\n---\n\n".join(parts)
        truncated = total_chars > max_chars
        if truncated:
            context = context[:max_chars]

        # UC / SQL imports often store traces with empty `spans` (include_spans=False).
        # Fall back to adapter tool evidence so faithfulness can still score.
        final_answer = ""
        if not context.strip():
            adapter_ctx, final_answer = _adapter_retrieval_fallback(doc, max_chars)
            if adapter_ctx:
                context = adapter_ctx
                sources.append({
                    "span_name": "trace_adapter",
                    "span_type": "ADAPTER",
                    "chars": len(context),
                })

        return {
            "trace_id": trace_id,
            "context": context,
            "sources": sources,
            "truncated": truncated or len(context) >= max_chars,
            "final_answer": final_answer,
        }

    # ------------------------------------------------------------------
    # Convert traces → ground truth
    # ------------------------------------------------------------------

    def convert_to_ground_truth(self, params: dict) -> dict:
        """Convert imported traces into Q&A pairs for the evaluation pipeline.

        Extracts request/response from traces and inserts into generated_qna
        collection in the same format as bulk-uploaded ground truth, so an
        import becomes usable in Eval Studio.

        Args:
            params: {
                import_id: str or trace_ids: list[str],
                question_set_id: str — target question set (auto-generated
                    from import_id when omitted, so the caller needn't type one),
                collection_id: str — organizing folder; auto from import_id
                    when omitted. A collection marker is registered so the
                    Collections screen lists it as a folder holding the import.
                groundtruth_mode: "agent_response" (default) | "blank".
                    - agent_response: groundtruth = the trace's response.
                      Usable by BOTH the DeepEval path and LLM-as-Judge.
                    - blank: groundtruth = "" + needs_review=true. DeepEval
                      SKIPS blank-groundtruth rows, so a blank set is for the
                      LLM-as-Judge path only (which needs no groundtruth).
                user_name: str — stamped so get_question_set (user-scoped)
                    surfaces the set in the Eval Studio picker.
            }
        """
        import_id = params.get("import_id")
        trace_ids = params.get("trace_ids")
        source_tag = params.get("source_tag")
        user_name = params.get("user_name", "")
        groundtruth_mode = (params.get("groundtruth_mode") or "agent_response").lower()
        question_set_id, collection_id = _resolve_convert_ids(params)

        col = self.db.get_collection(TRACES_COLLECTION)
        traces, error = _load_traces_for_convert(col, import_id, source_tag, trace_ids)
        if error:
            return error

        qna_col = self.db.get_collection(config.collection_name)

        extracted = []
        for trace in traces:
            request_text = trace.get("extracted_input") or self._extract_user_input(trace)
            response_text = trace.get("extracted_response") or self._extract_agent_response(trace)
            if not request_text or not response_text:
                continue
            extracted.append({
                "question": request_text,
                "response": response_text,
                "trace_id": trace.get("trace_id", ""),
                "import_id": trace.get("import_id", ""),
            })

        topic_map = self._run_topic_modeling_on_texts(
            [e["question"] for e in extracted]
        )

        blank_gt = groundtruth_mode == "blank"
        qa_pairs = [
            _build_qa_pair_doc(
                item,
                i,
                blank_gt=blank_gt,
                groundtruth_mode=groundtruth_mode,
                collection_id=collection_id,
                question_set_id=question_set_id,
                topic_name=topic_map.get(i, "general"),
                user_name=user_name,
            )
            for i, item in enumerate(extracted)
        ]

        if qa_pairs:
            qna_col.insert_many(qa_pairs)
            docs_col = self.db.get_collection(config.input_documents_collection)
            marker_id = f"trace:{import_id or question_set_id}"
            docs_col.update_one(
                {"collection_id": collection_id, "file_id": marker_id},
                {MONGO_SET: {
                    "collection_id": collection_id,
                    "file_id": marker_id,
                    "file_name": f"{import_id or question_set_id} (traces)",
                    "folder_name": marker_id,
                    "source": "trace_import",
                    "question_set_id": question_set_id,
                    "user_name": user_name,
                    "file_timestamp": utc_now().isoformat(),
                }},
                upsert=True,
            )

        return {
            "status": "converted",
            "question_set_id": question_set_id,
            "collection_id": collection_id,
            "groundtruth_mode": groundtruth_mode,
            "total_traces": len(traces),
            "qa_pairs_created": len(qa_pairs),
            "skipped": len(traces) - len(qa_pairs),
        }

    # ------------------------------------------------------------------
    # Match trace ↔ question set by input similarity (ADR-023 Phase 2)
    # ------------------------------------------------------------------

    def match_trace_to_question_set(
        self,
        trace_id: str,
        question_set_id: str,
        top_k: int = 5,
        min_score: float = 0.0,
    ) -> dict:
        """Find which ground-truth question most closely matches a trace.

        Loads the trace's extracted user input, fetches the question set
        from `generated_qna`, and delegates to
        `default_match_trace_to_question_set`.

        Raises `ValueError` when the trace or question set cannot be
        found — callers map these to HTTP 404.
        """
        if not trace_id:
            raise ValueError("trace_id is required")
        if not question_set_id:
            raise ValueError("question_set_id is required")

        trace_col = self.db.get_collection(TRACES_COLLECTION)
        trace = trace_col.find_one({"trace_id": trace_id})
        if not trace:
            raise ValueError(f"Trace not found: {trace_id}")

        qna_col = self.db.get_collection(config.collection_name)
        qa_pairs = list(qna_col.find({"question_set_id": question_set_id}))
        if not qa_pairs:
            # No ground-truth rows under this set — return an empty match
            # result with the right trace_input echo so the UI can still
            # render "no candidates" without treating it as an error.
            request_text = trace.get("extracted_input") or self._extract_user_input(trace)
            result = default_match_trace_to_question_set(
                trace_input=request_text,
                qa_pairs=[],
                top_k=top_k,
                min_score=min_score,
            )
            result["trace_id"] = trace_id
            result["question_set_id"] = question_set_id
            result["trace_input"] = request_text
            return result

        request_text = trace.get("extracted_input") or self._extract_user_input(trace)
        result = default_match_trace_to_question_set(
            trace_input=request_text,
            qa_pairs=qa_pairs,
            top_k=top_k,
            min_score=min_score,
        )
        result["trace_id"] = trace_id
        result["question_set_id"] = question_set_id
        result["trace_input"] = request_text
        return result

    # ------------------------------------------------------------------
    # Convert traces → simulation scenarios
    # ------------------------------------------------------------------

    def convert_to_scenarios(self, params: dict) -> dict:
        """Convert imported traces into IntellAgent simulation scenarios.

        Extracts multi-turn conversations from traces and creates scenario
        definitions that can be fed to IntellAgent dialog simulation.

        Args:
            params: {
                import_id: str or trace_ids: list[str],
                agent_definition_id: str — target agent definition,
                user_name: str,
            }
        """
        import_id = params.get("import_id")
        trace_ids = params.get("trace_ids")
        agent_definition_id = params.get("agent_definition_id")
        user_name = params.get("user_name", "")

        if not agent_definition_id:
            return {"error": "agent_definition_id is required"}

        col = self.db.get_collection(TRACES_COLLECTION)
        if import_id:
            traces = list(col.find({"import_id": import_id}))
        elif trace_ids:
            traces = list(col.find({"trace_id": {"$in": trace_ids}}))
        else:
            return {"error": "import_id or trace_ids is required"}

        scenarios = []
        for trace in traces:
            request_text = self._extract_user_input(trace)
            if not request_text:
                continue

            scenario = {
                "scenario": request_text,
                "expected_behaviour": self._extract_agent_response(trace) or "",
                "source_trace_id": trace.get("trace_id", ""),
                "challenge_level": 5,  # default mid-difficulty
                "spans": self._extract_span_summary(trace),
            }
            scenarios.append(scenario)

        # Store scenarios linked to agent definition
        scenarios_col = self.db.get_collection("simulation_scenarios")
        if scenarios:
            doc = {
                "agent_definition_id": agent_definition_id,
                "source": "mlflow_trace_import",
                "source_import_id": import_id,
                "scenarios": scenarios,
                "created_at": utc_now(),
                "created_by": user_name,
            }
            scenarios_col.insert_one(doc)

        return {
            "status": "converted",
            "agent_definition_id": agent_definition_id,
            "total_traces": len(traces),
            "scenarios_created": len(scenarios),
        }

    # ------------------------------------------------------------------
    # Filtering & sampling helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_filters(
        traces: List[dict],
        duration_min_ms: int = None,
        duration_max_ms: int = None,
        time_from: str = None,
        time_to: str = None,
    ) -> List[dict]:
        """Post-filter trace dicts by duration range and time window."""
        if duration_min_ms is not None:
            traces = [t for t in traces if (t.get("execution_duration_ms") or 0) >= duration_min_ms]
        if duration_max_ms is not None:
            traces = [t for t in traces if (t.get("execution_duration_ms") or 0) <= duration_max_ms]
        if time_from:
            from_ts = int(datetime.fromisoformat(time_from.replace("Z", ISO_TZ_SUFFIX)).timestamp() * 1000)
            traces = [t for t in traces if (t.get("timestamp") or 0) >= from_ts]
        if time_to:
            to_ts = int(datetime.fromisoformat(time_to.replace("Z", ISO_TZ_SUFFIX)).timestamp() * 1000)
            traces = [t for t in traces if (t.get("timestamp") or 0) <= to_ts]
        return traces

    @staticmethod
    def _apply_sampling(
        traces: List[dict],
        sample_size: int = None,
        sample_seed: int = None,
    ) -> List[dict]:
        """Random sample for statistically representative test sets.

        Uses stratified sampling by duration quartiles when possible,
        falling back to simple random sampling.
        """
        if not sample_size or sample_size >= len(traces):
            return traces

        rng = random.Random(sample_seed if sample_seed is not None else 42)
        durations = [t.get("execution_duration_ms") or 0 for t in traces]
        if not any(d > 0 for d in durations):
            return rng.sample(traces, sample_size)
        return TraceImportService._stratified_sample_traces(
            traces, sample_size, rng,
        )

    @staticmethod
    def _stratified_sample_traces(
        traces: List[dict], sample_size: int, rng: random.Random,
    ) -> List[dict]:
        sorted_traces = sorted(traces, key=lambda t: t.get("execution_duration_ms") or 0)
        n = len(sorted_traces)
        quartile_size = n // 4 or 1
        buckets = [
            sorted_traces[:quartile_size],
            sorted_traces[quartile_size:2 * quartile_size],
            sorted_traces[2 * quartile_size:3 * quartile_size],
            sorted_traces[3 * quartile_size:],
        ]
        sampled = []
        remaining = sample_size
        for i, bucket in enumerate(buckets):
            if not bucket:
                continue
            if i == len(buckets) - 1:
                k = remaining
            else:
                k = max(1, round(sample_size * len(bucket) / n))
            k = min(k, len(bucket), remaining)
            sampled.extend(rng.sample(bucket, k))
            remaining -= k
            if remaining <= 0:
                break
        if len(sampled) < sample_size:
            sampled_ids = {t["trace_id"] for t in sampled}
            leftovers = [t for t in traces if t["trace_id"] not in sampled_ids]
            sampled.extend(rng.sample(leftovers, min(sample_size - len(sampled), len(leftovers))))
        return sampled[:sample_size]

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_cost(cost) -> Optional[float]:
        """MLflow may return cost as a float or `{input_cost, output_cost, total_cost}`."""
        if cost is None:
            return None
        if isinstance(cost, (int, float)):
            return float(cost)
        if isinstance(cost, dict):
            total = cost.get("total_cost")
            if total is not None:
                return float(total)
            inp = cost.get("input_cost") or 0
            out = cost.get("output_cost") or 0
            if inp or out:
                return float(inp) + float(out)
        return None

    @staticmethod
    def _trace_info_to_dict(trace) -> dict:
        """Convert MLflow Trace to a summary dict (no spans)."""
        info = trace.info
        return {
            "trace_id": info.request_id,
            "experiment_id": info.experiment_id,
            "status": str(info.status),
            "timestamp": info.timestamp_ms,
            "execution_duration_ms": info.execution_duration,
            "request_preview": info.request_preview,
            "response_preview": info.response_preview,
            "token_usage": info.token_usage,
            "cost": TraceImportService._normalize_cost(info.cost),
            "tags": dict(info.request_metadata) if info.request_metadata else {},
        }

    @staticmethod
    def _truncate_field(value, max_chars=10_000):
        """Truncate large string/dict fields to stay within MongoDB's 16MB BSON limit."""
        if value is None:
            return value
        if isinstance(value, str):
            return value[:max_chars] + "... [truncated]" if len(value) > max_chars else value
        if isinstance(value, dict):
            import json
            serialized = json.dumps(value, default=str)
            if len(serialized) > max_chars:
                return {"_truncated": True, "preview": serialized[:max_chars]}
            return value
        if isinstance(value, list):
            import json
            serialized = json.dumps(value, default=str)
            if len(serialized) > max_chars:
                return {"_truncated": True, "preview": serialized[:max_chars]}
            return value
        return value

    @staticmethod
    def _trace_to_dict(trace) -> dict:
        """Convert MLflow Trace to a full dict with spans."""
        info = trace.info
        data = trace.data
        truncate = TraceImportService._truncate_field
        doc = {
            "trace_id": info.request_id,
            "experiment_id": info.experiment_id,
            "status": str(info.status),
            "timestamp": info.timestamp_ms,
            "execution_duration_ms": info.execution_duration,
            "request_preview": info.request_preview,
            "response_preview": info.response_preview,
            "token_usage": info.token_usage,
            "cost": TraceImportService._normalize_cost(info.cost),
            "tags": dict(info.request_metadata) if info.request_metadata else {},
            "request": truncate(data.request if hasattr(data, "request") else None),
            "response": truncate(data.response if hasattr(data, "response") else None),
        }

        # Convert spans
        spans = []
        if hasattr(trace, "search_spans"):
            for span in trace.search_spans():
                spans.append({
                    "span_id": span.span_id,
                    "parent_id": span.parent_id,
                    "name": span.name,
                    "span_type": str(span.span_type) if span.span_type else None,
                    "status": str(span.status) if span.status else None,
                    "start_time_ns": span.start_time_ns,
                    "end_time_ns": span.end_time_ns,
                    "inputs": truncate(span.inputs),
                    "outputs": truncate(span.outputs),
                    "attributes": truncate(span.attributes),
                    "model_name": span.model_name,
                })
        doc["spans"] = spans
        return doc

    @staticmethod
    def _trace_to_dict_raw(trace) -> dict:
        """Convert MLflow Trace to dict WITHOUT truncation (for text extraction)."""
        info = trace.info
        data = trace.data
        doc = {
            "trace_id": info.request_id,
            "experiment_id": info.experiment_id,
            "status": str(info.status),
            "timestamp": info.timestamp_ms,
            "execution_duration_ms": info.execution_duration,
            "request_preview": info.request_preview,
            "response_preview": info.response_preview,
            "token_usage": info.token_usage,
            "cost": TraceImportService._normalize_cost(info.cost),
            "tags": dict(info.request_metadata) if info.request_metadata else {},
            "request": data.request if hasattr(data, "request") else None,
            "response": data.response if hasattr(data, "response") else None,
        }
        spans = []
        if hasattr(trace, "search_spans"):
            for span in trace.search_spans():
                spans.append({
                    "span_id": span.span_id,
                    "parent_id": span.parent_id,
                    "name": span.name,
                    "span_type": str(span.span_type) if span.span_type else None,
                    "status": str(span.status) if span.status else None,
                    "start_time_ns": span.start_time_ns,
                    "end_time_ns": span.end_time_ns,
                    "inputs": span.inputs,
                    "outputs": span.outputs,
                    "attributes": span.attributes,
                    "model_name": span.model_name,
                })
        doc["spans"] = spans
        return doc

    @staticmethod
    def _parse_json_field(value):
        """Parse a JSON string to dict/list, or return as-is if already parsed or plain text."""
        if isinstance(value, str):
            try:
                import json
                return json.loads(value)
            except json.JSONDecodeError:
                return value
        return value

    @staticmethod
    def _extract_last_message(messages, roles):
        """Find the last message matching given roles and return its content."""
        for msg in reversed(messages):
            msg_role = msg.get("role") or msg.get("type", "")
            if msg_role.lower() in roles:
                return msg.get("content", "")
        return None

    def _run_topic_modeling_on_texts(self, texts: List[str]) -> Dict[int, str]:
        """Run BERTopic on a list of texts, returning {index: topic_name}.

        Uses the same BERTopic pipeline as QnA generation for consistency.
        Falls back to simple keyword-based topics if BERTopic is unavailable.
        """
        if not texts:
            return {}

        try:
            from bertopic import BERTopic
            from bertopic.vectorizers import ClassTfidfTransformer
            from bertopic.backend import OpenAIBackend
            from umap import UMAP
            from hdbscan import HDBSCAN
            from sklearn.feature_extraction.text import CountVectorizer
            import openai
            import numpy as np

            # Pad short lists (BERTopic needs >= 5 docs)
            text_list = list(texts)
            original_len = len(text_list)
            if original_len == 1:
                text_list = text_list * 5
            elif original_len < 5:
                text_list = text_list * 3

            client = openai.OpenAI(
                api_key=config.api_key,
                base_url=config.api_base_serving_endpoint,
            )
            embedding_model = OpenAIBackend(
                client, config.embedding_model, batch_size=28
            )

            umap_model = UMAP(random_state=42, init="random")
            hdbscan_model = HDBSCAN(
                min_cluster_size=2,
                metric="euclidean",
                cluster_selection_method="eom",
                prediction_data=True,
            )
            vectorizer_model = CountVectorizer(
                ngram_range=(1, 3), stop_words="english"
            )
            ctfidf_model = ClassTfidfTransformer(reduce_frequent_words=True)

            topic_model = BERTopic(
                embedding_model=embedding_model,
                umap_model=umap_model,
                hdbscan_model=hdbscan_model,
                vectorizer_model=vectorizer_model,
                ctfidf_model=ctfidf_model,
                calculate_probabilities=True,
                top_n_words=15,
            )

            topic_ids, _ = topic_model.fit_transform(np.array(text_list))

            # Map each original index to its topic name
            result = {}
            for i in range(original_len):
                tid = topic_ids[i]
                if tid == -1:
                    result[i] = self._derive_topic(texts[i])
                else:
                    words = topic_model.get_topic(tid)
                    result[i] = words[0][0] if words else f"topic_{tid}"
            return result

        except Exception as e:
            print(f"BERTopic unavailable ({e}), falling back to keyword topics")
            return {i: self._derive_topic(t) for i, t in enumerate(texts)}

    @staticmethod
    def _derive_topic(question: str, trace_doc: dict = None) -> str:
        """Derive a short topic label from the question text.

        Uses the first few meaningful words of the question, cleaned up
        to produce a readable topic slug like 'flex_credit' or 'customer_count'.
        """
        import re
        if not question:
            return "general"
        text = _strip_question_topic_prefix(question.strip().lower())
        words = re.findall(r"[a-z0-9]+", text)
        words = [w for w in words if len(w) > 1][:4]
        if not words:
            return "general"
        return "_".join(words)

    @staticmethod
    def _input_from_messages_field(field_value, roles: set) -> str:
        parsed = TraceImportService._parse_json_field(field_value)
        if isinstance(parsed, dict) and "messages" in parsed:
            content = TraceImportService._extract_last_message(parsed["messages"], roles)
            if content:
                return content
        if isinstance(parsed, str):
            return parsed
        if isinstance(parsed, dict):
            return parsed.get("input", parsed.get("query", parsed.get("question", str(parsed))))
        return ""

    @staticmethod
    def _input_from_root_span(trace_doc: dict) -> str:
        for span in trace_doc.get("spans", []):
            if span.get("parent_id") is None and span.get("inputs"):
                inp = TraceImportService._parse_json_field(span["inputs"])
                if isinstance(inp, str):
                    return inp
                if isinstance(inp, dict):
                    return inp.get("input", inp.get("query", str(inp)))
        return ""

    @staticmethod
    def _extract_user_input(trace_doc: dict) -> str:
        """Extract the user's input/question from a trace document."""
        if trace_doc.get("request_preview"):
            content = TraceImportService._input_from_messages_field(
                trace_doc["request_preview"], {"user", "human"},
            )
            if content:
                return content
        if trace_doc.get("request"):
            content = TraceImportService._input_from_messages_field(
                trace_doc["request"], {"user", "human"},
            )
            if content:
                return content
        return TraceImportService._input_from_root_span(trace_doc)

    @staticmethod
    def _extract_content_from_output(out):
        """Extract text content from various LLM output formats."""
        return _extract_content_from_output_value(out)

    @staticmethod
    def _agent_response_from_chat_spans(trace_doc: dict) -> str:
        chat_spans = [
            s for s in trace_doc.get("spans", [])
            if s.get("span_type") in ("CHAT_MODEL", "LLM") and s.get("outputs")
        ]
        chat_spans.sort(key=lambda s: len(str(s.get("outputs", ""))), reverse=True)
        for span in chat_spans:
            content = TraceImportService._extract_content_from_output(span["outputs"])
            if content and len(content) > 10:
                return content
        return ""

    @staticmethod
    def _extract_agent_response(trace_doc: dict) -> str:
        """Extract the agent's response from a trace document."""
        content = TraceImportService._agent_response_from_chat_spans(trace_doc)
        if content:
            return content

        for field in ("response_preview", "response"):
            if trace_doc.get(field):
                content = TraceImportService._extract_content_from_output(trace_doc[field])
                if content:
                    return content

        for span in trace_doc.get("spans", []):
            if span.get("parent_id") is None and span.get("outputs"):
                content = TraceImportService._extract_content_from_output(span["outputs"])
                if content:
                    return content
        return ""

    @staticmethod
    def _extract_span_summary(trace_doc: dict) -> List[dict]:
        """Extract a concise span summary for scenario context."""
        summaries = []
        for span in trace_doc.get("spans", []):
            summaries.append({
                "name": span.get("name"),
                "type": span.get("span_type"),
                "model": span.get("model_name"),
                "duration_ms": (
                    (span.get("end_time_ns", 0) - span.get("start_time_ns", 0)) / 1e6
                    if span.get("end_time_ns") and span.get("start_time_ns") else None
                ),
            })
        return summaries


# ----------------------------------------------------------------------------
# Trace <-> question-set matching (ADR-023 Phase 2)
# ----------------------------------------------------------------------------
#
# When a team already has a curated question set (ground truth) and imports
# production traces, the natural next question is "which trace went through
# which of our known questions?"  This bridges observability (what happened)
# and evaluation (what should have happened) without forcing the user to
# manually pair each trace with a reference answer.
#
# Similarity is intentionally simple: token-level Jaccard over lowercased
# alphanumeric tokens.  This matches the existing `_tokenize_question` /
# `_jaccard` convention already in use by the prompt optimization service
# so the two surfaces agree on what "similar question" means.  Semantic
# (embedding-based) similarity is left for a future iteration behind an
# injectable `similarity_fn` hook.


def _tokenize_trace_input(text: str) -> set:
    """Lowercased alphanumeric bag-of-words tokenizer.

    Kept identical in spirit to `prompt_optimization_service._tokenize_question`
    so both surfaces agree on similarity boundaries.  Duplicated rather than
    imported to avoid a cross-service coupling.
    """
    if not text or not isinstance(text, str):
        return set()
    out: set = set()
    buf: List[str] = []
    for ch in text.lower():
        if ch.isalnum():
            buf.append(ch)
        else:
            if buf:
                out.add("".join(buf))
                buf = []
    if buf:
        out.add("".join(buf))
    return out


def _jaccard_similarity(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _empty_trace_match_result() -> Dict:
    return {
        "matches": [],
        "top_match": None,
        "total_candidates": 0,
        "ranked_candidates": 0,
    }


def _score_all_trace_qa_pairs(
    pair_list: List[Any],
    trace_tokens: set,
    min_score: float,
    score_fn,
) -> tuple[List[tuple], int]:
    scored: List[tuple] = []
    total_candidates = 0
    for idx, entry in enumerate(pair_list):
        q = entry.get("question") if isinstance(entry, dict) else None
        if isinstance(q, str) and q.strip():
            total_candidates += 1
        row = _score_trace_qa_entry(entry, idx, trace_tokens, min_score, score_fn)
        if row is not None:
            scored.append(row)
    return scored, total_candidates


def _effective_trace_top_k(top_k: Any) -> int:
    try:
        return int(top_k)
    except (TypeError, ValueError):
        return 0


def default_match_trace_to_question_set(
    trace_input,
    qa_pairs,
    top_k: int = 5,
    min_score: float = 0.0,
    similarity_fn=None,
) -> Dict:
    """Rank question-set entries by similarity to a trace's user input.

    Args:
        trace_input: The trace's extracted user question (string). Blank
            inputs return an empty result — matching nothing is a correct
            "don't know" signal, not an error.
        qa_pairs: Iterable of `{"question": str, "groundtruth"|"response": str, ...}`
            dicts as stored in the `generated_qna` collection. Non-dict
            entries or entries missing a usable "question" field are
            skipped silently.
        top_k: Maximum number of ranked matches to return.  `top_k <= 0`
            returns an empty `matches` list but still reports the total
            number of candidates that met `min_score`.
        min_score: Minimum similarity threshold [0.0, 1.0].  Candidates
            below this are filtered out before ranking.
        similarity_fn: Optional override `(trace_tokens, candidate_tokens) -> float`
            for injecting embedding-based similarity in tests or future
            phases.  Defaults to token-Jaccard.

    Returns:
        {
            "matches": [
                {
                    "question_set_entry_id": str | None,
                    "question": str,
                    "groundtruth": str | None,
                    "score": float,
                    "rank": int,  # 1-indexed
                },
                ...
            ],
            "top_match": <first entry of matches, or None>,
            "total_candidates": int,  # all valid qa_pairs considered
            "ranked_candidates": int,  # how many passed min_score
        }

    Notes:
        - Ranking is deterministic: primary key is score descending,
          secondary key is the candidate's original index (earlier wins
          ties) so the output is stable across runs.
        - Blank `trace_input` short-circuits to an empty result *before*
          iterating qa_pairs; `total_candidates=0` in that case.
        - The function never mutates its inputs.
    """
    if not isinstance(trace_input, str) or not trace_input.strip():
        return _empty_trace_match_result()

    if qa_pairs is None:
        return _empty_trace_match_result()

    try:
        pair_list = list(qa_pairs)
    except TypeError:
        return _empty_trace_match_result()

    score_fn = similarity_fn or _jaccard_similarity
    trace_tokens = _tokenize_trace_input(trace_input)
    scored, total_candidates = _score_all_trace_qa_pairs(
        pair_list, trace_tokens, min_score, score_fn,
    )
    scored.sort(key=lambda t: (-t[0], t[1]))
    effective_top_k = _effective_trace_top_k(top_k)

    matches: List[Dict] = []
    if effective_top_k > 0:
        for rank, (score, _idx, entry) in enumerate(scored[:effective_top_k], start=1):
            matches.append(_build_trace_match_row(rank, score, entry))

    return {
        "matches": matches,
        "top_match": matches[0] if matches else None,
        "total_candidates": total_candidates,
        "ranked_candidates": len(scored),
    }
