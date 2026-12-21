"""Tests for schedule conflict detection (ADR-014 deferred phase)."""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from services.schedule_service import (
    ScheduleService,
    _empty_result,
    default_detect_schedule_conflicts,
)


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------

# A fixed anchor so our "horizon_hours" windows are deterministic.
ANCHOR = dt.datetime(2026, 5, 1, 0, 0, 0, tzinfo=dt.timezone.utc)
CRON_DAILY_9AM = "0 9 * * *"
CRON_DAILY_9AM_6FIELD = "0 0 9 * * *"


def _cron(cron, *, tz="UTC", _id=None, name=None, kind=None):
    out = {"cron": cron, "timezone": tz}
    if _id is not None:
        out["id"] = _id
    if name is not None:
        out["name"] = name
    if kind is not None:
        out["kind"] = kind
    return out


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_empty_candidate_returns_empty():
    assert default_detect_schedule_conflicts(None, []) == _empty_result(168, 300)


def test_non_dict_candidate_returns_empty():
    assert default_detect_schedule_conflicts("not a dict", [])["total_conflicts"] == 0
    assert default_detect_schedule_conflicts(42, [])["total_conflicts"] == 0


def test_blank_cron_returns_empty():
    assert default_detect_schedule_conflicts({"cron": ""}, [])["total_conflicts"] == 0
    assert default_detect_schedule_conflicts({"cron": "   "}, [])["total_conflicts"] == 0


def test_non_string_cron_returns_empty():
    assert default_detect_schedule_conflicts({"cron": 42}, [])["total_conflicts"] == 0


def test_invalid_cron_appends_skipped_and_returns_empty():
    result = default_detect_schedule_conflicts(
        {"cron": "not a cron", "id": "cand1"},
        [_cron(CRON_DAILY_9AM)],
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] == 0
    assert any(s["reason"] == "candidate_cron_invalid" for s in result["skipped"])


def test_none_existing_handled_gracefully():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM), None, starting_at=ANCHOR,
    )
    assert result["total_conflicts"] == 0
    assert result["candidate_fires"] > 0


def test_non_iterable_existing_handled():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM), 42, starting_at=ANCHOR,
    )
    assert result["total_conflicts"] == 0


def test_exact_time_match_is_conflict():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM, _id="e1", name="Existing")],
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] >= 1
    assert "e1" in result["conflicting_schedule_ids"]
    first = result["conflicts"][0]
    assert first["existing_id"] == "e1"
    assert first["delta_seconds"] == 0


def test_near_match_within_window_is_conflict():
    # 9:00 vs 9:01, window 120s → conflict
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron("1 9 * * *", _id="e1")],
        window_seconds=120,
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] >= 1
    assert all(c["delta_seconds"] <= 120 for c in result["conflicts"])


def test_outside_window_no_conflict():
    # 9:00 vs 9:06, window 120s → no conflict
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron("6 9 * * *", _id="e1")],
        window_seconds=120,
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] == 0
    assert result["conflicting_schedule_ids"] == []


def test_different_timezones_but_same_utc_collide():
    # 9:00 UTC vs 2:00 in America/Los_Angeles (= 9:00 UTC on same day in May)
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM, tz="UTC"),
        [_cron("0 2 * * *", tz="America/Los_Angeles", _id="la")],
        window_seconds=60,
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] >= 1
    assert "la" in result["conflicting_schedule_ids"]


def test_existing_blank_cron_is_skipped():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [
            {"cron": "", "id": "blank"},
            _cron(CRON_DAILY_9AM, _id="ok"),
        ],
        starting_at=ANCHOR,
    )
    assert any(s["reason"] == "missing_or_blank_cron" for s in result["skipped"])
    assert "ok" in result["conflicting_schedule_ids"]


def test_existing_invalid_cron_is_skipped():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [
            {"cron": "nope", "id": "bad"},
            _cron(CRON_DAILY_9AM, _id="ok"),
        ],
        starting_at=ANCHOR,
    )
    assert any(s["reason"] == "existing_cron_invalid" and s["id"] == "bad" for s in result["skipped"])
    assert "ok" in result["conflicting_schedule_ids"]


def test_non_dict_existing_entry_is_ignored():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        ["not a dict", None, 42, _cron(CRON_DAILY_9AM, _id="ok")],
        starting_at=ANCHOR,
    )
    assert result["total_candidates_checked"] == 1
    assert "ok" in result["conflicting_schedule_ids"]


def test_exclude_self_by_id():
    # Candidate matches an existing that has the same id → should be skipped.
    result = default_detect_schedule_conflicts(
        {"cron": CRON_DAILY_9AM, "timezone": "UTC", "id": "same"},
        [_cron(CRON_DAILY_9AM, _id="same")],
        starting_at=ANCHOR,
    )
    assert result["total_conflicts"] == 0
    assert result["total_candidates_checked"] == 0


def test_multiple_conflicts_single_schedule_listed_once_in_ids():
    # Daily cron vs identical daily cron over 7d horizon → 7 collisions
    # but only one schedule id in conflicting_schedule_ids.
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM, _id="dup")],
        starting_at=ANCHOR,
        horizon_hours=168,
    )
    assert result["total_conflicts"] >= 7
    assert result["conflicting_schedule_ids"] == ["dup"]


def test_horizon_zero_returns_empty():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM)],
        starting_at=ANCHOR,
        horizon_hours=0,
    )
    assert result == _empty_result(0, 300)


def test_max_fires_zero_returns_empty():
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM)],
        starting_at=ANCHOR,
        max_fires_per_schedule=0,
    )
    assert result["total_conflicts"] == 0


def test_negative_window_coerced_to_zero():
    # With window_seconds=0, only exact-timestamp matches count as conflicts.
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron("1 9 * * *", _id="e1")],
        window_seconds=-100,
        starting_at=ANCHOR,
    )
    assert result["window_seconds"] == 0
    assert result["total_conflicts"] == 0


def test_invalid_window_falls_back_to_default():
    bad_window: Any = "not-a-number"
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM)],
        window_seconds=bad_window,
        starting_at=ANCHOR,
    )
    assert result["window_seconds"] == 300


def test_conflicts_sorted_by_delta_ascending():
    # Two existing crons: one 30s away, one 120s away. Expect sort by delta.
    result = default_detect_schedule_conflicts(
        {"cron": CRON_DAILY_9AM_6FIELD, "timezone": "UTC"},
        [
            {"cron": "30 0 9 * * *", "timezone": "UTC", "id": "thirty"},
            {"cron": "0 2 9 * * *", "timezone": "UTC", "id": "two_min"},
        ],
        window_seconds=300,
        starting_at=ANCHOR,
        horizon_hours=24,
    )
    # First conflict emitted should be the 30-second one.
    deltas = [c["delta_seconds"] for c in result["conflicts"]]
    assert deltas == sorted(deltas)
    if deltas:
        assert deltas[0] <= deltas[-1]


def test_injectable_cron_parser_is_used():
    calls = {"n": 0}

    class _FixedTrigger:
        def __init__(self, offset_seconds):
            self.offset = offset_seconds

        def get_next_fire_time(self, previous, now):
            # Fire once per day at (ANCHOR + offset).
            anchor_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
            candidate = anchor_day + dt.timedelta(seconds=self.offset)
            if candidate <= now:
                candidate = candidate + dt.timedelta(days=1)
            return candidate

    def fake_parser(cron, _tz):
        calls["n"] += 1
        # Encode fire offset directly in the cron string for testing.
        return _FixedTrigger(int(cron))

    result = default_detect_schedule_conflicts(
        {"cron": "100", "timezone": None},
        [{"cron": "130", "timezone": None, "id": "close"},
         {"cron": "600", "timezone": None, "id": "far"}],
        window_seconds=60,
        starting_at=ANCHOR,
        horizon_hours=48,
        cron_parser=fake_parser,
    )
    assert calls["n"] >= 1
    assert "close" in result["conflicting_schedule_ids"]
    assert "far" not in result["conflicting_schedule_ids"]


def test_six_field_cron_supported():
    # SEAL uses 6-field (sec min hour day month dow).
    result = default_detect_schedule_conflicts(
        {"cron": CRON_DAILY_9AM_6FIELD, "timezone": "UTC"},
        [{"cron": CRON_DAILY_9AM_6FIELD, "timezone": "UTC", "id": "match"}],
        starting_at=ANCHOR,
    )
    assert "match" in result["conflicting_schedule_ids"]


def test_result_is_json_serialisable():
    import json
    result = default_detect_schedule_conflicts(
        _cron(CRON_DAILY_9AM),
        [_cron(CRON_DAILY_9AM, _id="e1", name="X", kind="evaluation")],
        starting_at=ANCHOR,
    )
    # Roundtrip to ensure no non-JSON types leak through.
    assert json.loads(json.dumps(result))["total_conflicts"] >= 1


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def _make_service(fake_db):
    svc = ScheduleService(db=fake_db)
    svc.evaluation_collection_name = "eval_collection"
    svc.suite_collection_name = "suite_collection"
    return svc


def test_service_rejects_blank_cron(fake_db):
    svc = _make_service(fake_db)
    with pytest.raises(ValueError, match="cron"):
        svc.detect_conflicts(cron="", timezone="UTC")


def test_service_rejects_invalid_kind(fake_db):
    svc = _make_service(fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.detect_conflicts(cron=CRON_DAILY_9AM, kind="bogus")


def test_service_empty_db_returns_no_conflicts(fake_db):
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    assert result["total_conflicts"] == 0
    assert result["total_candidates_checked"] == 0
    assert result["kind"] == "evaluation"
    assert result["cron"] == CRON_DAILY_9AM


def test_service_loads_active_eval_schedules(fake_db):
    fake_db.get_collection("eval_collection").insert_many([
        {
            "evaluation_name": "Daily QA",
            "schedule": CRON_DAILY_9AM,
            "timezone": "UTC",
            "is_schedule_active": True,
            "user_name": "alice",
        },
        {
            "evaluation_name": "Inactive",
            "schedule": CRON_DAILY_9AM,
            "timezone": "UTC",
            "is_schedule_active": False,
            "user_name": "alice",
        },
    ])
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    # Only the active schedule should be in the candidate pool.
    assert result["total_candidates_checked"] == 1
    assert result["total_conflicts"] >= 1


def test_service_skips_docs_with_blank_schedule(fake_db):
    fake_db.get_collection("eval_collection").insert_many([
        {"evaluation_name": "A", "schedule": "", "timezone": "UTC", "is_schedule_active": True},
        {"evaluation_name": "B", "schedule": None, "timezone": "UTC", "is_schedule_active": True},
        {"evaluation_name": "C", "schedule": CRON_DAILY_9AM, "timezone": "UTC", "is_schedule_active": True},
    ])
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    assert result["total_candidates_checked"] == 1


def test_service_includes_suite_schedules(fake_db):
    fake_db.get_collection("suite_collection").insert_one({
        "suite_name": "Nightly Suite",
        "schedule": CRON_DAILY_9AM,
        "timezone": "UTC",
        "is_schedule_active": True,
    })
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    assert result["total_candidates_checked"] == 1
    assert any(c.get("existing_kind") == "suite" for c in result["conflicts"])


def test_service_filters_by_user_name(fake_db):
    fake_db.get_collection("eval_collection").insert_many([
        {"evaluation_name": "Alice", "schedule": CRON_DAILY_9AM, "timezone": "UTC",
         "is_schedule_active": True, "user_name": "alice"},
        {"evaluation_name": "Bob", "schedule": CRON_DAILY_9AM, "timezone": "UTC",
         "is_schedule_active": True, "user_name": "bob"},
    ])
    svc = _make_service(fake_db)
    alice_result = svc.detect_conflicts(
        cron=CRON_DAILY_9AM, user_name="alice", starting_at=ANCHOR,
    )
    assert alice_result["total_candidates_checked"] == 1
    bob_result = svc.detect_conflicts(
        cron=CRON_DAILY_9AM, user_name="bob", starting_at=ANCHOR,
    )
    assert bob_result["total_candidates_checked"] == 1
    unfiltered = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    assert unfiltered["total_candidates_checked"] == 2


def test_service_excludes_self_when_editing(fake_db):
    from bson import ObjectId
    own_id = ObjectId()
    fake_db.get_collection("eval_collection").insert_one({
        "_id": own_id,
        "evaluation_name": "Editing Me",
        "schedule": CRON_DAILY_9AM,
        "timezone": "UTC",
        "is_schedule_active": True,
    })
    svc = _make_service(fake_db)
    # With exclude_id set, the same doc is filtered out of the pool.
    result = svc.detect_conflicts(
        cron=CRON_DAILY_9AM,
        exclude_id=str(own_id),
        kind="evaluation",
        starting_at=ANCHOR,
    )
    assert result["total_candidates_checked"] == 0
    # Without exclude_id, the doc is included again and matches.
    result2 = svc.detect_conflicts(
        cron=CRON_DAILY_9AM, kind="evaluation", starting_at=ANCHOR,
    )
    assert result2["total_candidates_checked"] == 1


def test_service_default_timezone_utc_when_doc_missing_timezone(fake_db):
    fake_db.get_collection("eval_collection").insert_one({
        "evaluation_name": "No TZ",
        "schedule": CRON_DAILY_9AM,
        "is_schedule_active": True,
        # No "timezone" field — service should default to UTC.
    })
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(cron=CRON_DAILY_9AM, starting_at=ANCHOR)
    assert result["total_candidates_checked"] == 1
    assert result["total_conflicts"] >= 1


def test_service_result_echoes_inputs(fake_db):
    svc = _make_service(fake_db)
    result = svc.detect_conflicts(
        cron=CRON_DAILY_9AM,
        timezone="Asia/Kolkata",
        kind="suite",
        starting_at=ANCHOR,
    )
    assert result["kind"] == "suite"
    assert result["cron"] == CRON_DAILY_9AM
    assert result["timezone"] == "Asia/Kolkata"
