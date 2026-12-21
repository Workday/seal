"""Invoke a Databricks Model Serving agent by its invocation URL.

A connection is ``{name, url, body_template}`` (connection_type
``serving_endpoint``). ``body_template`` is the JSON request body the user
entered when registering the connection. The same JSON shape is sent on
every call (TEST and evaluations); only ``{{placeholders}}`` are filled in:

* A string that is exactly ``"{{name}}"`` is replaced by the raw value
  (objects/lists/numbers keep their type).
* ``{{name}}`` inside a longer string is replaced by the value as text.
* ``{{name|fallback}}`` uses ``fallback`` when ``name`` is missing/empty
  (e.g. ``"corpus": "{{corpus|discovery_guide}}"``).
* Unknown placeholders without a fallback are left untouched.

A body with no placeholders is static: every evaluation row sends the same
request (and so gets the same answer). :func:`template_warnings` flags that.

Available placeholders: every ground-truth column (``question``,
``groundtruth``, ``question_number``, ``topic_name``, ...), ``prompt``
(= question), the agent fields ``request_id``, ``source``,
``text_assessments``, ``retrieval_assessments``, plus ``agent_inputs``
(object) and ``agent_inputs_json`` (string).

Connections saved without a template use :data:`DEFAULT_BODY_TEMPLATE`,
the notebook ``dataframe_split`` [input, custom_inputs] body.

Auth: ``Authorization: Bearer <token>``, where the token is the secret
``seal-databricks-secrets/databricks-api-key`` (the same value as
``dbutils.secrets.get(scope="seal-databricks-secrets", key="databricks-api-key")``).
In the app it arrives as env ``DATABRICKS_API_KEY`` via the
``databricks-api-key`` secret resource; if that is empty it is read from the
secret scope with the Databricks SDK.
"""

from __future__ import annotations

import ast
import base64
import json
import re
import threading
import time
from typing import Any, Dict, Optional

import pandas as pd
import requests

from core import config

CONNECTION_TYPE = "serving_endpoint"
DEFAULT_TIMEOUT_S = 300.0

SECRET_SCOPE = "seal-databricks-secrets"
SECRET_KEY = "databricks-api-key"

# Pre-filled in the Add Connection form; also used for connections saved
# before body templates existed (same body the notebook score_model sends).
DEFAULT_BODY_TEMPLATE = json.dumps({
    "dataframe_split": {
        "index": [0],
        "columns": ["input", "custom_inputs"],
        "data": [[
            [{"role": "user", "content": "{{agent_inputs_json}}"}],
            {
                "request_id": "{{request_id}}",
                "source": "{{source}}",
                "text_assessments": "{{text_assessments}}",
                "retrieval_assessments": "{{retrieval_assessments}}",
            },
        ]],
    }
}, indent=2)

# {{name}} or {{name|fallback}}
_PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z0-9_.\-]+)\s*(?:\|([^}]*))?\}\}")
# Any {{...}}; ones that are not a valid placeholder (e.g. "{{what is the product}}")
# are literal text: the braces are dropped and the inner text is sent.
_BRACED = re.compile(r"\{\{([^{}]*)\}\}")


def literal_braces(text: str) -> list:
    """``{{...}}`` segments that are not placeholders (sent as plain text)."""
    return [m.group(0) for m in _BRACED.finditer(text or "") if not _PLACEHOLDER.fullmatch(m.group(0))]

# Always available, regardless of the ground-truth columns.
# The expected answer is NEVER sent to the endpoint: it is not a placeholder,
# it is not used for any auto-filled field, and any copy of it found in an
# outgoing body is blanked (see scrub_groundtruth).
GROUNDTRUTH_KEYS = ("groundtruth", "ground_truth", "expected_answer", "expected_response")

KNOWN_PLACEHOLDERS = ("question", "question_number", "topic_name", "prompt",
                      "request_id", "source", "text_assessments", "retrieval_assessments",
                      "agent_inputs", "agent_inputs_json")

# Fixed body used by the TEST buttons.
SAMPLE_AGENT_INPUTS: Dict[str, str] = {
    "request_id": "1",
    "source": "random_source",
    "text_assessments": "text_assessments",
    "retrieval_assessments": "retrieval_assessments",
}


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return str(value)


def build_agent_inputs(gt_row: Dict[str, Any], idx: int = 0) -> Dict[str, str]:
    """Map one ground-truth row to the agent's ``custom_inputs``.

    A field that already exists on the ground-truth row (e.g. an uploaded
    ``text_assessments`` column) is used as-is. Otherwise:
      * request_id            <- question_number (or row position + 1)
      * source                <- topic_name (or question_set_id)
      * text_assessments      <- question
      * retrieval_assessments <- "" (never the groundtruth: the endpoint must
                                 answer on its own, not be handed the answer)
    """
    row = gt_row or {}

    def pick(key: str, *fallbacks: Any) -> str:
        for v in (row.get(key), *fallbacks):
            s = _text(v).strip()
            if s:
                return s
        return ""

    return {
        "request_id": pick("request_id", row.get("question_number"), idx + 1),
        "source": pick("source", row.get("topic_name"), row.get("question_set_id"), "seal_eval"),
        "text_assessments": pick("text_assessments", row.get("question")),
        "retrieval_assessments": pick("retrieval_assessments"),
    }


def _plain(value: Any) -> Any:
    """JSON-safe raw value (numpy scalars -> Python, NaN/None -> "")."""
    if value is None:
        return ""
    if hasattr(value, "item") and not isinstance(value, (dict, list, str)):
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, float) and pd.isna(value):
        return ""
    return value


# Keys that mark a serialized endpoint request (Responses / chat / MLflow).
_REQUEST_KEYS = ("input", "messages", "dataframe_records", "dataframe_split", "instances", "inputs")


def _strip_none(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {k: _strip_none(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [_strip_none(v) for v in obj]
    return obj


def _load_request_obj(question: Any) -> Any:
    """The question as a parsed object (JSON or Python literal), else None."""
    if isinstance(question, dict):
        return question
    text = str(question or "").strip()
    if not (text.startswith("{") and text.endswith("}")):
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        return ast.literal_eval(text)  # literals only; never executes code
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return None


def parse_recorded_request(question: Any) -> Optional[Dict[str, Any]]:
    """The endpoint request stored in a ground-truth ``question``, if any.

    Question sets imported from inference tables / traces store the whole
    request (e.g. ``{'req': {'input': [{'role': 'user', 'content': 'ping'}],
    'custom_inputs': ..., 'tools': None, ...}}`` as JSON or a Python repr).
    Returns that request with ``None`` fields dropped, else ``None``.
    """
    obj = _load_request_obj(question)
    if not isinstance(obj, dict):
        return None
    for wrapper in ("req", "request", "request_body"):
        if isinstance(obj.get(wrapper), dict) and len(obj) == 1:
            obj = obj[wrapper]
            break
    if not any(k in obj for k in _REQUEST_KEYS):
        return None
    return _strip_none(obj)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content).strip()
    return "" if content is None else str(content)


def recorded_question_text(req: Dict[str, Any]) -> str:
    """The last user message of a recorded request (the real question)."""
    msgs = req.get("input") if isinstance(req.get("input"), list) else req.get("messages")
    text = ""
    if isinstance(msgs, list):
        users = [m for m in msgs if isinstance(m, dict) and m.get("role", "user") == "user"]
        if users:
            text = _content_text(users[-1].get("content"))
    elif isinstance(req.get("input"), str):
        text = req["input"]
    # Content that is itself the agent_inputs JSON: the question is text_assessments.
    if text.strip().startswith("{"):
        try:
            inner = json.loads(text)
            if isinstance(inner, dict) and _text(inner.get("text_assessments")).strip():
                return _text(inner["text_assessments"]).strip()
        except ValueError:
            pass
    return text


def _norm(text: Any) -> str:
    return " ".join(_text(text).split()).lower()


def scrub_groundtruth(payload: Any, groundtruth: Any) -> tuple:
    """Blank every string in ``payload`` that is (or contains) the groundtruth.

    Final guard so the expected answer can never reach the endpoint, e.g. via
    a replayed request or a ground-truth column copied into the body.
    Returns ``(payload, n_blanked)``.
    """
    gt = _norm(groundtruth)
    if len(gt) < 20:  # short answers (yes/no, numbers) could collide with real inputs
        return payload, 0
    counter = [0]
    return _scrub_node(payload, gt, counter), counter[0]


def _scrub_node(node: Any, gt: str, counter: list) -> Any:
    """Recursive worker for scrub_groundtruth; counter[0] counts blanked strings."""
    if isinstance(node, dict):
        return {k: _scrub_node(v, gt, counter) for k, v in node.items()}
    if isinstance(node, list):
        return [_scrub_node(v, gt, counter) for v in node]
    if isinstance(node, str) and gt in _norm(node):
        return _scrub_matching_string(node, gt, counter)
    return node


def _scrub_matching_string(node: str, gt: str, counter: list) -> str:
    if node.strip().startswith("{"):
        try:  # JSON-in-a-string (agent_inputs_json): scrub inside it
            return json.dumps(_scrub_node(json.loads(node), gt, counter))
        except ValueError:
            pass
    counter[0] += 1
    return ""


def is_default_template(template: Any) -> bool:
    try:
        return json.loads(parse_body_template(template)) == json.loads(DEFAULT_BODY_TEMPLATE)
    except ValueError:
        return False


def build_variables(gt_row: Optional[Dict[str, Any]] = None, idx: int = 0,
                    question: Optional[str] = None) -> Dict[str, Any]:
    """Placeholder values for one ground-truth row.

    If the row's ``question`` is a recorded endpoint request, ``question``
    becomes its user message text and the request itself is kept as
    ``recorded_request`` (the raw value stays in ``question_raw``).
    """
    row = dict(gt_row or {})
    if question is not None:
        row.setdefault("question", question)
    recorded = parse_recorded_request(row.get("question"))
    if recorded is not None:
        row["question_raw"] = row.get("question")
        row["question"] = recorded_question_text(recorded) or row.get("question")
    agent_inputs = build_agent_inputs(row, idx)
    variables: Dict[str, Any] = {str(k): v for k, v in row.items()
                                 if str(k).lower() not in GROUNDTRUTH_KEYS}
    variables.update(agent_inputs)
    variables.setdefault("prompt", row.get("question", ""))
    variables["agent_inputs"] = agent_inputs
    variables["agent_inputs_json"] = json.dumps(agent_inputs)
    if recorded is not None:
        variables["recorded_request"] = recorded
    return variables


def sample_variables(question: Optional[str] = None) -> Dict[str, Any]:
    """Placeholder values used by the TEST buttons.

    ``question`` is the Test question typed in the form; it fills
    ``{{question}}`` / ``{{prompt}}`` / ``{{text_assessments}}``. Without it
    the fixed sample values are used.
    """
    s = SAMPLE_AGENT_INPUTS
    q = (question or "").strip()
    return build_variables({
        "question_number": s["request_id"],
        "topic_name": s["source"],
        "question": q or s["text_assessments"],
        "retrieval_assessments": s["retrieval_assessments"],
    })


def parse_body_template(template: Any) -> str:
    """Validate a user-entered JSON body; returns it pretty-printed.

    Empty -> :data:`DEFAULT_BODY_TEMPLATE`. Raises ``ValueError`` if it is
    not a JSON object/array.
    """
    if isinstance(template, (dict, list)):
        obj = template
    else:
        text = str(template or "").strip()
        if not text:
            return DEFAULT_BODY_TEMPLATE
        try:
            obj = json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"Request body is not valid JSON: {e.msg} (line {e.lineno}, column {e.colno})")
    if not isinstance(obj, (dict, list)):
        raise ValueError("Request body must be a JSON object or array")
    return json.dumps(obj, indent=2)


def template_placeholders(template: Any) -> list:
    """Placeholder names used in the template, in order, without duplicates."""
    text = parse_body_template(template)
    seen = []
    for m in _PLACEHOLDER.finditer(text):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def template_warnings(template: Any) -> list:
    """Human-readable warnings about a body template (never blocks saving)."""
    text = parse_body_template(template)
    warnings = []
    literals = literal_braces(text)
    if literals:
        warnings.append(
            "Not a placeholder (sent as plain text without the braces): "
            + ", ".join(sorted(set(literals)))
            + ". Placeholders are variable names like {{question}}; to ask a fixed question, "
            "write it without braces."
        )
    if not _PLACEHOLDER.search(text):
        warnings.append(
            "The request body has no {{placeholders}}. Test sends it exactly as written; "
            "during evaluations each row's question is put into the endpoint's text field "
            "automatically and every other value stays fixed. Use \"{{question}}\" to choose "
            "the field yourself."
        )
    gt_used = sorted({m.group(1) for m in _PLACEHOLDER.finditer(text)
                      if m.group(1).lower() in GROUNDTRUTH_KEYS})
    if gt_used:
        warnings.append(
            "The expected answer is never sent to the endpoint, so these placeholders are left "
            "empty: " + ", ".join("{{%s}}" % n for n in gt_used) + "."
        )
    unknown = [m.group(1) for m in _PLACEHOLDER.finditer(text)
               if m.group(2) is None and m.group(1) not in KNOWN_PLACEHOLDERS
               and m.group(1).lower() not in GROUNDTRUTH_KEYS]
    if unknown:
        warnings.append(
            "These placeholders are only filled if the ground-truth data has a column with that "
            "name; otherwise they are sent as literal text: "
            + ", ".join(sorted(set(unknown)))
            + ". Add a fallback like {{name|value}} if needed."
        )
    return warnings


def _lookup(variables: Dict[str, Any], name: str, fallback: Optional[str]):
    """(found, value) for a placeholder; empty values use the fallback."""
    if name in variables and _text(_plain(variables[name])).strip() != "":
        return True, variables[name]
    if fallback is not None:
        try:  # {{num_results|5}} -> 5, {{flag|true}} -> True
            return True, json.loads(fallback)
        except ValueError:
            return True, fallback
    if name in variables:
        return True, variables[name]
    return False, None


def render_body(template: Any, variables: Dict[str, Any]) -> Any:
    """Fill ``{{placeholders}}`` in the JSON template, keeping its shape."""
    obj = json.loads(parse_body_template(template))
    return _render_node(obj, variables)


def _render_node(node: Any, variables: Dict[str, Any]) -> Any:
    if isinstance(node, dict):
        return {k: _render_node(v, variables) for k, v in node.items()}
    if isinstance(node, list):
        return [_render_node(v, variables) for v in node]
    if isinstance(node, str):
        return _render_string(node, variables)
    return node


def _render_string(node: str, variables: Dict[str, Any]) -> Any:
    whole = _PLACEHOLDER.fullmatch(node.strip())
    if whole:
        found, value = _lookup(variables, whole.group(1), whole.group(2))
        if found:
            return _plain(value)

    def repl(m):
        found, value = _lookup(variables, m.group(1), m.group(2))
        return _text(_plain(value)) if found else m.group(0)

    out = _PLACEHOLDER.sub(repl, node)
    # {{free text}} that is not a placeholder -> the text itself
    return _BRACED.sub(
        lambda m: m.group(0) if _PLACEHOLDER.fullmatch(m.group(0)) else m.group(1).strip(),
        out,
    )


def build_payload(agent_inputs: Dict[str, Any]) -> Dict[str, Any]:
    """Same body the notebook's score_model() sends."""
    df = pd.DataFrame([{
        "input": [{"role": "user", "content": json.dumps(agent_inputs)}],
        "custom_inputs": agent_inputs,
    }])
    return {"dataframe_split": df.to_dict(orient="split")}


_token_lock = threading.Lock()
_secret_token: Optional[str] = None


def _secret_from_scope() -> str:
    """App-side equivalent of dbutils.secrets.get(SECRET_SCOPE, SECRET_KEY)."""
    global _secret_token
    with _token_lock:
        if _secret_token is None:
            from databricks.sdk import WorkspaceClient
            raw = WorkspaceClient().secrets.get_secret(scope=SECRET_SCOPE, key=SECRET_KEY).value or ""
            try:
                _secret_token = base64.b64decode(raw).decode("utf-8").strip()
            except Exception:
                _secret_token = raw.strip()
        return _secret_token


def get_token() -> str:
    token = (config.api_key or "").strip()
    if token:
        return token
    try:
        token = _secret_from_scope()
    except Exception as e:
        raise ValueError(
            f"DATABRICKS_API_KEY is not set and secret {SECRET_SCOPE}/{SECRET_KEY} could not be read: {e}"
        )
    if not token:
        raise ValueError(f"secret {SECRET_SCOPE}/{SECRET_KEY} is empty")
    return token


def _auth_headers() -> Dict[str, str]:
    return {"Authorization": f"Bearer {get_token()}", "Content-Type": "application/json"}


def _responses_text(item: Any) -> Optional[str]:
    """Assistant text from a Responses-API object: output[].content[].text."""
    if not isinstance(item, dict) or not isinstance(item.get("output"), list):
        return None
    parts = []
    for out in item["output"]:
        content = out.get("content") if isinstance(out, dict) else None
        parts.extend(_output_content_parts(content))
    return "\n\n".join(parts) if parts else None


def _output_content_parts(content: Any) -> list:
    """Non-empty stripped text pieces of one Responses-API output content."""
    if isinstance(content, str):
        return [content.strip()] if content.strip() else []
    if isinstance(content, list):
        return [
            c["text"].strip() for c in content
            if isinstance(c, dict) and isinstance(c.get("text"), str) and c["text"].strip()
        ]
    return []


def extract_text(result: Any) -> str:
    """Readable answer from the invocation response; JSON as a fallback."""
    body = result.get("predictions", result) if isinstance(result, dict) else result
    if isinstance(body, list) and len(body) == 1:
        body = body[0]
    if isinstance(body, str):
        return body.strip()
    return (
        _responses_text(body)
        or _chat_completion_text(body)
        or _named_field_text(body)
        or json.dumps(body, default=str)
    )


def _chat_completion_text(body: Any) -> Optional[str]:
    """choices[0] text of a chat/completions response (foundation & external models)."""
    if not (isinstance(body, dict) and isinstance(body.get("choices"), list) and body["choices"]):
        return None
    c0 = body["choices"][0] if isinstance(body["choices"][0], dict) else {}
    msg = c0.get("message") or {}
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, list):
        content = "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    content = content or c0.get("text")
    if isinstance(content, str) and content.strip():
        return content.strip()
    return None


def _named_field_text(body: Any) -> Optional[str]:
    if isinstance(body, dict):
        for k in ("response", "text", "answer", "content", "output"):
            if isinstance(body.get(k), str) and body[k].strip():
                return body[k].strip()
    return None


def _post(url: str, headers: Dict[str, str], payload: Any, timeout_s: float):
    from services.url_guard import validate_outbound_url
    validate_outbound_url(url)
    return requests.post(url, headers=headers,
                         data=json.dumps(payload, allow_nan=True, default=str),
                         timeout=timeout_s)


def score_model(url: str, agent_inputs: Optional[Dict[str, Any]] = None,
                timeout_s: float = DEFAULT_TIMEOUT_S,
                body_template: Any = None,
                variables: Optional[Dict[str, Any]] = None,
                auto_schema: bool = True,
                question_into_static: bool = True,
                groundtruth: Any = None) -> Dict[str, Any]:
    """POST to the invocation URL.

    With ``body_template`` the user's JSON is sent with placeholders filled
    from ``variables``; otherwise the default dataframe_split body built
    from ``agent_inputs``.

    With ``auto_schema`` (default) the endpoint's input schema is discovered
    (services/endpoint_schema.py) and every *required* field the body is
    missing is filled from the row; a static body gets the row's question in
    its primary text field. A 400 schema error triggers one fixed retry.

    Returns ``{status, response, raw, error, http_status, latency_ms,
    request, adjustments, schema}`` (``request`` = the exact body sent);
    never raises for HTTP/transport/template errors.
    """
    from services import endpoint_schema as es

    started = time.monotonic()
    out: Dict[str, Any] = {"status": "error", "response": "", "raw": None,
                           "error": None, "http_status": None, "latency_ms": 0.0,
                           "request": None, "adjustments": [], "schema": None}
    try:
        vars_ = variables if variables is not None else build_variables(agent_inputs or {})
        payload, static = _initial_payload(
            agent_inputs, body_template, vars_, question_into_static, out["adjustments"])
        headers = _auth_headers()
        schema = es.discover_schema(url, headers) if auto_schema else None
        if schema:
            payload, adj = es.satisfy_required(payload, schema, vars_, static)
            out["adjustments"].extend(adj)
        payload, blanked = scrub_groundtruth(payload, groundtruth)
        if blanked:
            out["adjustments"].append(
                f"Removed the expected answer from {blanked} request field(s) so the endpoint answers on its own")
        out["schema"] = schema
        out["request"] = payload
        resp = _post(url, headers, payload, timeout_s)
        if auto_schema and resp.status_code == 400:
            resp = _retry_after_schema_error(
                es, url, headers, payload, resp, out, vars_, static, groundtruth, timeout_s)
        _record_response(out, resp)
    except (requests.RequestException, ValueError) as e:
        out["error"] = str(e)
    out["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
    return out


def _initial_payload(agent_inputs, body_template, vars_, question_into_static, adjustments):
    """(payload, static) to send before any schema fixes."""
    recorded = vars_.get("recorded_request")
    if recorded is not None and (not body_template or is_default_template(body_template)):
        # The GT row holds the endpoint's own request: replay it as-is so
        # the endpoint gets its native format (input/messages/custom_inputs).
        payload = json.loads(json.dumps(recorded, default=str))
        adjustments.append(
            "Sent the request recorded in the ground-truth question in its original format")
        return payload, False
    if body_template:
        payload = render_body(body_template, vars_)
        # Evaluations put each row's question into a static body; Test
        # (question_into_static=False) sends the user's literal values as written.
        static = question_into_static and not _PLACEHOLDER.search(parse_body_template(body_template))
        return payload, static
    return build_payload(agent_inputs or {}), False


def _schema_error_fields(es, resp_text: str):
    fields = es.parse_mlflow_schema(resp_text)
    if not fields:
        fields = [{"name": n, "type": "string", "required": True}
                  for n in es.parse_missing_inputs(resp_text)] or None
    return fields


def _retry_after_schema_error(es, url, headers, payload, resp, out, vars_, static,
                              groundtruth, timeout_s):
    """One fixed retry after a 400 schema error; returns the response to use."""
    fields = _schema_error_fields(es, resp.text or "")
    if not fields:
        return resp
    schema = {"source": "mlflow_signature", "fields": fields}
    es.remember(url, schema)
    fixed, adj = es.satisfy_required(payload, schema, vars_, static)
    fixed, _ = scrub_groundtruth(fixed, groundtruth)
    if fixed == payload:
        return resp
    out["adjustments"].extend(adj + ["Retried after the endpoint reported a schema error"])
    out["schema"], out["request"] = schema, fixed
    return _post(url, headers, fixed, timeout_s)


def _record_response(out: Dict[str, Any], resp) -> None:
    out["http_status"] = resp.status_code
    try:
        out["raw"] = resp.json()
    except ValueError:
        out["raw"] = (resp.text or "")[:4000]
    if resp.status_code != 200:
        out["error"] = f"Request failed with status {resp.status_code}, {(resp.text or '')[:1000]}"
    else:
        out["status"] = "ok"
        out["response"] = extract_text(out["raw"])


def validate_url(url: str) -> str:
    url = (url or "").strip()
    if not url.lower().startswith("https://"):
        raise ValueError("url must be the endpoint invocation URL (https://.../serving-endpoints/<name>/invocations)")
    return url


__all__ = ["CONNECTION_TYPE", "DEFAULT_BODY_TEMPLATE", "SAMPLE_AGENT_INPUTS",
           "build_agent_inputs", "build_payload", "build_variables", "sample_variables",
           "parse_body_template", "render_body", "get_token", "KNOWN_PLACEHOLDERS",
           "template_placeholders", "template_warnings",
           "extract_text", "score_model", "validate_url"]
