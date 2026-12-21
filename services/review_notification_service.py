"""Review completion notifications (ADR-011 deferred phase).

Emits notification events when review assignments change state or
become overdue. Two producer paths:

  1. ``on_assignment_change(before_doc, after_doc)`` — called from
     the assignment service (or an endpoint) on every update. Diffs
     the two snapshots and records ``assigned`` / ``completed`` /
     ``reassigned`` / ``canceled`` events.
  2. ``check_overdue(now)`` — periodic sweep that scans the
     assignments collection, records ``overdue`` events for any
     non-terminal assignment whose ``due_date`` has elapsed (with a
     per-assignment cooldown so the sweep doesn't spam).

Consumers (a dispatcher cron, a frontend inbox) read via
``list_events(...)`` and call ``mark_delivered(event_id)`` when
they've shipped the notification. The service itself does NOT
dispatch — the ``channels`` field is informational so whatever
downstream routes Slack/email/PagerDuty can pick it up.

Persisted event shape (``review_notifications`` collection)::

    {
        "event_id": str (uuid),
        "assignment_id": str,
        "event_type": "assigned"|"completed"|"reassigned"|"canceled"|"overdue",
        "recipient": str,                # who should be told
        "from_status": str | None,
        "to_status": str | None,
        "priority": "low"|"normal"|"high"|"urgent",
        "channels": [str, ...],
        "message": str,
        "delivered": bool,
        "delivered_at": iso str | None,
        "timestamp": iso str,
        "metadata": { ... },             # extra context for the dispatcher
    }

Module is stdlib-only. No ``apscheduler`` / ``databricks_langchain``
at import time.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_build_change_events",
    "default_build_overdue_event",
    "default_summarize_notification_events",
    "ReviewNotificationService",
    "VALID_EVENT_TYPES",
]


VALID_EVENT_TYPES = (
    "assigned",
    "reassigned",
    "completed",
    "canceled",
    "overdue",
)

_TERMINAL_STATUSES = ("completed", "canceled")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _to_utc(value: Any) -> Optional[dt.datetime]:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc)
    if isinstance(value, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(value), tz=dt.timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    return None


def _iso(value: Optional[dt.datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clean_channels(raw: Any) -> List[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    out: List[str] = []
    seen = set()
    for v in raw:
        if _blank(v):
            continue
        s = str(v).strip().lower()
        if s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _build_new_assignment_events(
    after_doc: Dict[str, Any],
    *,
    mk: Any,
    after_assignee: Any,
    after_status: Any,
    priority: str,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    if not _blank(after_assignee):
        events.append(mk(
            event_type="assigned",
            recipient=str(after_assignee).strip(),
            message=(
                f"New review assignment (priority={priority}) "
                f"for {after_doc.get('question_set_id') or '(unknown qset)'}"
            ),
            from_status=None,
            to_status=after_status,
            metadata={
                "scope": after_doc.get("scope"),
                "topic_name": after_doc.get("topic_name"),
                "due_date": after_doc.get("due_date"),
                "assigner": after_doc.get("assigner"),
            },
        ))
    return events


def _build_status_change_events(
    _before_doc: Dict[str, Any],
    after_doc: Dict[str, Any],
    *,
    mk: Any,
    before_status: Any,
    after_status: str,
    after_assignee: Any,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    if after_status == "completed":
        recipient = (
            str(after_doc.get("assigner")).strip()
            if not _blank(after_doc.get("assigner"))
            else str(after_doc.get("original_assignee") or "").strip()
        )
        if recipient:
            events.append(mk(
                event_type="completed",
                recipient=recipient,
                message=(
                    f"Review completed by "
                    f"{str(after_assignee or '').strip() or '(unknown)'}"
                ),
                from_status=before_status,
                to_status=after_status,
                metadata={
                    "completed_at": after_doc.get("completed_at"),
                    "scope": after_doc.get("scope"),
                },
            ))
    elif after_status == "canceled":
        recipient = (
            str(after_doc.get("assigner")).strip()
            if not _blank(after_doc.get("assigner"))
            else str(after_assignee or "").strip()
        )
        if recipient:
            events.append(mk(
                event_type="canceled",
                recipient=recipient,
                message="Review canceled",
                from_status=before_status,
                to_status=after_status,
                metadata={"scope": after_doc.get("scope")},
            ))
    return events


def _build_reassignment_event(
    mk: Any,
    after_assignee: Any,
    before_assignee: Any,
    before_status: Any,
    after_status: Any,
    after_doc: Dict[str, Any],
) -> Dict[str, Any]:
    return mk(
        event_type="reassigned",
        recipient=str(after_assignee).strip(),
        message=(
            f"Review reassigned to you from "
            f"{str(before_assignee).strip()}"
        ),
        from_status=before_status,
        to_status=after_status,
        metadata={
            "previous_assignee": str(before_assignee).strip(),
            "scope": after_doc.get("scope"),
        },
    )


def _assignee_changed(before_assignee: Any, after_assignee: Any) -> bool:
    if _blank(after_assignee) or _blank(before_assignee):
        return False
    return str(after_assignee).strip() != str(before_assignee).strip()


def default_build_change_events(
    before_doc: Any,
    after_doc: Any,
    *,
    now: Optional[dt.datetime] = None,
    channels: Any = None,
) -> Dict[str, Any]:
    """Diff two assignment docs and emit events for the transitions.

    Returns ``{"events": [...], "skipped_reason": None | str}``.

    Skipped reasons: ``after_missing`` (after_doc isn't a dict — no
    events ever, creation always needs an after_doc), ``no_change``
    (no relevant field changed).

    A brand-new assignment (``before_doc is None``) always emits
    ``assigned``. A status change to ``completed`` / ``canceled``
    emits the corresponding event. A change in ``assignee`` emits
    ``reassigned``. Multiple events can fire on one call (e.g.
    reassign + cancel in the same write).
    """
    if not isinstance(after_doc, dict):
        return {"events": [], "skipped_reason": "after_missing"}

    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    ts = _iso(now_dt)

    assignment_id = after_doc.get("assignment_id")
    if _blank(assignment_id):
        return {"events": [], "skipped_reason": "assignment_id_missing"}

    channels_clean = _clean_channels(channels)
    priority = after_doc.get("priority") or "normal"
    after_status = after_doc.get("status")
    after_assignee = after_doc.get("assignee")

    events: List[Dict[str, Any]] = []

    def _mk(event_type: str, recipient: str, message: str,
            from_status: Optional[str], to_status: Optional[str],
            metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return {
            "event_id": str(uuid.uuid4()),
            "assignment_id": str(assignment_id).strip(),
            "event_type": event_type,
            "recipient": recipient,
            "from_status": from_status,
            "to_status": to_status,
            "priority": priority,
            "channels": list(channels_clean),
            "message": message,
            "delivered": False,
            "delivered_at": None,
            "timestamp": ts,
            "metadata": dict(metadata) if isinstance(metadata, dict) else {},
        }

    if before_doc is None or not isinstance(before_doc, dict):
        events = _build_new_assignment_events(
            after_doc,
            mk=_mk,
            after_assignee=after_assignee,
            after_status=after_status,
            priority=priority,
        )
        if not events:
            return {"events": [], "skipped_reason": "no_recipient"}
        return {"events": events, "skipped_reason": None}

    before_status = before_doc.get("status")
    before_assignee = before_doc.get("assignee")

    if _assignee_changed(before_assignee, after_assignee):
        events.append(_build_reassignment_event(
            _mk, after_assignee, before_assignee,
            before_status, after_status, after_doc,
        ))

    if isinstance(after_status, str) and after_status != before_status:
        events.extend(_build_status_change_events(
            before_doc,
            after_doc,
            mk=_mk,
            before_status=before_status,
            after_status=after_status,
            after_assignee=after_assignee,
        ))

    if not events:
        return {"events": [], "skipped_reason": "no_change"}
    return {"events": events, "skipped_reason": None}


def _overdue_cooldown_active(
    last_overdue_event_at: Any,
    now_dt: dt.datetime,
    cooldown_hours: float,
) -> bool:
    last_dt = _to_utc(last_overdue_event_at)
    if last_dt is None or cooldown_hours <= 0:
        return False
    elapsed_h = (now_dt - last_dt).total_seconds() / 3600.0
    return elapsed_h < cooldown_hours


def default_build_overdue_event(
    assignment_doc: Any,
    *,
    now: Optional[dt.datetime] = None,
    channels: Any = None,
    cooldown_hours: float = 24.0,
    last_overdue_event_at: Any = None,
) -> Dict[str, Any]:
    """Build a single ``overdue`` event if the assignment qualifies.

    An assignment qualifies iff:
      - status is non-terminal (not completed/canceled),
      - due_date is in the past relative to ``now``,
      - cooldown has elapsed since the last overdue event (if any).

    Returns ``{"event": dict | None, "skipped_reason": None | str}``.
    Skipped reasons: ``doc_missing``, ``not_non_terminal``,
    ``no_due_date``, ``not_overdue``, ``cooldown_active``.
    """
    if not isinstance(assignment_doc, dict):
        return {"event": None, "skipped_reason": "doc_missing"}

    status = assignment_doc.get("status")
    if not isinstance(status, str) or status.strip().lower() in _TERMINAL_STATUSES:
        return {"event": None, "skipped_reason": "not_non_terminal"}

    due_dt = _to_utc(assignment_doc.get("due_date"))
    if due_dt is None:
        return {"event": None, "skipped_reason": "no_due_date"}

    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    if due_dt >= now_dt:
        return {"event": None, "skipped_reason": "not_overdue"}

    try:
        cooldown = float(cooldown_hours)
    except (TypeError, ValueError):
        cooldown = 24.0
    if cooldown < 0:
        cooldown = 0.0
    if _overdue_cooldown_active(last_overdue_event_at, now_dt, cooldown):
        return {"event": None, "skipped_reason": "cooldown_active"}

    assignment_id = assignment_doc.get("assignment_id")
    if _blank(assignment_id):
        return {"event": None, "skipped_reason": "assignment_id_missing"}

    assignee = assignment_doc.get("assignee")
    if _blank(assignee):
        return {"event": None, "skipped_reason": "no_recipient"}

    overdue_hours = round((now_dt - due_dt).total_seconds() / 3600.0, 3)
    priority = assignment_doc.get("priority") or "normal"
    channels_clean = _clean_channels(channels)

    event = {
        "event_id": str(uuid.uuid4()),
        "assignment_id": str(assignment_id).strip(),
        "event_type": "overdue",
        "recipient": str(assignee).strip(),
        "from_status": status,
        "to_status": status,
        "priority": priority,
        "channels": channels_clean,
        "message": (
            f"Review is overdue by {overdue_hours:.2f}h "
            f"(due {assignment_doc.get('due_date')})"
        ),
        "delivered": False,
        "delivered_at": None,
        "timestamp": _iso(now_dt),
        "metadata": {
            "overdue_hours": overdue_hours,
            "due_date": assignment_doc.get("due_date"),
            "scope": assignment_doc.get("scope"),
        },
    }
    return {"event": event, "skipped_reason": None}


def default_summarize_notification_events(events: Iterable[Any]) -> Dict[str, Any]:
    """Aggregate counts over a list of event dicts.

    Returns ``{total, considered_count, by_event_type, by_recipient,
    by_priority, delivered_count, pending_count}``.
    """
    total = 0
    considered = 0
    by_event: Dict[str, int] = {}
    by_recipient: Dict[str, int] = {}
    by_priority: Dict[str, int] = {}
    delivered = 0
    pending = 0

    for raw in events or []:
        total += 1
        if not isinstance(raw, dict):
            continue
        event_type = raw.get("event_type")
        if not isinstance(event_type, str) or event_type.strip() not in VALID_EVENT_TYPES:
            continue
        considered += 1
        by_event[event_type] = by_event.get(event_type, 0) + 1
        recipient = raw.get("recipient") or "(anonymous)"
        by_recipient[recipient] = by_recipient.get(recipient, 0) + 1
        priority = raw.get("priority") or "normal"
        by_priority[priority] = by_priority.get(priority, 0) + 1
        if raw.get("delivered"):
            delivered += 1
        else:
            pending += 1

    return {
        "total": total,
        "considered_count": considered,
        "by_event_type": by_event,
        "by_recipient": by_recipient,
        "by_priority": by_priority,
        "delivered_count": delivered,
        "pending_count": pending,
    }


def _coerce_list_limit(limit: Any, *, default: int = 100, max_limit: int = 1000) -> int:
    try:
        limit_n = int(limit)
    except (TypeError, ValueError):
        limit_n = default
    if limit_n <= 0:
        limit_n = default
    if limit_n > max_limit:
        limit_n = max_limit
    return limit_n


class ReviewNotificationService:
    """Persist review notification events + dispatcher delivery flag."""

    DEFAULT_EVENT_COLLECTION = "review_notifications"
    DEFAULT_ASSIGNMENT_COLLECTION = "review_assignments"

    def __init__(
        self,
        db=None,
        *,
        event_collection_name: Optional[str] = None,
        assignment_collection_name: Optional[str] = None,
    ):
        self.event_collection_name = (
            event_collection_name or self.DEFAULT_EVENT_COLLECTION
        )
        self.assignment_collection_name = (
            assignment_collection_name or self.DEFAULT_ASSIGNMENT_COLLECTION
        )
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    @property
    def db(self):
        return self._db

    def _events(self):
        return self._db.get_collection(self.event_collection_name)

    def _assignments(self):
        return self._db.get_collection(self.assignment_collection_name)

    # -------------------- event producers --------------------

    def on_assignment_change(
        self,
        *,
        before: Any,
        after: Any,
        channels: Any = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        """Record any events produced by an assignment state change.

        Returns ``{"recorded": [event_id, ...], "events": [event, ...],
        "skipped_reason": None | str}``.
        """
        result = default_build_change_events(
            before, after, now=now, channels=channels
        )
        if result["skipped_reason"] is not None:
            return {
                "recorded": [],
                "events": [],
                "skipped_reason": result["skipped_reason"],
            }

        col = self._events()
        recorded: List[str] = []
        for ev in result["events"]:
            col.insert_one(dict(ev))
            recorded.append(ev["event_id"])
        return {
            "recorded": recorded,
            "events": result["events"],
            "skipped_reason": None,
        }

    def record_custom_event(
        self,
        *,
        assignment_id: str,
        event_type: str,
        recipient: str,
        message: str = "",
        priority: str = "normal",
        channels: Any = None,
        metadata: Optional[Dict[str, Any]] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        """Record a bespoke event (e.g. a reminder) outside the
        state-transition flow."""
        if _blank(assignment_id):
            raise ValueError("assignment_id must be a non-blank string")
        if not isinstance(event_type, str) or event_type.strip() not in VALID_EVENT_TYPES:
            raise ValueError(f"event_type must be one of {VALID_EVENT_TYPES}")
        if _blank(recipient):
            raise ValueError("recipient must be a non-blank string")

        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        event = {
            "event_id": str(uuid.uuid4()),
            "assignment_id": str(assignment_id).strip(),
            "event_type": event_type.strip(),
            "recipient": str(recipient).strip(),
            "from_status": None,
            "to_status": None,
            "priority": str(priority).strip().lower() or "normal",
            "channels": _clean_channels(channels),
            "message": str(message).strip(),
            "delivered": False,
            "delivered_at": None,
            "timestamp": _iso(now_dt),
            "metadata": dict(metadata) if isinstance(metadata, dict) else {},
        }
        self._events().insert_one(dict(event))
        return {"event": event, "recorded": True}

    def check_overdue(
        self,
        *,
        now: Optional[dt.datetime] = None,
        cooldown_hours: float = 24.0,
        channels: Any = None,
        assignee: Optional[str] = None,
        question_set_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Scan assignments and record ``overdue`` events as needed.

        Returns ``{checked, recorded, skipped_by_reason, events}``.
        """
        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        query: Dict[str, Any] = {"status": {"$in": ["pending", "in_review"]}}
        if not _blank(assignee):
            query["assignee"] = str(assignee).strip()
        if not _blank(question_set_id):
            query["question_set_id"] = str(question_set_id).strip()

        ev_col = self._events()
        checked = 0
        recorded: List[Dict[str, Any]] = []
        skipped: Dict[str, int] = {}

        for doc in list(self._assignments().find(query)):
            checked += 1
            last_event = self._last_overdue_event_at(
                ev_col, doc.get("assignment_id")
            )
            result = default_build_overdue_event(
                doc,
                now=now_dt,
                channels=channels,
                cooldown_hours=cooldown_hours,
                last_overdue_event_at=last_event,
            )
            if result["event"] is None:
                reason = result["skipped_reason"] or "unknown"
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            ev_col.insert_one(dict(result["event"]))
            recorded.append(result["event"])

        return {
            "checked": checked,
            "recorded_count": len(recorded),
            "skipped_by_reason": skipped,
            "events": recorded,
        }

    def _last_overdue_event_at(
        self, ev_col, assignment_id: Any
    ) -> Optional[str]:
        if _blank(assignment_id):
            return None
        latest: Optional[str] = None
        for doc in ev_col.find({
            "assignment_id": str(assignment_id).strip(),
            "event_type": "overdue",
        }):
            ts = doc.get("timestamp")
            if isinstance(ts, str) and (latest is None or ts > latest):
                latest = ts
        return latest

    # -------------------- consumer operations --------------------

    def mark_delivered(
        self,
        *,
        event_id: str,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        """Flip ``delivered=True`` on an event (idempotent)."""
        if _blank(event_id):
            raise ValueError("event_id must be a non-blank string")
        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        col = self._events()
        doc = col.find_one({"event_id": str(event_id).strip()})
        if doc is None:
            return {"applied": False, "skipped_reason": "event_not_found", "event": None}
        if doc.get("delivered"):
            return {
                "applied": False,
                "skipped_reason": "already_delivered",
                "event": {k: v for k, v in doc.items() if k != "_id"},
            }
        col.update_one(
            {"event_id": str(event_id).strip()},
            {"$set": {"delivered": True, "delivered_at": _iso(now_dt)}},
        )
        stored = col.find_one({"event_id": str(event_id).strip()}) or doc
        return {
            "applied": True,
            "skipped_reason": None,
            "event": {k: v for k, v in stored.items() if k != "_id"},
        }

    def _build_events_query(
        self,
        *,
        assignment_id: Optional[str],
        recipient: Optional[str],
        event_type: Optional[str],
        delivered: Optional[bool],
        since: Any,
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        query: Dict[str, Any] = {}
        if not _blank(assignment_id):
            query["assignment_id"] = str(assignment_id).strip()
        if not _blank(recipient):
            query["recipient"] = str(recipient).strip()
        if not _blank(event_type):
            et = str(event_type).strip()
            if et not in VALID_EVENT_TYPES:
                raise ValueError(f"event_type must be one of {VALID_EVENT_TYPES}")
            query["event_type"] = et
        if delivered is not None:
            query["delivered"] = bool(delivered)
        since_dt = _to_utc(since) if since is not None else None
        return query, _iso(since_dt)

    def list_events(
        self,
        *,
        assignment_id: Optional[str] = None,
        recipient: Optional[str] = None,
        event_type: Optional[str] = None,
        delivered: Optional[bool] = None,
        since: Any = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        query, since_iso = self._build_events_query(
            assignment_id=assignment_id,
            recipient=recipient,
            event_type=event_type,
            delivered=delivered,
            since=since,
        )
        limit_n = _coerce_list_limit(limit)

        docs: List[Dict[str, Any]] = []
        for doc in self._events().find(query):
            if since_iso is not None:
                ts = doc.get("timestamp")
                if isinstance(ts, str) and ts < since_iso:
                    continue
            docs.append({k: v for k, v in doc.items() if k != "_id"})

        docs.sort(key=lambda d: d.get("timestamp", ""), reverse=True)
        docs = docs[:limit_n]
        return {
            "events": docs,
            "count": len(docs),
            "query": {
                "assignment_id": query.get("assignment_id"),
                "recipient": query.get("recipient"),
                "event_type": query.get("event_type"),
                "delivered": query.get("delivered"),
                "since": since_iso,
                "limit": limit_n,
            },
        }

    def summarize(
        self,
        *,
        assignment_id: Optional[str] = None,
        recipient: Optional[str] = None,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(assignment_id):
            query["assignment_id"] = str(assignment_id).strip()
        if not _blank(recipient):
            query["recipient"] = str(recipient).strip()

        docs = list(self._events().find(query))
        summary = default_summarize_notification_events(docs)
        summary["filter"] = {
            "assignment_id": query.get("assignment_id"),
            "recipient": query.get("recipient"),
        }
        return summary
