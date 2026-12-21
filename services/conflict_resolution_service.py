"""Conflict resolution for concurrent edits (ADR-011 deferred phase).

Provides optimistic-concurrency control for bulk review edits. The
client captures a ``base_snapshot`` when they open an edit form (the
field values they saw). When they submit, the service compares

    base_snapshot[field]  <-- what the editor thought was there
    current_doc[field]    <-- what is actually in Mongo right now
    proposed_updates[field] <-- what the editor wants to set

and classifies each proposed field as:

  - ``noop``     proposed == current (nothing to do)
  - ``safe``     base == current, and proposed differs from current
  - ``conflict`` base != current (someone else already changed it)

Strategies for what to do with conflicts:

  - ``reject``         any conflict aborts the whole update
  - ``override``       proposed wins (last-writer-wins)
  - ``keep_current``   conflicts drop proposed; safe updates go through
  - ``merge_preferred`` per-field policy via ``preferred_by``

The service also persists each conflict event to a ``conflict_log``
collection for audit so operators can see why an update was partial.

Module is stdlib-only — no ``databricks_langchain`` / NumPy / NetworkX.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_detect_conflicts",
    "default_resolve_conflicts",
    "ConflictResolutionService",
    "VALID_STRATEGIES",
    "VALID_OUTCOMES",
]


VALID_STRATEGIES = ("reject", "override", "keep_current", "merge_preferred")
VALID_OUTCOMES = ("applied", "partial", "rejected", "noop")

_PREFERRED_SOURCES = ("proposed", "current")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(value: Optional[dt.datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def default_detect_conflicts(
    base_snapshot: Any,
    current_doc: Any,
    proposed_updates: Any,
    *,
    fields_to_check: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Classify each proposed field as noop/safe/conflict.

    Returns::

        {
          "has_conflict": bool,
          "conflicts": [{"field", "base_value", "current_value", "proposed_value"}, ...],
          "safe_updates": {field: proposed_value, ...},
          "noop_fields": [field, ...],
          "skipped_reason": None | "base_snapshot_missing" | "current_missing" |
                            "proposed_missing" | "no_changes"
        }
    """
    if not isinstance(base_snapshot, dict):
        return {
            "has_conflict": False,
            "conflicts": [],
            "safe_updates": {},
            "noop_fields": [],
            "skipped_reason": "base_snapshot_missing",
        }
    if not isinstance(current_doc, dict):
        return {
            "has_conflict": False,
            "conflicts": [],
            "safe_updates": {},
            "noop_fields": [],
            "skipped_reason": "current_missing",
        }
    if not isinstance(proposed_updates, dict) or not proposed_updates:
        return {
            "has_conflict": False,
            "conflicts": [],
            "safe_updates": {},
            "noop_fields": [],
            "skipped_reason": "proposed_missing",
        }

    if fields_to_check is not None:
        candidates = [f for f in fields_to_check if f in proposed_updates]
    else:
        candidates = list(proposed_updates.keys())

    conflicts: List[Dict[str, Any]] = []
    safe: Dict[str, Any] = {}
    noops: List[str] = []

    for field in candidates:
        proposed_value = proposed_updates[field]
        current_value = current_doc.get(field)
        base_value = base_snapshot.get(field)

        if proposed_value == current_value:
            noops.append(field)
            continue

        if base_value == current_value:
            safe[field] = proposed_value
            continue

        conflicts.append({
            "field": field,
            "base_value": base_value,
            "current_value": current_value,
            "proposed_value": proposed_value,
        })

    if not conflicts and not safe and not noops:
        return {
            "has_conflict": False,
            "conflicts": [],
            "safe_updates": {},
            "noop_fields": [],
            "skipped_reason": "no_changes",
        }

    return {
        "has_conflict": bool(conflicts),
        "conflicts": conflicts,
        "safe_updates": safe,
        "noop_fields": noops,
        "skipped_reason": None,
    }


def _resolve_single_conflict(
    raw: Dict[str, Any],
    strategy: str,
    preferred_by: Optional[Dict[str, str]],
) -> Tuple[Optional[str], Any, Optional[Dict[str, Any]]]:
    """Return (field, resolved_value, rejected_entry). One of resolved/rejected is set."""
    field = raw.get("field")
    if not isinstance(field, str) or not field.strip():
        return None, None, None
    base = raw.get("base_value")
    current = raw.get("current_value")
    proposed = raw.get("proposed_value")
    rejected_entry = {
        "field": field,
        "base_value": base,
        "current_value": current,
        "proposed_value": proposed,
    }

    if strategy == "reject":
        rejected_entry["reason"] = "strategy_reject"
        return field, None, rejected_entry
    if strategy == "override":
        return field, proposed, None
    if strategy == "keep_current":
        rejected_entry["reason"] = "keep_current"
        return field, None, rejected_entry

    pref_map = preferred_by if isinstance(preferred_by, dict) else {}
    pick = pref_map.get(field, "current")
    if not isinstance(pick, str):
        pick = "current"
    pick = pick.strip().lower()
    if pick == "proposed":
        return field, proposed, None
    reason = "merge_kept_current" if pick == "current" else "merge_unknown_preference"
    rejected_entry["reason"] = reason
    return field, None, rejected_entry


def default_resolve_conflicts(
    conflicts: Iterable[Any],
    strategy: str,
    *,
    preferred_by: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Apply a resolution strategy to a conflict list.

    Returns::

        {
          "resolved": {field: value, ...},       # updates to write
          "rejected": [{field, base, current, proposed, reason}, ...],
          "strategy": str,
        }
    """
    if not isinstance(strategy, str) or strategy not in VALID_STRATEGIES:
        raise ValueError(f"strategy must be one of {VALID_STRATEGIES}")

    resolved: Dict[str, Any] = {}
    rejected: List[Dict[str, Any]] = []

    for raw in conflicts or []:
        if not isinstance(raw, dict):
            continue
        field, value, rejected_entry = _resolve_single_conflict(
            raw, strategy, preferred_by,
        )
        if field is None:
            continue
        if rejected_entry is not None:
            rejected.append(rejected_entry)
        else:
            resolved[field] = value

    return {
        "resolved": resolved,
        "rejected": rejected,
        "strategy": strategy,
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


def _since_iso_from_value(since: Any) -> Optional[str]:
    if since is None or (isinstance(since, str) and since.strip() == ""):
        return None
    if isinstance(since, dt.datetime):
        since_dt = (
            since.replace(tzinfo=dt.timezone.utc)
            if since.tzinfo is None
            else since.astimezone(dt.timezone.utc)
        )
        return _iso(since_dt)
    if isinstance(since, str):
        return since.strip()
    return None


def _accumulate_conflict_log_doc(
    doc: Dict[str, Any],
    by_strategy: Dict[str, int],
    by_editor: Dict[str, int],
    by_field: Dict[str, int],
) -> Tuple[int, int]:
    total_conflicts = 0
    total_rejected = 0
    strat = doc.get("strategy") or "unknown"
    by_strategy[strat] = by_strategy.get(strat, 0) + 1
    editor = doc.get("editor") or "(anonymous)"
    by_editor[editor] = by_editor.get(editor, 0) + 1
    for c in doc.get("conflicts") or []:
        if isinstance(c, dict):
            f = c.get("field")
            if isinstance(f, str) and f.strip():
                by_field[f] = by_field.get(f, 0) + 1
            total_conflicts += 1
    rej = doc.get("rejected") or []
    if isinstance(rej, list):
        total_rejected += len(rej)
    return total_conflicts, total_rejected


def _validate_apply_update_inputs(
    source_collection: str,
    doc_filter: Dict[str, Any],
    strategy: str,
    base_snapshot: Dict[str, Any],
    proposed_updates: Dict[str, Any],
) -> None:
    if _blank(source_collection):
        raise ValueError("source_collection must be a non-blank string")
    if not isinstance(doc_filter, dict) or not doc_filter:
        raise ValueError("doc_filter must be a non-empty dict")
    if not isinstance(strategy, str) or strategy not in VALID_STRATEGIES:
        raise ValueError(f"strategy must be one of {VALID_STRATEGIES}")
    if not isinstance(base_snapshot, dict):
        raise ValueError("base_snapshot must be a dict")
    if not isinstance(proposed_updates, dict) or not proposed_updates:
        raise ValueError("proposed_updates must be a non-empty dict")


class ConflictResolutionService:
    """Apply optimistic-concurrency updates and log any conflicts."""

    DEFAULT_LOG_COLLECTION = "conflict_log"

    def __init__(
        self,
        db=None,
        log_collection_name: Optional[str] = None,
    ):
        self.log_collection_name = log_collection_name or self.DEFAULT_LOG_COLLECTION
        if db is None:
            from mongo_db import MongoDB  # type: ignore

            self._db = MongoDB()
        else:
            self._db = db

    @property
    def db(self):
        return self._db

    def _log_collection(self):
        return self._db.get_collection(self.log_collection_name)

    # -------------------- main entry --------------------

    def _doc_snapshot(self, doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def _build_apply_result(
        self,
        *,
        outcome: str,
        final_updates: Dict[str, Any],
        detection: Dict[str, Any],
        resolution: Dict[str, Any],
        current: Dict[str, Any],
        stored: Optional[Dict[str, Any]],
        skipped_reason: Optional[str],
        log_id: Optional[str],
    ) -> Dict[str, Any]:
        doc_after = stored if stored is not None else current
        return {
            "outcome": outcome,
            "applied_updates": dict(final_updates),
            "conflicts": list(detection["conflicts"]),
            "rejected": list(resolution["rejected"]),
            "skipped_reason": skipped_reason,
            "doc_snapshot_after": self._doc_snapshot(doc_after),
            "log_id": log_id,
        }

    def _maybe_log_conflict(
        self,
        *,
        has_conflict: bool,
        source_collection: str,
        doc_filter: Dict[str, Any],
        strategy: str,
        editor: Optional[str],
        note: Optional[str],
        detection: Dict[str, Any],
        resolution: Dict[str, Any],
        final_updates: Dict[str, Any],
        ts: str,
    ) -> Optional[str]:
        if not has_conflict:
            return None
        log_id = str(uuid.uuid4())
        self._log_collection().insert_one({
            "log_id": log_id,
            "source_collection": source_collection,
            "doc_filter": doc_filter,
            "strategy": strategy,
            "editor": str(editor).strip() if not _blank(editor) else None,
            "note": str(note).strip() if not _blank(note) else None,
            "conflicts": list(detection["conflicts"]),
            "rejected": list(resolution["rejected"]),
            "applied_updates": dict(final_updates),
            "timestamp": ts,
        })
        return log_id

    def apply_update(
        self,
        *,
        source_collection: str,
        doc_filter: Dict[str, Any],
        base_snapshot: Dict[str, Any],
        proposed_updates: Dict[str, Any],
        strategy: str = "reject",
        preferred_by: Optional[Dict[str, str]] = None,
        editor: Optional[str] = None,
        fields_to_check: Optional[Iterable[str]] = None,
        note: Optional[str] = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        """Detect conflicts against current doc and apply per strategy.

        Returns ``{outcome, applied_updates, conflicts, rejected, skipped_reason,
        doc_snapshot_after, log_id}``. ``outcome`` is one of
        ``applied``, ``partial``, ``rejected``, ``noop``.
        """
        _validate_apply_update_inputs(
            source_collection, doc_filter, strategy, base_snapshot, proposed_updates,
        )

        source = self._db.get_collection(source_collection)
        current = source.find_one(doc_filter)
        if current is None:
            return self._build_apply_result(
                outcome="rejected",
                final_updates={},
                detection={"conflicts": []},
                resolution={"rejected": []},
                current={},
                stored=None,
                skipped_reason="document_not_found",
                log_id=None,
            )

        detection = default_detect_conflicts(
            base_snapshot,
            current,
            proposed_updates,
            fields_to_check=fields_to_check,
        )
        if detection["skipped_reason"] == "no_changes":
            return self._build_apply_result(
                outcome="noop",
                final_updates={},
                detection=detection,
                resolution={"rejected": []},
                current=current,
                stored=current,
                skipped_reason="no_changes",
                log_id=None,
            )

        resolution = default_resolve_conflicts(
            detection["conflicts"], strategy, preferred_by=preferred_by
        )

        final_updates: Dict[str, Any] = {}
        final_updates.update(detection["safe_updates"])
        final_updates.update(resolution["resolved"])

        now_dt = now if isinstance(now, dt.datetime) else _utcnow()
        if now_dt.tzinfo is None:
            now_dt = now_dt.replace(tzinfo=dt.timezone.utc)
        ts = _iso(now_dt)

        has_conflict = detection["has_conflict"]
        log_id = self._maybe_log_conflict(
            has_conflict=has_conflict,
            source_collection=source_collection,
            doc_filter=doc_filter,
            strategy=strategy,
            editor=editor,
            note=note,
            detection=detection,
            resolution=resolution,
            final_updates=final_updates,
            ts=ts,
        )

        # Strategy == reject + any conflict => abort ALL (not just conflicts)
        if strategy == "reject" and has_conflict:
            return self._build_apply_result(
                outcome="rejected",
                final_updates={},
                detection=detection,
                resolution=resolution,
                current=current,
                stored=current,
                skipped_reason="strategy_reject",
                log_id=log_id,
            )

        if not final_updates:
            outcome = "rejected" if has_conflict else "noop"
            return self._build_apply_result(
                outcome=outcome,
                final_updates={},
                detection=detection,
                resolution=resolution,
                current=current,
                stored=current,
                skipped_reason="no_safe_updates" if has_conflict else "no_changes",
                log_id=log_id,
            )

        # Always bump the updated_at so downstream readers see the revision.
        write_payload = dict(final_updates)
        write_payload.setdefault("updated_at", ts)
        source.update_one(doc_filter, {"$set": write_payload})
        stored = source.find_one(doc_filter) or current
        outcome = "partial" if (has_conflict and strategy != "override") else "applied"
        return self._build_apply_result(
            outcome=outcome,
            final_updates=final_updates,
            detection=detection,
            resolution=resolution,
            current=current,
            stored=stored,
            skipped_reason=None,
            log_id=log_id,
        )

    # -------------------- log readout --------------------

    def list_conflicts(
        self,
        *,
        source_collection: Optional[str] = None,
        editor: Optional[str] = None,
        strategy: Optional[str] = None,
        since: Any = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        query: Dict[str, Any] = {}
        if not _blank(source_collection):
            query["source_collection"] = str(source_collection).strip()
        if not _blank(editor):
            query["editor"] = str(editor).strip()
        if not _blank(strategy):
            ss = str(strategy).strip().lower()
            if ss not in VALID_STRATEGIES:
                raise ValueError(f"strategy must be one of {VALID_STRATEGIES}")
            query["strategy"] = ss

        limit_n = _coerce_list_limit(limit)
        since_iso = _since_iso_from_value(since)

        docs: List[Dict[str, Any]] = []
        for doc in self._log_collection().find(query):
            if since_iso is not None:
                doc_ts = doc.get("timestamp")
                if isinstance(doc_ts, str) and doc_ts < since_iso:
                    continue
            docs.append({k: v for k, v in doc.items() if k != "_id"})

        docs.sort(key=lambda d: d.get("timestamp", ""), reverse=True)
        docs = docs[:limit_n]
        return {
            "conflicts": docs,
            "count": len(docs),
            "query": {
                "source_collection": query.get("source_collection"),
                "editor": query.get("editor"),
                "strategy": query.get("strategy"),
                "since": since_iso,
                "limit": limit_n,
            },
        }


    def summarize_conflicts(
        self,
        *,
        source_collection: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Aggregate counts by strategy, editor, and field-under-conflict."""
        query: Dict[str, Any] = {}
        if not _blank(source_collection):
            query["source_collection"] = str(source_collection).strip()

        total = 0
        by_strategy: Dict[str, int] = {}
        by_editor: Dict[str, int] = {}
        by_field: Dict[str, int] = {}
        total_conflicts = 0
        total_rejected = 0

        for doc in self._log_collection().find(query):
            total += 1
            doc_conflicts, doc_rejected = _accumulate_conflict_log_doc(
                doc, by_strategy, by_editor, by_field,
            )
            total_conflicts += doc_conflicts
            total_rejected += doc_rejected

        return {
            "total_log_entries": total,
            "total_field_conflicts": total_conflicts,
            "total_rejected_fields": total_rejected,
            "by_strategy": by_strategy,
            "by_editor": by_editor,
            "by_field": by_field,
            "filter": {"source_collection": query.get("source_collection")},
        }
