"""Tests for the generic UC-table importer (uc_table_import_service).

Covers the format registry, per-format row→doc mapping, the CSV/rows
path, and idempotency — all without Databricks (the SQL path is
exercised only through its pure row-mapping, same as the reader tests).
"""
from __future__ import annotations

import csv as _csv
import os as _os

import pytest

from services.uc_table_import_service import (
    UCTableImportService,
    FORMAT_REGISTRY,
    list_formats,
)


_FIXTURE = _os.path.join(
    _os.path.dirname(__file__), "fixtures",
    "agentforce_parent_messaging_session_sample.csv",
)


class _FakeCol:
    def __init__(self):
        self.docs = {}
        self.markers = {}  # collection markers (input_documents upserts)
    def replace_one(self, flt, doc, upsert=False):
        self.docs[flt["trace_id"]] = doc
    def update_one(self, flt, update, upsert=False):
        # Minimal upsert-by-filter to support _register_collection_marker.
        key = tuple(sorted(flt.items()))
        self.markers[key] = {**update.get("$set", {})}


class _FakeDB:
    def __init__(self):
        self.col = _FakeCol()
    def get_collection(self, name):
        return self.col


# --- registry -------------------------------------------------------

def test_registry_has_both_formats():
    fmts = {f["format"] for f in list_formats()}
    assert fmts == {"agentforce", "mlflow_unified"}


def test_each_format_has_required_spec_keys():
    for key, spec in FORMAT_REGISTRY.items():
        for k in ("label", "default_table", "columns", "select_cols", "where", "mapper"):
            assert k in spec, f"{key} missing {k}"


def test_unknown_format_raises():
    svc = UCTableImportService(access_token="x", http_path="dummy")
    with pytest.raises(ValueError):
        svc.import_from_rows(_FakeDB(), [{}], fmt="nope")


# --- agentforce CSV path (real fixture) -----------------------------

@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_agentforce_rows_import():
    with open(_FIXTURE, newline="", encoding="utf-8") as f:
        rows = list(_csv.DictReader(f))
    db = _FakeDB()
    svc = UCTableImportService(access_token="x", http_path="dummy")
    res = svc.import_from_rows(db, rows, fmt="agentforce", source_tag="uc-test")
    assert res["fetched"] == 10
    assert res["upserted"] == 10
    assert res["skipped"] == 0
    assert res["adapters"].get("agentforce_chat") == 10
    assert res["read_via"] == "rows"
    # Every doc is canonical imported_traces shape.
    for doc in db.col.docs.values():
        assert doc["trace_id"].startswith("af:")
        assert doc["_adapter"] == "agentforce_chat"
        assert doc["tags"]["source_tag"] == "uc-test"
        assert doc["extracted_response"]


@pytest.mark.skipif(not _os.path.exists(_FIXTURE), reason="fixture missing")
def test_agentforce_import_idempotent():
    with open(_FIXTURE, newline="", encoding="utf-8") as f:
        rows = list(_csv.DictReader(f))
    db = _FakeDB()
    svc = UCTableImportService(access_token="x", http_path="dummy")
    svc.import_from_rows(db, rows, fmt="agentforce", source_tag="uc-test")
    n1 = len(db.col.docs)
    svc.import_from_rows(db, rows, fmt="agentforce", source_tag="uc-test")
    assert len(db.col.docs) == n1  # deterministic trace_id → upsert, no dupes


# --- mlflow_unified mapper (synthetic row) --------------------------

def test_mlflow_unified_row_mapping():
    # A minimal unified-view row; the mapper delegates to
    # DatabricksQueryService._sql_row_to_trace_doc.
    row = {
        "trace_id": "tr-abc123",
        "client_request_id": "req-1",
        "request_time": None,
        "state": "OK",
        "execution_duration_ms": 1200,
        "request": '{"messages":[{"role":"user","content":"hi"}]}',
        "response": '{"messages":[{"role":"assistant","content":"hello there"}]}',
        "trace_metadata": {},
        "tags": {},
    }
    db = _FakeDB()
    svc = UCTableImportService(access_token="x", http_path="dummy")
    res = svc.import_from_rows(db, [row], fmt="mlflow_unified", source_tag="uc-mlf")
    assert res["upserted"] == 1
    doc = db.col.docs["tr-abc123"]
    assert doc["tags"]["source"] == "databricks_sql"
    assert doc["tags"]["source_tag"] == "uc-mlf"
    assert doc["import_id"].startswith("imp-uc-mlflow_unified-")


def test_mlflow_unified_skips_row_without_trace_id():
    db = _FakeDB()
    svc = UCTableImportService(access_token="x", http_path="dummy")
    res = svc.import_from_rows(db, [{"request": "x"}], fmt="mlflow_unified", source_tag="t")
    assert res["upserted"] == 0
    assert res["skipped"] == 1


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
