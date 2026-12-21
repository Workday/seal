"""Schedule pause / resume (ADR-014 deferred phase).

Orthogonal to the existing ``is_schedule_active`` activate/deactivate
axis. Pause is a *temporary*, operator-driven suppression that:

- keeps the underlying schedule config intact,
- records a reason + optional auto-resume time,
- preserves history of pause/resume events for audit,
- lets the scheduler loop skip fires while paused,
- can be lifted manually (``resume``) or automatically when
  ``resume_at`` elapses (``auto_resume_if_due``).

A schedule is **effectively active** when both conditions hold:
1. ``is_schedule_active`` is ``True`` on the source doc
2. No active pause entry exists (or the pause has already
   auto-resumed).

Pause state shape (collection ``schedule_pauses``)::

    {
        "pause_id": str (uuid),
        "schedule_kind": "evaluation" | "suite",
        "schedule_id": str,
        "paused": bool,
        "paused_at": iso str (UTC) | None,
        "paused_by": str | None,
        "pause_reason": str | None,
        "resume_at": iso str (UTC) | None,   # auto-resume deadline
        "resumed_at": iso str (UTC) | None,
        "resumed_by": str | None,
        "history": [
            {"action": "pause"|"resume"|"auto_resume",
             "actor": str | None,
             "reason": str | None,
             "resume_at": iso | None,
             "timestamp": iso,
             "from_state": "active"|"paused",
             "to_state": "active"|"paused"},
            ...
        ],
        "updated_at": iso str (UTC),
    }

Module is stdlib-only. No ``apscheduler`` / ``databricks_langchain``
at import time.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_decide_pause_action",
    "default_summarize_pause_events",
    "SchedulePauseService",
    "VALID_ACTIONS",
    "VALID_SCHEDULE_KINDS",
]


VALID_ACTIONS = ("pause", "resume", "auto_resume_if_due")
VALID_SCHEDULE_KINDS = ("evaluation", "suite")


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


def _pause_rejected(skipped_reason: str) -> Dict[str, Any]:
    return {
        "decision": "rejected",
        "skipped_reason": skipped_reason,
        "new_paused": None,
        "audit_entry": None,
        "apply_fields": {},
    }


def _pause_noop(
    skipped_reason: str,
    new_paused: bool,
) -> Dict[str, Any]:
    return {
        "decision": "noop",
        "skipped_reason": skipped_reason,
        "new_paused": new_paused,
        "audit_entry": None,
        "apply_fields": {},
    }


def _validate_resume_at(
    resume_at: Any,
    now_dt: dt.datetime,
) -> Tuple[Optional[dt.datetime], Optional[str]]:
    resume_dt = _to_utc(resume_at)
    if resume_at is not None and not (
        isinstance(resume_at, str) and resume_at.strip() == ""
    ) and resume_dt is None:
        return None, "resume_at_invalid"
    if resume_dt is not None and resume_dt <= now_dt:
        return None, "resume_at_in_past"
    return resume_dt, None


def _decide_pause_action(
    *,
    currently_paused: bool,
    actor_clean: Optional[str],
    reason_clean: Optional[str],
    resume_dt: Optional[dt.datetime],
    ts: str,
) -> Dict[str, Any]:
    if currently_paused:
        update_fields: Dict[str, Any] = {}
        if reason_clean is not None:
            update_fields["pause_reason"] = reason_clean
        if resume_dt is not None:
            update_fields["resume_at"] = _iso(resume_dt)
        if not update_fields:
            return _pause_noop("already_paused", True)
        update_fields["updated_at"] = ts
        return {
            "decision": "apply",
            "skipped_reason": "metadata_updated",
            "new_paused": True,
            "audit_entry": None,
            "apply_fields": update_fields,
        }
    audit = {
        "action": "pause",
        "actor": actor_clean,
        "reason": reason_clean,
        "resume_at": _iso(resume_dt),
        "timestamp": ts,
        "from_state": "active",
        "to_state": "paused",
    }
    return {
        "decision": "apply",
        "skipped_reason": None,
        "new_paused": True,
        "audit_entry": audit,
        "apply_fields": {
            "paused": True,
            "paused_at": ts,
            "paused_by": actor_clean,
            "pause_reason": reason_clean,
            "resume_at": _iso(resume_dt),
            "resumed_at": None,
            "resumed_by": None,
            "updated_at": ts,
        },
    }


def _decide_resume_action(
    *,
    currently_paused: bool,
    actor_clean: Optional[str],
    reason_clean: Optional[str],
    ts: str,
) -> Dict[str, Any]:
    if not currently_paused:
        return _pause_noop("already_active", False)
    audit = {
        "action": "resume",
        "actor": actor_clean,
        "reason": reason_clean,
        "resume_at": None,
        "timestamp": ts,
        "from_state": "paused",
        "to_state": "active",
    }
    return {
        "decision": "apply",
        "skipped_reason": None,
        "new_paused": False,
        "audit_entry": audit,
        "apply_fields": {
            "paused": False,
            "resumed_at": ts,
            "resumed_by": actor_clean,
            "resume_at": None,
            "updated_at": ts,
        },
    }


def _decide_auto_resume_action(
    pause_doc: Dict[str, Any],
    *,
    reason_clean: Optional[str],
    now_dt: dt.datetime,
    ts: str,
) -> Dict[str, Any]:
    existing_resume = _to_utc(pause_doc.get("resume_at"))
    if existing_resume is None:
        return _pause_noop("no_resume_at", True)
    if existing_resume > now_dt:
        return _pause_noop("not_due", True)
    audit = {
        "action": "auto_resume",
        "actor": None,
        "reason": reason_clean or "resume_at elapsed",
        "resume_at": None,
        "timestamp": ts,
        "from_state": "paused",
        "to_state": "active",
    }
    return {
        "decision": "apply",
        "skipped_reason": None,
        "new_paused": False,
        "audit_entry": audit,
        "apply_fields": {
            "paused": False,
            "resumed_at": ts,
            "resumed_by": None,
            "resume_at": None,
            "updated_at": ts,
        },
    }


def default_decide_pause_action(
    pause_doc: Any,
    action: str,
    *,
    actor: Optional[str] = None,
    reason: Optional[str] = None,
    resume_at: Any = None,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Decide what to do given the current pause state and a requested action.

    ``pause_doc`` may be ``None`` (no prior pause entry — schedule
    is implicitly active from this service's perspective).

    Returns ``{decision, skipped_reason, new_paused, audit_entry, apply_fields}``
    where:
      - ``decision`` ∈ {``apply``, ``noop``, ``rejected``}
      - ``new_paused`` is the pause-boolean the service should write
      - ``audit_entry`` is the history record to append (or None for noop)
      - ``apply_fields`` is the ``$set`` payload for the doc
    """
    if not isinstance(action, str) or action.strip().lower() not in VALID_ACTIONS:
        return _pause_rejected("unknown_action")
    act = action.strip().lower()

    currently_paused = bool(pause_doc.get("paused")) if isinstance(pause_doc, dict) else False

    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
    ts = _iso(now_dt)

    resume_dt, resume_err = _validate_resume_at(resume_at, now_dt)
    if resume_err is not None:
        return _pause_rejected(resume_err)

    actor_clean = str(actor).strip() if not _blank(actor) else None
    reason_clean = str(reason).strip() if not _blank(reason) else None

    if act == "pause":
        return _decide_pause_action(
            currently_paused=currently_paused,
            actor_clean=actor_clean,
            reason_clean=reason_clean,
            resume_dt=resume_dt,
            ts=ts,
        )
    if act == "resume":
        return _decide_resume_action(
            currently_paused=currently_paused,
            actor_clean=actor_clean,
            reason_clean=reason_clean,
            ts=ts,
        )

    if not currently_paused:
        return _pause_noop("not_paused", False)
    if not isinstance(pause_doc, dict):
        return _pause_noop("not_paused", False)
    return _decide_auto_resume_action(
        pause_doc,
        reason_clean=reason_clean,
        now_dt=now_dt,
        ts=ts,
    )


def _accumulate_pause_doc(
    raw: Dict[str, Any],
    counters: Dict[str, Any],
) -> None:
    counters["total"] += 1
    is_paused = bool(raw.get("paused"))
    if is_paused:
        counters["paused_count"] += 1
    else:
        counters["active_count"] += 1
    kind = raw.get("schedule_kind") or "unknown"
    counters["by_kind"][kind] = counters["by_kind"].get(kind, 0) + 1
    actor = raw.get("paused_by") or "(anonymous)"
    if is_paused:
        counters["by_actor"][actor] = counters["by_actor"].get(actor, 0) + 1
    if is_paused and raw.get("resume_at"):
        counters["auto_resume_pending"] += 1
    for h in raw.get("history") or []:
        if not isinstance(h, dict):
            continue
        ha = h.get("action")
        if ha == "pause":
            counters["pause_events"] += 1
        elif ha in ("resume", "auto_resume"):
            counters["resume_events"] += 1


def default_summarize_pause_events(pauses: Iterable[Any]) -> Dict[str, Any]:
    """Aggregate across pause docs.

    Returns ``{total, paused_count, active_count, by_kind, by_actor,
    auto_resume_pending, pause_event_total, resume_event_total}``.
    """
    counters: Dict[str, Any] = {
        "total": 0,
        "paused_count": 0,
        "active_count": 0,
        "by_kind": {},
        "by_actor": {},
        "auto_resume_pending": 0,
        "pause_events": 0,
        "resume_events": 0,
    }

    for raw in pauses or []:
        if not isinstance(raw, dict):
            continue
        _accumulate_pause_doc(raw, counters)

    return {
        "total": counters["total"],
        "paused_count": counters["paused_count"],
        "active_count": counters["active_count"],
        "by_kind": counters["by_kind"],
        "by_actor": counters["by_actor"],
        "auto_resume_pending": counters["auto_resume_pending"],
        "pause_event_total": counters["pause_events"],
        "resume_event_total": counters["resume_events"],
    }


class SchedulePauseService:
    """Persist pause state, expose pause/resume + auto-resume sweeps."""

    DEFAULT_COLLECTION = "schedule_pauses"

    def __init__(self, db=None, collection_name: Optional[str] = None):
        self.collection_name = collection_name or self.DEFAULT_COLLECTION
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    @property
    def db(self):
        return self._db

    def _collection(self):
        return self._db.get_collection(self.collection_name)

    # -------------------- single-schedule ops --------------------

    def pause_schedule(
        self,
        *,
        schedule_kind: str,
        schedule_id: str,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        resume_at: Any = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        self._validate_kind_and_id(schedule_kind, schedule_id)
        return self._apply_action(
            schedule_kind=schedule_kind,
            schedule_id=schedule_id,
            action="pause",
            actor=actor,
            reason=reason,
            resume_at=resume_at,
            now=now,
        )

    def resume_schedule(
        self,
        *,
        schedule_kind: str,
        schedule_id: str,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        self._validate_kind_and_id(schedule_kind, schedule_id)
        return self._apply_action(
            schedule_kind=schedule_kind,
            schedule_id=schedule_id,
            action="resume",
            actor=actor,
            reason=reason,
            now=now,
        )

    def get_pause_state(
        self, *, schedule_kind: str, schedule_id: str
    ) -> Dict[str, Any]:
        self._validate_kind_and_id(schedule_kind, schedule_id)
        doc = self._collection().find_one({
            "schedule_kind": schedule_kind,
            "schedule_id": schedule_id,
        })
        if doc is None:
            return {
                "found": False,
                "effectively_paused": False,
                "state": None,
            }
        return {
            "found": True,
            "effectively_paused": bool(doc.get("paused")),
            "state": {k: v for k, v in doc.items() if k != "_id"},
        }

    def is_effectively_paused(
        self, *, schedule_kind: str, schedule_id: str
    ) -> bool:
        state = self.get_pause_state(
            schedule_kind=schedule_kind, schedule_id=schedule_id
        )
        return bool(state["effectively_paused"])

    # -------------------- bulk / sweep --------------------

    def list_paused(
        self,
        *,
        schedule_kind: Optional[str] = None,
        include_active: bool = False,
        limit: int = 100,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(schedule_kind):
            k = str(schedule_kind).strip().lower()
            if k not in VALID_SCHEDULE_KINDS:
                raise ValueError(
                    f"schedule_kind must be one of {VALID_SCHEDULE_KINDS}"
                )
            query["schedule_kind"] = k
        if not include_active:
            query["paused"] = True

        try:
            limit_n = int(limit)
        except (TypeError, ValueError):
            limit_n = 100
        if limit_n <= 0:
            limit_n = 100
        if limit_n > 1000:
            limit_n = 1000

        docs: List[Dict[str, Any]] = []
        for doc in self._collection().find(query):
            docs.append({k: v for k, v in doc.items() if k != "_id"})

        docs.sort(key=lambda d: d.get("paused_at") or "", reverse=True)
        docs = docs[:limit_n]
        return {
            "pauses": docs,
            "count": len(docs),
            "query": {
                "schedule_kind": query.get("schedule_kind"),
                "include_active": include_active,
                "limit": limit_n,
            },
        }

    def sweep_auto_resume(
        self, *, now: Optional[dt.datetime] = None
    ) -> Dict[str, Any]:
        """Auto-resume any paused schedule whose ``resume_at`` has elapsed.

        Returns ``{resumed, checked, resumed_details: [...]}``.
        """
        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

        checked = 0
        resumed_details: List[Dict[str, Any]] = []
        for doc in list(self._collection().find({"paused": True})):
            checked += 1
            result = self._apply_action(
                schedule_kind=doc.get("schedule_kind"),
                schedule_id=doc.get("schedule_id"),
                action="auto_resume_if_due",
                now=now_dt,
                _preloaded=doc,
            )
            if result.get("decision") == "apply":
                resumed_details.append({
                    "schedule_kind": doc.get("schedule_kind"),
                    "schedule_id": doc.get("schedule_id"),
                    "resumed_at": _iso(now_dt),
                })
        return {
            "resumed": len(resumed_details),
            "checked": checked,
            "resumed_details": resumed_details,
        }

    def summarize(self) -> Dict[str, Any]:
        docs = list(self._collection().find({}))
        return default_summarize_pause_events(docs)

    # -------------------- internals --------------------

    def _validate_kind_and_id(self, schedule_kind: Any, schedule_id: Any) -> None:
        if not isinstance(schedule_kind, str) or schedule_kind.strip().lower() not in VALID_SCHEDULE_KINDS:
            raise ValueError(
                f"schedule_kind must be one of {VALID_SCHEDULE_KINDS}"
            )
        if _blank(schedule_id):
            raise ValueError("schedule_id must be a non-blank string")

    def _apply_action(
        self,
        *,
        schedule_kind: str,
        schedule_id: str,
        action: str,
        actor: Optional[str] = None,
        reason: Optional[str] = None,
        resume_at: Any = None,
        now: Optional[dt.datetime] = None,
        _preloaded: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        col = self._collection()
        query = {"schedule_kind": schedule_kind, "schedule_id": schedule_id}
        doc = _preloaded if _preloaded is not None else col.find_one(query)

        decision = default_decide_pause_action(
            doc, action,
            actor=actor, reason=reason,
            resume_at=resume_at, now=now,
        )

        if decision["decision"] == "rejected":
            return {
                "applied": False,
                "skipped_reason": decision["skipped_reason"],
                "state": (
                    {k: v for k, v in doc.items() if k != "_id"}
                    if isinstance(doc, dict) else None
                ),
                "decision": decision["decision"],
            }

        if decision["decision"] == "noop":
            return {
                "applied": False,
                "skipped_reason": decision["skipped_reason"],
                "state": (
                    {k: v for k, v in doc.items() if k != "_id"}
                    if isinstance(doc, dict) else None
                ),
                "decision": decision["decision"],
            }

        # apply: merge history + apply_fields, upsert if doc didn't exist
        history = []
        if isinstance(doc, dict):
            history = list(doc.get("history") or [])
        audit = decision.get("audit_entry")
        if audit is not None:
            history.append(audit)

        updates: Dict[str, Any] = dict(decision["apply_fields"])
        updates["history"] = history
        updates["schedule_kind"] = schedule_kind
        updates["schedule_id"] = schedule_id
        if doc is None:
            updates["pause_id"] = str(uuid.uuid4())

        col.update_one(query, {"$set": updates}, upsert=True)
        stored = col.find_one(query)
        return {
            "applied": True,
            "skipped_reason": decision.get("skipped_reason"),
            "state": (
                {k: v for k, v in stored.items() if k != "_id"}
                if isinstance(stored, dict) else None
            ),
            "decision": decision["decision"],
        }
