"""Tests for services.review_notification_service (ADR-011 deferred phase)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.review_notification_service import (
    ReviewNotificationService,
    VALID_EVENT_TYPES,
    default_build_change_events,
    default_build_overdue_event,
    default_summarize_notification_events,
)


NOW = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
_TS_COMPLETED = "2026-04-30T12:00:00Z"


def _make_assignment(**overrides):
    base = {
        "assignment_id": "asg-1",
        "question_set_id": "qs-1",
        "assignee": "alice",
        "assigner": "carol",
        "priority": "normal",
        "status": "pending",
        "scope": "question_set",
        "topic_name": None,
        "qa_ids": None,
        "due_date": None,
        "notes": None,
        "original_assignee": "alice",
        "created_at": "2026-04-30T11:00:00Z",
        "updated_at": "2026-04-30T11:00:00Z",
        "completed_at": None,
        "status_history": [],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# default_build_change_events
# ---------------------------------------------------------------------------

class TestBuildChangeEvents:
    def test_after_missing(self):
        out = default_build_change_events(None, None, now=NOW)
        assert out["events"] == []
        assert out["skipped_reason"] == "after_missing"

    def test_after_not_dict(self):
        out = default_build_change_events(None, "not-a-doc", now=NOW)
        assert out["skipped_reason"] == "after_missing"

    def test_assignment_id_missing(self):
        out = default_build_change_events(
            None, {"status": "pending", "assignee": "alice"}, now=NOW
        )
        assert out["events"] == []
        assert out["skipped_reason"] == "assignment_id_missing"

    def test_creation_emits_assigned(self):
        after = _make_assignment()
        out = default_build_change_events(None, after, now=NOW)
        assert out["skipped_reason"] is None
        assert len(out["events"]) == 1
        ev = out["events"][0]
        assert ev["event_type"] == "assigned"
        assert ev["recipient"] == "alice"
        assert ev["from_status"] is None
        assert ev["to_status"] == "pending"
        assert ev["delivered"] is False
        assert ev["priority"] == "normal"

    def test_creation_with_channels(self):
        after = _make_assignment()
        out = default_build_change_events(
            None, after, now=NOW, channels=["slack", "email", "  "]
        )
        assert out["events"][0]["channels"] == ["slack", "email"]

    def test_creation_channels_dedupe_and_lowercase(self):
        after = _make_assignment()
        out = default_build_change_events(
            None, after, now=NOW, channels=["Slack", "SLACK", "email"]
        )
        assert out["events"][0]["channels"] == ["slack", "email"]

    def test_creation_with_no_assignee_emits_no_event(self):
        after = _make_assignment(assignee="")
        out = default_build_change_events(None, after, now=NOW)
        assert out["events"] == []
        assert out["skipped_reason"] == "no_recipient"

    def test_status_transition_to_completed_emits_to_assigner(self):
        before = _make_assignment(status="in_review")
        after = _make_assignment(
            status="completed", completed_at=_TS_COMPLETED
        )
        out = default_build_change_events(before, after, now=NOW)
        assert len(out["events"]) == 1
        ev = out["events"][0]
        assert ev["event_type"] == "completed"
        assert ev["recipient"] == "carol"  # the assigner
        assert ev["from_status"] == "in_review"
        assert ev["to_status"] == "completed"

    def test_completed_falls_back_to_original_assignee_without_assigner(self):
        before = _make_assignment(assigner=None, status="in_review")
        after = _make_assignment(
            assigner=None,
            status="completed",
            original_assignee="alice",
            completed_at=_TS_COMPLETED,
        )
        out = default_build_change_events(before, after, now=NOW)
        assert out["events"][0]["recipient"] == "alice"

    def test_transition_to_canceled_emits_event(self):
        before = _make_assignment(status="pending")
        after = _make_assignment(status="canceled")
        out = default_build_change_events(before, after, now=NOW)
        assert len(out["events"]) == 1
        assert out["events"][0]["event_type"] == "canceled"
        assert out["events"][0]["recipient"] == "carol"

    def test_reassignment_emits_reassigned(self):
        before = _make_assignment(assignee="alice", status="pending")
        after = _make_assignment(assignee="bob", status="pending")
        out = default_build_change_events(before, after, now=NOW)
        assert len(out["events"]) == 1
        ev = out["events"][0]
        assert ev["event_type"] == "reassigned"
        assert ev["recipient"] == "bob"
        assert ev["metadata"]["previous_assignee"] == "alice"

    def test_reassignment_and_status_change_fire_together(self):
        before = _make_assignment(assignee="alice", status="in_review")
        after = _make_assignment(
            assignee="bob",
            status="completed",
            completed_at=_TS_COMPLETED,
        )
        out = default_build_change_events(before, after, now=NOW)
        types = [ev["event_type"] for ev in out["events"]]
        assert "reassigned" in types
        assert "completed" in types

    def test_no_change_returns_no_change(self):
        before = _make_assignment(status="pending")
        after = _make_assignment(status="pending")
        out = default_build_change_events(before, after, now=NOW)
        assert out["events"] == []
        assert out["skipped_reason"] == "no_change"

    def test_transition_to_in_review_not_notified(self):
        # Per spec: only completed/canceled are status events; in_review
        # is a progress update that doesn't generate a notification.
        before = _make_assignment(status="pending")
        after = _make_assignment(status="in_review")
        out = default_build_change_events(before, after, now=NOW)
        assert out["events"] == []
        assert out["skipped_reason"] == "no_change"

    def test_same_assignee_no_reassigned(self):
        before = _make_assignment(assignee="alice", status="pending")
        after = _make_assignment(assignee="alice", status="pending")
        out = default_build_change_events(before, after, now=NOW)
        assert out["events"] == []


# ---------------------------------------------------------------------------
# default_build_overdue_event
# ---------------------------------------------------------------------------

class TestBuildOverdueEvent:
    def test_missing_doc(self):
        out = default_build_overdue_event(None, now=NOW)
        assert out["event"] is None
        assert out["skipped_reason"] == "doc_missing"

    def test_terminal_status_skipped(self):
        doc = _make_assignment(
            status="completed",
            due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "not_non_terminal"

    def test_canceled_skipped(self):
        doc = _make_assignment(
            status="canceled",
            due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "not_non_terminal"

    def test_no_due_date(self):
        doc = _make_assignment(status="pending", due_date=None)
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "no_due_date"

    def test_not_yet_overdue(self):
        doc = _make_assignment(
            status="pending",
            due_date=(NOW + dt.timedelta(hours=5)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "not_overdue"

    def test_overdue_emits_event(self):
        doc = _make_assignment(
            status="in_review",
            due_date=(NOW - dt.timedelta(hours=3)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] is None
        ev = out["event"]
        assert ev["event_type"] == "overdue"
        assert ev["recipient"] == "alice"
        assert ev["metadata"]["overdue_hours"] > 2.9

    def test_cooldown_suppresses(self):
        doc = _make_assignment(
            status="pending",
            due_date=(NOW - dt.timedelta(hours=10)).isoformat(),
        )
        last = (NOW - dt.timedelta(hours=2)).isoformat()
        out = default_build_overdue_event(
            doc, now=NOW, cooldown_hours=6, last_overdue_event_at=last
        )
        assert out["skipped_reason"] == "cooldown_active"

    def test_cooldown_past_emits(self):
        doc = _make_assignment(
            status="pending",
            due_date=(NOW - dt.timedelta(hours=24)).isoformat(),
        )
        last = (NOW - dt.timedelta(hours=10)).isoformat()
        out = default_build_overdue_event(
            doc, now=NOW, cooldown_hours=6, last_overdue_event_at=last
        )
        assert out["event"] is not None

    def test_zero_cooldown_always_emits(self):
        doc = _make_assignment(
            status="pending",
            due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
        )
        last = (NOW - dt.timedelta(minutes=1)).isoformat()
        out = default_build_overdue_event(
            doc, now=NOW, cooldown_hours=0, last_overdue_event_at=last
        )
        assert out["event"] is not None

    def test_blank_assignment_id(self):
        doc = _make_assignment(
            assignment_id="  ",
            status="pending",
            due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "assignment_id_missing"

    def test_no_recipient(self):
        doc = _make_assignment(
            assignee="",
            status="pending",
            due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
        )
        out = default_build_overdue_event(doc, now=NOW)
        assert out["skipped_reason"] == "no_recipient"


# ---------------------------------------------------------------------------
# default_summarize_notification_events
# ---------------------------------------------------------------------------

class TestSummarizeEvents:
    def test_empty(self):
        out = default_summarize_notification_events([])
        assert out == {
            "total": 0,
            "considered_count": 0,
            "by_event_type": {},
            "by_recipient": {},
            "by_priority": {},
            "delivered_count": 0,
            "pending_count": 0,
        }

    def test_counts(self):
        events = [
            {"event_type": "assigned", "recipient": "alice", "priority": "high", "delivered": True},
            {"event_type": "completed", "recipient": "carol", "priority": "normal", "delivered": False},
            {"event_type": "overdue", "recipient": "alice", "priority": "urgent", "delivered": False},
            {"event_type": "completed", "recipient": "carol", "priority": "normal", "delivered": True},
        ]
        out = default_summarize_notification_events(events)
        assert out["total"] == 4
        assert out["considered_count"] == 4
        assert out["by_event_type"] == {"assigned": 1, "completed": 2, "overdue": 1}
        assert out["by_recipient"] == {"alice": 2, "carol": 2}
        assert out["by_priority"] == {"high": 1, "normal": 2, "urgent": 1}
        assert out["delivered_count"] == 2
        assert out["pending_count"] == 2

    def test_malformed_skipped(self):
        events = [
            None,
            "x",
            {"event_type": "not-valid"},
            {"event_type": "completed"},
        ]
        out = default_summarize_notification_events(events)
        assert out["total"] == 4
        assert out["considered_count"] == 1

    def test_anonymous_recipient_bucket(self):
        events = [{"event_type": "completed"}]
        out = default_summarize_notification_events(events)
        assert out["by_recipient"] == {"(anonymous)": 1}


# ---------------------------------------------------------------------------
# ReviewNotificationService
# ---------------------------------------------------------------------------

class TestServiceOnAssignmentChange:
    def test_records_creation(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        after = _make_assignment()
        out = svc.on_assignment_change(before=None, after=after, now=NOW)
        assert len(out["recorded"]) == 1
        listing = svc.list_events()
        assert listing["count"] == 1
        assert listing["events"][0]["event_type"] == "assigned"

    def test_records_completion(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        before = _make_assignment(status="in_review")
        after = _make_assignment(
            status="completed", completed_at=_TS_COMPLETED
        )
        out = svc.on_assignment_change(before=before, after=after, now=NOW)
        assert len(out["recorded"]) == 1
        assert out["events"][0]["event_type"] == "completed"

    def test_records_multiple_events_at_once(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        before = _make_assignment(assignee="alice", status="in_review")
        after = _make_assignment(
            assignee="bob",
            status="completed",
            completed_at=_TS_COMPLETED,
        )
        out = svc.on_assignment_change(before=before, after=after, now=NOW)
        assert len(out["recorded"]) == 2
        types = [e["event_type"] for e in out["events"]]
        assert "reassigned" in types
        assert "completed" in types

    def test_no_change_is_noop(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        before = _make_assignment()
        after = _make_assignment()
        out = svc.on_assignment_change(before=before, after=after, now=NOW)
        assert out["recorded"] == []
        assert out["skipped_reason"] == "no_change"

    def test_after_missing_returns_skip(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        out = svc.on_assignment_change(before=None, after=None, now=NOW)
        assert out["skipped_reason"] == "after_missing"

    def test_passes_channels_through(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        after = _make_assignment()
        out = svc.on_assignment_change(
            before=None, after=after, channels=["slack", "email"], now=NOW
        )
        assert out["events"][0]["channels"] == ["slack", "email"]


class TestRecordCustomEvent:
    def test_happy_path(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        out = svc.record_custom_event(
            assignment_id="asg-1",
            event_type="overdue",
            recipient="alice",
            message="reminder",
            priority="high",
            channels=["slack"],
            now=NOW,
        )
        assert out["recorded"] is True
        assert out["event"]["event_type"] == "overdue"
        assert out["event"]["priority"] == "high"

    def test_blank_assignment_id_raises(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        with pytest.raises(ValueError):
            svc.record_custom_event(
                assignment_id="",
                event_type="overdue",
                recipient="alice",
            )

    def test_invalid_event_type_raises(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        with pytest.raises(ValueError):
            svc.record_custom_event(
                assignment_id="asg-1",
                event_type="bogus",
                recipient="alice",
            )

    def test_blank_recipient_raises(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        with pytest.raises(ValueError):
            svc.record_custom_event(
                assignment_id="asg-1",
                event_type="overdue",
                recipient="",
            )


class TestCheckOverdue:
    def _seed_assignments(self, fake_db, docs):
        col = fake_db.get_collection("review_assignments")
        for d in docs:
            col.insert_one(dict(d))

    def test_no_assignments(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        out = svc.check_overdue(now=NOW)
        assert out["checked"] == 0
        assert out["recorded_count"] == 0

    def test_records_only_overdue_non_terminal(self, fake_db):
        self._seed_assignments(fake_db, [
            _make_assignment(
                assignment_id="a1",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=4)).isoformat(),
            ),
            _make_assignment(
                assignment_id="a2",
                status="pending",
                due_date=(NOW + dt.timedelta(hours=4)).isoformat(),
            ),
            _make_assignment(
                assignment_id="a3",
                status="completed",
                due_date=(NOW - dt.timedelta(hours=4)).isoformat(),
            ),
            _make_assignment(
                assignment_id="a4",
                status="in_review",
                due_date=None,
            ),
        ])
        svc = ReviewNotificationService(db=fake_db)
        out = svc.check_overdue(now=NOW)
        # completed is filtered by the query {status: pending|in_review},
        # so it doesn't count toward "checked".
        assert out["checked"] == 3
        assert out["recorded_count"] == 1
        assert out["events"][0]["assignment_id"] == "a1"

    def test_cooldown_respected_across_sweeps(self, fake_db):
        self._seed_assignments(fake_db, [
            _make_assignment(
                assignment_id="a1",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=10)).isoformat(),
            ),
        ])
        svc = ReviewNotificationService(db=fake_db)
        svc.check_overdue(now=NOW, cooldown_hours=24)
        # Second sweep right after — should be suppressed by cooldown
        out2 = svc.check_overdue(
            now=NOW + dt.timedelta(hours=1), cooldown_hours=24
        )
        assert out2["recorded_count"] == 0
        assert out2["skipped_by_reason"].get("cooldown_active") == 1

    def test_cooldown_elapsed_re_emits(self, fake_db):
        self._seed_assignments(fake_db, [
            _make_assignment(
                assignment_id="a1",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=50)).isoformat(),
            ),
        ])
        svc = ReviewNotificationService(db=fake_db)
        svc.check_overdue(now=NOW, cooldown_hours=24)
        out2 = svc.check_overdue(
            now=NOW + dt.timedelta(hours=25), cooldown_hours=24
        )
        assert out2["recorded_count"] == 1

    def test_filter_by_assignee(self, fake_db):
        self._seed_assignments(fake_db, [
            _make_assignment(
                assignment_id="a1",
                assignee="alice",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
            ),
            _make_assignment(
                assignment_id="a2",
                assignee="bob",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
            ),
        ])
        svc = ReviewNotificationService(db=fake_db)
        out = svc.check_overdue(now=NOW, assignee="alice")
        assert out["checked"] == 1
        assert out["recorded_count"] == 1

    def test_filter_by_question_set(self, fake_db):
        self._seed_assignments(fake_db, [
            _make_assignment(
                assignment_id="a1",
                question_set_id="qs-A",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
            ),
            _make_assignment(
                assignment_id="a2",
                question_set_id="qs-B",
                status="pending",
                due_date=(NOW - dt.timedelta(hours=5)).isoformat(),
            ),
        ])
        svc = ReviewNotificationService(db=fake_db)
        out = svc.check_overdue(now=NOW, question_set_id="qs-B")
        assert out["checked"] == 1
        assert out["recorded_count"] == 1


class TestMarkDelivered:
    def test_happy_path(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        after = _make_assignment()
        svc.on_assignment_change(before=None, after=after, now=NOW)
        event_id = svc.list_events()["events"][0]["event_id"]
        out = svc.mark_delivered(event_id=event_id, now=NOW + dt.timedelta(seconds=10))
        assert out["applied"] is True
        assert out["event"]["delivered"] is True
        assert out["event"]["delivered_at"] is not None

    def test_missing_event_id(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        with pytest.raises(ValueError):
            svc.mark_delivered(event_id="  ")

    def test_event_not_found(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        out = svc.mark_delivered(event_id="does-not-exist")
        assert out["applied"] is False
        assert out["skipped_reason"] == "event_not_found"

    def test_already_delivered_is_noop(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        svc.on_assignment_change(
            before=None, after=_make_assignment(), now=NOW
        )
        event_id = svc.list_events()["events"][0]["event_id"]
        svc.mark_delivered(event_id=event_id, now=NOW)
        out = svc.mark_delivered(event_id=event_id, now=NOW + dt.timedelta(minutes=1))
        assert out["applied"] is False
        assert out["skipped_reason"] == "already_delivered"


class TestListEvents:
    def _seed(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        svc.on_assignment_change(
            before=None,
            after=_make_assignment(assignment_id="a1", assignee="alice"),
            now=NOW,
        )
        svc.on_assignment_change(
            before=_make_assignment(assignment_id="a1", status="in_review"),
            after=_make_assignment(
                assignment_id="a1",
                status="completed",
                completed_at="2026-04-30T12:30:00Z",
            ),
            now=NOW + dt.timedelta(minutes=30),
        )
        svc.on_assignment_change(
            before=None,
            after=_make_assignment(assignment_id="a2", assignee="bob"),
            now=NOW + dt.timedelta(hours=1),
        )
        return svc

    def test_filter_by_assignment(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events(assignment_id="a1")
        assert out["count"] == 2
        assert all(e["assignment_id"] == "a1" for e in out["events"])

    def test_filter_by_recipient(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events(recipient="alice")
        assert out["count"] == 1

    def test_filter_by_event_type(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events(event_type="completed")
        assert out["count"] == 1

    def test_invalid_event_type_raises(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        with pytest.raises(ValueError):
            svc.list_events(event_type="bogus")

    def test_filter_by_delivered_true(self, fake_db):
        svc = self._seed(fake_db)
        all_events = svc.list_events()["events"]
        svc.mark_delivered(event_id=all_events[0]["event_id"], now=NOW)
        out = svc.list_events(delivered=True)
        assert out["count"] == 1

    def test_filter_by_delivered_false(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events(delivered=False)
        assert out["count"] == 3

    def test_since_filter(self, fake_db):
        svc = self._seed(fake_db)
        cutoff = (NOW + dt.timedelta(minutes=45)).isoformat()
        out = svc.list_events(since=cutoff)
        assert out["count"] == 1

    def test_limit_clamps(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events(limit=9999)
        assert out["query"]["limit"] == 1000
        out = svc.list_events(limit=-1)
        assert out["query"]["limit"] == 100
        out = svc.list_events(limit="nope")  # type: ignore[arg-type]
        assert out["query"]["limit"] == 100

    def test_sort_desc(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_events()
        timestamps = [e["timestamp"] for e in out["events"]]
        assert timestamps == sorted(timestamps, reverse=True)


class TestSummarize:
    def test_empty(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        out = svc.summarize()
        assert out["total"] == 0

    def test_end_to_end(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        svc.on_assignment_change(
            before=None,
            after=_make_assignment(assignment_id="a1"),
            now=NOW,
        )
        svc.on_assignment_change(
            before=_make_assignment(assignment_id="a1", status="in_review"),
            after=_make_assignment(
                assignment_id="a1",
                status="completed",
                completed_at="2026-04-30T12:30:00Z",
            ),
            now=NOW + dt.timedelta(minutes=30),
        )
        out = svc.summarize()
        assert out["total"] == 2
        assert out["by_event_type"] == {"assigned": 1, "completed": 1}

    def test_filter_by_assignment(self, fake_db):
        svc = ReviewNotificationService(db=fake_db)
        svc.on_assignment_change(
            before=None,
            after=_make_assignment(assignment_id="a1"),
            now=NOW,
        )
        svc.on_assignment_change(
            before=None,
            after=_make_assignment(assignment_id="a2", assignee="bob"),
            now=NOW,
        )
        out = svc.summarize(assignment_id="a1")
        assert out["total"] == 1


def test_valid_event_types_constant():
    assert VALID_EVENT_TYPES == (
        "assigned",
        "reassigned",
        "completed",
        "canceled",
        "overdue",
    )
