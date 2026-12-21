"""Required-field auto-fill for registered serving_endpoint connections."""

import json

from services import endpoint_schema as es

RAG_ERR = ("Failed to enforce schema of data '            corpus\n0  discovery_guide' with schema "
           "'['query': string (required), 'corpus': string (optional), 'num_results': long (optional), "
           "'category': string (optional)]'. Error: Model is missing inputs ['query'].")
AGENT_ERR = ("Failed to enforce schema of data 'x' with schema '['background': boolean (optional), "
             "'context': {conversation_id: string (optional), user_id: string (optional)} (optional), "
             "'custom_inputs': Map(str -> Any) (optional), 'input': Array(Any) (required)]'.")
V = {"question": "What is X?", "agent_inputs": {"request_id": "1"}}


def test_parse_mlflow_schema_handles_nested_types():
    f = es.parse_mlflow_schema(AGENT_ERR)
    assert [(x["name"], x["required"]) for x in f] == [
        ("background", False), ("context", False), ("custom_inputs", False), ("input", True)]
    assert es.parse_missing_inputs(RAG_ERR) == ["query"]


def test_fills_missing_required_field():
    schema = {"source": "mlflow_signature", "fields": es.parse_mlflow_schema(RAG_ERR)}
    out, adj = es.satisfy_required({"dataframe_records": [{"corpus": "c"}]}, schema, V)
    assert out == {"dataframe_records": [{"corpus": "c", "query": "What is X?"}]}
    assert adj


def test_static_body_gets_row_question_and_keeps_other_fields():
    schema = {"source": "mlflow_signature", "fields": es.parse_mlflow_schema(RAG_ERR)}
    body = {"dataframe_records": [{"query": "fixed", "corpus": "c", "num_results": 5}]}
    out, _ = es.satisfy_required(body, schema, V, static=True)
    assert out["dataframe_records"][0] == {"query": "What is X?", "corpus": "c", "num_results": 5}
    # templated bodies are never overridden
    out2, adj2 = es.satisfy_required(body, schema, V, static=False)
    assert out2 == body and adj2 == []


def test_dataframe_split_and_messages():
    schema = {"source": "mlflow_signature", "fields": es.parse_mlflow_schema(AGENT_ERR)}
    out, _ = es.satisfy_required({"dataframe_split": {"columns": ["custom_inputs"], "data": [[{}]]}}, schema, V)
    ds = out["dataframe_split"]
    assert ds["columns"] == ["custom_inputs", "input"]
    assert ds["data"][0][1] == [{"role": "user", "content": "What is X?"}]


def test_chat_static_replaces_last_user_message_only():
    schema = {"source": "openapi", "fields": [{"name": "messages", "type": "array", "required": True},
                                              {"name": "max_tokens", "type": "integer", "required": False}]}
    body = {"messages": [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "hi"}]}
    out, _ = es.satisfy_required(body, schema, V, static=True)
    assert out["messages"] == [{"role": "system", "content": "Be brief"}, {"role": "user", "content": "What is X?"}]


def test_recorded_request_in_gt_question_is_replayed_natively():
    import importlib, sys, types
    if "core" not in sys.modules:
        core = types.ModuleType("core"); core.config = types.SimpleNamespace(api_key="x")
        sys.modules["core"] = core; sys.modules["core.config"] = core.config
    sec = importlib.import_module("services.serving_endpoint_client")
    q = ("{'req': {'tool_choice': None, 'tools': None, 'input': [{'status': None, 'content': "
         "'Summarize Lumen Media', 'role': 'user', 'type': 'message'}], "
         "'custom_inputs': {'session_id': 'Lumen Media'}, 'context': None}}")
    req = sec.parse_recorded_request(q)
    assert req == {"input": [{"content": "Summarize Lumen Media", "role": "user", "type": "message"}],
                   "custom_inputs": {"session_id": "Lumen Media"}}
    v = sec.build_variables({"question": q, "groundtruth": "g"})
    assert v["question"] == "Summarize Lumen Media" and v["recorded_request"] == req
    assert sec.parse_recorded_request("What is the product?") is None
    assert sec.parse_recorded_request("{'a': 1}") is None
    assert sec.is_default_template(None) and not sec.is_default_template('{"q": "{{question}}"}')


def _sec():
    import importlib, sys, types
    if "core" not in sys.modules:
        core = types.ModuleType("core"); core.config = types.SimpleNamespace(api_key="x")
        sys.modules["core"] = core; sys.modules["core.config"] = core.config
    return importlib.import_module("services.serving_endpoint_client")


GT = "The platform is a cloud system for finance and HR, used by thousands of companies."


def test_groundtruth_is_never_sent_to_the_endpoint():
    sec = _sec()
    row = {"question": "What is the product?", "groundtruth": GT, "question_number": 3}
    ai = sec.build_agent_inputs(row)
    assert ai["text_assessments"] == "What is the product?" and ai["retrieval_assessments"] == ""
    v = sec.build_variables(row)
    assert "groundtruth" not in v and GT not in json.dumps(v)
    # {{groundtruth}} in a template renders empty, never the answer
    body = sec.render_body('{"q": "{{question}}", "gt": "{{groundtruth}}"}', v)
    assert body["q"] == "What is the product?" and GT not in json.dumps(body)
    assert any("never sent" in w for w in sec.template_warnings('{"gt": "{{groundtruth}}"}'))


def test_scrub_removes_groundtruth_from_replayed_requests():
    sec = _sec()
    inner = json.dumps({"text_assessments": "What is the product?", "retrieval_assessments": GT})
    payload = {"input": [{"role": "user", "content": inner}],
               "custom_inputs": {"text_assessments": "What is the product?", "retrieval_assessments": GT}}
    out, n = sec.scrub_groundtruth(payload, GT)
    assert n == 2 and GT not in json.dumps(out)
    assert json.loads(out["input"][0]["content"])["text_assessments"] == "What is the product?"
    assert out["custom_inputs"]["text_assessments"] == "What is the product?"


def test_recorded_agent_inputs_content_yields_real_question():
    sec = _sec()
    q = str({"req": {"input": [{"role": "user", "content": json.dumps(
        {"request_id": "1", "text_assessments": "Google Inc."})}]}})
    assert sec.build_variables({"question": q})["question"] == "Google Inc."


def test_suggest_template():
    schema = {"source": "mlflow_signature", "fields": es.parse_mlflow_schema(RAG_ERR)}
    assert '"query": "{{question}}"' in es.suggest_template(schema)
