"""Unit tests for services.schedule_rate_limit_service (ADR-014 iter 70)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.schedule_rate_limit_service import (
    ScheduleRateLimitService,
    VALID_COUNT_STATUSES,
    VALID_KINDS,
    VALID_SEVERITIES,
    default_decide_rate_limit,
    default_summarize_rate_decisions,
)


def _iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _hist(trigger_time: dt.datetime, *, kind="evaluation", sid="s1", status="success") -> dict:
    return {
        "kind": kind,
        "schedule_id": sid,
        "trigger_time": _iso(trigger_time),
        "status": status,
        "recorded_at": _iso(trigger_time),
    }


NOW = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_valid_kinds(self):
        assert VALID_KINDS == ("evaluation", "suite")

    def test_valid_statuses(self):
        assert set(VALID_COUNT_STATUSES) == {
            "success", "failure", "running", "skipped", "timeout"
        }

    def test_valid_severities(self):
        assert VALID_SEVERITIES == ("info", "warning", "critical")


# ---------------------------------------------------------------------------
# Pure decision function
# ---------------------------------------------------------------------------

class TestDecideRateLimit:
    def test_no_history_allows(self):
        out = default_decide_rate_limit(
            now=NOW, history_records=[], window_seconds=60, max_executions=3
        )
        assert out["allowed"] is True
        assert out["action"] == "allow"
        assert out["count"] == 0
        assert out["remaining"] == 3
        assert out["retry_after_seconds"] is None

    def test_under_limit_allows(self):
        records = [_hist(NOW - dt.timedelta(seconds=30))]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=3
        )
        assert out["allowed"] is True
        assert out["count"] == 1
        assert out["remaining"] == 2

    def test_at_limit_denies(self):
        records = [
            _hist(NOW - dt.timedelta(seconds=10)),
            _hist(NOW - dt.timedelta(seconds=20)),
            _hist(NOW - dt.timedelta(seconds=30)),
        ]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=3
        )
        assert out["allowed"] is False
        assert out["action"] == "deny"
        assert out["count"] == 3
        assert out["remaining"] == 0
        # oldest was 30s ago, so retry_after = 60 - 30 = 30s
        assert out["retry_after_seconds"] == 30.0

    def test_over_limit_denies(self):
        records = [_hist(NOW - dt.timedelta(seconds=i)) for i in (5, 10, 15, 20, 25)]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=2
        )
        assert out["allowed"] is False
        assert out["count"] == 5

    def test_events_outside_window_ignored(self):
        records = [
            _hist(NOW - dt.timedelta(seconds=30)),
            _hist(NOW - dt.timedelta(seconds=120)),  # outside 60s window
            _hist(NOW - dt.timedelta(seconds=45)),
        ]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=10
        )
        assert out["count"] == 2

    def test_future_events_ignored(self):
        records = [
            _hist(NOW + dt.timedelta(seconds=30)),  # future
            _hist(NOW - dt.timedelta(seconds=10)),
        ]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=10
        )
        assert out["count"] == 1

    def test_status_filtering(self):
        records = [
            _hist(NOW - dt.timedelta(seconds=10), status="success"),
            _hist(NOW - dt.timedelta(seconds=15), status="skipped"),
            _hist(NOW - dt.timedelta(seconds=20), status="failure"),
        ]
        out = default_decide_rate_limit(
            now=NOW,
            history_records=records,
            window_seconds=60,
            max_executions=10,
            count_statuses=("success",),
        )
        assert out["count"] == 1

    def test_default_count_statuses(self):
        records = [
            _hist(NOW - dt.timedelta(seconds=10), status="success"),
            _hist(NOW - dt.timedelta(seconds=15), status="failure"),
            _hist(NOW - dt.timedelta(seconds=20), status="running"),
            _hist(NOW - dt.timedelta(seconds=25), status="skipped"),  # excluded by default
            _hist(NOW - dt.timedelta(seconds=30), status="timeout"),  # excluded by default
        ]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=10
        )
        assert out["count"] == 3
        assert set(out["matched_statuses"]) == {"success", "failure", "running"}

    def test_retry_after_is_zero_when_oldest_equals_window_edge(self):
        # oldest counted entry is exactly at window start -> retry ~= 0
        records = [_hist(NOW - dt.timedelta(seconds=60))]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=1
        )
        assert out["allowed"] is False
        assert out["retry_after_seconds"] == 0.0

    def test_invalid_window_skipped(self):
        out = default_decide_rate_limit(
            now=NOW, history_records=[], window_seconds=0, max_executions=3
        )
        assert out["allowed"] is True
        assert out["skipped_reason"] == "invalid_window"

    def test_invalid_limit_skipped(self):
        out = default_decide_rate_limit(
            now=NOW, history_records=[], window_seconds=60, max_executions=0
        )
        assert out["allowed"] is True
        assert out["skipped_reason"] == "invalid_limit"

    def test_malformed_record_ignored(self):
        records = [
            "not a dict",
            {"status": "success"},  # no trigger_time
            {"status": "success", "trigger_time": "garbage"},
            _hist(NOW - dt.timedelta(seconds=10)),
        ]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=10
        )
        assert out["count"] == 1

    def test_retry_rounded_to_millis(self):
        records = [_hist(NOW - dt.timedelta(seconds=30))]
        out = default_decide_rate_limit(
            now=NOW, history_records=records, window_seconds=60, max_executions=1
        )
        # 30.0 seconds remaining until oldest falls out
        assert out["retry_after_seconds"] == 30.0
        assert isinstance(out["retry_after_seconds"], float)

    def test_none_now_uses_utcnow(self):
        out = default_decide_rate_limit(
            now=None, history_records=[], window_seconds=60, max_executions=3
        )
        assert out["now"] is not None  # got filled in


# ---------------------------------------------------------------------------
# Pure summary
# ---------------------------------------------------------------------------

class TestSummarize:
    def test_empty(self):
        s = default_summarize_rate_decisions([])
        assert s["total"] == 0
        assert s["considered_count"] == 0
        assert s["by_kind"] == {}
        assert s["latest_recorded_at"] is None

    def test_counts(self):
        entries = [
            {"schedule_kind": "evaluation", "schedule_id": "a", "severity": "warning", "recorded_at": "2026-04-30T11:00:00Z"},
            {"schedule_kind": "evaluation", "schedule_id": "a", "severity": "critical", "recorded_at": "2026-04-30T12:00:00Z"},
            {"schedule_kind": "suite", "schedule_id": "b", "severity": "warning", "recorded_at": "2026-04-30T10:00:00Z"},
        ]
        s = default_summarize_rate_decisions(entries)
        assert s["total"] == 3
        assert s["considered_count"] == 3
        assert s["by_kind"] == {"evaluation": 2, "suite": 1}
        assert s["by_schedule"] == {"a": 2, "b": 1}
        assert s["by_severity"] == {"warning": 2, "critical": 1}
        assert s["latest_recorded_at"] == "2026-04-30T12:00:00Z"

    def test_malformed_filtered(self):
        entries = ["junk", 123, {"schedule_kind": "evaluation", "schedule_id": "x", "severity": "info", "recorded_at": "2026-04-30T01:00:00Z"}]
        s = default_summarize_rate_decisions(entries)
        assert s["total"] == 3
        assert s["considered_count"] == 1


# ---------------------------------------------------------------------------
# Service: policy CRUD
# ---------------------------------------------------------------------------

class TestUpsertPolicy:
    def test_create_specific(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.upsert_policy(
            schedule_kind="evaluation",
            schedule_id="sched1",
            max_executions=5,
            window_seconds=3600,
            now=NOW,
        )
        assert out["upserted"] is True
        assert out["policy"]["schedule_kind"] == "evaluation"
        assert out["policy"]["schedule_id"] == "sched1"
        assert out["policy"]["max_executions"] == 5
        assert out["policy"]["enabled"] is True

    def test_create_default_for_kind(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.upsert_policy(
            schedule_kind="suite",
            schedule_id=None,
            max_executions=100,
            window_seconds=86400,
            now=NOW,
        )
        assert out["policy"]["schedule_id"] is None

    def test_blank_schedule_id_treated_as_none(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.upsert_policy(
            schedule_kind="evaluation",
            schedule_id="   ",
            max_executions=3,
            window_seconds=60,
            now=NOW,
        )
        assert out["policy"]["schedule_id"] is None

    def test_invalid_kind_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="schedule_kind"):
            svc.upsert_policy(
                schedule_kind="bogus",
                schedule_id="s1",
                max_executions=3,
                window_seconds=60,
            )

    def test_invalid_max_executions_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="max_executions"):
            svc.upsert_policy(
                schedule_kind="evaluation",
                schedule_id="s1",
                max_executions=0,
                window_seconds=60,
            )

    def test_invalid_window_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="window_seconds"):
            svc.upsert_policy(
                schedule_kind="evaluation",
                schedule_id="s1",
                max_executions=3,
                window_seconds=-5,
            )

    def test_invalid_severity_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="severity"):
            svc.upsert_policy(
                schedule_kind="evaluation",
                schedule_id="s1",
                max_executions=3,
                window_seconds=60,
                severity="panic",
            )

    def test_update_existing_policy(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        created = svc.upsert_policy(
            schedule_kind="evaluation",
            schedule_id="s1",
            max_executions=3,
            window_seconds=60,
            now=NOW,
        )
        pid = created["policy_id"]
        updated = svc.upsert_policy(
            policy_id=pid,
            schedule_kind="evaluation",
            schedule_id="s1",
            max_executions=10,
            window_seconds=300,
            severity="critical",
            now=NOW + dt.timedelta(seconds=30),
        )
        assert updated["upserted"] is False
        assert updated["policy"]["max_executions"] == 10
        assert updated["policy"]["window_seconds"] == 300
        assert updated["policy"]["severity"] == "critical"

    def test_update_missing_policy_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="not found"):
            svc.upsert_policy(
                policy_id="missing-id",
                schedule_kind="evaluation",
                schedule_id="s1",
                max_executions=3,
                window_seconds=60,
            )

    def test_count_statuses_normalised(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.upsert_policy(
            schedule_kind="evaluation",
            schedule_id="s1",
            max_executions=3,
            window_seconds=60,
            count_statuses=["SUCCESS", "SUCCESS", "bogus", "failure"],
        )
        assert out["policy"]["count_statuses"] == ["success", "failure"]


class TestListPolicies:
    def test_empty(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        assert svc.list_policies() == []

    def test_list_filters(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=3, window_seconds=60, now=NOW)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s2",
                          max_executions=3, window_seconds=60, now=NOW)
        svc.upsert_policy(schedule_kind="suite", schedule_id="s3",
                          max_executions=3, window_seconds=60, now=NOW)
        evs = svc.list_policies(schedule_kind="evaluation")
        assert len(evs) == 2
        suites = svc.list_policies(schedule_kind="suite")
        assert len(suites) == 1

    def test_filter_by_schedule_id(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=3, window_seconds=60, now=NOW)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s2",
                          max_executions=3, window_seconds=60, now=NOW)
        out = svc.list_policies(schedule_id="s1")
        assert len(out) == 1
        assert out[0]["schedule_id"] == "s1"

    def test_filter_by_enabled(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=3, window_seconds=60, enabled=True, now=NOW)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s2",
                          max_executions=3, window_seconds=60, enabled=False, now=NOW)
        on = svc.list_policies(enabled=True)
        off = svc.list_policies(enabled=False)
        assert len(on) == 1
        assert len(off) == 1


class TestDeletePolicy:
    def test_delete_existing(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        created = svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=3, window_seconds=60, now=NOW,
        )
        pid = created["policy_id"]
        out = svc.delete_policy(policy_id=pid)
        assert out["deleted"] is True
        assert out["skipped_reason"] is None
        assert svc.list_policies() == []

    def test_delete_missing(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.delete_policy(policy_id="does-not-exist")
        assert out["deleted"] is False
        assert out["skipped_reason"] == "not_found"

    def test_delete_blank_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="policy_id"):
            svc.delete_policy(policy_id="")


# ---------------------------------------------------------------------------
# Service: check (resolution + history lookup + deny recording)
# ---------------------------------------------------------------------------

class TestCheck:
    def test_no_policy_allows(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is True
        assert out["match_type"] == "none"
        assert out["policy_id"] is None
        assert out["decision"]["skipped_reason"] == "no_policy"

    def test_specific_policy_matches(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=2, window_seconds=60, now=NOW,
        )
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=10))
        )
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=20))
        )
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is False
        assert out["match_type"] == "specific"
        assert out["recorded_deny"] is True

    def test_default_policy_used_when_no_specific(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id=None,
            max_executions=1, window_seconds=60, now=NOW,
        )
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=10), sid="anything")
        )
        out = svc.check(schedule_kind="evaluation", schedule_id="anything", now=NOW)
        assert out["match_type"] == "default"
        assert out["allowed"] is False

    def test_specific_beats_default(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        # default: very restrictive
        svc.upsert_policy(schedule_kind="evaluation", schedule_id=None,
                          max_executions=1, window_seconds=60, now=NOW)
        # specific: loose
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=100, window_seconds=60, now=NOW)
        for i in range(5):
            fake_db.get_collection("schedule_history").insert_one(
                _hist(NOW - dt.timedelta(seconds=i + 1))
            )
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["match_type"] == "specific"
        assert out["allowed"] is True

    def test_disabled_policy_ignored(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=60, enabled=False, now=NOW)
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=10)))
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is True
        assert out["match_type"] == "none"

    def test_cross_schedule_history_ignored(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=60, now=NOW)
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=5), sid="other")
        )
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is True

    def test_cross_kind_history_ignored(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=60, now=NOW)
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=5), kind="suite", sid="s1")
        )
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is True

    def test_record_deny_false_skips_log(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=60, now=NOW)
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        out = svc.check(schedule_kind="evaluation", schedule_id="s1",
                        now=NOW, record_deny=False)
        assert out["allowed"] is False
        assert out["recorded_deny"] is False
        assert list(fake_db.get_collection("schedule_rate_limit_log").find({})) == []

    def test_check_emits_log_entry(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=1, window_seconds=60, severity="critical", now=NOW,
        )
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        logs = list(fake_db.get_collection("schedule_rate_limit_log").find({}))
        assert len(logs) == 1
        assert logs[0]["severity"] == "critical"
        assert logs[0]["limit"] == 1
        assert logs[0]["count"] == 1

    def test_missing_schedule_id_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="schedule_id"):
            svc.check(schedule_kind="evaluation", schedule_id="")

    def test_invalid_kind_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="schedule_kind"):
            svc.check(schedule_kind="bogus", schedule_id="s1")

    def test_count_statuses_override_policy(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=1, window_seconds=60,
            count_statuses=("success",), now=NOW,
        )
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=5), status="failure")
        )
        # per-policy config ignores failures -> allow
        out = svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        assert out["allowed"] is True
        # override to count failures too -> deny
        out2 = svc.check(
            schedule_kind="evaluation", schedule_id="s1", now=NOW,
            count_statuses=("success", "failure"),
        )
        assert out2["allowed"] is False


# ---------------------------------------------------------------------------
# Service: bulk_check
# ---------------------------------------------------------------------------

class TestBulkCheck:
    def test_empty(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.bulk_check(schedules=[])
        assert out["checked"] == 0
        assert out["allowed_count"] == 0
        assert out["denied_count"] == 0

    def test_mixed_outcomes(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=60, now=NOW)
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        out = svc.bulk_check(
            schedules=[
                {"schedule_kind": "evaluation", "schedule_id": "s1"},
                {"schedule_kind": "evaluation", "schedule_id": "s2"},  # no history, allowed
            ],
            now=NOW,
        )
        assert out["checked"] == 2
        assert out["denied_count"] == 1
        assert out["allowed_count"] == 1

    def test_invalid_input_returns_allow(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.bulk_check(
            schedules=[{"schedule_kind": "bogus", "schedule_id": "s1"}],
            now=NOW,
        )
        assert out["checked"] == 1
        assert out["results"][0]["allowed"] is True
        assert "invalid_input" in out["results"][0]["decision"]["skipped_reason"]

    def test_non_dict_items_skipped(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.bulk_check(schedules=["junk", None, 123])
        assert out["checked"] == 0


# ---------------------------------------------------------------------------
# Service: list_deny_log + summarize
# ---------------------------------------------------------------------------

class TestDenyLog:
    def _seed_deny(self, fake_db, svc, count=3):
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=3600, now=NOW)
        for i in range(count):
            fake_db.get_collection("schedule_history").insert_one(
                _hist(NOW - dt.timedelta(seconds=i + 1))
            )
            svc.check(
                schedule_kind="evaluation", schedule_id="s1",
                now=NOW + dt.timedelta(seconds=i),
            )

    def test_empty_log(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        assert svc.list_deny_log() == []

    def test_sort_desc_and_limit(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        self._seed_deny(fake_db, svc, count=5)
        out = svc.list_deny_log(limit=3)
        assert len(out) == 3
        # sorted desc by recorded_at
        for earlier, later in zip(out[1:], out[:-1]):
            assert earlier["recorded_at"] <= later["recorded_at"]

    def test_filter_by_kind(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        self._seed_deny(fake_db, svc, count=2)
        out = svc.list_deny_log(schedule_kind="evaluation")
        assert len(out) == 2
        out_suite = svc.list_deny_log(schedule_kind="suite")
        assert out_suite == []

    def test_filter_by_schedule_id(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        self._seed_deny(fake_db, svc, count=2)
        out = svc.list_deny_log(schedule_id="s1")
        assert len(out) == 2
        out_none = svc.list_deny_log(schedule_id="other")
        assert out_none == []

    def test_filter_by_severity(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=1, window_seconds=60, severity="critical", now=NOW,
        )
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        out = svc.list_deny_log(severity="critical")
        assert len(out) == 1
        out_info = svc.list_deny_log(severity="info")
        assert out_info == []

    def test_filter_by_since(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(schedule_kind="evaluation", schedule_id="s1",
                          max_executions=1, window_seconds=3600, now=NOW)
        # first deny at NOW
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        # second deny 10 minutes later (cooldown doesn't apply -- this is rate limits, not notifications)
        later = NOW + dt.timedelta(minutes=10)
        fake_db.get_collection("schedule_history").insert_one(
            _hist(later - dt.timedelta(seconds=5))
        )
        svc.check(schedule_kind="evaluation", schedule_id="s1", now=later)
        cutoff = NOW + dt.timedelta(minutes=5)
        out = svc.list_deny_log(since=cutoff)
        assert len(out) == 1

    def test_limit_clamped(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        self._seed_deny(fake_db, svc, count=3)
        assert len(svc.list_deny_log(limit=-5)) == 1  # clamps to 1
        assert len(svc.list_deny_log(limit=9999)) == 3

    def test_invalid_since_raises(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        with pytest.raises(ValueError, match="since"):
            svc.list_deny_log(since="garbage-date-string-!!!")


class TestSummarize:
    def test_empty(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.summarize()
        assert out["total"] == 0
        assert out["filter"]["schedule_kind"] is None

    def test_filter_is_echoed(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        out = svc.summarize(
            schedule_kind="evaluation",
            schedule_id="s1",
            since=NOW - dt.timedelta(hours=1),
        )
        assert out["filter"]["schedule_kind"] == "evaluation"
        assert out["filter"]["schedule_id"] == "s1"
        assert out["filter"]["since"] is not None

    def test_end_to_end_aggregates(self, fake_db):
        svc = ScheduleRateLimitService(db=fake_db)
        svc.upsert_policy(
            schedule_kind="evaluation", schedule_id="s1",
            max_executions=1, window_seconds=3600,
            severity="warning", now=NOW,
        )
        svc.upsert_policy(
            schedule_kind="suite", schedule_id="s2",
            max_executions=1, window_seconds=3600,
            severity="critical", now=NOW,
        )
        # two evaluation denies + one suite deny
        fake_db.get_collection("schedule_history").insert_one(_hist(NOW - dt.timedelta(seconds=5)))
        svc.check(schedule_kind="evaluation", schedule_id="s1", now=NOW)
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW + dt.timedelta(seconds=10) - dt.timedelta(seconds=5))
        )
        svc.check(
            schedule_kind="evaluation", schedule_id="s1",
            now=NOW + dt.timedelta(seconds=10),
        )
        fake_db.get_collection("schedule_history").insert_one(
            _hist(NOW - dt.timedelta(seconds=2), kind="suite", sid="s2")
        )
        svc.check(schedule_kind="suite", schedule_id="s2", now=NOW)
        out = svc.summarize()
        assert out["total"] == 3
        assert out["by_kind"] == {"evaluation": 2, "suite": 1}
        assert out["by_severity"] == {"warning": 2, "critical": 1}
