"""Tests for ADR-011 conflict resolution service."""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from services.conflict_resolution_service import (
    ConflictResolutionService,
    VALID_STRATEGIES,
    default_detect_conflicts,
    default_resolve_conflicts,
)


# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_WHAT_IS_X = 'What is X?'
_ORIGINAL_ANSWER = 'The original answer.'
_TS_2026_04_29 = '2026-04-29T00:00:00Z'
_NUANCED_ANSWER = 'A more nuanced answer.'
_MY_EDIT = 'my edit'
_WHAT_IS_X_REALLY = 'What is X really?'

# ------------------------------------------------------ detect_conflicts ----

def test_detect_noop_when_proposed_matches_current():
    base = {"question": "Q1"}
    current = {"question": "Q1"}
    proposed = {"question": "Q1"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["has_conflict"] is False
    assert res["noop_fields"] == ["question"]
    assert res["safe_updates"] == {}
    assert res["conflicts"] == []


def test_detect_safe_when_base_matches_current_and_proposed_differs():
    base = {"question": "Q1"}
    current = {"question": "Q1"}
    proposed = {"question": "Q1_edited"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["has_conflict"] is False
    assert res["safe_updates"] == {"question": "Q1_edited"}
    assert res["conflicts"] == []


def test_detect_conflict_when_base_diverges_from_current():
    base = {"question": "Q1"}
    current = {"question": "Q1_other_edit"}
    proposed = {"question": "Q1_my_edit"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["has_conflict"] is True
    assert len(res["conflicts"]) == 1
    c = res["conflicts"][0]
    assert c["field"] == "question"
    assert c["base_value"] == "Q1"
    assert c["current_value"] == "Q1_other_edit"
    assert c["proposed_value"] == "Q1_my_edit"


def test_detect_mixed_fields():
    base = {"q": "Q1", "a": "A1", "note": "old"}
    current = {"q": "Q1", "a": "A1_concurrent", "note": "old"}
    proposed = {"q": "Q1_edit", "a": "A1_mine", "note": "old"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["safe_updates"] == {"q": "Q1_edit"}
    assert res["noop_fields"] == ["note"]
    assert len(res["conflicts"]) == 1
    assert res["conflicts"][0]["field"] == "a"


def test_detect_respects_fields_to_check_filter():
    base = {"q": "Q1", "a": "A1"}
    current = {"q": "Q1", "a": "A1_changed"}
    proposed = {"q": "Q1_edit", "a": "A1_mine"}
    res = default_detect_conflicts(base, current, proposed, fields_to_check=["q"])
    assert res["safe_updates"] == {"q": "Q1_edit"}
    assert res["conflicts"] == []
    assert res["noop_fields"] == []


def test_detect_base_snapshot_missing():
    res = default_detect_conflicts(None, {"q": "x"}, {"q": "y"})
    assert res["skipped_reason"] == "base_snapshot_missing"


def test_detect_current_missing():
    res = default_detect_conflicts({"q": "x"}, None, {"q": "y"})
    assert res["skipped_reason"] == "current_missing"


def test_detect_proposed_missing():
    res = default_detect_conflicts({"q": "x"}, {"q": "x"}, None)
    assert res["skipped_reason"] == "proposed_missing"


def test_detect_proposed_empty_dict():
    res = default_detect_conflicts({"q": "x"}, {"q": "x"}, {})
    assert res["skipped_reason"] == "proposed_missing"


def test_detect_new_field_not_in_current_is_safe():
    # If base didn't have it (None) and current doesn't have it (None),
    # base == current, so proposed is safely added.
    base = {}
    current = {}
    proposed = {"tag": "new"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["safe_updates"] == {"tag": "new"}


def test_detect_field_added_by_someone_else_is_conflict():
    base = {}  # field wasn't there when I loaded
    current = {"tag": "added_by_other"}
    proposed = {"tag": "mine"}
    res = default_detect_conflicts(base, current, proposed)
    assert res["has_conflict"] is True


# ----------------------------------------------------- resolve_conflicts ----

@pytest.fixture
def sample_conflicts():
    return [
        {"field": "q", "base_value": "Q1", "current_value": "Q1b", "proposed_value": "Q1c"},
        {"field": "a", "base_value": "A1", "current_value": "A1b", "proposed_value": "A1c"},
    ]


def test_resolve_reject_rejects_everything(sample_conflicts):
    res = default_resolve_conflicts(sample_conflicts, "reject")
    assert res["resolved"] == {}
    assert len(res["rejected"]) == 2
    assert all(r["reason"] == "strategy_reject" for r in res["rejected"])


def test_resolve_override_wins_all(sample_conflicts):
    res = default_resolve_conflicts(sample_conflicts, "override")
    assert res["resolved"] == {"q": "Q1c", "a": "A1c"}
    assert res["rejected"] == []


def test_resolve_keep_current_drops_all(sample_conflicts):
    res = default_resolve_conflicts(sample_conflicts, "keep_current")
    assert res["resolved"] == {}
    assert all(r["reason"] == "keep_current" for r in res["rejected"])


def test_resolve_merge_preferred_per_field(sample_conflicts):
    res = default_resolve_conflicts(
        sample_conflicts,
        "merge_preferred",
        preferred_by={"q": "proposed", "a": "current"},
    )
    assert res["resolved"] == {"q": "Q1c"}
    assert len(res["rejected"]) == 1
    assert res["rejected"][0]["field"] == "a"
    assert res["rejected"][0]["reason"] == "merge_kept_current"


def test_resolve_merge_preferred_unknown_falls_back_to_current(sample_conflicts):
    res = default_resolve_conflicts(
        sample_conflicts,
        "merge_preferred",
        preferred_by={"q": "random_value"},
    )
    assert res["resolved"] == {}
    assert res["rejected"][0]["reason"] == "merge_unknown_preference"


def test_resolve_merge_preferred_empty_map_defaults_current(sample_conflicts):
    res = default_resolve_conflicts(sample_conflicts, "merge_preferred")
    assert res["resolved"] == {}
    assert all(r["reason"] == "merge_kept_current" for r in res["rejected"])


def test_resolve_invalid_strategy_raises():
    with pytest.raises(ValueError):
        default_resolve_conflicts([], "bogus")


def test_resolve_empty_input_returns_empty():
    res = default_resolve_conflicts([], "override")
    assert res == {"resolved": {}, "rejected": [], "strategy": "override"}


def test_resolve_filters_malformed_entries():
    conflicts = [
        {"field": "ok", "base_value": 1, "current_value": 2, "proposed_value": 3},
        "bogus",
        {"field": ""},  # blank field
        {"field": None},
    ]
    res = default_resolve_conflicts(conflicts, "override")
    assert res["resolved"] == {"ok": 3}


# --------------------------------------------------- service: apply_update

@pytest.fixture
def seeded_source(fake_db):
    col = fake_db.get_collection("qa_docs")
    col.insert_one({
        "qa_id": "qa-1",
        "question": _WHAT_IS_X,
        "answer": _ORIGINAL_ANSWER,
        "notes": "",
        "updated_at": _TS_2026_04_29,
    })
    return fake_db


def test_service_applies_safe_update(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"question": _WHAT_IS_X, "answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _NUANCED_ANSWER},
        strategy="reject",
        editor="alice",
    )
    assert res["outcome"] == "applied"
    assert res["applied_updates"] == {"answer": _NUANCED_ANSWER}
    assert res["conflicts"] == []
    assert res["doc_snapshot_after"]["answer"] == _NUANCED_ANSWER


def test_service_rejects_on_conflict_when_strategy_reject(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    # simulate a concurrent edit: someone else changed the answer
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other person's edit"}})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"question": _WHAT_IS_X, "answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _MY_EDIT},
        strategy="reject",
        editor="alice",
    )
    assert res["outcome"] == "rejected"
    assert res["applied_updates"] == {}
    assert len(res["conflicts"]) == 1
    assert res["skipped_reason"] == "strategy_reject"
    assert res["log_id"] is not None
    # Doc was NOT updated
    current = col.find_one({"qa_id": "qa-1"})
    assert current["answer"] == "other person's edit"


def test_service_override_wins(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other"}})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _MY_EDIT},
        strategy="override",
        editor="alice",
    )
    assert res["outcome"] == "applied"
    assert res["applied_updates"] == {"answer": _MY_EDIT}
    assert col.find_one({"qa_id": "qa-1"})["answer"] == _MY_EDIT


def test_service_keep_current_rejects_conflicts_but_writes_safe(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    # concurrent change on answer only
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other"}})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={
            "question": _WHAT_IS_X,
            "answer": _ORIGINAL_ANSWER,
            "notes": "",
        },
        proposed_updates={
            "question": _WHAT_IS_X_REALLY,  # safe
            "answer": _MY_EDIT,               # conflict
            "notes": "my note",                # safe
        },
        strategy="keep_current",
    )
    assert res["outcome"] == "partial"
    assert res["applied_updates"] == {
        "question": _WHAT_IS_X_REALLY,
        "notes": "my note",
    }
    assert len(res["conflicts"]) == 1
    assert res["log_id"] is not None
    stored = col.find_one({"qa_id": "qa-1"})
    assert stored["question"] == _WHAT_IS_X_REALLY
    assert stored["answer"] == "other"  # concurrent edit preserved


def test_service_merge_preferred_per_field(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {
        "answer": "other", "notes": "other_note",
    }})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER, "notes": ""},
        proposed_updates={"answer": _MY_EDIT, "notes": "my_note"},
        strategy="merge_preferred",
        preferred_by={"answer": "proposed", "notes": "current"},
    )
    assert res["outcome"] == "partial"
    assert res["applied_updates"] == {"answer": _MY_EDIT}
    assert len(res["conflicts"]) == 2
    assert len(res["rejected"]) == 1  # notes was kept_current
    stored = col.find_one({"qa_id": "qa-1"})
    assert stored["answer"] == _MY_EDIT
    assert stored["notes"] == "other_note"


def test_service_noop_when_proposed_matches_current(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _ORIGINAL_ANSWER},
        strategy="reject",
    )
    assert res["outcome"] == "noop"
    assert res["applied_updates"] == {}
    assert res["log_id"] is None  # no conflict, no log entry


def test_service_document_not_found(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "does-not-exist"},
        base_snapshot={"q": "x"},
        proposed_updates={"q": "y"},
        strategy="reject",
    )
    assert res["outcome"] == "rejected"
    assert res["skipped_reason"] == "document_not_found"
    assert res["log_id"] is None


def test_service_rejects_blank_source_collection(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    with pytest.raises(ValueError):
        svc.apply_update(
            source_collection="",
            doc_filter={"qa_id": "qa-1"},
            base_snapshot={},
            proposed_updates={"a": "b"},
        )


def test_service_rejects_empty_filter(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    with pytest.raises(ValueError):
        svc.apply_update(
            source_collection="qa_docs",
            doc_filter={},
            base_snapshot={},
            proposed_updates={"a": "b"},
        )


def test_service_rejects_invalid_strategy(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    with pytest.raises(ValueError):
        svc.apply_update(
            source_collection="qa_docs",
            doc_filter={"qa_id": "qa-1"},
            base_snapshot={},
            proposed_updates={"a": "b"},
            strategy="yolo",
        )


def test_service_rejects_non_dict_base(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    with pytest.raises(ValueError):
        svc.apply_update(
            source_collection="qa_docs",
            doc_filter={"qa_id": "qa-1"},
            base_snapshot="not-a-dict",  # type: ignore[arg-type]
            proposed_updates={"a": "b"},
        )


def test_service_rejects_empty_proposed(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    with pytest.raises(ValueError):
        svc.apply_update(
            source_collection="qa_docs",
            doc_filter={"qa_id": "qa-1"},
            base_snapshot={},
            proposed_updates={},
        )


def test_service_fields_to_check_narrows_scope(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other"}})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"question": _WHAT_IS_X, "answer": _ORIGINAL_ANSWER},
        proposed_updates={"question": "new q", "answer": _MY_EDIT},
        strategy="reject",
        fields_to_check=["question"],  # only compare 'question'
    )
    # answer not checked, so no conflict detected
    assert res["outcome"] == "applied"
    assert res["applied_updates"] == {"question": "new q"}


def test_service_writes_updated_at_timestamp(seeded_source):
    fixed = dt.datetime(2026, 4, 30, 15, 0, 0, tzinfo=dt.timezone.utc)
    svc = ConflictResolutionService(db=seeded_source)
    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _MY_EDIT},
        strategy="reject",
        now=fixed,
    )
    assert res["outcome"] == "applied"
    stored = seeded_source.get_collection("qa_docs").find_one({"qa_id": "qa-1"})
    assert stored["updated_at"] == "2026-04-30T15:00:00Z"


def test_service_log_contains_full_context(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other"}})

    svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _MY_EDIT},
        strategy="override",
        editor="bob",
        note="urgent correction",
    )
    logs = list(seeded_source.get_collection("conflict_log").find({}))
    assert len(logs) == 1
    log = logs[0]
    assert log["source_collection"] == "qa_docs"
    assert log["strategy"] == "override"
    assert log["editor"] == "bob"
    assert log["note"] == "urgent correction"
    assert log["conflicts"][0]["field"] == "answer"
    assert log["applied_updates"] == {"answer": _MY_EDIT}


def test_service_all_conflicts_keep_current_returns_rejected(seeded_source):
    svc = ConflictResolutionService(db=seeded_source)
    col = seeded_source.get_collection("qa_docs")
    col.update_one({"qa_id": "qa-1"}, {"$set": {"answer": "other"}})

    res = svc.apply_update(
        source_collection="qa_docs",
        doc_filter={"qa_id": "qa-1"},
        base_snapshot={"answer": _ORIGINAL_ANSWER},
        proposed_updates={"answer": _MY_EDIT},  # the only proposed is a conflict
        strategy="keep_current",
    )
    assert res["outcome"] == "rejected"
    assert res["applied_updates"] == {}
    assert res["skipped_reason"] == "no_safe_updates"


# --------------------------------------------------- service: list_conflicts

def _seed_log(fake_db):
    col = fake_db.get_collection("conflict_log")
    col.insert_one({
        "log_id": "L1", "source_collection": "qa_docs",
        "strategy": "reject", "editor": "alice",
        "timestamp": "2026-04-28T00:00:00Z",
        "conflicts": [{"field": "question", "base_value": 1, "current_value": 2, "proposed_value": 3}],
        "rejected": [{"field": "question", "reason": "strategy_reject"}],
        "applied_updates": {},
    })
    col.insert_one({
        "log_id": "L2", "source_collection": "qa_docs",
        "strategy": "override", "editor": "bob",
        "timestamp": _TS_2026_04_29,
        "conflicts": [{"field": "answer", "base_value": "x", "current_value": "y", "proposed_value": "z"}],
        "rejected": [],
        "applied_updates": {"answer": "z"},
    })
    col.insert_one({
        "log_id": "L3", "source_collection": "corpus_docs",
        "strategy": "override", "editor": "alice",
        "timestamp": "2026-04-30T00:00:00Z",
        "conflicts": [{"field": "text", "base_value": "a", "current_value": "b", "proposed_value": "c"}],
        "rejected": [],
        "applied_updates": {"text": "c"},
    })
    return fake_db


def test_list_conflicts_unfiltered_desc_time(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts()
    assert res["count"] == 3
    # newest first
    assert [c["log_id"] for c in res["conflicts"]] == ["L3", "L2", "L1"]


def test_list_conflicts_filter_by_source_collection(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts(source_collection="qa_docs")
    assert {c["log_id"] for c in res["conflicts"]} == {"L1", "L2"}


def test_list_conflicts_filter_by_editor(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts(editor="alice")
    assert {c["log_id"] for c in res["conflicts"]} == {"L1", "L3"}


def test_list_conflicts_filter_by_strategy(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts(strategy="override")
    assert {c["log_id"] for c in res["conflicts"]} == {"L2", "L3"}


def test_list_conflicts_invalid_strategy(fake_db):
    svc = ConflictResolutionService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_conflicts(strategy="yolo")


def test_list_conflicts_since_filter(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts(since=_TS_2026_04_29)
    assert {c["log_id"] for c in res["conflicts"]} == {"L2", "L3"}


def test_list_conflicts_limit_cap(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.list_conflicts(limit=1)
    assert res["count"] == 1
    assert res["query"]["limit"] == 1
    capped = svc.list_conflicts(limit=5000)
    assert capped["query"]["limit"] == 1000
    bad_limit: Any = "abc"
    garbage = svc.list_conflicts(limit=bad_limit)
    assert garbage["query"]["limit"] == 100


# ----------------------------------------------- service: summarize_conflicts

def test_summarize_conflicts_aggregates(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.summarize_conflicts()
    assert res["total_log_entries"] == 3
    assert res["total_field_conflicts"] == 3
    assert res["total_rejected_fields"] == 1
    assert res["by_strategy"] == {"reject": 1, "override": 2}
    assert res["by_editor"] == {"alice": 2, "bob": 1}
    assert res["by_field"] == {"question": 1, "answer": 1, "text": 1}


def test_summarize_conflicts_filter_by_source(fake_db):
    _seed_log(fake_db)
    svc = ConflictResolutionService(db=fake_db)
    res = svc.summarize_conflicts(source_collection="qa_docs")
    assert res["total_log_entries"] == 2
    assert res["filter"] == {"source_collection": "qa_docs"}


def test_summarize_empty_when_no_logs(fake_db):
    svc = ConflictResolutionService(db=fake_db)
    res = svc.summarize_conflicts()
    assert res["total_log_entries"] == 0
    assert res["by_strategy"] == {}
    assert res["by_editor"] == {}
    assert res["by_field"] == {}


# ------------------------------------------------------ sanity

def test_valid_strategies_tuple_stable():
    assert VALID_STRATEGIES == (
        "reject", "override", "keep_current", "merge_preferred",
    )
