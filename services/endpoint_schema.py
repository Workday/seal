"""Discover a Model Serving endpoint's input schema and make every request
carry the endpoint's required fields, filled from the ground-truth row.

Works for every registered ``serving_endpoint`` connection:

1. Schema discovery (cached per URL for :data:`TTL_S`):
   * ``GET /api/2.0/serving-endpoints/<name>/openapi`` (foundation / external
     models, and custom models when the caller may read the UC model), else
   * a schema probe ``POST {"dataframe_records": [{}]}``: MLflow rejects it
     with ``Failed to enforce schema ... with schema '[...]'`` which lists every
     input with its type and ``(required)`` / ``(optional)``. Nothing runs.
2. :func:`satisfy_required` fills each missing/empty *required* field of the
   user's body (``dataframe_records`` / ``dataframe_split`` / ``instances`` /
   ``inputs`` / plain JSON) with data from the row:
   * a ground-truth column with the same name wins;
   * text fields (``query``, ``question``, ``prompt``, ...) get the question;
   * message arrays (``input`` / ``messages``) get ``[{role: user, content: question}]``;
   * ``custom_inputs`` gets the agent_inputs built from the row.
   If the body has no ``{{placeholders}}`` at all (static), the primary text
   field is set to the row's question so each row really asks its question.
3. If the endpoint still answers 400 with a schema error, the schema in that
   error is used, the body is fixed and the call is retried once.

Every change is reported back as a human-readable ``adjustments`` list.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import requests

TTL_S = 600.0
PROBE_TIMEOUT_S = 30.0

# Field names that carry the user's question, in priority order.
TEXT_FIELD_NAMES = ("query", "question", "prompt", "input", "messages", "text", "message",
                    "content", "q", "user_input", "input_text", "user_query", "inputs")
_NUMERIC = ("long", "integer", "int", "double", "float", "number")

_cache: Dict[str, Tuple[float, Optional[dict]]] = {}
_lock = threading.Lock()


def endpoint_name(url: str) -> Optional[str]:
    m = re.search(r"/serving-endpoints/([^/?#]+)/invocations", url or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- parsing

def _split_top(text: str) -> List[str]:
    """Split on commas that are not nested in {} [] ()."""
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        parts.append("".join(cur))
    return parts


def parse_mlflow_schema(message: str) -> Optional[List[dict]]:
    """Fields from an MLflow schema-enforcement error message."""
    m = re.search(r"with schema '\[(.*)\]'", message or "", re.S)
    if not m:
        return None
    fields = []
    for item in _split_top(m.group(1)):
        fm = re.match(r"\s*'([^']+)':\s*(.*?)\s*\((required|optional)\)\s*$", item, re.S)
        if fm:
            fields.append({"name": fm.group(1), "type": fm.group(2).strip(),
                           "required": fm.group(3) == "required"})
    return fields or None


def parse_missing_inputs(message: str) -> List[str]:
    m = re.search(r"missing inputs \[([^\]]*)\]", message or "")
    return re.findall(r"'([^']+)'", m.group(1)) if m else []


def _openapi_fields(spec: dict) -> Optional[List[dict]]:
    for ops in (spec.get("paths") or {}).values():
        schema = (((ops.get("post") or {}).get("requestBody") or {}).get("content") or {}) \
            .get("application/json", {}).get("schema") or {}
        props = schema.get("properties") or {}
        if not props:
            continue
        required = set(schema.get("required") or [])
        if not required:  # chat/completions specs don't mark it; the prompt carrier is required
            for n in ("messages", "prompt", "input"):
                if n in props:
                    required.add(n)
                    break
        return [{"name": n, "type": str(p.get("type") or "object"), "required": n in required}
                for n, p in props.items()]
    return None


# ---------------------------------------------------------------- discovery

def discover_schema(url: str, headers: Dict[str, str], force: bool = False) -> Optional[dict]:
    """``{"source": "openapi"|"mlflow_signature", "fields": [...]}`` or None."""
    name = endpoint_name(url)
    if not name:
        return None
    now = time.monotonic()
    with _lock:
        hit = _cache.get(url)
        if hit and not force and now - hit[0] < TTL_S:
            return hit[1]
    from services.url_guard import UnsafeOutboundURL, validate_outbound_url
    try:
        validate_outbound_url(url)
    except UnsafeOutboundURL:
        return None
    schema = None
    p = urlparse(url)
    try:
        r = requests.get(f"{p.scheme}://{p.netloc}/api/2.0/serving-endpoints/{name}/openapi",
                         headers=headers, timeout=PROBE_TIMEOUT_S)
        if r.status_code == 200:
            fields = _openapi_fields(r.json())
            if fields:
                schema = {"source": "openapi", "fields": fields}
    except (requests.RequestException, ValueError):
        pass
    if schema is None:
        try:
            r = requests.post(url, headers=headers, data=json.dumps({"dataframe_records": [{}]}),
                              timeout=PROBE_TIMEOUT_S)
            if r.status_code == 400:
                fields = parse_mlflow_schema(r.text)
                if fields:
                    schema = {"source": "mlflow_signature", "fields": fields}
        except requests.RequestException:
            pass
    remember(url, schema)
    return schema


def remember(url: str, schema: Optional[dict]) -> None:
    with _lock:
        _cache[url] = (time.monotonic(), schema)


# ---------------------------------------------------------------- filling

def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip()) or (isinstance(v, (list, dict)) and not v)


def _question(variables: Dict[str, Any]) -> str:
    for k in ("question", "prompt", "text_assessments"):
        v = variables.get(k)
        if v is not None and str(v).strip():
            return str(v)
    return ""


def _is_messages(field: dict) -> bool:
    t = field["type"].lower()
    return field["name"] in ("messages", "input") and (t.startswith("array") or t.startswith("list"))


def primary_field(fields: List[dict]) -> Optional[dict]:
    """The field that carries the question."""
    req = [f for f in fields if f["required"]]
    for pool in (req, fields):
        for n in TEXT_FIELD_NAMES:
            for f in pool:
                if f["name"] == n:
                    return f
    for f in req:
        if f["type"].lower() == "string":
            return f
    return None


def value_for(field: dict, variables: Dict[str, Any]) -> Any:
    """Row value for one field, or None if nothing sensible exists."""
    n, t = field["name"], field["type"].lower()
    own = variables.get(n)
    if not _empty(own) and n not in ("input", "messages"):
        return own
    if _is_messages(field):
        return [{"role": "user", "content": _question(variables)}]
    if n == "custom_inputs":
        return variables.get("agent_inputs") or {}
    if t in _NUMERIC or t == "boolean":
        return None
    if t.startswith("map") or t.startswith("{") or t == "object":
        return None
    return _question(variables)


def _with_question(value: Any, q: str) -> Any:
    """Put the question into an existing value, keeping its shape."""
    if isinstance(value, list) and value and all(isinstance(m, dict) for m in value):
        out = copy.deepcopy(value)
        users = [m for m in out if m.get("role") == "user"] or out
        target = users[-1]
        if isinstance(target.get("content"), list):
            target["content"] = [{"type": "text", "text": q}]
        else:
            target["content"] = q
        return out
    return q


def _fix_record(rec: Dict[str, Any], fields: List[dict], variables: Dict[str, Any],
                static: bool, adjustments: List[str]) -> None:
    for f in fields:
        if f["required"] and _empty(rec.get(f["name"])):
            v = value_for(f, variables)
            if v is not None:
                rec[f["name"]] = v
                adjustments.append(f"Filled required field '{f['name']}' from the ground-truth row")
            else:
                adjustments.append(f"Required field '{f['name']}' ({f['type']}) has no value in the body or the row")
    prim = primary_field(fields)
    q = _question(variables)
    if static and prim and q:
        cur = rec.get(prim["name"])
        new = _with_question(cur, q) if not _empty(cur) else value_for(prim, variables)
        if new is not None and new != cur:
            rec[prim["name"]] = new
            adjustments.append(
                f"Body has no placeholders, so '{prim['name']}' was set to the question")


def satisfy_required(payload: Any, schema: Optional[dict], variables: Dict[str, Any],
                     static: bool = False) -> Tuple[Any, List[str]]:
    """Return ``(payload, adjustments)`` with the endpoint's required fields present."""
    if not schema or not schema.get("fields") or not isinstance(payload, dict):
        return payload, []
    fields = schema["fields"]
    out = copy.deepcopy(payload)
    adj: List[str] = []
    if isinstance(out.get("dataframe_records"), list):
        recs = out["dataframe_records"] or [{}]
        for rec in recs:
            if isinstance(rec, dict):
                _fix_record(rec, fields, variables, static, adj)
        out["dataframe_records"] = recs
    elif isinstance(out.get("dataframe_split"), dict):
        ds = out["dataframe_split"]
        cols = list(ds.get("columns") or [])
        rows = ds.get("data") or [[None] * len(cols)]
        recs = [dict(zip(cols, r)) for r in rows]
        for rec in recs:
            _fix_record(rec, fields, variables, static, adj)
        for rec in recs:
            for k in rec:
                if k not in cols:
                    cols.append(k)
        ds["columns"] = cols
        ds["data"] = [[rec.get(c) for c in cols] for rec in recs]
        if "index" in ds:
            ds["index"] = list(range(len(recs)))
    elif isinstance(out.get("instances"), list) and all(isinstance(r, dict) for r in out["instances"]):
        recs = out["instances"] or [{}]
        for rec in recs:
            _fix_record(rec, fields, variables, static, adj)
        out["instances"] = recs
    elif isinstance(out.get("inputs"), dict):
        _fix_record(out["inputs"], fields, variables, static, adj)
    elif isinstance(out.get("inputs"), list) and all(isinstance(r, dict) for r in out["inputs"]):
        for rec in out["inputs"]:
            _fix_record(rec, fields, variables, static, adj)
    else:
        _fix_record(out, fields, variables, static, adj)
    # de-duplicate (one line per field, not per record)
    seen, uniq = set(), []
    for a in adj:
        if a not in seen:
            seen.add(a)
            uniq.append(a)
    return out, uniq


def suggest_template(schema: Optional[dict]) -> Optional[str]:
    """A body template for the endpoint: required fields + the question."""
    if not schema or not schema.get("fields"):
        return None
    fields = schema["fields"]
    prim = primary_field(fields)
    rec: Dict[str, Any] = {}
    for f in fields:
        if not (f["required"] or f is prim):
            continue
        if _is_messages(f):
            rec[f["name"]] = [{"role": "user", "content": "{{question}}"}]
        elif f["name"] == "custom_inputs":
            rec[f["name"]] = "{{agent_inputs}}"
        else:
            rec[f["name"]] = "{{question}}" if f is prim else "{{" + f["name"] + "}}"
    body = rec if schema.get("source") == "openapi" else {"dataframe_records": [rec]}
    return json.dumps(body, indent=2)


__all__ = ["discover_schema", "satisfy_required", "suggest_template", "parse_mlflow_schema",
           "parse_missing_inputs", "primary_field", "endpoint_name", "remember"]
