"""Load tests against Model Serving endpoints (HTTP, Responses API).

No network: requests.post is replaced with a fake streaming response.
"""

import json

import requests

from services import load_test_service as lts

TRACE_QUESTION = (
    "{'req': {'tool_choice': None, 'stream': None, 'input': [{'status': None, "
    "'content': 'How should we classify that use case?', 'role': 'user', 'type': 'message'}], "
    "'custom_inputs': {'session_id': 'Lumen Media'}, 'context': None}}"
)
HOST = "https://example.cloud.databricks.com/serving-endpoints/partner-agent/invocations"


class _Resp:
    def __init__(self, status=200, lines=(), ctype="text/event-stream", body=None, text=""):
        self.status_code = status
        self.headers = {"content-type": ctype}
        self._lines = list(lines)
        self._body = body
        self.text = text

    def iter_lines(self, decode_unicode=True):
        return iter(self._lines)

    def json(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _sse(*events):
    return [f"data: {json.dumps(e)}" for e in events] + ["data: [DONE]"]


def _patch_post(monkeypatch, resp, sent):
    def fake_post(url, **kwargs):
        sent.update(url=url, **kwargs)
        if isinstance(resp, Exception):
            raise resp
        return resp
    monkeypatch.setattr(lts.requests, "post", fake_post)


def test_parse_trace_question_extracts_user_text_and_custom_inputs():
    assert lts._parse_question(TRACE_QUESTION) == (
        "How should we classify that use case?", {"session_id": "Lumen Media"},
    )


def test_parse_leaves_plain_and_unparseable_text_alone():
    for raw in ("What is SEAL?", "{not a dict", "{'req': {'input': []}}", "__import__('os')"):
        assert lts._parse_question(raw) == (raw, {})


def test_parse_json_messages_and_content_parts():
    raw = json.dumps({"messages": [{"role": "system", "content": "s"},
                                   {"role": "user", "content": [{"type": "text", "text": "hello"}]}]})
    assert lts._parse_question(raw) == ("hello", {})


def test_invocations_url():
    assert lts._invocations_url("https://h/serving-endpoints/a") == "https://h/serving-endpoints/a/invocations"
    assert lts._invocations_url("h/serving-endpoints/a/invocations/") == "https://h/serving-endpoints/a/invocations"
    assert lts._is_serving_endpoint(HOST) and not lts._is_serving_endpoint("https://my-app.databricksapps.com")


def test_agent_with_item_events_succeeds(monkeypatch):
    sent = {}
    lines = _sse(
        {"type": "response.output_item.done", "item": {"type": "function_call", "name": "tool"}},
        {"type": "response.output_item.done", "item": {"type": "function_call_output", "output": "x"}},
        {"type": "response.output_item.done", "item": {"type": "message", "role": "assistant",
                                                      "content": [{"type": "output_text", "text": "Answer"}]}},
    )
    _patch_post(monkeypatch, _Resp(lines=lines), sent)
    r = lts.LoadTestService._run_serving_request(HOST, "q", {"session_id": "S"}, 1, 2, "tok")
    assert r["success"] is True and r["error"] is None
    assert r["response_preview"] == "Answer" and r["chunks"] == 3
    assert r["ttft_ms"] is not None and r["total_time_ms"] >= r["ttft_ms"]
    assert (r["user"], r["request"]) == (1, 2)
    assert sent["url"] == HOST and sent["stream"] is True
    assert sent["headers"]["Authorization"] == "Bearer tok"
    assert sent["json"] == {"input": [{"role": "user", "content": "q"}], "stream": True,
                            "custom_inputs": {"session_id": "S"}}


def test_token_streaming_agent_concatenates_deltas(monkeypatch):
    lines = _sse({"type": "response.output_text.delta", "delta": "Hel"},
                 {"type": "response.output_text.delta", "delta": "lo"})
    _patch_post(monkeypatch, _Resp(lines=lines), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] and r["response_preview"] == "Hello" and r["chunks"] == 2


def test_non_streaming_json_body(monkeypatch):
    body = {"output": [{"type": "message", "content": [{"type": "output_text", "text": "Hi"}]}]}
    _patch_post(monkeypatch, _Resp(ctype="application/json", body=body), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] and r["response_preview"] == "Hi"


def test_http_error_is_reported(monkeypatch):
    _patch_post(monkeypatch, _Resp(status=403, text="PERMISSION_DENIED"), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] is False and r["error"].startswith("HTTP 403: PERMISSION_DENIED")


def test_connection_error_is_reported(monkeypatch):
    _patch_post(monkeypatch, requests.ConnectionError("refused"), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] is False and "ConnectionError" in r["error"]


def test_stream_without_answer_is_a_failure(monkeypatch):
    lines = _sse({"type": "response.output_item.done", "item": {"type": "function_call"}})
    _patch_post(monkeypatch, _Resp(lines=lines), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] is False and r["error"] == "Endpoint returned no answer text"


def test_error_event_marks_failure(monkeypatch):
    lines = _sse({"type": "error", "message": "rate limited"},
                 {"type": "response.output_text.delta", "delta": "partial"})
    _patch_post(monkeypatch, _Resp(lines=lines), {})
    r = lts.LoadTestService._run_serving_request(HOST, "q", {}, 0, 0, "tok")
    assert r["success"] is False and "rate limited" in r["error"]


def test_run_routes_serving_hosts_to_http_and_parses_questions(monkeypatch):
    calls = []
    monkeypatch.setattr(lts.LoadTestService, "_get_oauth_token", staticmethod(lambda: "tok"))
    monkeypatch.setattr(lts.LoadTestService, "_run_serving_request",
                        staticmethod(lambda h, q, ci, u, r, t: calls.append(("http", q, ci)) or {"success": True}))
    monkeypatch.setattr(lts.LoadTestService, "_run_single_request",
                        staticmethod(lambda h, q, u, r, t, uid: calls.append(("ws", q)) or {"success": True}))
    updates = {}
    svc = lts.LoadTestService(db=None)
    monkeypatch.setattr(svc, "_update", lambda _id, fields: updates.update(fields))
    svc._run_load_test("lt1", HOST, [TRACE_QUESTION], 1, 1, 0, "me")
    svc._run_load_test("lt2", "https://my-app.databricksapps.com", ["plain"], 1, 1, 0, "me")
    assert calls == [("http", "How should we classify that use case?", {"session_id": "Lumen Media"}),
                     ("ws", "plain")]
    assert updates["status"] == "COMPLETED"
