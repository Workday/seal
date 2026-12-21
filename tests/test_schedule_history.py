"""Tests for schedule history / execution log (ADR-014 deferred phase)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.schedule_history_service import (
    ScheduleHistoryService,
    default_build_history_entry,
    default_summarize_history,
)


UTC = dt.timezone.utc
TS_2026_0430_0900Z = "2026-04-30T09:00:00Z"
TS_2026_0430_1000Z = "2026-04-30T10:00:00Z"
TS_2026_0430_0800Z = "2026-04-30T08:00:00Z"


# ---------------------------------------------------------------------------
# default_build_history_entry — validation
# ---------------------------------------------------------------------------

def test_build_entry_happy_path():
    r = default_build_history_entry(
        schedule_id="sched-1",
        kind="evaluation",
        trigger_time=TS_2026_0430_0900Z,
        status="success",
        duration_ms=1234,
        result_id="run-99",
        user_name="alice",
    )
    assert r["skipped_reason"] is None
    e = r["entry"]
    assert e["schedule_id"] == "sched-1"
    assert e["kind"] == "evaluation"
    assert e["status"] == "success"
    assert e["trigger_time"] == TS_2026_0430_0900Z
    assert e["duration_ms"] == 1234
    assert e["result_id"] == "run-99"
    assert e["user_name"] == "alice"
    assert e["recorded_at"].endswith("Z")


def test_build_entry_blank_schedule_id_skipped():
    r = default_build_history_entry(
        schedule_id="", kind="evaluation", trigger_time=TS_2026_0430_0900Z,
        status="success",
    )
    assert r["skipped_reason"] == "schedule_id_missing"
    assert r["entry"] is None


def test_build_entry_none_schedule_id_skipped():
    r = default_build_history_entry(
        schedule_id=None, kind="suite", trigger_time=TS_2026_0430_0900Z,
        status="success",
    )
    assert r["skipped_reason"] == "schedule_id_missing"


def test_build_entry_invalid_kind_skipped():
    r = default_build_history_entry(
        schedule_id="s1", kind="unknown", trigger_time=TS_2026_0430_0900Z,
        status="success",
    )
    assert r["skipped_reason"] == "kind_invalid"


def test_build_entry_invalid_status_skipped():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z, status="pending",
    )
    assert r["skipped_reason"] == "status_invalid"


def test_build_entry_invalid_trigger_time_skipped():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time="not a date", status="success",
    )
    assert r["skipped_reason"] == "trigger_time_invalid"


def test_build_entry_naive_datetime_treated_as_utc():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=dt.datetime(2026, 4, 30, 9, 0, 0),
        status="success",
    )
    assert r["skipped_reason"] is None
    assert r["entry"]["trigger_time"] == TS_2026_0430_0900Z


def test_build_entry_epoch_seconds_accepted():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=1_700_000_000, status="success",
    )
    assert r["skipped_reason"] is None


def test_build_entry_timezone_converted_to_utc():
    # 9:00 IST = 3:30 UTC
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=dt.datetime(2026, 4, 30, 9, 0, 0, tzinfo=ist),
        status="success",
    )
    assert r["entry"]["trigger_time"] == "2026-04-30T03:30:00Z"


def test_build_entry_negative_duration_dropped():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z,
        status="success", duration_ms=-50,
    )
    assert "duration_ms" not in r["entry"]


def test_build_entry_error_coerced_to_string():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z,
        status="failure", error=RuntimeError("boom"),
    )
    assert "boom" in r["entry"]["error"]


def test_build_entry_metadata_copied_not_aliased():
    meta = {"run_host": "worker-1"}
    r = default_build_history_entry(
        schedule_id="s1", kind="suite",
        trigger_time=TS_2026_0430_0900Z,
        status="success", metadata=meta,
    )
    r["entry"]["metadata"]["run_host"] = "CHANGED"
    assert meta["run_host"] == "worker-1"


def test_build_entry_empty_error_string_dropped():
    r = default_build_history_entry(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z,
        status="failure", error="   ",
    )
    assert "error" not in r["entry"]


def test_build_entry_case_folds_kind_and_status():
    r = default_build_history_entry(
        schedule_id="s1", kind="EVALUATION",
        trigger_time=TS_2026_0430_0900Z, status="Failure",
    )
    assert r["entry"]["kind"] == "evaluation"
    assert r["entry"]["status"] == "failure"


# ---------------------------------------------------------------------------
# default_summarize_history
# ---------------------------------------------------------------------------

def _e(schedule_id, status, trigger_time, *, duration_ms=None, error=None, kind="evaluation"):
    entry: dict = {
        "schedule_id": schedule_id,
        "kind": kind,
        "trigger_time": trigger_time,
        "status": status,
    }
    if duration_ms is not None:
        entry["duration_ms"] = duration_ms
    if error is not None:
        entry["error"] = error
    return entry


def test_summary_empty_returns_zeros():
    r = default_summarize_history([])
    assert r["total"] == 0
    assert r["considered_count"] == 0
    assert r["success_rate"] is None
    assert r["duration_ms"]["count"] == 0
    assert r["recent_failures"] == []
    assert r["consecutive_failures"] == 0


def test_summary_counts_by_status():
    entries = [
        _e("s1", "success", TS_2026_0430_0900Z),
        _e("s1", "failure", TS_2026_0430_1000Z),
        _e("s1", "success", "2026-04-30T11:00:00Z"),
    ]
    r = default_summarize_history(entries)
    assert r["total"] == 3
    assert r["considered_count"] == 3
    assert r["by_status"] == {"success": 2, "failure": 1}
    assert r["success_count"] == 2
    assert r["failure_count"] == 1
    assert r["success_rate"] == pytest.approx(2/3, abs=1e-5)


def test_summary_duration_percentiles():
    entries = [
        _e("s1", "success", f"2026-04-30T09:0{i}:00Z", duration_ms=100 * (i + 1))
        for i in range(5)
    ]
    r = default_summarize_history(entries)
    assert r["duration_ms"]["count"] == 5
    assert r["duration_ms"]["min"] == 100
    assert r["duration_ms"]["max"] == 500
    assert r["duration_ms"]["mean"] == 300.0
    # p50 of [100,200,300,400,500] = 300
    assert r["duration_ms"]["p50"] == pytest.approx(300.0)


def test_summary_last_timestamps():
    entries = [
        _e("s1", "success", TS_2026_0430_0900Z),
        _e("s1", "failure", TS_2026_0430_1000Z, error="boom"),
        _e("s1", "success", TS_2026_0430_0800Z),
    ]
    r = default_summarize_history(entries)
    assert r["last_trigger_at"] == TS_2026_0430_1000Z
    assert r["last_success_at"] == TS_2026_0430_0900Z
    assert r["last_failure_at"] == TS_2026_0430_1000Z


def test_summary_consecutive_failures():
    entries = [
        _e("s1", "success", "2026-04-30T07:00:00Z"),
        _e("s1", "failure", TS_2026_0430_0800Z),
        _e("s1", "failure", TS_2026_0430_0900Z),
        _e("s1", "failure", TS_2026_0430_1000Z),
    ]
    r = default_summarize_history(entries)
    assert r["consecutive_failures"] == 3


def test_summary_consecutive_failures_resets_after_success():
    entries = [
        _e("s1", "failure", TS_2026_0430_0800Z),
        _e("s1", "failure", TS_2026_0430_0900Z),
        _e("s1", "success", TS_2026_0430_1000Z),
    ]
    r = default_summarize_history(entries)
    assert r["consecutive_failures"] == 0


def test_summary_consecutive_failures_ignores_running_transitional():
    entries = [
        _e("s1", "failure", TS_2026_0430_0800Z),
        _e("s1", "failure", TS_2026_0430_0900Z),
        _e("s1", "running", TS_2026_0430_1000Z),
    ]
    r = default_summarize_history(entries)
    # running is not terminal → skipped, so consec still counts prior two
    assert r["consecutive_failures"] == 2


def test_summary_recent_failures_capped_and_ordered():
    entries = [
        _e(f"s{i}", "failure", f"2026-04-30T0{i}:00:00Z", error=f"err-{i}")
        for i in range(1, 8)
    ]
    r = default_summarize_history(entries, recent_failure_limit=3)
    assert len(r["recent_failures"]) == 3
    # Most recent (highest hour) first
    assert r["recent_failures"][0]["trigger_time"] == "2026-04-30T07:00:00Z"


def test_summary_horizon_filter():
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=UTC)
    entries = [
        _e("s1", "success", TS_2026_0430_0900Z),  # within 4h
        _e("s1", "failure", "2026-04-29T10:00:00Z"),  # outside
    ]
    r = default_summarize_history(entries, horizon_hours=4, now=now)
    assert r["considered_count"] == 1
    assert r["by_status"] == {"success": 1}
    assert r["horizon_hours"] == 4


def test_summary_skipped_counts_non_dict_and_bad_time():
    entries = [
        _e("s1", "success", TS_2026_0430_0900Z),
        "not a dict",
        {"schedule_id": "s2", "status": "success", "trigger_time": "nope"},
        {"schedule_id": "s3", "trigger_time": TS_2026_0430_0900Z},  # no status
    ]
    r = default_summarize_history(entries)
    assert r["total"] == 4
    assert r["considered_count"] == 1
    assert r["skipped_count"] == 3


def test_summary_non_terminal_statuses_not_in_success_rate():
    entries = [
        _e("s1", "running", TS_2026_0430_0800Z),
        _e("s1", "success", TS_2026_0430_0900Z),
    ]
    r = default_summarize_history(entries)
    # Only the success is terminal
    assert r["success_rate"] == 1.0


def test_summary_by_kind():
    entries = [
        _e("s1", "success", TS_2026_0430_0800Z, kind="evaluation"),
        _e("s2", "success", TS_2026_0430_0900Z, kind="suite"),
        _e("s2", "failure", TS_2026_0430_1000Z, kind="suite"),
    ]
    r = default_summarize_history(entries)
    assert r["by_kind"] == {"evaluation": 1, "suite": 2}


# ---------------------------------------------------------------------------
# ScheduleHistoryService.record_execution
# ---------------------------------------------------------------------------

def test_service_record_execution_persists(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.record_execution(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z, status="success",
        duration_ms=500,
    )
    assert r["recorded"] is True
    assert r["skipped_reason"] is None
    col = fake_db.get_collection("schedule_history")
    assert len(col._docs) == 1
    assert col._docs[0]["schedule_id"] == "s1"


def test_service_record_skipped_entry_not_persisted(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.record_execution(
        schedule_id="", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z, status="success",
    )
    assert r["recorded"] is False
    assert r["skipped_reason"] == "schedule_id_missing"
    col = fake_db.get_collection("schedule_history")
    assert col._docs == []


def test_service_record_includes_id_on_success(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.record_execution(
        schedule_id="s1", kind="evaluation",
        trigger_time=TS_2026_0430_0900Z, status="failure",
        error="oom",
    )
    assert "_id" in r["entry"]
    assert r["entry"]["error"] == "oom"


# ---------------------------------------------------------------------------
# ScheduleHistoryService.list_executions
# ---------------------------------------------------------------------------

def _seed(fake_db, *, schedule_id, kind, trigger_time, status, user_name=None):
    svc = ScheduleHistoryService(db=fake_db)
    svc.record_execution(
        schedule_id=schedule_id, kind=kind, trigger_time=trigger_time,
        status=status, user_name=user_name,
    )


def test_service_list_filters_by_schedule_id(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s2", kind="evaluation",
          trigger_time=TS_2026_0430_1000Z, status="failure")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(schedule_id="s1")
    assert r["count"] == 1
    assert r["entries"][0]["schedule_id"] == "s1"


def test_service_list_filters_by_kind(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s2", kind="suite",
          trigger_time=TS_2026_0430_1000Z, status="success")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(kind="suite")
    assert r["count"] == 1
    assert r["entries"][0]["kind"] == "suite"


def test_service_list_filters_by_user(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success",
          user_name="alice")
    _seed(fake_db, schedule_id="s2", kind="evaluation",
          trigger_time=TS_2026_0430_1000Z, status="success",
          user_name="bob")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(user_name="alice")
    assert r["count"] == 1
    assert r["entries"][0]["user_name"] == "alice"


def test_service_list_filters_by_status(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_1000Z, status="failure")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(schedule_id="s1", status="failure")
    assert r["count"] == 1


def test_service_list_invalid_kind_rejected(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.list_executions(kind="bogus")


def test_service_list_invalid_status_rejected(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    with pytest.raises(ValueError, match="status"):
        svc.list_executions(status="running-bogus")


def test_service_list_limit_is_capped(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    # Asking for negative / zero / too-large should behave sanely
    for n in range(30):
        _seed(fake_db, schedule_id="s1", kind="evaluation",
              trigger_time=f"2026-04-30T{n:02d}:00:00Z" if n < 24 else "2026-04-30T23:00:00Z",
              status="success")
    r = svc.list_executions(schedule_id="s1", limit=0)
    assert r["query"]["limit"] == 100  # zero flips back to default
    r2 = svc.list_executions(schedule_id="s1", limit=10)
    assert r2["query"]["limit"] == 10


def test_service_list_strips_internal_id(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(schedule_id="s1")
    # _id is stringified, not raw ObjectId
    assert isinstance(r["entries"][0]["_id"], str)


def test_service_list_echoes_filter_block(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.list_executions(schedule_id="s1", kind="evaluation", limit=20)
    q = r["query"]
    assert q["schedule_id"] == "s1"
    assert q["kind"] == "evaluation"
    assert q["limit"] == 20


# ---------------------------------------------------------------------------
# ScheduleHistoryService.summarize
# ---------------------------------------------------------------------------

def test_service_summarize_end_to_end(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_1000Z, status="failure")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.summarize(schedule_id="s1")
    assert r["considered_count"] == 2
    assert r["success_count"] == 1
    assert r["failure_count"] == 1
    assert r["filter"]["schedule_id"] == "s1"


def test_service_summarize_honours_horizon(fake_db):
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=UTC)
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time="2026-04-28T09:00:00Z", status="failure")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.summarize(schedule_id="s1", horizon_hours=6, now=now)
    assert r["considered_count"] == 1


def test_service_summarize_invalid_kind_rejected(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.summarize(kind="invalid")


def test_service_summarize_empty_filter_covers_all(fake_db):
    _seed(fake_db, schedule_id="s1", kind="evaluation",
          trigger_time=TS_2026_0430_0900Z, status="success")
    _seed(fake_db, schedule_id="s2", kind="suite",
          trigger_time=TS_2026_0430_1000Z, status="failure")
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.summarize()
    assert r["considered_count"] == 2
    assert r["by_kind"] == {"evaluation": 1, "suite": 1}


def test_service_summarize_filter_block_reflects_lowered_kind(fake_db):
    svc = ScheduleHistoryService(db=fake_db)
    r = svc.summarize(kind="EVALUATION")
    assert r["filter"]["kind"] == "evaluation"
