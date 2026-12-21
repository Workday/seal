"""Tests for review approval/rejection workflow (ADR-011 deferred phase)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from services.review_workflow_service import (
    ReviewWorkflowService,
    VALID_ACTIONS,
    VALID_STATUSES,
    default_review_workflow_decision,
    default_review_workflow_progress,
)


# ----------------------------------------------------------------------
# Pure decision function
# ----------------------------------------------------------------------

def test_unknown_action_refused_with_reason():
    d = default_review_workflow_decision("pending", "nuke_it_from_orbit")
    assert d["allowed"] is False
    assert d["skipped_reason"] == "unknown_action"
    assert d["audit_entry"] is None


def test_none_action_refused_with_reason():
    d = default_review_workflow_decision("pending", None)
    assert d["allowed"] is False
    assert d["skipped_reason"] == "unknown_action"


def test_invalid_transition_refused():
    # approved → start_review is not in the table
    d = default_review_workflow_decision("approved", "start_review")
    assert d["allowed"] is False
    assert d["skipped_reason"] == "invalid_transition"
    assert d["status_after"] == "approved"
    assert d["audit_entry"] is None


def test_pending_to_in_review_allowed():
    d = default_review_workflow_decision(
        "pending", "start_review", reviewer="alice", note="picking up",
    )
    assert d["allowed"] is True
    assert d["status_before"] == "pending"
    assert d["status_after"] == "in_review"
    assert d["audit_entry"]["new_value"] == "in_review"
    assert d["audit_entry"]["modified_by"] == "alice"
    assert d["audit_entry"]["note"] == "picking up"


def test_approve_from_in_review():
    d = default_review_workflow_decision(
        "in_review", "approve", reviewer="bob",
    )
    assert d["status_after"] == "approved"
    assert d["audit_entry"]["action"] == "approve"


def test_reject_from_pending_skips_intermediate_review():
    d = default_review_workflow_decision("pending", "reject", reviewer="carol")
    assert d["allowed"] is True
    assert d["status_after"] == "rejected"


def test_approved_can_be_reopened_as_needs_revision():
    d = default_review_workflow_decision("approved", "request_revision")
    assert d["allowed"] is True
    assert d["status_after"] == "needs_revision"


def test_reset_from_approved_returns_to_pending():
    d = default_review_workflow_decision("approved", "reset")
    assert d["status_after"] == "pending"


def test_needs_revision_to_in_review_to_approve_loop():
    d1 = default_review_workflow_decision(
        "needs_revision", "start_review", reviewer="alice",
    )
    d2 = default_review_workflow_decision(
        d1["status_after"], "approve", reviewer="alice",
    )
    assert d1["status_after"] == "in_review"
    assert d2["status_after"] == "approved"


def test_blank_reviewer_normalised_to_none():
    d = default_review_workflow_decision(
        "pending", "approve", reviewer="   ",
    )
    assert d["reviewer"] is None
    assert d["audit_entry"]["modified_by"] is None


def test_blank_note_normalised_to_none():
    d = default_review_workflow_decision(
        "pending", "approve", note="   ",
    )
    assert d["audit_entry"]["note"] is None


def test_unknown_current_status_treated_as_pending():
    d = default_review_workflow_decision("gibberish", "approve")
    assert d["allowed"] is True
    assert d["status_before"] == "pending"
    assert d["status_after"] == "approved"


def test_none_current_status_treated_as_pending():
    d = default_review_workflow_decision(None, "approve")
    assert d["status_before"] == "pending"
    assert d["status_after"] == "approved"


def test_action_accepts_case_variations():
    d = default_review_workflow_decision("pending", "  APPROVE ")
    assert d["allowed"] is True
    assert d["action"] == "approve"


def test_explicit_now_preserved_in_audit_timestamp():
    ts = datetime(2026, 4, 30, 12, 0, 0, tzinfo=timezone.utc)
    d = default_review_workflow_decision("pending", "approve", now=ts)
    assert d["audit_entry"]["timestamp"] == ts.isoformat()


def test_decision_is_json_serialisable():
    d = default_review_workflow_decision(
        "pending", "approve", reviewer="alice", note="looks good",
    )
    roundtrip = json.loads(json.dumps(d))
    assert roundtrip["status_after"] == "approved"


def test_all_valid_actions_exposed():
    assert set(VALID_ACTIONS) == {
        "approve", "reject", "request_revision",
        "reset", "start_review",
    }


def test_all_valid_statuses_exposed():
    assert set(VALID_STATUSES) == {
        "pending", "in_review", "approved",
        "rejected", "needs_revision",
    }


# ----------------------------------------------------------------------
# Pure progress aggregation
# ----------------------------------------------------------------------

def test_progress_none_input_returns_reason():
    p = default_review_workflow_progress(None)
    assert p["skipped_reason"] == "input_missing"
    assert p["total"] == 0


def test_progress_empty_list_flagged():
    p = default_review_workflow_progress([])
    assert p["skipped_reason"] == "empty_items"


def test_progress_missing_status_defaults_to_pending():
    p = default_review_workflow_progress([
        {"question": "q1"}, {"question": "q2"},
    ])
    assert p["total"] == 2
    assert p["counts"]["pending"] == 2


def test_progress_all_buckets_counted():
    p = default_review_workflow_progress([
        {"review_status": "pending"},
        {"review_status": "in_review"},
        {"review_status": "approved"},
        {"review_status": "approved"},
        {"review_status": "rejected"},
        {"review_status": "needs_revision"},
    ])
    assert p["total"] == 6
    assert p["counts"]["approved"] == 2
    assert p["resolved_count"] == 4  # 2 approved + 1 rejected + 1 revision
    assert p["pending_count"] == 2   # 1 pending + 1 in_review
    assert p["percent_approved"] == round(2 / 6, 4)


def test_progress_unknown_status_bucketed_as_pending():
    p = default_review_workflow_progress([
        {"review_status": "garbage"}, {"review_status": "also_bad"},
    ])
    assert p["counts"]["pending"] == 2
    assert p["percent_by_status"]["pending"] == 1.0


def test_progress_non_dict_entries_dropped():
    p = default_review_workflow_progress([
        {"review_status": "approved"}, "garbage", None, 42,
    ])
    assert p["total"] == 1


# ----------------------------------------------------------------------
# Service — single-item apply
# ----------------------------------------------------------------------

def _seed_qa(fake_db, doc):
    col = fake_db.get_collection("generated_qna")
    col.insert_one(doc)
    return col.find_one({"question": doc["question"]})


def test_service_applies_approve_and_persists_audit(fake_db):
    seeded = _seed_qa(fake_db, {
        "question_set_id": "qs1", "question": "Q1",
        "review_status": "pending",
    })
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.apply_action(
        qa_id=str(seeded["_id"]), action="approve", reviewer="alice",
    )
    assert r["applied"] is True
    assert r["decision"]["status_after"] == "approved"
    after = fake_db.get_collection("generated_qna").find_one(
        {"_id": seeded["_id"]},
    )
    assert after["review_status"] == "approved"
    assert len(after["review_audit_log"]) == 1
    assert after["last_reviewed_by"] == "alice"


def test_service_audit_log_appends_across_actions(fake_db):
    seeded = _seed_qa(fake_db, {
        "question_set_id": "qs1", "question": "Q1",
        "review_status": "pending",
    })
    svc = ReviewWorkflowService(db=fake_db)
    svc.apply_action(qa_id=str(seeded["_id"]), action="start_review", reviewer="alice")
    svc.apply_action(qa_id=str(seeded["_id"]), action="approve", reviewer="alice")
    svc.apply_action(qa_id=str(seeded["_id"]), action="request_revision", reviewer="bob")
    after = fake_db.get_collection("generated_qna").find_one(
        {"_id": seeded["_id"]},
    )
    assert after["review_status"] == "needs_revision"
    assert [e["action"] for e in after["review_audit_log"]] == [
        "start_review", "approve", "request_revision",
    ]


def test_service_rejects_invalid_transition_without_writing(fake_db):
    seeded = _seed_qa(fake_db, {
        "question_set_id": "qs1", "question": "Q1",
        "review_status": "approved",
    })
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.apply_action(
        qa_id=str(seeded["_id"]), action="start_review", reviewer="alice",
    )
    assert r["applied"] is False
    assert r["skipped_reason"] == "invalid_transition"
    after = fake_db.get_collection("generated_qna").find_one(
        {"_id": seeded["_id"]},
    )
    assert after["review_status"] == "approved"
    assert "review_audit_log" not in after  # no write


def test_service_not_found_returns_reason(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.apply_action(qa_id="missing-id", action="approve")
    assert r["applied"] is False
    assert r["skipped_reason"] == "not_found"


def test_service_rejects_blank_qa_id(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="qa_id"):
        svc.apply_action(qa_id="   ", action="approve")


def test_service_rejects_blank_action(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="action"):
        svc.apply_action(qa_id="anything", action="")


def test_service_lookup_falls_back_to_qa_id_field(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_one({
        "qa_id": "custom-id-1",
        "question": "Q1",
        "review_status": "pending",
    })
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.apply_action(qa_id="custom-id-1", action="approve", reviewer="alice")
    assert r["applied"] is True
    after = col.find_one({"qa_id": "custom-id-1"})
    assert after["review_status"] == "approved"


# ----------------------------------------------------------------------
# Service — bulk apply
# ----------------------------------------------------------------------

def test_service_bulk_apply_reports_applied_and_skipped(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"qa_id": "a", "question_set_id": "qs1", "review_status": "pending"},
        {"qa_id": "b", "question_set_id": "qs1", "review_status": "approved"},
        {"qa_id": "c", "question_set_id": "qs1", "review_status": "pending"},
    ])
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.bulk_apply(
        qa_ids=["a", "b", "c", "missing"],
        action="approve",
        reviewer="alice",
    )
    assert r["total"] == 4
    assert r["applied_count"] == 2   # a, c
    assert r["skipped_count"] == 2   # b (noop), missing (not_found)
    assert r["skipped_by_reason"]["noop"] == 1
    assert r["skipped_by_reason"]["not_found"] == 1


def test_service_bulk_apply_rejects_empty_list(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="qa_ids"):
        svc.bulk_apply(qa_ids=[], action="approve")


def test_service_bulk_apply_rejects_non_list(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="qa_ids"):
        svc.bulk_apply(qa_ids="a,b,c", action="approve")  # type: ignore[arg-type]


def test_service_bulk_apply_handles_invalid_transitions(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"qa_id": "a", "review_status": "approved"},
        {"qa_id": "b", "review_status": "rejected"},
    ])
    svc = ReviewWorkflowService(db=fake_db)
    r = svc.bulk_apply(qa_ids=["a", "b"], action="start_review")
    assert r["applied_count"] == 0
    assert r["skipped_by_reason"]["invalid_transition"] == 2


# ----------------------------------------------------------------------
# Service — progress & audit reads
# ----------------------------------------------------------------------

def test_service_progress_counts_by_status(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs1", "review_status": "pending"},
        {"question_set_id": "qs1", "review_status": "pending"},
        {"question_set_id": "qs1", "review_status": "approved"},
        {"question_set_id": "qs1", "review_status": "rejected"},
        {"question_set_id": "other", "review_status": "approved"},  # filtered out
    ])
    svc = ReviewWorkflowService(db=fake_db)
    p = svc.get_progress_for_set(question_set_id="qs1")
    assert p["total"] == 4
    assert p["counts"]["approved"] == 1
    assert p["question_set_id"] == "qs1"
    assert "user_name" not in p  # not supplied → not echoed


def test_service_progress_with_user_filter(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs1", "user_name": "alice", "review_status": "pending"},
        {"question_set_id": "qs1", "user_name": "bob", "review_status": "approved"},
    ])
    svc = ReviewWorkflowService(db=fake_db)
    p = svc.get_progress_for_set(question_set_id="qs1", user_name="alice")
    assert p["total"] == 1
    assert p["user_name"] == "alice"


def test_service_progress_rejects_blank_question_set_id(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="question_set_id"):
        svc.get_progress_for_set(question_set_id="   ")


def test_service_progress_rejects_blank_user_name_when_supplied(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="user_name"):
        svc.get_progress_for_set(question_set_id="qs1", user_name="   ")


def test_service_audit_trail_returned_with_latest_status(fake_db):
    seeded = _seed_qa(fake_db, {
        "question": "Q1", "review_status": "pending",
    })
    svc = ReviewWorkflowService(db=fake_db)
    svc.apply_action(qa_id=str(seeded["_id"]), action="approve", reviewer="alice")
    svc.apply_action(qa_id=str(seeded["_id"]), action="request_revision", reviewer="bob")
    trail = svc.get_audit_trail(qa_id=str(seeded["_id"]))
    assert trail["review_status"] == "needs_revision"
    assert len(trail["audit_log"]) == 2
    assert trail["last_reviewed_by"] == "bob"


def test_service_audit_trail_not_found(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    trail = svc.get_audit_trail(qa_id="nope")
    assert trail["skipped_reason"] == "not_found"
    assert trail["audit_log"] == []


def test_service_audit_trail_rejects_blank_qa_id(fake_db):
    svc = ReviewWorkflowService(db=fake_db)
    with pytest.raises(ValueError, match="qa_id"):
        svc.get_audit_trail(qa_id="")
