"""Schedule rate limiting (ADR-014 deferred phase).

Caps how often a scheduled job can fire inside a sliding time window by
consulting iter 64's ``schedule_history`` log. Complements the other
scheduler subsystems:

- iter 61 conflict detection  -> "will these clash?"  (future)
- iter 64 history             -> "what fired when?"   (past)
- iter 65 notifications       -> "alert me about failures"
- iter 68 pause/resume        -> "suppress until resumed"
- iter 70 rate limits (this)  -> "don't fire more than N per window"

Policies are stored in ``schedule_rate_limit_policies``. Each policy
targets either a specific ``(schedule_kind, schedule_id)`` pair or acts
as a kind-scoped default (``schedule_id is None``). The most specific
match wins when the service resolves which policy applies.

Policy shape::

    {
        "policy_id": str (uuid),
        "schedule_kind": "evaluation" | "suite",
        "schedule_id": str | None,        # None == default for that kind
        "max_executions": int,            # >= 1
        "window_seconds": int,            # >= 1
        "enabled": bool,
        "count_statuses": tuple[str, ...],# which history statuses count
        "severity": "info" | "warning" | "critical",
        "note": str | None,
        "created_by": str | None,
        "created_at": iso Z,
        "updated_at": iso Z,
    }

Optional audit log ``schedule_rate_limit_log`` captures every ``deny``
decision so operators can see *why* a fire was skipped without
reconstructing from ``schedule_history``.

Module is stdlib-only and import-safe without ``apscheduler`` /
``databricks_langchain`` / NetworkX. Pure helpers take plain dicts so
they can be exercised without a Mongo connection.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_decide_rate_limit",
    "default_summarize_rate_decisions",
    "ScheduleRateLimitService",
    "VALID_KINDS",
    "VALID_COUNT_STATUSES",
    "VALID_SEVERITIES",
]


VALID_KINDS = ("evaluation", "suite")
VALID_COUNT_STATUSES = ("success", "failure", "running", "skipped", "timeout")
VALID_SEVERITIES = ("info", "warning", "critical")
_DEFAULT_COUNT_STATUSES = ("success", "failure", "running")


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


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


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _clean_statuses(raw: Any) -> Tuple[str, ...]:
    if raw is None:
        return tuple(_DEFAULT_COUNT_STATUSES)
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return tuple(_DEFAULT_COUNT_STATUSES)
    out: List[str] = []
    seen: set = set()
    for item in items:
        if not isinstance(item, str):
            continue
        t = item.strip().lower()
        if not t or t not in VALID_COUNT_STATUSES or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return tuple(out) if out else tuple(_DEFAULT_COUNT_STATUSES)


def _rate_limit_skipped(
    now_dt,
    window_seconds,
    max_executions,
    statuses,
    skipped_reason: str,
) -> Dict[str, Any]:
    return {
        "allowed": True,
        "action": "allow",
        "now": _iso(now_dt),
        "window_start": None,
        "window_seconds": window_seconds if isinstance(window_seconds, int) else 0,
        "limit": max_executions if isinstance(max_executions, int) else 0,
        "count": 0,
        "remaining": 0,
        "retry_after_seconds": None,
        "skipped_reason": skipped_reason,
        "matched_statuses": list(statuses),
    }


def _count_window_executions(
    history_records,
    statuses,
    window_start,
    now_dt,
) -> tuple:
    count = 0
    counted_times: List[dt.datetime] = []
    for rec in history_records or []:
        if not isinstance(rec, dict):
            continue
        status = rec.get("status")
        if not isinstance(status, str) or status.strip().lower() not in statuses:
            continue
        when = _to_utc(rec.get("trigger_time"))
        if when is None:
            continue
        if when < window_start or when > now_dt:
            continue
        count += 1
        counted_times.append(when)
    return count, counted_times


def default_decide_rate_limit(
    *,
    now: Any = None,
    history_records: Optional[Iterable[Dict[str, Any]]] = None,
    window_seconds: int,
    max_executions: int,
    count_statuses: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Sliding-window rate-limit decision.

    Counts history records whose ``trigger_time`` falls within
    ``[now - window_seconds, now]`` and whose ``status`` is in
    ``count_statuses``. Returns::

        {
            "allowed": bool,
            "action": "allow" | "deny",
            "now": iso,
            "window_start": iso,
            "window_seconds": int,
            "limit": int,
            "count": int,
            "remaining": int,
            "retry_after_seconds": float | None,
            "skipped_reason": None | "invalid_limit" | "invalid_window",
            "matched_statuses": list[str],
        }

    ``retry_after_seconds`` is the time until the oldest counted entry
    falls out of the window (``None`` when under limit).
    """
    now_dt = _to_utc(now) or _utcnow()
    statuses = _clean_statuses(count_statuses)

    if not isinstance(window_seconds, int) or window_seconds <= 0:
        return _rate_limit_skipped(
            now_dt, window_seconds, max_executions, statuses, "invalid_window",
        )
    if not isinstance(max_executions, int) or max_executions < 1:
        return _rate_limit_skipped(
            now_dt, window_seconds, max_executions, statuses, "invalid_limit",
        )

    window_start = now_dt - dt.timedelta(seconds=window_seconds)
    count, counted_times = _count_window_executions(
        history_records, statuses, window_start, now_dt,
    )

    allowed = count < max_executions
    remaining = max(0, max_executions - count)
    retry_after: Optional[float] = None
    if not allowed and counted_times:
        oldest = min(counted_times)
        retry_dt = oldest + dt.timedelta(seconds=window_seconds)
        retry_after = max(0.0, (retry_dt - now_dt).total_seconds())
        retry_after = round(retry_after, 3)

    return {
        "allowed": allowed,
        "action": "allow" if allowed else "deny",
        "now": _iso(now_dt),
        "window_start": _iso(window_start),
        "window_seconds": window_seconds,
        "limit": max_executions,
        "count": count,
        "remaining": remaining,
        "retry_after_seconds": retry_after,
        "skipped_reason": None,
        "matched_statuses": list(statuses),
    }


def _accumulate_rate_decision_entry(
    entry: Dict[str, Any],
    *,
    by_kind: Dict[str, int],
    by_schedule: Dict[str, int],
    by_severity: Dict[str, int],
    latest: Optional[str],
) -> Optional[str]:
    kind = entry.get("schedule_kind")
    if isinstance(kind, str) and kind.strip():
        by_kind[kind] = by_kind.get(kind, 0) + 1
    sid = entry.get("schedule_id")
    if isinstance(sid, str) and sid.strip():
        by_schedule[sid] = by_schedule.get(sid, 0) + 1
    sev = entry.get("severity")
    if isinstance(sev, str) and sev.strip():
        by_severity[sev] = by_severity.get(sev, 0) + 1
    ts = entry.get("recorded_at")
    if isinstance(ts, str) and ts.strip() and (latest is None or ts > latest):
        return ts
    return latest


def default_summarize_rate_decisions(
    decisions: Iterable[Dict[str, Any]],
) -> Dict[str, Any]:
    """Aggregate a collection of persisted deny-log entries."""
    total = 0
    considered = 0
    by_kind: Dict[str, int] = {}
    by_schedule: Dict[str, int] = {}
    by_severity: Dict[str, int] = {}
    latest: Optional[str] = None
    for entry in decisions or []:
        total += 1
        if not isinstance(entry, dict):
            continue
        considered += 1
        latest = _accumulate_rate_decision_entry(
            entry,
            by_kind=by_kind,
            by_schedule=by_schedule,
            by_severity=by_severity,
            latest=latest,
        )
    return {
        "total": total,
        "considered_count": considered,
        "by_kind": by_kind,
        "by_schedule": by_schedule,
        "by_severity": by_severity,
        "latest_recorded_at": latest,
    }


def _validate_kind(kind: Any) -> str:
    if not isinstance(kind, str) or kind.strip().lower() not in VALID_KINDS:
        raise ValueError(
            f"schedule_kind must be one of {VALID_KINDS}, got {kind!r}"
        )
    return kind.strip().lower()


def _validate_severity(sev: Any) -> str:
    if sev is None:
        return "warning"
    if not isinstance(sev, str) or sev.strip().lower() not in VALID_SEVERITIES:
        raise ValueError(
            f"severity must be one of {VALID_SEVERITIES}, got {sev!r}"
        )
    return sev.strip().lower()


def _validate_positive_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"{field} must be a positive integer, got {value!r}")
    return value


class ScheduleRateLimitService:
    """CRUD for policies + sliding-window check against history.

    Collections:
      - ``schedule_rate_limit_policies`` : persisted caps
      - ``schedule_history``             : iter 64 execution log (read-only)
      - ``schedule_rate_limit_log``      : optional audit log of deny events
    """

    POLICY_COLLECTION = "schedule_rate_limit_policies"
    HISTORY_COLLECTION = "schedule_history"
    LOG_COLLECTION = "schedule_rate_limit_log"

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # local import: heavy dep

            self.db = MongoDB()
        else:
            self.db = db

    # --- policy CRUD -------------------------------------------------

    def upsert_policy(
        self,
        *,
        policy_id: Optional[str] = None,
        schedule_kind: Any,
        schedule_id: Any = None,
        max_executions: Any,
        window_seconds: Any,
        enabled: Any = True,
        count_statuses: Any = None,
        severity: Any = None,
        note: Any = None,
        created_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        kind = _validate_kind(schedule_kind)
        max_exec = _validate_positive_int(max_executions, "max_executions")
        window = _validate_positive_int(window_seconds, "window_seconds")
        sev = _validate_severity(severity)
        sid: Optional[str] = None
        if schedule_id is not None and not _blank(schedule_id):
            if not isinstance(schedule_id, str):
                raise ValueError(
                    f"schedule_id must be str or None, got {type(schedule_id).__name__}"
                )
            sid = schedule_id.strip()
        statuses = list(_clean_statuses(count_statuses))
        now_dt = _to_utc(now) or _utcnow()
        now_iso = _iso(now_dt)
        enabled_bool = bool(enabled)
        note_clean = note.strip() if isinstance(note, str) and note.strip() else None
        actor_clean = (
            created_by.strip()
            if isinstance(created_by, str) and created_by.strip()
            else None
        )
        col = self.db.get_collection(self.POLICY_COLLECTION)
        if policy_id and isinstance(policy_id, str) and policy_id.strip():
            pid = policy_id.strip()
            existing = col.find_one({"policy_id": pid})
            if existing is None:
                raise ValueError(f"policy_id {pid!r} not found")
            col.update_one(
                {"policy_id": pid},
                {
                    "$set": {
                        "schedule_kind": kind,
                        "schedule_id": sid,
                        "max_executions": max_exec,
                        "window_seconds": window,
                        "enabled": enabled_bool,
                        "count_statuses": statuses,
                        "severity": sev,
                        "note": note_clean,
                        "updated_at": now_iso,
                    }
                },
            )
            updated = col.find_one({"policy_id": pid})
            return {"upserted": False, "policy_id": pid, "policy": _strip_id(updated)}
        pid = str(uuid.uuid4())
        doc = {
            "policy_id": pid,
            "schedule_kind": kind,
            "schedule_id": sid,
            "max_executions": max_exec,
            "window_seconds": window,
            "enabled": enabled_bool,
            "count_statuses": statuses,
            "severity": sev,
            "note": note_clean,
            "created_by": actor_clean,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        col.insert_one(dict(doc))
        return {"upserted": True, "policy_id": pid, "policy": doc}

    def list_policies(
        self,
        *,
        schedule_kind: Any = None,
        schedule_id: Any = None,
        enabled: Any = None,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        if schedule_kind is not None:
            query["schedule_kind"] = _validate_kind(schedule_kind)
        if schedule_id is not None and not _blank(schedule_id):
            if not isinstance(schedule_id, str):
                raise ValueError("schedule_id must be a string")
            query["schedule_id"] = schedule_id.strip()
        if enabled is not None:
            query["enabled"] = bool(enabled)
        docs = list(self.db.get_collection(self.POLICY_COLLECTION).find(query))
        docs = [_strip_id(d) for d in docs if isinstance(d, dict)]
        docs.sort(
            key=lambda d: (
                d.get("schedule_kind") or "",
                d.get("schedule_id") or "",
                d.get("created_at") or "",
            )
        )
        return docs

    def delete_policy(self, *, policy_id: Any) -> Dict[str, Any]:
        if _blank(policy_id) or not isinstance(policy_id, str):
            raise ValueError("policy_id is required")
        pid = policy_id.strip()
        existing = self.db.get_collection(self.POLICY_COLLECTION).find_one({"policy_id": pid})
        if existing is None:
            return {"deleted": False, "policy_id": pid, "skipped_reason": "not_found"}
        self.db.get_collection(self.POLICY_COLLECTION).delete_one({"policy_id": pid})
        return {"deleted": True, "policy_id": pid, "skipped_reason": None}

    # --- resolution + check -----------------------------------------

    def _resolve_policy(
        self, kind: str, schedule_id: str
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """Most-specific-first policy lookup.

        Returns (policy, match_type) where match_type is one of
        ``specific``, ``default``, ``none``.
        """
        col = self.db.get_collection(self.POLICY_COLLECTION)
        specific = col.find_one(
            {
                "schedule_kind": kind,
                "schedule_id": schedule_id,
                "enabled": True,
            }
        )
        if isinstance(specific, dict):
            return _strip_id(specific), "specific"
        default = col.find_one(
            {
                "schedule_kind": kind,
                "schedule_id": None,
                "enabled": True,
            }
        )
        if isinstance(default, dict):
            return _strip_id(default), "default"
        return None, "none"

    def check(
        self,
        *,
        schedule_kind: Any,
        schedule_id: Any,
        now: Any = None,
        count_statuses: Any = None,
        record_deny: bool = True,
    ) -> Dict[str, Any]:
        kind = _validate_kind(schedule_kind)
        if _blank(schedule_id) or not isinstance(schedule_id, str):
            raise ValueError("schedule_id is required")
        sid = schedule_id.strip()
        policy, match_type = self._resolve_policy(kind, sid)
        now_dt = _to_utc(now) or _utcnow()
        now_iso = _iso(now_dt)
        if policy is None:
            return {
                "allowed": True,
                "action": "allow",
                "schedule_kind": kind,
                "schedule_id": sid,
                "policy_id": None,
                "match_type": "none",
                "decision": {
                    "allowed": True,
                    "action": "allow",
                    "now": now_iso,
                    "window_start": None,
                    "window_seconds": 0,
                    "limit": 0,
                    "count": 0,
                    "remaining": 0,
                    "retry_after_seconds": None,
                    "skipped_reason": "no_policy",
                    "matched_statuses": [],
                },
                "recorded_deny": False,
            }
        effective_statuses = (
            count_statuses
            if count_statuses is not None
            else policy.get("count_statuses")
        )
        horizon = now_dt - dt.timedelta(seconds=int(policy["window_seconds"]))
        horizon_iso = _iso(horizon)
        hist_cursor = self.db.get_collection(self.HISTORY_COLLECTION).find(
            {
                "kind": kind,
                "schedule_id": sid,
                "trigger_time": {"$gte": horizon_iso},
            }
        )
        history = list(hist_cursor or [])
        decision = default_decide_rate_limit(
            now=now_dt,
            history_records=history,
            window_seconds=int(policy["window_seconds"]),
            max_executions=int(policy["max_executions"]),
            count_statuses=effective_statuses,
        )
        recorded_deny = False
        if not decision["allowed"] and record_deny:
            entry = {
                "event_id": str(uuid.uuid4()),
                "schedule_kind": kind,
                "schedule_id": sid,
                "policy_id": policy.get("policy_id"),
                "match_type": match_type,
                "severity": policy.get("severity") or "warning",
                "decision": dict(decision),
                "limit": decision["limit"],
                "count": decision["count"],
                "window_seconds": decision["window_seconds"],
                "recorded_at": now_iso,
            }
            self.db.get_collection(self.LOG_COLLECTION).insert_one(dict(entry))
            recorded_deny = True
        return {
            "allowed": decision["allowed"],
            "action": decision["action"],
            "schedule_kind": kind,
            "schedule_id": sid,
            "policy_id": policy.get("policy_id"),
            "match_type": match_type,
            "decision": decision,
            "recorded_deny": recorded_deny,
        }

    def bulk_check(
        self,
        *,
        schedules: Iterable[Dict[str, Any]],
        now: Any = None,
        record_deny: bool = True,
    ) -> Dict[str, Any]:
        now_dt = _to_utc(now) or _utcnow()
        results: List[Dict[str, Any]] = []
        allowed_count = 0
        denied_count = 0
        for item in schedules or []:
            if not isinstance(item, dict):
                continue
            try:
                outcome = self.check(
                    schedule_kind=item.get("schedule_kind"),
                    schedule_id=item.get("schedule_id"),
                    now=now_dt,
                    count_statuses=item.get("count_statuses"),
                    record_deny=record_deny,
                )
            except ValueError as exc:
                outcome = {
                    "allowed": True,
                    "action": "allow",
                    "schedule_kind": item.get("schedule_kind"),
                    "schedule_id": item.get("schedule_id"),
                    "policy_id": None,
                    "match_type": "none",
                    "decision": {"skipped_reason": f"invalid_input: {exc}"},
                    "recorded_deny": False,
                }
            results.append(outcome)
            if outcome["allowed"]:
                allowed_count += 1
            else:
                denied_count += 1
        return {
            "checked": len(results),
            "allowed_count": allowed_count,
            "denied_count": denied_count,
            "results": results,
        }

    # --- audit log --------------------------------------------------

    def list_deny_log(
        self,
        *,
        schedule_kind: Any = None,
        schedule_id: Any = None,
        severity: Any = None,
        since: Any = None,
        limit: Any = 100,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        if schedule_kind is not None:
            query["schedule_kind"] = _validate_kind(schedule_kind)
        if schedule_id is not None and not _blank(schedule_id):
            if not isinstance(schedule_id, str):
                raise ValueError("schedule_id must be a string")
            query["schedule_id"] = schedule_id.strip()
        if severity is not None:
            query["severity"] = _validate_severity(severity)
        if since is not None:
            since_dt = _to_utc(since)
            if since_dt is None:
                raise ValueError(f"since could not be parsed: {since!r}")
            query["recorded_at"] = {"$gte": _iso(since_dt)}
        try:
            lim = int(limit) if limit is not None else 100
        except (TypeError, ValueError):
            lim = 100
        if lim < 1:
            lim = 1
        if lim > 1000:
            lim = 1000
        docs = list(self.db.get_collection(self.LOG_COLLECTION).find(query))
        docs = [_strip_id(d) for d in docs if isinstance(d, dict)]
        docs.sort(key=lambda d: d.get("recorded_at") or "", reverse=True)
        return docs[:lim]

    def summarize(
        self,
        *,
        schedule_kind: Any = None,
        schedule_id: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_deny_log(
            schedule_kind=schedule_kind,
            schedule_id=schedule_id,
            since=since,
            limit=1000,
        )
        result = default_summarize_rate_decisions(entries)
        result["filter"] = {
            "schedule_kind": _validate_kind(schedule_kind)
            if schedule_kind is not None
            else None,
            "schedule_id": schedule_id.strip()
            if isinstance(schedule_id, str) and schedule_id.strip()
            else None,
            "since": _iso(_to_utc(since)) if since is not None else None,
        }
        return result


def _strip_id(doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if doc is None:
        return None
    out = {k: v for k, v in doc.items() if k != "_id"}
    return out
