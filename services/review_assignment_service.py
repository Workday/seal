"""Review assignment to specific SMEs (ADR-011 deferred phase).

Routes specific Q/A pairs — or topic-scoped / question-set-scoped
review workloads — to a named SME. Complements iter 60's review
workflow (approve/reject/audit): the workflow tells you *what* can
happen to a Q/A pair, this service tells you *who owns* reviewing
it.

Persisted assignment shape::

    {
        "assignment_id": str (uuid),
        "question_set_id": str,
        "assignee": str,                       # SME user_name
        "assigner": str | None,                # who created the assignment
        "priority": "low" | "normal" | "high" | "urgent",
        "status": "pending" | "in_review" | "completed" | "canceled",
        "scope": "question_set" | "topic" | "items",
        "topic_name": str | None,
        "qa_ids": [str, ...] | None,
        "due_date": iso str (UTC) | None,
        "notes": str | None,
        "original_assignee": str | None,       # first assignee after reassign
        "created_at": iso str (UTC),
        "updated_at": iso str (UTC),
        "completed_at": iso str (UTC) | None,
        "status_history": [
            {"from": status, "to": status, "actor": str, "note": str|None,
             "timestamp": iso str (UTC)},
            ...
        ],
    }

Module is stdlib-only and import-safe without ``apscheduler`` /
``databricks_langchain`` / NetworkX. The pure helpers operate on
plain dicts so they can be exercised without a Mongo connection.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_build_review_assignment",
    "default_summarize_review_assignments",
    "ReviewAssignmentService",
    "VALID_PRIORITIES",
    "VALID_STATUSES",
    "VALID_SCOPES",
]


VALID_PRIORITIES = ("low", "normal", "high", "urgent")
VALID_STATUSES = ("pending", "in_review", "completed", "canceled")
VALID_SCOPES = ("question_set", "topic", "items")

_TERMINAL_STATUSES = ("completed", "canceled")
_PRIORITY_ORDER = {p: i for i, p in enumerate(VALID_PRIORITIES)}
ERR_ASSIGNMENT_ID_REQUIRED = "assignment_id must be a non-blank string"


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


def _clean_qa_ids(raw: Any) -> List[str]:
    if not isinstance(raw, (list, tuple, set)):
        return []
    out: List[str] = []
    seen = set()
    for v in raw:
        if _blank(v):
            continue
        s = str(v).strip()
        if s in seen:
            continue
        seen.add(s)
        out.append(s)
    return out


def _validate_assignment_priority(priority: Any) -> Tuple[Optional[str], Optional[str]]:
    if isinstance(priority, str):
        prio = priority.strip().lower()
    else:
        prio = ""
    if prio == "":
        prio = "normal"
    if prio not in VALID_PRIORITIES:
        return None, "priority_invalid"
    return prio, None


def _resolve_assignment_scope(
    qa_ids: Any,
    topic_name: Any,
) -> Tuple[Optional[str], Optional[str]]:
    items = _clean_qa_ids(qa_ids)
    if qa_ids is not None and not isinstance(qa_ids, (list, tuple, set)):
        return None, "qa_ids_invalid"
    if items:
        return "items", None
    if not _blank(topic_name):
        return "topic", None
    return "question_set", None


def _parse_assignment_due_date(
    due_date: Any,
) -> Tuple[Optional[dt.datetime], Optional[str]]:
    if due_date is None or (isinstance(due_date, str) and due_date.strip() == ""):
        return None, None
    due_dt = _to_utc(due_date)
    if due_dt is None:
        return None, "due_date_invalid"
    return due_dt, None


def _build_assignment_entry_dict(
    *,
    assignment_id: str,
    question_set_id: Any,
    assignee: Any,
    assigner: Any,
    prio: str,
    scope: str,
    topic_name: Any,
    items: List[str],
    due_dt: Optional[dt.datetime],
    notes: Any,
    now_dt: dt.datetime,
) -> Dict[str, Any]:
    return {
        "assignment_id": assignment_id,
        "question_set_id": str(question_set_id).strip(),
        "assignee": str(assignee).strip(),
        "assigner": str(assigner).strip() if not _blank(assigner) else None,
        "priority": prio,
        "status": "pending",
        "scope": scope,
        "topic_name": str(topic_name).strip() if not _blank(topic_name) else None,
        "qa_ids": items if items else None,
        "due_date": _iso(due_dt),
        "notes": str(notes).strip() if not _blank(notes) else None,
        "original_assignee": str(assignee).strip(),
        "created_at": _iso(now_dt),
        "updated_at": _iso(now_dt),
        "completed_at": None,
        "status_history": [],
    }


def default_build_review_assignment(
    question_set_id: Any,
    assignee: Any,
    *,
    assigner: Any = None,
    priority: Any = "normal",
    due_date: Any = None,
    topic_name: Any = None,
    qa_ids: Any = None,
    notes: Any = None,
    assignment_id: Optional[str] = None,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Validate + normalise inputs into an assignment dict.

    Returns ``{"entry": dict | None, "skipped_reason": None | str}``.

    Skipped reasons: ``question_set_id_missing``, ``assignee_missing``,
    ``priority_invalid``, ``due_date_invalid``, ``qa_ids_invalid``.
    """
    if _blank(question_set_id):
        return {"entry": None, "skipped_reason": "question_set_id_missing"}
    if _blank(assignee):
        return {"entry": None, "skipped_reason": "assignee_missing"}

    prio, prio_err = _validate_assignment_priority(priority)
    if prio_err is not None:
        return {"entry": None, "skipped_reason": prio_err}

    due_dt, due_err = _parse_assignment_due_date(due_date)
    if due_err is not None:
        return {"entry": None, "skipped_reason": due_err}

    scope, scope_err = _resolve_assignment_scope(qa_ids, topic_name)
    if scope_err is not None:
        return {"entry": None, "skipped_reason": scope_err}
    items = _clean_qa_ids(qa_ids)

    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    aid = assignment_id or str(uuid.uuid4())
    entry = _build_assignment_entry_dict(
        assignment_id=aid,
        question_set_id=question_set_id,
        assignee=assignee,
        assigner=assigner,
        prio=prio,
        scope=scope,
        topic_name=topic_name,
        items=items,
        due_dt=due_dt,
        notes=notes,
        now_dt=now_dt,
    )
    return {"entry": entry, "skipped_reason": None}


def _accumulate_assignment_counts(
    status: str,
    priority_clean: str,
    assignee: str,
    *,
    by_status: Dict[str, int],
    by_priority: Dict[str, int],
    by_assignee: Dict[str, int],
) -> None:
    by_status[status] = by_status.get(status, 0) + 1
    by_priority[priority_clean] = by_priority.get(priority_clean, 0) + 1
    by_assignee[assignee.strip()] = by_assignee.get(assignee.strip(), 0) + 1


def _track_assignment_timing(
    raw: Dict[str, Any],
    status: str,
    now_dt: dt.datetime,
    *,
    counters: Dict[str, Any],
    completion_deltas: List[int],
) -> None:
    due_dt = _to_utc(raw.get("due_date"))
    if due_dt is not None and status not in _TERMINAL_STATUSES and due_dt < now_dt:
        counters["overdue"] += 1

    if status == "pending":
        created_dt = _to_utc(raw.get("created_at"))
        oldest = counters.get("oldest_pending")
        if created_dt is not None and (oldest is None or created_dt < oldest):
            counters["oldest_pending"] = created_dt

    if status != "completed":
        return
    created_dt = _to_utc(raw.get("created_at"))
    completed_dt = _to_utc(raw.get("completed_at"))
    if created_dt is None or completed_dt is None:
        return
    delta_ms = int((completed_dt - created_dt).total_seconds() * 1000)
    if delta_ms >= 0:
        completion_deltas.append(delta_ms)


def _accumulate_assignment_row(
    raw: Dict[str, Any],
    *,
    now_dt: dt.datetime,
    by_status: Dict[str, int],
    by_priority: Dict[str, int],
    by_assignee: Dict[str, int],
    completion_deltas: List[int],
    counters: Dict[str, Any],
) -> None:
    status = raw.get("status")
    if not isinstance(status, str) or status.strip().lower() not in VALID_STATUSES:
        counters["skipped"] += 1
        return
    priority = raw.get("priority")
    priority_clean = priority.strip().lower() if isinstance(priority, str) else "normal"
    if priority_clean not in VALID_PRIORITIES:
        priority_clean = "normal"
    assignee = raw.get("assignee")
    if not isinstance(assignee, str) or not assignee.strip():
        counters["skipped"] += 1
        return

    counters["considered"] += 1
    _accumulate_assignment_counts(
        status, priority_clean, assignee,
        by_status=by_status, by_priority=by_priority, by_assignee=by_assignee,
    )
    _track_assignment_timing(
        raw, status, now_dt, counters=counters, completion_deltas=completion_deltas,
    )


def default_summarize_review_assignments(
    assignments: Iterable[Any],
    *,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Compute aggregate stats over a list of assignment dicts.

    Returns::

        {
            "total": int,
            "considered_count": int,
            "skipped_count": int,
            "by_status": {status: count, ...},
            "by_priority": {priority: count, ...},
            "by_assignee": {assignee: count, ...},
            "overdue_count": int,
            "completion_ms": {count, mean, min, max} | None,
            "oldest_pending_at": iso str | None,
        }
    """
    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    total = 0
    counters: Dict[str, Any] = {
        "considered": 0,
        "skipped": 0,
        "overdue": 0,
        "oldest_pending": None,
    }
    by_status: Dict[str, int] = {}
    by_priority: Dict[str, int] = {}
    by_assignee: Dict[str, int] = {}
    completion_deltas: List[int] = []

    for raw in assignments or []:
        total += 1
        if not isinstance(raw, dict):
            counters["skipped"] += 1
            continue
        _accumulate_assignment_row(
            raw,
            now_dt=now_dt,
            by_status=by_status,
            by_priority=by_priority,
            by_assignee=by_assignee,
            completion_deltas=completion_deltas,
            counters=counters,
        )

    completion_block: Optional[Dict[str, Any]] = None
    if completion_deltas:
        completion_block = {
            "count": len(completion_deltas),
            "mean": round(sum(completion_deltas) / len(completion_deltas), 3),
            "min": min(completion_deltas),
            "max": max(completion_deltas),
        }

    return {
        "total": total,
        "considered_count": counters["considered"],
        "skipped_count": counters["skipped"],
        "by_status": by_status,
        "by_priority": by_priority,
        "by_assignee": by_assignee,
        "overdue_count": counters["overdue"],
        "completion_ms": completion_block,
        "oldest_pending_at": _iso(counters.get("oldest_pending")),
    }


def _validate_transition(current: str, new: str) -> bool:
    """Allowed status transitions.

    ``pending → in_review → completed`` is the happy path.
    ``canceled`` is reachable from pending/in_review. Same-state
    transitions are noops (allowed, but no history entry).
    """
    if current == new:
        return True
    table = {
        "pending": {"in_review", "canceled"},
        "in_review": {"completed", "canceled", "pending"},
        "completed": set(),       # terminal, only re-open via reassign
        "canceled": {"pending"},  # un-cancel reopens as pending
    }
    return new in table.get(current, set())


class ReviewAssignmentService:
    """Persist review assignments, list/filter, track status + reassign."""

    DEFAULT_COLLECTION = "review_assignments"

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

    @staticmethod
    def _status_side_effects(current: str, new_status: str, ts: str) -> Dict[str, Any]:
        effects: Dict[str, Any] = {}
        if new_status == "completed":
            effects["completed_at"] = ts
        if current == "completed" and new_status != "completed":
            effects["completed_at"] = None
        return effects

    @staticmethod
    def _append_status_history(
        doc: Dict[str, Any],
        current: str,
        new_status: str,
        actor: Optional[str],
        note: Optional[str],
        ts: str,
    ) -> List[Dict[str, Any]]:
        history = list(doc.get("status_history") or [])
        if current != new_status:
            history.append({
                "from": current,
                "to": new_status,
                "actor": str(actor).strip() if not _blank(actor) else None,
                "note": str(note).strip() if not _blank(note) else None,
                "timestamp": ts,
            })
        return history

    # -------------------- write --------------------

    def create_assignment(
        self,
        *,
        question_set_id: Any,
        assignee: Any,
        assigner: Any = None,
        priority: Any = "normal",
        due_date: Any = None,
        topic_name: Any = None,
        qa_ids: Any = None,
        notes: Any = None,
        assignment_id: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        built = default_build_review_assignment(
            question_set_id=question_set_id,
            assignee=assignee,
            assigner=assigner,
            priority=priority,
            due_date=due_date,
            topic_name=topic_name,
            qa_ids=qa_ids,
            notes=notes,
            assignment_id=assignment_id,
            now=now,
        )
        if built.get("skipped_reason") is not None or not built.get("entry"):
            return {
                "created": False,
                "assignment": None,
                "skipped_reason": built.get("skipped_reason"),
            }
        entry = built["entry"]
        col = self._collection()
        existing = col.find_one({"assignment_id": entry["assignment_id"]})
        if existing is not None:
            return {
                "created": False,
                "assignment": {k: v for k, v in existing.items() if k != "_id"},
                "skipped_reason": "assignment_id_exists",
            }
        col.insert_one(entry)
        stored = col.find_one({"assignment_id": entry["assignment_id"]}) or entry
        return {
            "created": True,
            "assignment": {k: v for k, v in stored.items() if k != "_id"},
            "skipped_reason": None,
        }

    # -------------------- read --------------------

    def list_assignments(
        self,
        *,
        assignee: Optional[str] = None,
        question_set_id: Optional[str] = None,
        status: Optional[str] = None,
        priority: Optional[str] = None,
        assigner: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(assignee):
            query["assignee"] = str(assignee).strip()
        if not _blank(question_set_id):
            query["question_set_id"] = str(question_set_id).strip()
        if not _blank(status):
            ss = str(status).strip().lower()
            if ss not in VALID_STATUSES:
                raise ValueError(f"status must be one of {VALID_STATUSES}")
            query["status"] = ss
        if not _blank(priority):
            pp = str(priority).strip().lower()
            if pp not in VALID_PRIORITIES:
                raise ValueError(f"priority must be one of {VALID_PRIORITIES}")
            query["priority"] = pp
        if not _blank(assigner):
            query["assigner"] = str(assigner).strip()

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

        # Sort: priority desc (urgent first), then created_at asc (oldest first).
        docs.sort(
            key=lambda d: (
                -_PRIORITY_ORDER.get(d.get("priority", "normal"), 1),
                d.get("created_at") or "",
            )
        )
        docs = docs[:limit_n]
        return {
            "assignments": docs,
            "count": len(docs),
            "query": {
                "assignee": query.get("assignee"),
                "question_set_id": query.get("question_set_id"),
                "status": query.get("status"),
                "priority": query.get("priority"),
                "assigner": query.get("assigner"),
                "limit": limit_n,
            },
        }

    def get_assignment(self, assignment_id: str) -> Dict[str, Any]:
        if _blank(assignment_id):
            raise ValueError(ERR_ASSIGNMENT_ID_REQUIRED)
        doc = self._collection().find_one({"assignment_id": assignment_id})
        if doc is None:
            return {"found": False, "assignment": None}
        return {
            "found": True,
            "assignment": {k: v for k, v in doc.items() if k != "_id"},
        }

    # -------------------- transitions --------------------

    def update_status(
        self,
        *,
        assignment_id: str,
        new_status: str,
        actor: Optional[str] = None,
        note: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        if _blank(assignment_id):
            raise ValueError(ERR_ASSIGNMENT_ID_REQUIRED)
        if not isinstance(new_status, str):
            raise ValueError(f"new_status must be one of {VALID_STATUSES}")
        ss = new_status.strip().lower()
        if ss not in VALID_STATUSES:
            raise ValueError(f"new_status must be one of {VALID_STATUSES}")

        col = self._collection()
        doc = col.find_one({"assignment_id": assignment_id})
        if doc is None:
            return {"updated": False, "skipped_reason": "not_found", "assignment": None}

        current = doc.get("status", "pending")
        if not _validate_transition(current, ss):
            return {
                "updated": False,
                "skipped_reason": "invalid_transition",
                "assignment": {k: v for k, v in doc.items() if k != "_id"},
            }

        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
        ts = _iso(now_dt)

        updates: Dict[str, Any] = {"status": ss, "updated_at": ts}
        updates.update(self._status_side_effects(current, ss, ts))
        updates["status_history"] = self._append_status_history(
            doc, current, ss, actor, note, ts,
        )

        col.update_one({"assignment_id": assignment_id}, {"$set": updates})
        stored = col.find_one({"assignment_id": assignment_id})
        return {
            "updated": True,
            "skipped_reason": "noop" if current == ss else None,
            "assignment": {k: v for k, v in (stored or {}).items() if k != "_id"},
        }

    def reassign(
        self,
        *,
        assignment_id: str,
        new_assignee: str,
        actor: Optional[str] = None,
        note: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        if _blank(assignment_id):
            raise ValueError(ERR_ASSIGNMENT_ID_REQUIRED)
        if _blank(new_assignee):
            raise ValueError("new_assignee must be a non-blank string")

        col = self._collection()
        doc = col.find_one({"assignment_id": assignment_id})
        if doc is None:
            return {"updated": False, "skipped_reason": "not_found", "assignment": None}

        current_status = doc.get("status", "pending")
        if current_status in _TERMINAL_STATUSES:
            return {
                "updated": False,
                "skipped_reason": "terminal_status",
                "assignment": {k: v for k, v in doc.items() if k != "_id"},
            }

        old_assignee = doc.get("assignee")
        new_name = str(new_assignee).strip()
        if old_assignee == new_name:
            return {
                "updated": False,
                "skipped_reason": "noop",
                "assignment": {k: v for k, v in doc.items() if k != "_id"},
            }

        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
        ts = _iso(now_dt)

        history = list(doc.get("status_history") or [])
        history.append({
            "from": current_status,
            "to": current_status,
            "actor": str(actor).strip() if not _blank(actor) else None,
            "note": (str(note).strip() if not _blank(note)
                     else f"reassigned from {old_assignee} to {new_name}"),
            "timestamp": ts,
            "reassigned_from": old_assignee,
            "reassigned_to": new_name,
        })

        col.update_one({"assignment_id": assignment_id}, {"$set": {
            "assignee": new_name,
            "updated_at": ts,
            "status_history": history,
        }})
        stored = col.find_one({"assignment_id": assignment_id})
        return {
            "updated": True,
            "skipped_reason": None,
            "assignment": {k: v for k, v in (stored or {}).items() if k != "_id"},
        }

    # -------------------- summary --------------------

    def summarize(
        self,
        *,
        assignee: Optional[str] = None,
        question_set_id: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(assignee):
            query["assignee"] = str(assignee).strip()
        if not _blank(question_set_id):
            query["question_set_id"] = str(question_set_id).strip()
        docs = list(self._collection().find(query))
        summary = default_summarize_review_assignments(docs, now=now)
        summary["filter"] = {
            "assignee": query.get("assignee"),
            "question_set_id": query.get("question_set_id"),
        }
        return summary
