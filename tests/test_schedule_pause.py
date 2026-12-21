"""Tests for services.schedule_pause_service (ADR-014 deferred phase)."""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from services.schedule_pause_service import (
    SchedulePauseService,
    VALID_ACTIONS,
    VALID_SCHEDULE_KINDS,
    default_decide_pause_action,
    default_summarize_pause_events,
)


# ---------------------------------------------------------------------------
# default_decide_pause_action
# ---------------------------------------------------------------------------

NOW = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
_TZ_UTC_SUFFIX = "+00:00"


class TestDecidePauseAction:
    def test_unknown_action_rejected(self):
        out = default_decide_pause_action(None, "frobnicate", now=NOW)
        assert out["decision"] == "rejected"
        assert out["skipped_reason"] == "unknown_action"
        assert out["audit_entry"] is None
        assert out["apply_fields"] == {}

    def test_non_string_action_rejected(self):
        bad_action: Any = 42
        out = default_decide_pause_action(None, bad_action, now=NOW)
        assert out["decision"] == "rejected"
        assert out["skipped_reason"] == "unknown_action"

    def test_pause_on_missing_doc_applies(self):
        out = default_decide_pause_action(
            None, "pause", actor="alice", reason="maintenance", now=NOW
        )
        assert out["decision"] == "apply"
        assert out["new_paused"] is True
        assert out["audit_entry"]["action"] == "pause"
        assert out["audit_entry"]["actor"] == "alice"
        assert out["audit_entry"]["from_state"] == "active"
        assert out["audit_entry"]["to_state"] == "paused"
        assert out["apply_fields"]["paused"] is True
        assert out["apply_fields"]["paused_by"] == "alice"
        assert out["apply_fields"]["pause_reason"] == "maintenance"
        assert out["apply_fields"]["resumed_at"] is None

    def test_pause_on_already_paused_noop(self):
        doc = {"paused": True, "pause_reason": "old"}
        out = default_decide_pause_action(doc, "pause", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "already_paused"
        assert out["audit_entry"] is None

    def test_pause_on_already_paused_with_new_reason_updates_metadata(self):
        doc = {"paused": True, "pause_reason": "old"}
        out = default_decide_pause_action(
            doc, "pause", reason="new-reason", now=NOW
        )
        assert out["decision"] == "apply"
        assert out["skipped_reason"] == "metadata_updated"
        assert out["audit_entry"] is None
        assert out["apply_fields"]["pause_reason"] == "new-reason"

    def test_pause_on_already_paused_with_new_resume_at_updates_metadata(self):
        doc = {"paused": True, "pause_reason": "old"}
        future = (NOW + dt.timedelta(hours=2)).isoformat()
        out = default_decide_pause_action(
            doc, "pause", resume_at=future, now=NOW
        )
        assert out["decision"] == "apply"
        assert out["skipped_reason"] == "metadata_updated"
        assert out["apply_fields"]["resume_at"].startswith("2026-04-30T14")

    def test_pause_with_invalid_resume_at_rejected(self):
        out = default_decide_pause_action(
            None, "pause", resume_at="not-a-date", now=NOW
        )
        assert out["decision"] == "rejected"
        assert out["skipped_reason"] == "resume_at_invalid"

    def test_pause_with_past_resume_at_rejected(self):
        past = (NOW - dt.timedelta(hours=1)).isoformat()
        out = default_decide_pause_action(
            None, "pause", resume_at=past, now=NOW
        )
        assert out["decision"] == "rejected"
        assert out["skipped_reason"] == "resume_at_in_past"

    def test_pause_with_future_resume_at_applies(self):
        future = NOW + dt.timedelta(hours=3)
        out = default_decide_pause_action(
            None, "pause", resume_at=future, now=NOW
        )
        assert out["decision"] == "apply"
        assert out["apply_fields"]["resume_at"] is not None

    def test_pause_trims_blank_actor_reason(self):
        out = default_decide_pause_action(
            None, "pause", actor="  ", reason="   ", now=NOW
        )
        assert out["decision"] == "apply"
        assert out["apply_fields"]["paused_by"] is None
        assert out["apply_fields"]["pause_reason"] is None

    def test_pause_normalizes_whitespace_in_actor(self):
        out = default_decide_pause_action(None, "pause", actor="  bob  ", now=NOW)
        assert out["apply_fields"]["paused_by"] == "bob"

    def test_resume_on_paused_applies(self):
        doc = {"paused": True, "pause_reason": "old"}
        out = default_decide_pause_action(
            doc, "resume", actor="bob", reason="ok now", now=NOW
        )
        assert out["decision"] == "apply"
        assert out["new_paused"] is False
        assert out["audit_entry"]["action"] == "resume"
        assert out["audit_entry"]["from_state"] == "paused"
        assert out["audit_entry"]["to_state"] == "active"
        assert out["apply_fields"]["paused"] is False
        assert out["apply_fields"]["resumed_by"] == "bob"
        assert out["apply_fields"]["resume_at"] is None

    def test_resume_on_active_noop(self):
        out = default_decide_pause_action(None, "resume", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "already_active"

    def test_resume_on_doc_with_paused_false_noop(self):
        doc = {"paused": False}
        out = default_decide_pause_action(doc, "resume", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "already_active"

    def test_auto_resume_on_active_noop(self):
        out = default_decide_pause_action(None, "auto_resume_if_due", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "not_paused"

    def test_auto_resume_no_resume_at_noop(self):
        doc = {"paused": True}
        out = default_decide_pause_action(doc, "auto_resume_if_due", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "no_resume_at"

    def test_auto_resume_not_due_noop(self):
        future = (NOW + dt.timedelta(hours=1)).isoformat().replace(_TZ_UTC_SUFFIX, "Z")
        doc = {"paused": True, "resume_at": future}
        out = default_decide_pause_action(doc, "auto_resume_if_due", now=NOW)
        assert out["decision"] == "noop"
        assert out["skipped_reason"] == "not_due"

    def test_auto_resume_due_applies(self):
        past = (NOW - dt.timedelta(minutes=1)).isoformat().replace(_TZ_UTC_SUFFIX, "Z")
        doc = {"paused": True, "resume_at": past}
        out = default_decide_pause_action(doc, "auto_resume_if_due", now=NOW)
        assert out["decision"] == "apply"
        assert out["new_paused"] is False
        assert out["audit_entry"]["action"] == "auto_resume"
        assert out["audit_entry"]["actor"] is None
        assert out["apply_fields"]["paused"] is False
        assert out["apply_fields"]["resume_at"] is None

    def test_auto_resume_exactly_at_deadline_applies(self):
        at = NOW.isoformat().replace(_TZ_UTC_SUFFIX, "Z")
        doc = {"paused": True, "resume_at": at}
        out = default_decide_pause_action(doc, "auto_resume_if_due", now=NOW)
        assert out["decision"] == "apply"

    def test_naive_now_coerced_to_utc(self):
        naive = dt.datetime(2026, 4, 30, 12, 0, 0)
        out = default_decide_pause_action(None, "pause", now=naive)
        assert out["decision"] == "apply"

    def test_empty_string_resume_at_treated_as_none(self):
        out = default_decide_pause_action(
            None, "pause", resume_at="   ", now=NOW
        )
        assert out["decision"] == "apply"
        assert out["apply_fields"]["resume_at"] is None

    def test_action_case_insensitive(self):
        out = default_decide_pause_action(None, "PAUSE", now=NOW)
        assert out["decision"] == "apply"

    def test_action_with_whitespace(self):
        out = default_decide_pause_action(None, "  resume  ", now=NOW)
        # active → resume is noop
        assert out["decision"] == "noop"


# ---------------------------------------------------------------------------
# default_summarize_pause_events
# ---------------------------------------------------------------------------

class TestSummarizePauseEvents:
    def test_empty_list(self):
        out = default_summarize_pause_events([])
        assert out == {
            "total": 0,
            "paused_count": 0,
            "active_count": 0,
            "by_kind": {},
            "by_actor": {},
            "auto_resume_pending": 0,
            "pause_event_total": 0,
            "resume_event_total": 0,
        }

    def test_none_input(self):
        bad_events: Any = None
        out = default_summarize_pause_events(bad_events)
        assert out["total"] == 0

    def test_counts_paused_vs_active(self):
        docs = [
            {"paused": True, "schedule_kind": "evaluation"},
            {"paused": False, "schedule_kind": "evaluation"},
            {"paused": True, "schedule_kind": "suite"},
        ]
        out = default_summarize_pause_events(docs)
        assert out["total"] == 3
        assert out["paused_count"] == 2
        assert out["active_count"] == 1
        assert out["by_kind"] == {"evaluation": 2, "suite": 1}

    def test_by_actor_only_counts_currently_paused(self):
        docs = [
            {"paused": True, "paused_by": "alice"},
            {"paused": True, "paused_by": "bob"},
            {"paused": False, "paused_by": "alice"},
        ]
        out = default_summarize_pause_events(docs)
        assert out["by_actor"] == {"alice": 1, "bob": 1}

    def test_anonymous_actor_key(self):
        docs = [{"paused": True}]
        out = default_summarize_pause_events(docs)
        assert out["by_actor"] == {"(anonymous)": 1}

    def test_unknown_kind_key(self):
        docs = [{"paused": True}]
        out = default_summarize_pause_events(docs)
        assert out["by_kind"] == {"unknown": 1}

    def test_auto_resume_pending(self):
        docs = [
            {"paused": True, "resume_at": "2026-05-01T00:00:00Z"},
            {"paused": True},
            {"paused": False, "resume_at": "2026-05-01T00:00:00Z"},
        ]
        out = default_summarize_pause_events(docs)
        assert out["auto_resume_pending"] == 1

    def test_pause_resume_event_tallies(self):
        docs = [
            {
                "paused": False,
                "history": [
                    {"action": "pause"},
                    {"action": "resume"},
                    {"action": "pause"},
                    {"action": "auto_resume"},
                ],
            }
        ]
        out = default_summarize_pause_events(docs)
        assert out["pause_event_total"] == 2
        assert out["resume_event_total"] == 2

    def test_malformed_entries_skipped(self):
        docs = [
            None,
            "not-a-dict",
            42,
            {"paused": True, "history": [None, "x", {"action": "pause"}]},
        ]
        out = default_summarize_pause_events(docs)
        assert out["total"] == 1
        assert out["pause_event_total"] == 1


# ---------------------------------------------------------------------------
# SchedulePauseService — single-schedule ops
# ---------------------------------------------------------------------------

class TestPauseResume:
    def test_pause_schedule_creates_entry(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            actor="alice",
            reason="maintenance",
            now=NOW,
        )
        assert out["applied"] is True
        assert out["decision"] == "apply"
        state = out["state"]
        assert state["paused"] is True
        assert state["schedule_kind"] == "evaluation"
        assert state["schedule_id"] == "eval-1"
        assert state["paused_by"] == "alice"
        assert state["pause_reason"] == "maintenance"
        assert "pause_id" in state
        assert len(state["history"]) == 1
        assert state["history"][0]["action"] == "pause"

    def test_pause_already_paused_is_noop(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation", schedule_id="eval-1", now=NOW
        )
        out = svc.pause_schedule(
            schedule_kind="evaluation", schedule_id="eval-1", now=NOW
        )
        assert out["applied"] is False
        assert out["skipped_reason"] == "already_paused"
        # history should not grow
        state = svc.get_pause_state(
            schedule_kind="evaluation", schedule_id="eval-1"
        )["state"]
        assert len(state["history"]) == 1

    def test_pause_metadata_update_keeps_single_history_entry(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            reason="first",
            now=NOW,
        )
        out = svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            reason="updated",
            now=NOW + dt.timedelta(minutes=1),
        )
        assert out["applied"] is True
        assert out["skipped_reason"] == "metadata_updated"
        state = out["state"]
        assert state["pause_reason"] == "updated"
        assert len(state["history"]) == 1

    def test_pause_rejects_past_resume_at(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        past = (NOW - dt.timedelta(hours=1)).isoformat()
        out = svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            resume_at=past,
            now=NOW,
        )
        assert out["applied"] is False
        assert out["skipped_reason"] == "resume_at_in_past"

    def test_pause_rejects_invalid_resume_at(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            resume_at="nope",
            now=NOW,
        )
        assert out["applied"] is False
        assert out["skipped_reason"] == "resume_at_invalid"

    def test_pause_raises_on_bad_kind(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        with pytest.raises(ValueError):
            svc.pause_schedule(schedule_kind="weird", schedule_id="x", now=NOW)

    def test_pause_raises_on_blank_id(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        with pytest.raises(ValueError):
            svc.pause_schedule(schedule_kind="evaluation", schedule_id="  ", now=NOW)

    def test_resume_schedule_happy_path(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation", schedule_id="eval-1", now=NOW
        )
        out = svc.resume_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            actor="bob",
            now=NOW + dt.timedelta(hours=1),
        )
        assert out["applied"] is True
        state = out["state"]
        assert state["paused"] is False
        assert state["resumed_by"] == "bob"
        assert state["resume_at"] is None
        assert len(state["history"]) == 2
        assert state["history"][-1]["action"] == "resume"

    def test_resume_when_active_is_noop(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.resume_schedule(
            schedule_kind="evaluation", schedule_id="eval-1", now=NOW
        )
        assert out["applied"] is False
        assert out["skipped_reason"] == "already_active"

    def test_resume_after_already_resumed_is_noop(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation", schedule_id="eval-1", now=NOW
        )
        svc.resume_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            now=NOW + dt.timedelta(minutes=10),
        )
        out = svc.resume_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            now=NOW + dt.timedelta(minutes=20),
        )
        assert out["applied"] is False
        assert out["skipped_reason"] == "already_active"


class TestGetPauseState:
    def test_missing_doc(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.get_pause_state(
            schedule_kind="evaluation", schedule_id="nope"
        )
        assert out["found"] is False
        assert out["effectively_paused"] is False
        assert out["state"] is None

    def test_found_active(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="suite", schedule_id="suite-1", now=NOW
        )
        svc.resume_schedule(
            schedule_kind="suite",
            schedule_id="suite-1",
            now=NOW + dt.timedelta(minutes=5),
        )
        out = svc.get_pause_state(
            schedule_kind="suite", schedule_id="suite-1"
        )
        assert out["found"] is True
        assert out["effectively_paused"] is False

    def test_found_paused(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="suite", schedule_id="suite-1", now=NOW
        )
        out = svc.get_pause_state(
            schedule_kind="suite", schedule_id="suite-1"
        )
        assert out["found"] is True
        assert out["effectively_paused"] is True

    def test_is_effectively_paused_shortcut(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        assert (
            svc.is_effectively_paused(
                schedule_kind="evaluation", schedule_id="x"
            )
            is False
        )
        svc.pause_schedule(
            schedule_kind="evaluation", schedule_id="x", now=NOW
        )
        assert (
            svc.is_effectively_paused(
                schedule_kind="evaluation", schedule_id="x"
            )
            is True
        )

    def test_get_pause_state_raises_on_bad_kind(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        with pytest.raises(ValueError):
            svc.get_pause_state(schedule_kind="weird", schedule_id="x")


# ---------------------------------------------------------------------------
# SchedulePauseService — list_paused
# ---------------------------------------------------------------------------

class TestListPaused:
    def _populate(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            now=NOW,
        )
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-2",
            now=NOW + dt.timedelta(minutes=5),
        )
        svc.pause_schedule(
            schedule_kind="suite",
            schedule_id="suite-1",
            now=NOW + dt.timedelta(minutes=10),
        )
        # resume one → becomes active
        svc.resume_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            now=NOW + dt.timedelta(minutes=15),
        )
        return svc

    def test_default_lists_only_paused(self, fake_db):
        svc = self._populate(fake_db)
        out = svc.list_paused()
        assert out["count"] == 2
        ids = [d["schedule_id"] for d in out["pauses"]]
        assert "eval-1" not in ids
        assert set(ids) == {"eval-2", "suite-1"}

    def test_include_active_includes_all(self, fake_db):
        svc = self._populate(fake_db)
        out = svc.list_paused(include_active=True)
        assert out["count"] == 3

    def test_filter_by_kind(self, fake_db):
        svc = self._populate(fake_db)
        out = svc.list_paused(schedule_kind="suite")
        assert out["count"] == 1
        assert out["pauses"][0]["schedule_id"] == "suite-1"

    def test_invalid_kind_raises(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        with pytest.raises(ValueError):
            svc.list_paused(schedule_kind="bogus")

    def test_limit_caps(self, fake_db):
        svc = self._populate(fake_db)
        out = svc.list_paused(limit=1)
        assert out["count"] == 1

    def test_limit_clamps_bounds(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.list_paused(limit=-5)
        assert out["query"]["limit"] == 100
        out = svc.list_paused(limit=9999)
        assert out["query"]["limit"] == 1000
        bad_limit: Any = "not-int"
        out = svc.list_paused(limit=bad_limit)
        assert out["query"]["limit"] == 100

    def test_sort_desc_by_paused_at(self, fake_db):
        svc = self._populate(fake_db)
        out = svc.list_paused(include_active=True)
        paused_ats = [d.get("paused_at") or "" for d in out["pauses"]]
        assert paused_ats == sorted(paused_ats, reverse=True)


# ---------------------------------------------------------------------------
# SchedulePauseService — sweep_auto_resume
# ---------------------------------------------------------------------------

class TestSweepAutoResume:
    def test_no_paused_docs(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.sweep_auto_resume(now=NOW)
        assert out == {"resumed": 0, "checked": 0, "resumed_details": []}

    def test_resumes_only_due(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        # Due: resume_at already past
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="due-1",
            resume_at=(NOW + dt.timedelta(minutes=5)).isoformat(),
            now=NOW,
        )
        # Not due: resume_at far future
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="future-1",
            resume_at=(NOW + dt.timedelta(hours=10)).isoformat(),
            now=NOW,
        )
        # No resume_at
        svc.pause_schedule(
            schedule_kind="suite", schedule_id="indef-1", now=NOW
        )
        # Sweep at later time where only due-1 is past
        sweep_now = NOW + dt.timedelta(minutes=10)
        out = svc.sweep_auto_resume(now=sweep_now)
        assert out["checked"] == 3
        assert out["resumed"] == 1
        assert out["resumed_details"][0]["schedule_id"] == "due-1"

        # Verify state of each
        assert (
            svc.is_effectively_paused(
                schedule_kind="evaluation", schedule_id="due-1"
            )
            is False
        )
        assert (
            svc.is_effectively_paused(
                schedule_kind="evaluation", schedule_id="future-1"
            )
            is True
        )
        assert (
            svc.is_effectively_paused(
                schedule_kind="suite", schedule_id="indef-1"
            )
            is True
        )

    def test_auto_resume_adds_history_entry(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="due-1",
            resume_at=(NOW + dt.timedelta(minutes=1)).isoformat(),
            now=NOW,
        )
        svc.sweep_auto_resume(now=NOW + dt.timedelta(minutes=5))
        state = svc.get_pause_state(
            schedule_kind="evaluation", schedule_id="due-1"
        )["state"]
        actions = [h["action"] for h in state["history"]]
        assert actions == ["pause", "auto_resume"]

    def test_sweep_without_now_uses_utcnow(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.sweep_auto_resume()
        assert "checked" in out


# ---------------------------------------------------------------------------
# SchedulePauseService — summarize
# ---------------------------------------------------------------------------

class TestSummarize:
    def test_summarize_empty(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        out = svc.summarize()
        assert out["total"] == 0

    def test_summarize_after_mixed_ops(self, fake_db):
        svc = SchedulePauseService(db=fake_db)
        svc.pause_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            actor="alice",
            now=NOW,
        )
        svc.pause_schedule(
            schedule_kind="suite",
            schedule_id="suite-1",
            actor="bob",
            now=NOW + dt.timedelta(minutes=5),
        )
        svc.resume_schedule(
            schedule_kind="evaluation",
            schedule_id="eval-1",
            now=NOW + dt.timedelta(minutes=10),
        )
        out = svc.summarize()
        assert out["total"] == 2
        assert out["paused_count"] == 1
        assert out["active_count"] == 1
        assert out["pause_event_total"] == 2
        assert out["resume_event_total"] == 1
        assert out["by_kind"] == {"evaluation": 1, "suite": 1}
        assert out["by_actor"] == {"bob": 1}


# ---------------------------------------------------------------------------
# Sanity constants
# ---------------------------------------------------------------------------

def test_valid_actions_constant():
    assert VALID_ACTIONS == ("pause", "resume", "auto_resume_if_due")


def test_valid_kinds_constant():
    assert VALID_SCHEDULE_KINDS == ("evaluation", "suite")
