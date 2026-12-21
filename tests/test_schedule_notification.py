"""Tests for schedule failure notifications (ADR-014 deferred phase)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.schedule_history_service import ScheduleHistoryService
from services.schedule_notification_service import (
    ScheduleNotificationService,
    default_evaluate_failure_policy,
    VALID_SEVERITIES,
)


UTC = dt.timezone.utc
_TS_0930 = "2026-04-30T09:00:00Z"
_TS_1030 = "2026-04-30T10:00:00Z"


def _summary(**overrides):
    base = {
        "considered_count": 0,
        "success_count": 0,
        "failure_count": 0,
        "success_rate": None,
        "consecutive_failures": 0,
        "last_success_at": None,
        "last_failure_at": None,
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# default_evaluate_failure_policy
# ---------------------------------------------------------------------------

def test_evaluate_happy_path_consec_fires():
    policy = {"active": True, "consecutive_failures_threshold": 3}
    summary = _summary(consecutive_failures=3, failure_count=3, considered_count=3)
    r = default_evaluate_failure_policy(summary, policy)
    assert r["triggered"] is True
    assert r["severity"] == "warning"  # default
    assert len(r["reasons"]) == 1
    assert "consecutive_failures" in r["reasons"][0]
    assert r["suppressed"] is False


def test_evaluate_non_dict_policy_suppressed():
    r = default_evaluate_failure_policy(_summary(), None)
    assert r["suppressed"] is True
    assert r["suppressed_reason"] == "policy_inactive"
    assert r["triggered"] is False


def test_evaluate_inactive_policy_suppressed():
    r = default_evaluate_failure_policy(
        _summary(consecutive_failures=10),
        {"active": False, "consecutive_failures_threshold": 3},
    )
    assert r["suppressed"] is True
    assert r["suppressed_reason"] == "policy_inactive"


def test_evaluate_non_dict_summary_suppressed():
    r = default_evaluate_failure_policy(None, {"consecutive_failures_threshold": 3})
    assert r["suppressed"] is True
    assert r["suppressed_reason"] == "summary_missing"


def test_evaluate_consec_below_threshold_not_triggered():
    policy = {"consecutive_failures_threshold": 5}
    r = default_evaluate_failure_policy(_summary(consecutive_failures=2), policy)
    assert r["triggered"] is False
    assert r["severity"] is None
    assert r["reasons"] == []


def test_evaluate_rate_only_threshold_fires():
    policy = {"failure_rate_threshold": 0.4}
    summary = _summary(considered_count=10, failure_count=5)
    r = default_evaluate_failure_policy(summary, policy)
    assert r["triggered"] is True
    assert "failure_rate" in r["reasons"][0]
    assert r["metrics"]["failure_rate"] == 0.5


def test_evaluate_rate_blocked_by_min_sample_size():
    policy = {"failure_rate_threshold": 0.5, "min_sample_size": 20}
    summary = _summary(considered_count=5, failure_count=4)
    r = default_evaluate_failure_policy(summary, policy)
    assert r["triggered"] is False


def test_evaluate_rate_with_no_runs_not_triggered():
    policy = {"failure_rate_threshold": 0.1}
    r = default_evaluate_failure_policy(_summary(considered_count=0), policy)
    assert r["triggered"] is False
    assert r["metrics"]["failure_rate"] is None


def test_evaluate_both_thresholds_fire_severity_max():
    policy = {
        "consecutive_failures_threshold": 2,
        "failure_rate_threshold": 0.5,
        "default_severity": "warning",
        "severity_map": {"consecutive_failures": "critical"},
    }
    summary = _summary(consecutive_failures=3, considered_count=6, failure_count=3)
    r = default_evaluate_failure_policy(summary, policy)
    assert r["triggered"] is True
    assert r["severity"] == "critical"
    assert len(r["reasons"]) == 2


def test_evaluate_default_severity_fallback():
    policy = {"consecutive_failures_threshold": 1, "default_severity": "info"}
    r = default_evaluate_failure_policy(_summary(consecutive_failures=1), policy)
    assert r["severity"] == "info"


def test_evaluate_invalid_default_severity_falls_back_to_warning():
    policy = {"consecutive_failures_threshold": 1, "default_severity": "bogus"}
    r = default_evaluate_failure_policy(_summary(consecutive_failures=1), policy)
    assert r["severity"] == "warning"


def test_evaluate_invalid_severity_map_entries_ignored():
    policy = {
        "consecutive_failures_threshold": 1,
        "severity_map": {"consecutive_failures": "oops", "failure_rate": "critical"},
    }
    r = default_evaluate_failure_policy(_summary(consecutive_failures=1), policy)
    # consec fires but severity_map entry invalid → default "warning"
    assert r["severity"] == "warning"


def test_evaluate_zero_or_negative_consec_threshold_ignored():
    policy = {"consecutive_failures_threshold": 0, "failure_rate_threshold": 0.9}
    summary = _summary(considered_count=10, failure_count=9)
    r = default_evaluate_failure_policy(summary, policy)
    # Only rate fires; consec=0 threshold ignored
    assert r["triggered"] is True
    assert len(r["reasons"]) == 1


def test_evaluate_no_thresholds_never_triggers():
    policy = {"active": True}
    summary = _summary(consecutive_failures=100, considered_count=100, failure_count=100)
    r = default_evaluate_failure_policy(summary, policy)
    assert r["triggered"] is False


def test_evaluate_cooldown_active_suppresses():
    policy = {"consecutive_failures_threshold": 1, "cooldown_minutes": 30}
    summary = _summary(consecutive_failures=5)
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=UTC)
    last = dt.datetime(2026, 4, 30, 11, 45, 0, tzinfo=UTC)
    r = default_evaluate_failure_policy(summary, policy, now=now, last_notification_at=last)
    assert r["triggered"] is True
    assert r["suppressed"] is True
    assert r["suppressed_reason"] == "cooldown_active"
    assert r["cooldown_minutes_remaining"] == pytest.approx(15.0)


def test_evaluate_cooldown_expired_does_not_suppress():
    policy = {"consecutive_failures_threshold": 1, "cooldown_minutes": 30}
    summary = _summary(consecutive_failures=5)
    now = dt.datetime(2026, 4, 30, 13, 0, 0, tzinfo=UTC)
    last = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=UTC)
    r = default_evaluate_failure_policy(summary, policy, now=now, last_notification_at=last)
    assert r["suppressed"] is False
    assert r["triggered"] is True


def test_evaluate_cooldown_without_last_notification_does_not_suppress():
    policy = {"consecutive_failures_threshold": 1, "cooldown_minutes": 30}
    r = default_evaluate_failure_policy(
        _summary(consecutive_failures=5), policy, last_notification_at=None,
    )
    assert r["suppressed"] is False


def test_evaluate_metrics_block_always_present():
    policy = {"consecutive_failures_threshold": 2}
    r = default_evaluate_failure_policy(_summary(consecutive_failures=1), policy)
    for k in (
        "consecutive_failures", "failure_count", "total_considered",
        "success_rate", "failure_rate",
    ):
        assert k in r["metrics"]


# ---------------------------------------------------------------------------
# save_policy
# ---------------------------------------------------------------------------

def test_save_policy_creates_with_uuid(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r = svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3,
    )
    assert r["created"] is True
    assert r["policy"]["policy_id"]
    assert len(r["policy"]["policy_id"]) >= 8


def test_save_policy_upserts_existing(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r1 = svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3,
    )
    pid = r1["policy"]["policy_id"]
    r2 = svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=5, policy_id=pid,
    )
    assert r2["created"] is False
    assert r2["policy"]["policy_id"] == pid
    assert r2["policy"]["consecutive_failures_threshold"] == 5
    assert len(fake_db.get_collection("schedule_policies")._docs) == 1


def test_save_policy_rejects_blank_schedule_id(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="schedule_id"):
        svc.save_policy(
            schedule_id="", kind="evaluation",
            consecutive_failures_threshold=3,
        )


def test_save_policy_rejects_invalid_kind(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.save_policy(
            schedule_id="s1", kind="bogus",
            consecutive_failures_threshold=3,
        )


def test_save_policy_requires_at_least_one_threshold(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="at least one"):
        svc.save_policy(schedule_id="s1", kind="evaluation")


def test_save_policy_rejects_nonpositive_consec(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="consecutive_failures_threshold"):
        svc.save_policy(
            schedule_id="s1", kind="evaluation",
            consecutive_failures_threshold=0,
        )


def test_save_policy_rejects_out_of_range_rate(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="failure_rate_threshold"):
        svc.save_policy(
            schedule_id="s1", kind="evaluation",
            failure_rate_threshold=1.5,
        )


def test_save_policy_rejects_negative_cooldown(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="cooldown_minutes"):
        svc.save_policy(
            schedule_id="s1", kind="evaluation",
            consecutive_failures_threshold=3, cooldown_minutes=-5,
        )


def test_save_policy_rejects_nonpositive_horizon(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="horizon_hours"):
        svc.save_policy(
            schedule_id="s1", kind="evaluation",
            consecutive_failures_threshold=3, horizon_hours=0,
        )


def test_save_policy_lowercases_kind_and_channels(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r = svc.save_policy(
        schedule_id="s1", kind="EVALUATION",
        consecutive_failures_threshold=3,
        channels=["Email", "slack", " webhook "],
    )
    assert r["policy"]["kind"] == "evaluation"
    assert r["policy"]["channels"] == ["email", "slack", "webhook"]


def test_save_policy_drops_invalid_severity_map_entries(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r = svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3,
        severity_map={"consecutive_failures": "critical", "bad_key": "bogus"},
    )
    sm = r["policy"]["severity_map"]
    assert sm == {"consecutive_failures": "critical"}


# ---------------------------------------------------------------------------
# list_policies / delete_policy
# ---------------------------------------------------------------------------

def test_list_policies_filters(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    svc.save_policy(schedule_id="s1", kind="evaluation", consecutive_failures_threshold=3)
    svc.save_policy(schedule_id="s2", kind="suite", consecutive_failures_threshold=3)
    svc.save_policy(schedule_id="s3", kind="evaluation", consecutive_failures_threshold=3, active=False)
    r = svc.list_policies(schedule_id="s1")
    assert r["count"] == 1
    r2 = svc.list_policies(kind="suite")
    assert r2["count"] == 1
    r3 = svc.list_policies(active=True)
    assert r3["count"] == 2


def test_list_policies_invalid_kind_rejected(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.list_policies(kind="bogus")


def test_list_policies_sorted_by_updated_at_desc(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    t1 = dt.datetime(2026, 4, 28, tzinfo=UTC)
    t2 = dt.datetime(2026, 4, 29, tzinfo=UTC)
    svc.save_policy(schedule_id="s1", kind="evaluation",
                    consecutive_failures_threshold=3, now=t1)
    svc.save_policy(schedule_id="s2", kind="evaluation",
                    consecutive_failures_threshold=3, now=t2)
    r = svc.list_policies()
    assert r["policies"][0]["schedule_id"] == "s2"


def test_delete_policy_removes(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r = svc.save_policy(
        schedule_id="s1", kind="evaluation", consecutive_failures_threshold=3,
    )
    pid = r["policy"]["policy_id"]
    d = svc.delete_policy(pid)
    assert d["deleted"] is True
    assert svc.list_policies()["count"] == 0


def test_delete_policy_rejects_blank(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="policy_id"):
        svc.delete_policy("")


def test_delete_policy_missing_returns_deleted_false(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    d = svc.delete_policy("nope")
    assert d["deleted"] is False


# ---------------------------------------------------------------------------
# evaluate (end-to-end)
# ---------------------------------------------------------------------------

def _seed_failures(hist_svc, schedule_id, kind, hours):
    for h in hours:
        hist_svc.record_execution(
            schedule_id=schedule_id, kind=kind,
            trigger_time=f"2026-04-30T{h:02d}:00:00Z", status="failure",
        )


def _seed_success(hist_svc, schedule_id, kind, hour):
    hist_svc.record_execution(
        schedule_id=schedule_id, kind=kind,
        trigger_time=f"2026-04-30T{hour:02d}:00:00Z", status="success",
    )


def test_evaluate_policy_missing(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    r = svc.evaluate(schedule_id="s1", kind="evaluation")
    assert r["evaluated"] is False
    assert r["policy_missing"] is True
    assert r["notification"] is None


def test_evaluate_triggers_and_writes_notification(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    _seed_failures(hist, "s1", "evaluation", [7, 8, 9, 10])
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3,
    )
    r = svc.evaluate(schedule_id="s1", kind="evaluation")
    assert r["evaluated"] is True
    assert r["triggered"] is True
    assert r["notification"] is not None
    assert r["notification"]["severity"] == "warning"
    col = fake_db.get_collection("schedule_notifications")
    assert len(col._docs) == 1


def test_evaluate_dry_run_does_not_write(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    _seed_failures(hist, "s1", "evaluation", [7, 8, 9, 10])
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3,
    )
    r = svc.evaluate(schedule_id="s1", kind="evaluation", dry_run=True)
    assert r["triggered"] is True
    assert r["notification"] is None
    assert r["dry_run"] is True
    col = fake_db.get_collection("schedule_notifications")
    assert col._docs == []


def test_evaluate_not_triggered_no_notification(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    _seed_failures(hist, "s1", "evaluation", [9])
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=5,
    )
    r = svc.evaluate(schedule_id="s1", kind="evaluation")
    assert r["triggered"] is False
    assert r["notification"] is None


def test_evaluate_suppressed_by_cooldown(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    _seed_failures(hist, "s1", "evaluation", [7, 8, 9, 10])
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=3, cooldown_minutes=60,
    )
    # Pre-populate a very recent notification
    fake_db.get_collection("schedule_notifications").insert_one({
        "notification_id": "n1",
        "policy_id": svc.list_policies()["policies"][0]["policy_id"],
        "schedule_id": "s1", "kind": "evaluation",
        "triggered_at": "2026-04-30T10:50:00Z",
        "severity": "warning", "reasons": ["stale"],
    })
    now = dt.datetime(2026, 4, 30, 11, 0, 0, tzinfo=UTC)
    r = svc.evaluate(schedule_id="s1", kind="evaluation", now=now)
    assert r["triggered"] is True
    assert r["suppressed"] is True
    assert r["suppressed_reason"] == "cooldown_active"
    assert r["notification"] is None


def test_evaluate_policy_by_id(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    _seed_failures(hist, "s1", "evaluation", [8, 9, 10])
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    p = svc.save_policy(
        schedule_id="s1", kind="evaluation",
        consecutive_failures_threshold=2,
    )
    pid = p["policy"]["policy_id"]
    r = svc.evaluate(policy_id=pid)
    assert r["evaluated"] is True
    assert r["triggered"] is True


def test_evaluate_missing_key_fields_raises(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="policy_id"):
        svc.evaluate()  # no policy_id, no schedule_id/kind


def test_evaluate_respects_horizon_hours(fake_db):
    hist = ScheduleHistoryService(db=fake_db)
    # Old failures way outside horizon
    hist.record_execution(
        schedule_id="s1", kind="evaluation",
        trigger_time="2026-04-25T09:00:00Z", status="failure",
    )
    hist.record_execution(
        schedule_id="s1", kind="evaluation",
        trigger_time="2026-04-25T10:00:00Z", status="failure",
    )
    svc = ScheduleNotificationService(db=fake_db, history_service=hist)
    svc.save_policy(
        schedule_id="s1", kind="evaluation",
        failure_rate_threshold=0.5, horizon_hours=6,
    )
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=UTC)
    r = svc.evaluate(schedule_id="s1", kind="evaluation", now=now)
    assert r["triggered"] is False  # old failures outside window


# ---------------------------------------------------------------------------
# list_notifications
# ---------------------------------------------------------------------------

def test_list_notifications_filters_and_sorts(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    col.insert_one({
        "notification_id": "n1", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_0930,
        "severity": "warning", "reasons": [],
    })
    col.insert_one({
        "notification_id": "n2", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_1030,
        "severity": "critical", "reasons": [],
    })
    r = svc.list_notifications(schedule_id="s1")
    assert r["count"] == 2
    assert r["notifications"][0]["notification_id"] == "n2"


def test_list_notifications_filters_by_severity(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    col.insert_one({
        "notification_id": "n1", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_0930,
        "severity": "warning", "reasons": [],
    })
    col.insert_one({
        "notification_id": "n2", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_1030,
        "severity": "critical", "reasons": [],
    })
    r = svc.list_notifications(severity="critical")
    assert r["count"] == 1
    assert r["notifications"][0]["severity"] == "critical"


def test_list_notifications_invalid_severity_rejected(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="severity"):
        svc.list_notifications(severity="oops")


def test_list_notifications_invalid_kind_rejected(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    with pytest.raises(ValueError, match="kind"):
        svc.list_notifications(kind="oops")


def test_list_notifications_limit_capped(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    for i in range(5):
        col.insert_one({
            "notification_id": f"n{i}", "policy_id": "p1",
            "schedule_id": "s1", "kind": "evaluation",
            "triggered_at": f"2026-04-30T0{i}:00:00Z",
            "severity": "warning", "reasons": [],
        })
    r = svc.list_notifications(limit=3)
    assert r["count"] == 3


def test_list_notifications_zero_limit_flips_to_default(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    for i in range(3):
        col.insert_one({
            "notification_id": f"n{i}", "policy_id": "p1",
            "schedule_id": "s1", "kind": "evaluation",
            "triggered_at": f"2026-04-30T0{i}:00:00Z",
            "severity": "warning", "reasons": [],
        })
    r = svc.list_notifications(limit=0)
    assert r["count"] == 3  # no entries dropped despite limit=0


def test_list_notifications_since_filter(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    col.insert_one({
        "notification_id": "n1", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_0930,
        "severity": "warning", "reasons": [],
    })
    col.insert_one({
        "notification_id": "n2", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": "2026-04-30T11:00:00Z",
        "severity": "warning", "reasons": [],
    })
    r = svc.list_notifications(since=_TS_1030)
    assert r["count"] == 1
    assert r["notifications"][0]["notification_id"] == "n2"


def test_list_notifications_stringifies_id(fake_db):
    svc = ScheduleNotificationService(db=fake_db)
    col = fake_db.get_collection("schedule_notifications")
    col.insert_one({
        "notification_id": "n1", "policy_id": "p1", "schedule_id": "s1",
        "kind": "evaluation", "triggered_at": _TS_0930,
        "severity": "warning", "reasons": [],
    })
    r = svc.list_notifications(schedule_id="s1")
    assert isinstance(r["notifications"][0]["_id"], str)


# ---------------------------------------------------------------------------
# Constants sanity
# ---------------------------------------------------------------------------

def test_valid_severities_tuple():
    assert VALID_SEVERITIES == ("info", "warning", "critical")
