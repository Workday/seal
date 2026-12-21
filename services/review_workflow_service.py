"""Review approval/rejection workflow (ADR-011 deferred phase).

State machine over the ``ReviewStatus`` value object from the SME
review bounded context, plus a per-document audit trail of every
status transition. Pure functions handle the state-machine decision
and progress aggregation; the service layer persists outcomes to the
collection that stores Q/A pairs (default: ``generated_qna``).

Status values::

    pending | in_review | approved | rejected | needs_revision

Actions (name → semantics)::

    start_review      — pick up a pending/revision-requested item
    approve           — mark the item approved
    reject            — mark the item rejected
    request_revision  — send back for revision
    reset             — undo a decision, return to pending

Anything outside the state-machine table is refused with
``skipped_reason=invalid_transition``; anything structurally wrong
(unknown action, malformed input) returns
``skipped_reason=unknown_action`` / ``input_missing`` so the caller
can branch on the reason rather than parsing a message.

Pure data + stdlib only — no LLM, no Mongo, no NumPy at module level.
Keeps the import graph free of ``databricks_langchain`` so the tests
run in the same sandbox as iter 54-59 services.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


VALID_STATUSES = (
    "pending",
    "in_review",
    "approved",
    "rejected",
    "needs_revision",
)

# Allowed (current_status, action) → next_status
_TRANSITIONS: Dict[tuple, str] = {
    ("pending", "start_review"): "in_review",
    ("pending", "approve"): "approved",
    ("pending", "reject"): "rejected",
    ("pending", "request_revision"): "needs_revision",
    ("in_review", "approve"): "approved",
    ("in_review", "reject"): "rejected",
    ("in_review", "request_revision"): "needs_revision",
    ("in_review", "reset"): "pending",
    ("approved", "request_revision"): "needs_revision",
    ("approved", "reset"): "pending",
    ("rejected", "request_revision"): "needs_revision",
    ("rejected", "reset"): "pending",
    ("needs_revision", "start_review"): "in_review",
    ("needs_revision", "approve"): "approved",
    ("needs_revision", "reject"): "rejected",
    ("needs_revision", "reset"): "pending",
    # Idempotent same-to-same transitions — bulk callers may retry
    # "approve all" over a mix; a re-approve should be a noop, not an
    # error. The noop branch in ``default_review_workflow_decision``
    # suppresses the audit entry so these don't pollute the trail.
    ("pending", "reset"): "pending",
    ("in_review", "start_review"): "in_review",
    ("approved", "approve"): "approved",
    ("rejected", "reject"): "rejected",
    ("needs_revision", "request_revision"): "needs_revision",
}

VALID_ACTIONS = tuple(sorted({k[1] for k in _TRANSITIONS}))


# ----------------------------------------------------------------------
# Input coercion
# ----------------------------------------------------------------------

def _now_iso(now: Any = None) -> str:
    if now is None:
        now = datetime.now(timezone.utc)
    if isinstance(now, datetime):
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.isoformat()
    return str(now)


def _normalise_status(value: Any) -> str:
    """Coerce any input to a valid status; unknowns become ``pending``."""
    if value is None:
        return "pending"
    s = str(value).strip().lower()
    if s in VALID_STATUSES:
        return s
    return "pending"


def _normalise_action(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if s in VALID_ACTIONS:
        return s
    return None


def _normalise_reviewer(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


def _normalise_note(value: Any) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip()
    return s or None


# ----------------------------------------------------------------------
# Pure decision function
# ----------------------------------------------------------------------

def default_review_workflow_decision(
    current_status: Any,
    action: Any,
    *,
    reviewer: Any = None,
    note: Any = None,
    now: Any = None,
) -> Dict[str, Any]:
    """Compute the outcome of applying ``action`` to ``current_status``.

    Returns a dict with the decision, an audit entry when a transition
    occurred, and (when applicable) a ``skipped_reason`` explaining
    why the transition was refused or treated as a noop.

    The audit entry is shaped like the ``Modification`` value object
    from ADR-011:
    ``{field_name, old_value, new_value, modified_by, timestamp}``
    with two extra keys (``action``, ``note``) so operators can tell
    why the change happened without having to diff two rows.
    """
    normalised_current = _normalise_status(current_status)
    normalised_action = _normalise_action(action)
    reviewer_id = _normalise_reviewer(reviewer)
    timestamp = _now_iso(now)
    note_s = _normalise_note(note)

    if normalised_action is None:
        return {
            "allowed": False,
            "status_before": normalised_current,
            "status_after": normalised_current,
            "action": str(action).strip() if isinstance(action, str) else action,
            "reviewer": reviewer_id,
            "note": note_s,
            "timestamp": timestamp,
            "audit_entry": None,
            "skipped_reason": "unknown_action",
        }

    next_status = _TRANSITIONS.get((normalised_current, normalised_action))
    if next_status is None:
        return {
            "allowed": False,
            "status_before": normalised_current,
            "status_after": normalised_current,
            "action": normalised_action,
            "reviewer": reviewer_id,
            "note": note_s,
            "timestamp": timestamp,
            "audit_entry": None,
            "skipped_reason": "invalid_transition",
        }

    if next_status == normalised_current:
        # Idempotent ask — same-to-same transition. Allowed but no audit.
        return {
            "allowed": True,
            "status_before": normalised_current,
            "status_after": next_status,
            "action": normalised_action,
            "reviewer": reviewer_id,
            "note": note_s,
            "timestamp": timestamp,
            "audit_entry": None,
            "skipped_reason": "noop",
        }

    audit_entry = {
        "field_name": "review_status",
        "old_value": normalised_current,
        "new_value": next_status,
        "modified_by": reviewer_id,
        "action": normalised_action,
        "note": note_s,
        "timestamp": timestamp,
    }
    return {
        "allowed": True,
        "status_before": normalised_current,
        "status_after": next_status,
        "action": normalised_action,
        "reviewer": reviewer_id,
        "note": note_s,
        "timestamp": timestamp,
        "audit_entry": audit_entry,
        "skipped_reason": None,
    }


# ----------------------------------------------------------------------
# Pure progress aggregation
# ----------------------------------------------------------------------

def default_review_workflow_progress(items: Any) -> Dict[str, Any]:
    """Aggregate review-status counts over a list of Q/A records.

    Each item may carry a ``review_status`` field; missing/unknown
    values default to ``pending`` so items that have never been
    touched still count toward the total. Returns per-status counts,
    percent of total per status, a resolved/pending split, and a
    percent-approved convenience metric for dashboards.

    ``skipped_reason`` is set when the input is not a list
    (``input_missing``) or when the list is empty (``empty_items``);
    the counts dict is still returned so UIs can render a zero-state
    without branching.
    """
    if not isinstance(items, list):
        return _empty_progress("input_missing")

    counts = Counter({s: 0 for s in VALID_STATUSES})
    total = 0
    for entry in items:
        if not isinstance(entry, dict):
            continue
        total += 1
        status = _normalise_status(entry.get("review_status"))
        counts[status] += 1

    if total == 0:
        return _empty_progress("empty_items")

    approved = counts["approved"]
    rejected = counts["rejected"]
    revision = counts["needs_revision"]
    resolved = approved + rejected + revision
    percent_by_status = {
        s: round(counts[s] / total, 4) for s in VALID_STATUSES
    }
    return {
        "total": total,
        "counts": dict(counts),
        "percent_by_status": percent_by_status,
        "pending_count": counts["pending"] + counts["in_review"],
        "resolved_count": resolved,
        "percent_resolved": round(resolved / total, 4),
        "percent_approved": round(approved / total, 4),
        "skipped_reason": None,
    }


def _empty_progress(reason: str) -> Dict[str, Any]:
    return {
        "total": 0,
        "counts": {s: 0 for s in VALID_STATUSES},
        "percent_by_status": {s: 0.0 for s in VALID_STATUSES},
        "pending_count": 0,
        "resolved_count": 0,
        "percent_resolved": 0.0,
        "percent_approved": 0.0,
        "skipped_reason": reason,
    }


# ----------------------------------------------------------------------
# Service layer
# ----------------------------------------------------------------------

class ReviewWorkflowService:
    """Persist approval decisions to the generated_qna collection.

    Every status-changing call reads the current doc, computes a
    decision via the pure function, and (if allowed) writes back the
    new ``review_status``/``last_reviewed_at``/``last_reviewed_by``
    fields alongside the appended ``review_audit_log`` entry. Lookup
    tries ``_id`` (both as ObjectId and raw string) and falls back to
    ``qa_id`` so callers with either identifier style work.
    """

    DEFAULT_COLLECTION = "generated_qna"

    def __init__(self, db=None, collection_name: Optional[str] = None):
        self.collection_name = collection_name or self.DEFAULT_COLLECTION
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _collection(self):
        return self._db.get_collection(self.collection_name)

    def _lookup_by_id(self, qa_id: str) -> Optional[Dict[str, Any]]:
        col = self._collection()
        queries: List[Dict[str, Any]] = []
        try:
            from bson import ObjectId  # type: ignore

            try:
                queries.append({"_id": ObjectId(qa_id)})
            except Exception:
                pass
        except Exception:
            pass
        queries.append({"_id": qa_id})
        queries.append({"qa_id": qa_id})
        for q in queries:
            doc = col.find_one(q)
            if doc is not None:
                return doc
        return None

    # ------------------------------------------------------------------
    # Single-item apply
    # ------------------------------------------------------------------

    def apply_action(
        self,
        *,
        qa_id: str,
        action: str,
        reviewer: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        qa_id_s = qa_id.strip() if isinstance(qa_id, str) else ""
        if not qa_id_s:
            raise ValueError("qa_id is required")
        if not isinstance(action, str) or not action.strip():
            raise ValueError("action is required")

        doc = self._lookup_by_id(qa_id_s)
        if doc is None:
            decision = default_review_workflow_decision(
                None, action, reviewer=reviewer, note=note,
            )
            return {
                "qa_id": qa_id_s,
                "applied": False,
                "decision": decision,
                "skipped_reason": "not_found",
            }

        decision = default_review_workflow_decision(
            doc.get("review_status"),
            action,
            reviewer=reviewer,
            note=note,
        )
        if not decision["allowed"] or decision["audit_entry"] is None:
            return {
                "qa_id": qa_id_s,
                "applied": False,
                "decision": decision,
                "skipped_reason": decision["skipped_reason"],
            }

        audit_log = list(doc.get("review_audit_log") or [])
        audit_log.append(decision["audit_entry"])
        col = self._collection()
        col.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "review_status": decision["status_after"],
                "last_reviewed_at": decision["timestamp"],
                "last_reviewed_by": decision["reviewer"],
                "review_audit_log": audit_log,
            }},
        )
        return {
            "qa_id": qa_id_s,
            "applied": True,
            "decision": decision,
            "skipped_reason": None,
        }

    # ------------------------------------------------------------------
    # Bulk apply
    # ------------------------------------------------------------------

    def _bulk_apply_one(
        self,
        qa_id: Any,
        action: str,
        reviewer: Optional[str],
        note: Optional[str],
    ) -> Dict[str, Any]:
        try:
            return self.apply_action(
                qa_id=qa_id if isinstance(qa_id, str) else str(qa_id),
                action=action,
                reviewer=reviewer,
                note=note,
            )
        except ValueError as exc:
            return {
                "qa_id": str(qa_id) if qa_id is not None else None,
                "applied": False,
                "decision": None,
                "skipped_reason": str(exc),
            }

    def bulk_apply(
        self,
        *,
        qa_ids: List[str],
        action: str,
        reviewer: Optional[str] = None,
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not isinstance(qa_ids, list) or not qa_ids:
            raise ValueError("qa_ids must be a non-empty list")
        if not isinstance(action, str) or not action.strip():
            raise ValueError("action is required")

        results: List[Dict[str, Any]] = []
        applied = 0
        skipped = 0
        per_reason: Counter = Counter()

        for qa_id in qa_ids:
            results.append(self._bulk_apply_one(qa_id, action, reviewer, note))
            r = results[-1]
            if r.get("applied"):
                applied += 1
            else:
                skipped += 1
                per_reason[r.get("skipped_reason") or "unknown"] += 1

        return {
            "action": action,
            "reviewer": _normalise_reviewer(reviewer),
            "total": len(qa_ids),
            "applied_count": applied,
            "skipped_count": skipped,
            "skipped_by_reason": dict(per_reason),
            "results": results,
        }

    # ------------------------------------------------------------------
    # Progress & audit-trail reads
    # ------------------------------------------------------------------

    def get_progress_for_set(
        self,
        *,
        question_set_id: str,
        user_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        qsid = (
            question_set_id.strip()
            if isinstance(question_set_id, str) else ""
        )
        if not qsid:
            raise ValueError("question_set_id is required")
        query: Dict[str, Any] = {"question_set_id": qsid}
        if user_name is not None:
            un_raw = str(user_name).strip()
            if not un_raw:
                raise ValueError("user_name must not be blank when supplied")
            query["user_name"] = un_raw
        col = self._collection()
        items = list(col.find(query, {"review_status": 1, "_id": 0}))
        progress = default_review_workflow_progress(items)
        progress["question_set_id"] = qsid
        if "user_name" in query:
            progress["user_name"] = query["user_name"]
        return progress

    def get_audit_trail(self, *, qa_id: str) -> Dict[str, Any]:
        qa_id_s = qa_id.strip() if isinstance(qa_id, str) else ""
        if not qa_id_s:
            raise ValueError("qa_id is required")
        doc = self._lookup_by_id(qa_id_s)
        if doc is None:
            return {
                "qa_id": qa_id_s,
                "review_status": None,
                "audit_log": [],
                "skipped_reason": "not_found",
            }
        return {
            "qa_id": qa_id_s,
            "review_status": _normalise_status(doc.get("review_status")),
            "audit_log": list(doc.get("review_audit_log") or []),
            "last_reviewed_at": doc.get("last_reviewed_at"),
            "last_reviewed_by": doc.get("last_reviewed_by"),
            "skipped_reason": None,
        }
