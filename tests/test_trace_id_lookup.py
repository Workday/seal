"""Databricks trace IDs contain slashes; agent-eval must still find the doc."""

from services.trace_import_service import (
    TraceImportService,
    _trace_id_lookup_candidates,
)


MLFLOW_ID = "trace:/lkh_dev.app_mlflow_traces/04c69c32e2c6237eb9c0fb7488acebb8"
HEX_ID = "04c69c32e2c6237eb9c0fb7488acebb8"


def test_candidates_include_prefix_path_and_hex():
    c = _trace_id_lookup_candidates(MLFLOW_ID)
    assert MLFLOW_ID in c
    assert "lkh_dev.app_mlflow_traces/04c69c32e2c6237eb9c0fb7488acebb8" in c
    assert HEX_ID in c


def test_candidates_unquote_encoded_colon():
    c = _trace_id_lookup_candidates(
        "trace%3A/lkh_dev.app_mlflow_traces/" + HEX_ID
    )
    assert MLFLOW_ID in c
    assert HEX_ID in c


def test_get_imported_trace_matches_hex_when_ui_sends_prefixed_id(fake_db):
    svc = TraceImportService.__new__(TraceImportService)
    svc.db = fake_db
    col = fake_db.get_collection("imported_traces")
    col.insert_one({
        "trace_id": HEX_ID,
        "spans": [{"span_id": "1", "name": "tool", "span_type": "TOOL"}],
    })
    doc = svc.get_imported_trace(MLFLOW_ID)
    assert doc is not None
    assert doc["trace_id"] == HEX_ID


def test_resolve_trace_for_eval_falls_back_to_live(fake_db):
    svc = TraceImportService.__new__(TraceImportService)
    svc.db = fake_db
    fake_db.get_collection("imported_traces")
    live = {"trace_id": MLFLOW_ID, "spans": [{"name": "llm"}]}
    svc.get_trace_detail = lambda tid: live if tid == MLFLOW_ID else (_ for _ in ()).throw(
        RuntimeError("nope")
    )
    doc = svc.resolve_trace_for_eval(MLFLOW_ID)
    assert doc["trace_id"] == MLFLOW_ID
