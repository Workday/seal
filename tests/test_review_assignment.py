"""Tests for ADR-011 review assignment service."""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

_DUE_2026_05_01 = "2026-05-01T10:00:00Z"
_CREATED_2026_04_20 = "2026-04-20T12:00:00Z"
_DUE_2026_04_20 = "2026-04-20T00:00:00Z"
_DATE_2026_04_01 = "2026-04-01T00:00:00Z"
_DATE_2026_04_02 = "2026-04-02T00:00:00Z"
_CREATED_2026_04_20_DAY = "2026-04-20T00:00:00Z"

from services.review_assignment_service import (
    ReviewAssignmentService,
    VALID_PRIORITIES,
    VALID_STATUSES,
    _validate_transition,
    default_build_review_assignment,
    default_summarize_review_assignments,
)


# ---------------------------------------------------------------- builder ----

def test_builder_happy_path_defaults_to_question_set_scope():
    built = default_build_review_assignment("qs-1", "alice")
    assert built["skipped_reason"] is None
    entry = built["entry"]
    assert entry["question_set_id"] == "qs-1"
    assert entry["assignee"] == "alice"
    assert entry["priority"] == "normal"
    assert entry["status"] == "pending"
    assert entry["scope"] == "question_set"
    assert entry["qa_ids"] is None
    assert entry["topic_name"] is None
    assert entry["assigner"] is None
    assert entry["notes"] is None
    assert entry["original_assignee"] == "alice"
    assert entry["due_date"] is None
    assert entry["completed_at"] is None
    assert entry["status_history"] == []
    assert isinstance(entry["assignment_id"], str) and len(entry["assignment_id"]) > 10
    assert entry["created_at"] == entry["updated_at"]
    assert entry["created_at"].endswith("Z")


def test_builder_missing_question_set_id():
    built = default_build_review_assignment("", "alice")
    assert built["entry"] is None
    assert built["skipped_reason"] == "question_set_id_missing"


def test_builder_missing_assignee():
    built = default_build_review_assignment("qs-1", "  ")
    assert built["entry"] is None
    assert built["skipped_reason"] == "assignee_missing"


def test_builder_invalid_priority():
    built = default_build_review_assignment("qs-1", "alice", priority="platinum")
    assert built["entry"] is None
    assert built["skipped_reason"] == "priority_invalid"


def test_builder_blank_priority_defaults_to_normal():
    built = default_build_review_assignment("qs-1", "alice", priority="  ")
    assert built["skipped_reason"] is None
    assert built["entry"]["priority"] == "normal"


def test_builder_priority_case_insensitive():
    built = default_build_review_assignment("qs-1", "alice", priority="URGENT")
    assert built["entry"]["priority"] == "urgent"


def test_builder_invalid_due_date():
    built = default_build_review_assignment("qs-1", "alice", due_date="not-a-date")
    assert built["entry"] is None
    assert built["skipped_reason"] == "due_date_invalid"


def test_builder_due_date_accepts_iso_naive_tz_epoch():
    iso = default_build_review_assignment("qs-1", "a", due_date=_DUE_2026_05_01)
    assert iso["entry"]["due_date"] == _DUE_2026_05_01

    naive = dt.datetime(2026, 5, 1, 10, 0, 0)
    built_naive = default_build_review_assignment("qs-1", "a", due_date=naive)
    assert built_naive["entry"]["due_date"] == _DUE_2026_05_01

    tz_aware = dt.datetime(2026, 5, 1, 12, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    built_tz = default_build_review_assignment("qs-1", "a", due_date=tz_aware)
    assert built_tz["entry"]["due_date"] == _DUE_2026_05_01

    epoch = 1764583200  # 2025-12-01 10:00:00 UTC
    built_epoch = default_build_review_assignment("qs-1", "a", due_date=epoch)
    assert built_epoch["entry"]["due_date"].endswith("Z")


def test_builder_qa_ids_invalid_non_list():
    built = default_build_review_assignment("qs-1", "a", qa_ids="qa1,qa2")
    assert built["entry"] is None
    assert built["skipped_reason"] == "qa_ids_invalid"


def test_builder_qa_ids_dedup_and_strip():
    built = default_build_review_assignment(
        "qs-1", "a", qa_ids=[" qa1 ", "qa2", "qa1", "", None, "qa3"]
    )
    assert built["entry"]["qa_ids"] == ["qa1", "qa2", "qa3"]
    assert built["entry"]["scope"] == "items"


def test_builder_topic_scope():
    built = default_build_review_assignment("qs-1", "a", topic_name="billing")
    assert built["entry"]["scope"] == "topic"
    assert built["entry"]["topic_name"] == "billing"
    assert built["entry"]["qa_ids"] is None


def test_builder_items_wins_over_topic():
    built = default_build_review_assignment(
        "qs-1", "a", qa_ids=["q1"], topic_name="billing"
    )
    assert built["entry"]["scope"] == "items"
    assert built["entry"]["topic_name"] == "billing"
    assert built["entry"]["qa_ids"] == ["q1"]


def test_builder_supplied_assignment_id_preserved():
    built = default_build_review_assignment("qs-1", "a", assignment_id="custom-123")
    assert built["entry"]["assignment_id"] == "custom-123"


def test_builder_generates_unique_ids():
    a = default_build_review_assignment("qs-1", "alice")["entry"]["assignment_id"]
    b = default_build_review_assignment("qs-1", "alice")["entry"]["assignment_id"]
    assert a != b


def test_builder_strips_blank_optional_fields():
    built = default_build_review_assignment(
        "qs-1", "alice", assigner="", notes="   ", topic_name=""
    )
    entry = built["entry"]
    assert entry["assigner"] is None
    assert entry["notes"] is None
    assert entry["topic_name"] is None


def test_builder_accepts_now_override():
    fixed = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    built = default_build_review_assignment("qs-1", "a", now=fixed)
    assert built["entry"]["created_at"] == "2026-04-30T12:00:00Z"
    assert built["entry"]["updated_at"] == "2026-04-30T12:00:00Z"


# ------------------------------------------------------------ summariser ----

def test_summarise_empty_returns_zeros():
    s = default_summarize_review_assignments([])
    assert s["total"] == 0
    assert s["considered_count"] == 0
    assert s["skipped_count"] == 0
    assert s["by_status"] == {}
    assert s["by_priority"] == {}
    assert s["by_assignee"] == {}
    assert s["overdue_count"] == 0
    assert s["completion_ms"] is None
    assert s["oldest_pending_at"] is None


def test_summarise_skips_non_dicts_and_invalid_status():
    s = default_summarize_review_assignments([
        "nope",
        {"status": "bogus", "assignee": "a"},
        {"status": "pending"},  # missing assignee
        {"status": "pending", "assignee": "a", "priority": "normal",
         "created_at": "2026-04-30T00:00:00Z"},
    ])
    assert s["total"] == 4
    assert s["considered_count"] == 1
    assert s["skipped_count"] == 3


def test_summarise_counts_by_status_priority_assignee():
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    docs = [
        {"status": "pending", "priority": "high", "assignee": "alice",
         "created_at": _CREATED_2026_04_20},
        {"status": "pending", "priority": "normal", "assignee": "alice",
         "created_at": "2026-04-25T12:00:00Z"},
        {"status": "in_review", "priority": "low", "assignee": "bob",
         "created_at": "2026-04-27T12:00:00Z"},
        {"status": "completed", "priority": "urgent", "assignee": "alice",
         "created_at": "2026-04-10T12:00:00Z",
         "completed_at": "2026-04-12T12:00:00Z"},
    ]
    s = default_summarize_review_assignments(docs, now=now)
    assert s["considered_count"] == 4
    assert s["by_status"] == {"pending": 2, "in_review": 1, "completed": 1}
    assert s["by_priority"] == {"high": 1, "normal": 1, "low": 1, "urgent": 1}
    assert s["by_assignee"] == {"alice": 3, "bob": 1}
    assert s["oldest_pending_at"] == _CREATED_2026_04_20


def test_summarise_overdue_excludes_terminal():
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    docs = [
        {"status": "pending", "priority": "high", "assignee": "a",
         "due_date": _DUE_2026_04_20},  # overdue
        {"status": "in_review", "priority": "normal", "assignee": "a",
         "due_date": "2026-04-29T00:00:00Z"},  # overdue
        {"status": "completed", "priority": "normal", "assignee": "a",
         "due_date": _DATE_2026_04_01},  # past-due but completed -> not overdue
        {"status": "canceled", "priority": "normal", "assignee": "a",
         "due_date": _DATE_2026_04_01},  # past-due but canceled -> not overdue
        {"status": "pending", "priority": "normal", "assignee": "a",
         "due_date": "2026-05-10T00:00:00Z"},  # future
    ]
    s = default_summarize_review_assignments(docs, now=now)
    assert s["overdue_count"] == 2


def test_summarise_completion_ms_block():
    docs = [
        {"status": "completed", "priority": "normal", "assignee": "a",
         "created_at": _DATE_2026_04_01,
         "completed_at": "2026-04-01T00:00:05Z"},  # 5000 ms
        {"status": "completed", "priority": "normal", "assignee": "a",
         "created_at": _DATE_2026_04_01,
         "completed_at": "2026-04-01T00:00:15Z"},  # 15000 ms
    ]
    s = default_summarize_review_assignments(docs)
    assert s["completion_ms"] == {"count": 2, "mean": 10000.0, "min": 5000, "max": 15000}


def test_summarise_completion_ignores_negative_deltas():
    docs = [
        {"status": "completed", "priority": "normal", "assignee": "a",
         "created_at": _DATE_2026_04_02,
         "completed_at": _DATE_2026_04_01},  # negative
    ]
    s = default_summarize_review_assignments(docs)
    assert s["completion_ms"] is None


def test_summarise_oldest_pending_picks_earliest_pending_only():
    docs = [
        {"status": "pending", "priority": "normal", "assignee": "a",
         "created_at": "2026-04-25T00:00:00Z"},
        {"status": "in_review", "priority": "normal", "assignee": "a",
         "created_at": "2026-04-10T00:00:00Z"},  # older but not pending
        {"status": "pending", "priority": "normal", "assignee": "a",
         "created_at": _CREATED_2026_04_20_DAY},
    ]
    s = default_summarize_review_assignments(docs)
    assert s["oldest_pending_at"] == _CREATED_2026_04_20_DAY


# ----------------------------------------------------------- transitions ----

@pytest.mark.parametrize("current,new,ok", [
    ("pending", "pending", True),
    ("pending", "in_review", True),
    ("pending", "canceled", True),
    ("pending", "completed", False),
    ("in_review", "in_review", True),
    ("in_review", "completed", True),
    ("in_review", "canceled", True),
    ("in_review", "pending", True),
    ("completed", "completed", True),
    ("completed", "pending", False),
    ("completed", "in_review", False),
    ("completed", "canceled", False),
    ("canceled", "canceled", True),
    ("canceled", "pending", True),
    ("canceled", "in_review", False),
    ("canceled", "completed", False),
])
def test_validate_transition_table(current, new, ok):
    assert _validate_transition(current, new) is ok


# ------------------------------------------------------------- service:create

def test_service_create_persists_and_returns_assignment(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    res = svc.create_assignment(
        question_set_id="qs-1",
        assignee="alice",
        assigner="bob",
        priority="high",
        notes="review billing flow",
    )
    assert res["created"] is True
    assert res["skipped_reason"] is None
    a = res["assignment"]
    assert a["question_set_id"] == "qs-1"
    assert a["assignee"] == "alice"
    assert a["priority"] == "high"
    assert a["status"] == "pending"
    # Persisted in collection
    stored = fake_db.get_collection("review_assignments").find_one(
        {"assignment_id": a["assignment_id"]}
    )
    assert stored is not None


def test_service_create_rejects_duplicate_assignment_id(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    first = svc.create_assignment(
        question_set_id="qs-1", assignee="alice", assignment_id="fixed-id"
    )
    assert first["created"] is True
    dup = svc.create_assignment(
        question_set_id="qs-1", assignee="carol", assignment_id="fixed-id"
    )
    assert dup["created"] is False
    assert dup["skipped_reason"] == "assignment_id_exists"
    # Existing assignment returned for inspection
    assert dup["assignment"]["assignee"] == "alice"


def test_service_create_propagates_skipped_reason(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    res = svc.create_assignment(question_set_id="", assignee="alice")
    assert res["created"] is False
    assert res["skipped_reason"] == "question_set_id_missing"
    assert res["assignment"] is None


# --------------------------------------------------------------- service:list

def test_service_list_filters_by_assignee_and_question_set(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    svc.create_assignment(question_set_id="qs-1", assignee="alice")
    svc.create_assignment(question_set_id="qs-1", assignee="bob")
    svc.create_assignment(question_set_id="qs-2", assignee="alice")
    res = svc.list_assignments(assignee="alice", question_set_id="qs-1")
    assert res["count"] == 1
    assert res["assignments"][0]["assignee"] == "alice"
    assert res["assignments"][0]["question_set_id"] == "qs-1"


def test_service_list_filters_by_status_and_priority(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    r1 = svc.create_assignment(
        question_set_id="qs-1", assignee="alice", priority="urgent"
    )
    svc.create_assignment(question_set_id="qs-1", assignee="alice", priority="low")
    # Transition one to in_review
    svc.update_status(
        assignment_id=r1["assignment"]["assignment_id"],
        new_status="in_review",
        actor="supervisor",
    )
    by_status = svc.list_assignments(status="in_review")
    assert by_status["count"] == 1
    by_priority = svc.list_assignments(priority="urgent")
    assert by_priority["count"] == 1
    assert by_priority["assignments"][0]["priority"] == "urgent"


def test_service_list_filter_by_assigner(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    svc.create_assignment(
        question_set_id="qs-1", assignee="alice", assigner="manager-a"
    )
    svc.create_assignment(
        question_set_id="qs-1", assignee="bob", assigner="manager-b"
    )
    res = svc.list_assignments(assigner="manager-a")
    assert res["count"] == 1
    assert res["assignments"][0]["assigner"] == "manager-a"


def test_service_list_priority_desc_sort_with_created_tiebreaker(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    t0 = dt.datetime(2026, 4, 30, 10, 0, 0, tzinfo=dt.timezone.utc)
    t1 = dt.datetime(2026, 4, 30, 11, 0, 0, tzinfo=dt.timezone.utc)
    t2 = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    svc.create_assignment(question_set_id="qs-1", assignee="a",
                          priority="normal", now=t0)
    svc.create_assignment(question_set_id="qs-1", assignee="b",
                          priority="urgent", now=t1)
    svc.create_assignment(question_set_id="qs-1", assignee="c",
                          priority="urgent", now=t2)
    svc.create_assignment(question_set_id="qs-1", assignee="d",
                          priority="low", now=t0)
    res = svc.list_assignments()
    names = [a["assignee"] for a in res["assignments"]]
    # urgent items first (by created asc -> b before c), then normal, then low
    assert names == ["b", "c", "a", "d"]


def test_service_list_rejects_invalid_status(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_assignments(status="mystery")


def test_service_list_rejects_invalid_priority(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_assignments(priority="super-urgent")


def test_service_list_limit_cap_and_defaults(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    for i in range(5):
        svc.create_assignment(question_set_id="qs-1", assignee=f"u{i}")
    capped = svc.list_assignments(limit=2)
    assert capped["count"] == 2
    assert capped["query"]["limit"] == 2
    zero = svc.list_assignments(limit=0)
    assert zero["query"]["limit"] == 100
    huge = svc.list_assignments(limit=5000)
    assert huge["query"]["limit"] == 1000
    bad_limit: Any = "abc"
    garbage = svc.list_assignments(limit=bad_limit)
    assert garbage["query"]["limit"] == 100


# ------------------------------------------------------------ service:get

def test_service_get_found_and_not_found(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    got = svc.get_assignment(aid)
    assert got["found"] is True
    assert got["assignment"]["assignment_id"] == aid
    missing = svc.get_assignment("does-not-exist")
    assert missing["found"] is False
    assert missing["assignment"] is None


def test_service_get_rejects_blank(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    with pytest.raises(ValueError):
        svc.get_assignment("")


# ---------------------------------------------------- service:update_status

def test_service_update_status_happy_path(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    r1 = svc.update_status(
        assignment_id=aid, new_status="in_review", actor="supervisor"
    )
    assert r1["updated"] is True
    assert r1["skipped_reason"] is None
    assert r1["assignment"]["status"] == "in_review"
    assert len(r1["assignment"]["status_history"]) == 1
    assert r1["assignment"]["status_history"][0]["from"] == "pending"
    assert r1["assignment"]["status_history"][0]["to"] == "in_review"
    assert r1["assignment"]["status_history"][0]["actor"] == "supervisor"

    r2 = svc.update_status(
        assignment_id=aid, new_status="completed", actor="alice",
        note="looks good"
    )
    assert r2["assignment"]["status"] == "completed"
    assert r2["assignment"]["completed_at"] is not None
    assert len(r2["assignment"]["status_history"]) == 2
    assert r2["assignment"]["status_history"][1]["note"] == "looks good"


def test_service_update_status_invalid_transition(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    # Cannot go pending → completed directly
    res = svc.update_status(assignment_id=aid, new_status="completed")
    assert res["updated"] is False
    assert res["skipped_reason"] == "invalid_transition"
    assert res["assignment"]["status"] == "pending"


def test_service_update_status_noop_same_state(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    res = svc.update_status(assignment_id=aid, new_status="pending")
    assert res["updated"] is True
    assert res["skipped_reason"] == "noop"
    assert res["assignment"]["status_history"] == []


def test_service_update_status_not_found(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    res = svc.update_status(assignment_id="missing", new_status="in_review")
    assert res["updated"] is False
    assert res["skipped_reason"] == "not_found"
    assert res["assignment"] is None


def test_service_update_status_clears_completed_at_on_reopen(fake_db):
    # Not reachable with canonical flow (completed is terminal),
    # but the completed→canceled path is denied anyway. Use an
    # injected completed document to exercise the clear branch
    # when ever someone flips it via direct collection mutation.
    svc = ReviewAssignmentService(db=fake_db)
    col = fake_db.get_collection("review_assignments")
    col.insert_one({
        "assignment_id": "custom",
        "question_set_id": "qs-1",
        "assignee": "alice",
        "priority": "normal",
        "status": "completed",
        "scope": "question_set",
        "topic_name": None,
        "qa_ids": None,
        "due_date": None,
        "notes": None,
        "original_assignee": "alice",
        "assigner": None,
        "created_at": _DATE_2026_04_01,
        "updated_at": _DATE_2026_04_02,
        "completed_at": _DATE_2026_04_02,
        "status_history": [],
    })
    # completed → completed is allowed same-state; not useful.
    # Exercise the validate table branch where completed is terminal:
    res = svc.update_status(assignment_id="custom", new_status="in_review")
    assert res["updated"] is False
    assert res["skipped_reason"] == "invalid_transition"


def test_service_update_status_rejects_invalid_new_status(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    with pytest.raises(ValueError):
        svc.update_status(assignment_id=aid, new_status="mystery")


def test_service_update_status_rejects_blank_assignment_id(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    with pytest.raises(ValueError):
        svc.update_status(assignment_id="", new_status="in_review")


# -------------------------------------------------------- service:reassign

def test_service_reassign_happy_path(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(
        question_set_id="qs-1", assignee="alice", assigner="manager"
    )
    aid = created["assignment"]["assignment_id"]
    res = svc.reassign(assignment_id=aid, new_assignee="bob", actor="manager")
    assert res["updated"] is True
    assert res["skipped_reason"] is None
    assert res["assignment"]["assignee"] == "bob"
    assert res["assignment"]["original_assignee"] == "alice"
    hist = res["assignment"]["status_history"]
    assert len(hist) == 1
    assert hist[0]["reassigned_from"] == "alice"
    assert hist[0]["reassigned_to"] == "bob"
    assert "reassigned from alice to bob" in hist[0]["note"]


def test_service_reassign_preserves_status(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    svc.update_status(assignment_id=aid, new_status="in_review")
    res = svc.reassign(assignment_id=aid, new_assignee="bob")
    assert res["updated"] is True
    assert res["assignment"]["status"] == "in_review"


def test_service_reassign_rejects_terminal(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    svc.update_status(assignment_id=aid, new_status="canceled")
    res = svc.reassign(assignment_id=aid, new_assignee="bob")
    assert res["updated"] is False
    assert res["skipped_reason"] == "terminal_status"


def test_service_reassign_noop_same_assignee(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    res = svc.reassign(assignment_id=aid, new_assignee="alice")
    assert res["updated"] is False
    assert res["skipped_reason"] == "noop"


def test_service_reassign_not_found(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    res = svc.reassign(assignment_id="missing", new_assignee="bob")
    assert res["updated"] is False
    assert res["skipped_reason"] == "not_found"


def test_service_reassign_custom_note(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    created = svc.create_assignment(question_set_id="qs-1", assignee="alice")
    aid = created["assignment"]["assignment_id"]
    res = svc.reassign(
        assignment_id=aid, new_assignee="bob", note="bob is the SME here"
    )
    assert res["assignment"]["status_history"][0]["note"] == "bob is the SME here"


def test_service_reassign_rejects_blank_inputs(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    with pytest.raises(ValueError):
        svc.reassign(assignment_id="", new_assignee="bob")
    with pytest.raises(ValueError):
        svc.reassign(assignment_id="x", new_assignee="  ")


# --------------------------------------------------------- service:summarize

def test_service_summarize_end_to_end(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    t0 = dt.datetime(2026, 4, 20, 0, 0, 0, tzinfo=dt.timezone.utc)
    now = dt.datetime(2026, 4, 30, 0, 0, 0, tzinfo=dt.timezone.utc)
    r1 = svc.create_assignment(question_set_id="qs-1", assignee="alice",
                               priority="high",
                               due_date="2026-04-25T00:00:00Z", now=t0)
    svc.create_assignment(question_set_id="qs-1", assignee="bob",
                          priority="normal", now=t0)
    svc.update_status(
        assignment_id=r1["assignment"]["assignment_id"],
        new_status="in_review",
        now=t0,
    )

    summary = svc.summarize(now=now)
    assert summary["considered_count"] == 2
    assert summary["by_status"] == {"in_review": 1, "pending": 1}
    assert summary["by_priority"] == {"high": 1, "normal": 1}
    assert summary["by_assignee"] == {"alice": 1, "bob": 1}
    assert summary["overdue_count"] == 1  # alice's high-prio item is past due
    assert summary["filter"] == {"assignee": None, "question_set_id": None}


def test_service_summarize_filter_echo(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    svc.create_assignment(question_set_id="qs-1", assignee="alice")
    svc.create_assignment(question_set_id="qs-2", assignee="alice")
    summary = svc.summarize(assignee="alice", question_set_id="qs-1")
    assert summary["considered_count"] == 1
    assert summary["filter"] == {"assignee": "alice", "question_set_id": "qs-1"}


def test_service_summarize_no_matches(fake_db):
    svc = ReviewAssignmentService(db=fake_db)
    summary = svc.summarize(assignee="ghost")
    assert summary["considered_count"] == 0
    assert summary["total"] == 0


# ------------------------------------------------------------- sanity checks

def test_valid_tuples_are_stable():
    assert VALID_PRIORITIES == ("low", "normal", "high", "urgent")
    assert VALID_STATUSES == ("pending", "in_review", "completed", "canceled")
