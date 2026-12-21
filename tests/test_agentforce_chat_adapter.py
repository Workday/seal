"""Tests for the Agentforce chat adapter + import mapper.

Covers the transcript encodings the `Chat_Transcript__c` custom field
shows up in across Salesforce messaging deployments, plus the
importer's row → `imported_traces` doc mapping and idempotency.

These run without Databricks access — the SQL reader is exercised only
through its pure row-mapping method (`row_to_trace_doc`), which is the
part that has to be correct regardless of connectivity.
"""
from __future__ import annotations

import json

import pytest

from services.trace_adapters import detect_adapter
from services.trace_adapters.agentforce_chat import AgentforceChatAdapter
from services.agentforce_chat_import_service import AgentforceChatImportService


ADAPTER = AgentforceChatAdapter()
_RESET_PASSWORD = "reset my password"


# --- transcript fixtures, one per known encoding --------------------

JSON_ARRAY = json.dumps([
    {"role": "user", "content": _RESET_PASSWORD},
    {"role": "agent", "content": "Sure — I sent a reset link to your email."},
])

JSON_OBJ_MESSAGES = json.dumps({
    "messages": [
        {"sender": "Visitor", "text": "where is my order?"},
        {"sender": "Chatbot", "text": "Your order ships tomorrow."},
    ]
})

CONVERSATION_ENTRIES = json.dumps({
    "conversationEntries": [
        {"EntryType": "ParticipantChanged", "actor": "system"},
        {"EntryType": "RoutingResult", "actor": "system"},
        {"EntryType": "Message", "sender": "EndUser", "MessageText": "cancel my plan"},
        {"EntryType": "Message", "sender": "Agentforce",
         "MessageText": "I can help cancel — confirm the account email."},
    ]
})

PLAINTEXT_LIVEAGENT = (
    "( 12:01:33 PM ) Chatbot: Hi, how can I help?\n"
    "( 12:01:47 PM ) Visitor: " + _RESET_PASSWORD + "\n"
    "( 12:02:01 PM ) Chatbot: I sent a reset link."
)

PLAINTEXT_AGENT_CUSTOMER = (
    "Agent: Welcome to support.\n"
    "Customer: My integration is failing.\n"
    "Agent: Let's check the API logs together."
)

ALL_ENCODINGS = {
    "json_array": (JSON_ARRAY, _RESET_PASSWORD, "reset link"),
    "json_obj_messages": (JSON_OBJ_MESSAGES, "where is my order?", "ships tomorrow"),
    "conversation_entries": (CONVERSATION_ENTRIES, "cancel my plan", "confirm the account email"),
    "plaintext_liveagent": (PLAINTEXT_LIVEAGENT, _RESET_PASSWORD, "sent a reset link"),
    "plaintext_agent_customer": (PLAINTEXT_AGENT_CUSTOMER, "My integration is failing", "API logs"),
}


# --- detection ------------------------------------------------------

@pytest.mark.parametrize("name", list(ALL_ENCODINGS))
def test_detect_each_encoding(name):
    transcript, _, _ = ALL_ENCODINGS[name]
    assert ADAPTER.detect("", transcript) is True


def test_detect_via_envelope_marker():
    env = json.dumps({"source": "agentforce_messaging_session", "session_id": "0Mw1"})
    assert ADAPTER.detect(env, "[]") is True


def test_does_not_claim_magneto_traces():
    mag = json.dumps({
        "smol_agent_results": [],
        "messages": [{"type": "ai", "name": "deep_agent_v2", "content": "x"}],
    })
    assert ADAPTER.detect("", mag) is False


def test_registry_routes_to_agentforce():
    env = json.dumps({"source": "agentforce_messaging_session"})
    adapter = detect_adapter(env, JSON_ARRAY)
    assert adapter is not None and adapter.name == "agentforce_chat"


# --- extraction -----------------------------------------------------

@pytest.mark.parametrize("name", list(ALL_ENCODINGS))
def test_extract_user_and_answer(name):
    transcript, want_q, want_a = ALL_ENCODINGS[name]
    q = ADAPTER.extract_user_question("", transcript)
    out = ADAPTER.extract_agent_output("", transcript)
    assert want_q.lower() in q.lower()
    assert want_a.lower() in out.final_answer.lower()


@pytest.mark.parametrize("name", list(ALL_ENCODINGS))
def test_render_puts_answer_first(name):
    transcript, _, _ = ALL_ENCODINGS[name]
    out = ADAPTER.extract_agent_output("", transcript)
    render = out.render_for_judge()
    assert render.startswith("[AGENT ANSWER]")
    # Whole dialogue preserved as evidence.
    assert "chat_transcript" in json.dumps(out.tool_outputs)


def test_routing_noise_dropped():
    out = ADAPTER.extract_agent_output("", CONVERSATION_ENTRIES)
    # 2 real Message turns; the ParticipantChanged/RoutingResult are dropped.
    dialogue = out.tool_outputs[0]["content"]
    assert "ParticipantChanged" not in dialogue
    assert "RoutingResult" not in dialogue
    assert dialogue.count("\n") == 1  # exactly 2 turns


def test_empty_transcript_is_safe():
    out = ADAPTER.extract_agent_output("", "")
    assert out.final_answer == ""
    assert ADAPTER.detect("", "") is False


def test_unparseable_json_falls_back_to_raw():
    weird = "not json, not a transcript, just prose about nothing in particular"
    # detect() should decline (no speaker lines, not our envelope)
    assert ADAPTER.detect("", weird) is False


# --- importer row → doc mapping -------------------------------------

def _row(session_id="0Mw000001", transcript=JSON_ARRAY, created="2026-07-01T10:00:00Z"):
    return {
        "Id": session_id,
        "Chat_Transcript__c": transcript,
        "CreatedDate": created,
        "LastModifiedDate": created,
        "_ingested_at_utc": created,
    }


def test_row_to_trace_doc_shape():
    doc = AgentforceChatImportService.row_to_trace_doc(_row(), source_tag="af-test")
    # Required imported_traces fields present.
    for key in ("trace_id", "status", "request_preview", "response_preview",
                "extracted_input", "extracted_response", "request", "response",
                "tags", "import_id", "otel", "_adapter"):
        assert key in doc, f"missing {key}"
    assert doc["_adapter"] == "agentforce_chat"
    assert doc["status"] == "OK"
    assert _RESET_PASSWORD in doc["extracted_input"].lower()
    assert "reset link" in doc["extracted_response"].lower()
    assert doc["tags"]["source"] == "agentforce_messaging_session"
    assert doc["tags"]["source_tag"] == "af-test"
    assert doc["record_id"] == "0Mw000001"


def test_trace_id_is_deterministic_and_idempotent():
    d1 = AgentforceChatImportService.row_to_trace_doc(_row(session_id="ABC"))
    d2 = AgentforceChatImportService.row_to_trace_doc(_row(session_id="ABC"))
    d3 = AgentforceChatImportService.row_to_trace_doc(_row(session_id="XYZ"))
    assert d1["trace_id"] == d2["trace_id"]          # same session → same id
    assert d1["trace_id"] != d3["trace_id"]          # diff session → diff id
    assert d1["trace_id"].startswith("af:")


def test_timestamp_from_datetime():
    from datetime import datetime, timezone
    dt = datetime(2026, 7, 1, 10, 0, 0, tzinfo=timezone.utc)
    doc = AgentforceChatImportService.row_to_trace_doc(_row(created=dt))
    assert isinstance(doc["timestamp"], int)
    assert doc["otel"]["start_time_ns"] == doc["timestamp"] * 1_000_000


def test_dict_transcript_is_json_encoded():
    # If the column comes back as a parsed dict (some drivers do this),
    # the mapper must still work.
    row = _row(transcript=json.loads(JSON_OBJ_MESSAGES))
    doc = AgentforceChatImportService.row_to_trace_doc(row)
    assert "ships tomorrow" in doc["extracted_response"].lower()


def test_import_sessions_upserts_into_fake_db():
    """import_sessions against an in-memory fake — verifies upsert-by
    trace_id and the returned summary, without Databricks or Mongo."""
    class FakeCol:
        def __init__(self):
            self.docs = {}
            self.markers = {}
        def replace_one(self, flt, doc, upsert=False):
            self.docs[flt["trace_id"]] = doc
        def update_one(self, flt, update, upsert=False):
            # Support _register_collection_marker's upsert-by-filter.
            self.markers[tuple(sorted(flt.items()))] = {**update.get("$set", {})}
    class FakeDB:
        def __init__(self):
            self.col = FakeCol()
        def get_collection(self, name):
            return self.col

    svc = AgentforceChatImportService(access_token="dummy", http_path="dummy")
    # Stub fetch_sessions so no network call happens.
    svc.fetch_sessions = lambda **kw: [  # type: ignore
        _row(session_id="S1", transcript=JSON_ARRAY),
        _row(session_id="S2", transcript=PLAINTEXT_AGENT_CUSTOMER),
        _row(session_id="S3", transcript=""),  # empty → skipped
    ]
    db = FakeDB()
    summary = svc.import_sessions(db, limit=10, source_tag="af-test")
    assert summary["fetched"] == 3
    assert summary["upserted"] == 2
    assert summary["skipped_empty"] == 1
    assert summary["adapters"].get("agentforce_chat") == 2
    assert len(db.col.docs) == 2
    # Re-import is idempotent (same trace_ids overwrite, count stays 2).
    svc.import_sessions(db, limit=10, source_tag="af-test")
    assert len(db.col.docs) == 2


# --- real-data regression (checked-in fixture) ---------------------
# 10 real sessions from <catalog>.salesforce.parent_messaging_session
# (URLs already ##url_redacted## in source; no emails/PII present).
# Locks the real Chat_Transcript__c encoding into CI: JSON object with
# {title, messages[{role,text,...}]}, where `text` is HTML prose, a
# single-quoted widget JSON (OPTIONS control / RICH_TEXT|TEXT answer),
# or plain text.

import csv as _csv
import os as _os

_FIXTURE = _os.path.join(
    _os.path.dirname(__file__), "fixtures",
    "agentforce_parent_messaging_session_sample.csv",
)


def _load_fixture_rows():
    with open(_FIXTURE, newline="", encoding="utf-8") as f:
        return list(_csv.DictReader(f))


@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_real_sample_all_detected_and_clean():
    rows = _load_fixture_rows()
    assert len(rows) == 10
    for i, r in enumerate(rows):
        tr = (r.get("Chat_Transcript__c") or "").strip()
        assert tr, f"row {i} empty"
        assert ADAPTER.detect("", tr) is True
        out = ADAPTER.extract_agent_output("", tr)
        fa = out.final_answer
        # No raw markup leaks into the scored answer.
        assert not fa.strip().startswith("{'type'"), f"row {i} widget-JSON leak"
        assert not fa.strip().startswith('{"type"'), f"row {i} widget-JSON leak"
        assert "<p>" not in fa and "<li>" not in fa, f"row {i} HTML leak"


@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_real_sample_question_from_title():
    rows = _load_fixture_rows()
    # Titles are the real questions; first user turn is often a consent reply.
    qs = [ADAPTER.extract_user_question("", r["Chat_Transcript__c"]) for r in rows]
    assert any("peakon" in q.lower() for q in qs)
    assert any("named support contact" in q.lower() for q in qs)
    # None should be a bare consent button.
    assert not any(q.strip().lower() in {"yes", "no"} for q in qs)


@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_real_sample_substantive_answer_in_evidence():
    """The multi-turn Payroll session must surface its real answer in the
    dialogue evidence even though the last agent turn is a pleasantry."""
    rows = _load_fixture_rows()
    for r in rows:
        out = ADAPTER.extract_agent_output("", r["Chat_Transcript__c"])
        render = out.render_for_judge()
        if "payroll integrations" in render.lower():
            assert "gross pay" in render.lower()  # real content preserved
            return
    pytest.skip("payroll session not in this fixture slice")


@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_real_sample_maps_to_trace_docs():
    rows = _load_fixture_rows()
    ids = set()
    for r in rows:
        doc = AgentforceChatImportService.row_to_trace_doc(r, source_tag="af-support")
        assert doc["_adapter"] == "agentforce_chat"
        assert doc["record_id"] == r["Id"]
        assert doc["trace_id"].startswith("af:")
        ids.add(doc["trace_id"])
    assert len(ids) == 10  # every session → unique deterministic id


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
