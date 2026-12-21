"""Schedule history / execution log (ADR-014 deferred phase).

Records scheduled evaluation and suite job executions to a
``schedule_history`` Mongo collection and exposes aggregate queries
over that log. Complements iter 61's schedule conflict detection —
conflict detection asks "will these clash in the future?", history
answers "what actually happened when they fired?".

Shape of a persisted entry::

    {
        "schedule_id": str,
        "kind": "evaluation" | "suite",
        "trigger_time": iso str (UTC),
        "status": "success" | "failure" | "running" | "skipped" | "timeout",
        "duration_ms": int | None,
        "error": str | None,
        "result_id": str | None,
        "user_name": str | None,
        "metadata": dict | None,
        "recorded_at": iso str (UTC),
    }

Module is stdlib-only and import-safe without ``apscheduler`` /
``databricks_langchain`` / NetworkX. The pure helpers operate on plain
dicts so they can be exercised without a Mongo connection.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_build_history_entry",
    "default_summarize_history",
    "ScheduleHistoryService",
    "VALID_KINDS",
    "VALID_STATUSES",
]


VALID_KINDS = ("evaluation", "suite")
VALID_STATUSES = ("success", "failure", "running", "skipped", "timeout")
_TERMINAL_STATUSES = ("success", "failure", "skipped", "timeout")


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


def _coerce_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _validate_history_kind_status(
    kind: Any,
    status: Any,
) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    if isinstance(kind, str):
        kind_clean = kind.strip().lower()
    else:
        kind_clean = ""
    if kind_clean not in VALID_KINDS:
        return None, None, "kind_invalid"

    if isinstance(status, str):
        status_clean = status.strip().lower()
    else:
        status_clean = ""
    if status_clean not in VALID_STATUSES:
        return None, None, "status_invalid"
    return kind_clean, status_clean, None


def _populate_optional_history_fields(
    entry: Dict[str, Any],
    *,
    duration_ms: Any,
    error: Any,
    result_id: Any,
    user_name: Any,
    metadata: Any,
) -> None:
    duration = _coerce_int(duration_ms)
    if duration is not None and duration >= 0:
        entry["duration_ms"] = duration

    if error is not None:
        if isinstance(error, str):
            err_text = error.strip()
            if err_text:
                entry["error"] = err_text
        else:
            entry["error"] = str(error)

    if not _blank(result_id):
        entry["result_id"] = str(result_id).strip()

    if not _blank(user_name):
        entry["user_name"] = str(user_name).strip()

    if isinstance(metadata, dict) and metadata:
        entry["metadata"] = dict(metadata)


def default_build_history_entry(
    schedule_id: Any,
    kind: Any,
    trigger_time: Any,
    status: Any,
    *,
    duration_ms: Any = None,
    error: Any = None,
    result_id: Any = None,
    user_name: Any = None,
    metadata: Any = None,
    now: Optional[dt.datetime] = None,
) -> Dict[str, Any]:
    """Validate + normalise inputs into a history entry dict.

    Returns ``{"entry": dict | None, "skipped_reason": None | str}``.

    Rejection reasons are surfaced rather than raised so bulk callers
    can log-and-continue: ``schedule_id_missing``, ``kind_invalid``,
    ``status_invalid``, ``trigger_time_invalid``.
    """
    if _blank(schedule_id):
        return {"entry": None, "skipped_reason": "schedule_id_missing"}

    kind_clean, status_clean, kind_status_err = _validate_history_kind_status(kind, status)
    if kind_status_err is not None:
        return {"entry": None, "skipped_reason": kind_status_err}

    trigger_dt = _to_utc(trigger_time)
    if trigger_dt is None:
        return {"entry": None, "skipped_reason": "trigger_time_invalid"}

    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    entry: Dict[str, Any] = {
        "schedule_id": str(schedule_id).strip(),
        "kind": kind_clean,
        "status": status_clean,
        "trigger_time": _iso(trigger_dt),
        "recorded_at": _iso(now_dt),
    }
    _populate_optional_history_fields(
        entry,
        duration_ms=duration_ms,
        error=error,
        result_id=result_id,
        user_name=user_name,
        metadata=metadata,
    )

    return {"entry": entry, "skipped_reason": None}


def _percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    if len(values) == 1:
        return float(values[0])
    sorted_vals = sorted(values)
    k = (len(sorted_vals) - 1) * pct
    lo = int(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = k - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def _parse_history_entry(
    raw: Any, cutoff: Optional[dt.datetime],
) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict):
        return None
    trigger_dt = _to_utc(raw.get("trigger_time"))
    if trigger_dt is None:
        return None
    if cutoff is not None and trigger_dt < cutoff:
        return None
    status = raw.get("status")
    if not isinstance(status, str):
        return None
    status = status.strip().lower()
    if status not in VALID_STATUSES:
        return None
    duration = _coerce_int(raw.get("duration_ms"))
    return {
        "schedule_id": raw.get("schedule_id"),
        "kind": raw.get("kind"),
        "trigger_time": trigger_dt,
        "status": status,
        "error": raw.get("error"),
        "duration_ms": duration,
        "result_id": raw.get("result_id"),
    }


def _count_consecutive_failures(normalised: List[Dict[str, Any]]) -> int:
    consec = 0
    for e in normalised:
        if e["status"] not in _TERMINAL_STATUSES:
            continue
        if e["status"] == "failure":
            consec += 1
        else:
            break
    return consec


def _collect_recent_failures(
    normalised: List[Dict[str, Any]], limit: int,
) -> List[Dict[str, Any]]:
    recent_failures: List[Dict[str, Any]] = []
    for e in normalised:
        if e["status"] != "failure":
            continue
        if len(recent_failures) >= max(0, limit):
            break
        recent_failures.append({
            "schedule_id": e.get("schedule_id"),
            "kind": e.get("kind"),
            "trigger_time": _iso(e["trigger_time"]),
            "error": e.get("error"),
            "result_id": e.get("result_id"),
        })
    return recent_failures


def _duration_stats_block(durations: List[int]) -> Dict[str, Any]:
    block: Dict[str, Any] = {
        "count": len(durations),
        "mean": None,
        "min": None,
        "max": None,
        "p50": None,
        "p95": None,
    }
    if not durations:
        return block
    block["mean"] = round(sum(durations) / len(durations), 3)
    block["min"] = min(durations)
    block["max"] = max(durations)
    float_durations = [float(v) for v in durations]
    block["p50"] = _percentile(float_durations, 0.5)
    block["p95"] = _percentile(float_durations, 0.95)
    return block


def _accumulate_summarized_entry(
    parsed: Dict[str, Any],
    *,
    by_status: Dict[str, int],
    by_kind: Dict[str, int],
    durations: List[int],
    last_trigger: Optional[dt.datetime],
    last_success: Optional[dt.datetime],
    last_failure: Optional[dt.datetime],
) -> tuple[Optional[dt.datetime], Optional[dt.datetime], Optional[dt.datetime]]:
    status = parsed["status"]
    by_status[status] = by_status.get(status, 0) + 1
    kind = parsed.get("kind")
    if isinstance(kind, str) and kind.strip():
        kind_key = kind.strip().lower()
        by_kind[kind_key] = by_kind.get(kind_key, 0) + 1

    duration = parsed.get("duration_ms")
    if duration is not None and duration >= 0:
        durations.append(duration)

    trigger_dt = parsed["trigger_time"]
    if last_trigger is None or trigger_dt > last_trigger:
        last_trigger = trigger_dt
    if status == "success" and (last_success is None or trigger_dt > last_success):
        last_success = trigger_dt
    if status == "failure" and (last_failure is None or trigger_dt > last_failure):
        last_failure = trigger_dt
    return last_trigger, last_success, last_failure


def _build_history_summary_result(
    *,
    total: int,
    considered: int,
    skipped: int,
    by_status: Dict[str, int],
    by_kind: Dict[str, int],
    durations: List[int],
    last_trigger: Optional[dt.datetime],
    last_success: Optional[dt.datetime],
    last_failure: Optional[dt.datetime],
    normalised: List[Dict[str, Any]],
    horizon_hours: Optional[int],
    recent_failure_limit: int,
) -> Dict[str, Any]:
    normalised.sort(key=lambda e: e["trigger_time"], reverse=True)
    consec = _count_consecutive_failures(normalised)
    recent_failures = _collect_recent_failures(
        normalised, max(0, int(recent_failure_limit or 0)),
    )
    success_count = by_status.get("success", 0)
    failure_count = by_status.get("failure", 0)
    terminal_total = sum(by_status.get(s, 0) for s in _TERMINAL_STATUSES)
    success_rate: Optional[float] = None
    if terminal_total > 0:
        success_rate = round(success_count / terminal_total, 6)
    duration_block = _duration_stats_block(durations)
    horizon_value = (
        int(horizon_hours)
        if isinstance(horizon_hours, (int, float)) and horizon_hours > 0
        else None
    )
    return {
        "total": total,
        "considered_count": considered,
        "skipped_count": skipped,
        "by_status": by_status,
        "by_kind": by_kind,
        "success_count": success_count,
        "failure_count": failure_count,
        "success_rate": success_rate,
        "duration_ms": duration_block,
        "last_trigger_at": _iso(last_trigger),
        "last_success_at": _iso(last_success),
        "last_failure_at": _iso(last_failure),
        "consecutive_failures": consec,
        "recent_failures": recent_failures,
        "horizon_hours": horizon_value,
    }


def default_summarize_history(
    entries: Iterable[Any],
    *,
    horizon_hours: Optional[int] = None,
    now: Optional[dt.datetime] = None,
    recent_failure_limit: int = 5,
) -> Dict[str, Any]:
    """Compute aggregate stats over a list of history entries.

    Returns a shape suitable for a monitoring dashboard::

        {
            "total": int,
            "considered_count": int,
            "skipped_count": int,
            "by_status": {status: count, ...},
            "by_kind": {kind: count, ...},
            "success_count": int,
            "failure_count": int,
            "success_rate": float | None,
            "duration_ms": {
                "count": int, "mean": float | None, "min": int | None,
                "max": int | None, "p50": float | None, "p95": float | None,
            },
            "last_trigger_at": str | None,
            "last_success_at": str | None,
            "last_failure_at": str | None,
            "consecutive_failures": int,
            "recent_failures": [...],
            "horizon_hours": int | None,
        }
    """
    now_dt = now if isinstance(now, dt.datetime) else _utcnow()
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.timezone.utc)

    cutoff: Optional[dt.datetime] = None
    if isinstance(horizon_hours, (int, float)) and horizon_hours > 0:
        cutoff = now_dt - dt.timedelta(hours=float(horizon_hours))

    by_status: Dict[str, int] = {}
    by_kind: Dict[str, int] = {}
    durations: List[int] = []
    total = 0
    considered = 0
    skipped = 0

    last_trigger: Optional[dt.datetime] = None
    last_success: Optional[dt.datetime] = None
    last_failure: Optional[dt.datetime] = None

    normalised: List[Dict[str, Any]] = []
    for raw in entries or []:
        total += 1
        parsed = _parse_history_entry(raw, cutoff)
        if parsed is None:
            skipped += 1
            continue

        considered += 1
        last_trigger, last_success, last_failure = _accumulate_summarized_entry(
            parsed,
            by_status=by_status,
            by_kind=by_kind,
            durations=durations,
            last_trigger=last_trigger,
            last_success=last_success,
            last_failure=last_failure,
        )
        normalised.append(parsed)

    return _build_history_summary_result(
        total=total,
        considered=considered,
        skipped=skipped,
        by_status=by_status,
        by_kind=by_kind,
        durations=durations,
        last_trigger=last_trigger,
        last_success=last_success,
        last_failure=last_failure,
        normalised=normalised,
        horizon_hours=horizon_hours,
        recent_failure_limit=recent_failure_limit,
    )


def _validate_execution_kind(kind: Optional[str]) -> Optional[str]:
    if _blank(kind):
        return None
    kind_key = str(kind).strip().lower()
    if kind_key not in VALID_KINDS:
        raise ValueError(f"kind must be one of {VALID_KINDS}")
    return kind_key


def _validate_execution_status(status: Optional[str]) -> Optional[str]:
    if _blank(status):
        return None
    status_key = str(status).strip().lower()
    if status_key not in VALID_STATUSES:
        raise ValueError(f"status must be one of {VALID_STATUSES}")
    return status_key


def _build_executions_query(
    *,
    schedule_id: Optional[str],
    kind: Optional[str],
    user_name: Optional[str],
    status: Optional[str],
    since: Any,
    until: Any,
) -> tuple[Dict[str, Any], Optional[dt.datetime], Optional[dt.datetime]]:
    query: Dict[str, Any] = {}
    if not _blank(schedule_id):
        query["schedule_id"] = str(schedule_id).strip()
    kind_key = _validate_execution_kind(kind)
    if kind_key is not None:
        query["kind"] = kind_key
    if not _blank(user_name):
        query["user_name"] = str(user_name).strip()
    status_key = _validate_execution_status(status)
    if status_key is not None:
        query["status"] = status_key
    since_dt = _to_utc(since) if since is not None else None
    until_dt = _to_utc(until) if until is not None else None
    if since_dt is not None or until_dt is not None:
        trigger_time: Dict[str, str] = {}
        if since_dt is not None:
            trigger_time["$gte"] = _iso(since_dt)
        if until_dt is not None:
            trigger_time["$lte"] = _iso(until_dt)
        query["trigger_time"] = trigger_time
    return query, since_dt, until_dt


def _normalize_execution_limit(limit: Any) -> int:
    try:
        limit_n = int(limit)
    except (TypeError, ValueError):
        limit_n = 100
    if limit_n <= 0:
        limit_n = 100
    if limit_n > 1000:
        limit_n = 1000
    return limit_n


def _clean_execution_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    cleaned = {k: v for k, v in doc.items() if k != "_id"}
    if "_id" in doc:
        cleaned["_id"] = str(doc["_id"])
    return cleaned


class ScheduleHistoryService:
    """Read/write scheduled-job executions to ``schedule_history``."""

    DEFAULT_COLLECTION = "schedule_history"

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

    # -------------------- write --------------------

    def _persist_history_entry(self, entry: Dict[str, Any]) -> Dict[str, Any]:
        res = self._collection().insert_one(entry)
        recorded = dict(entry)
        if hasattr(res, "inserted_id") and res.inserted_id is not None:
            recorded["_id"] = str(res.inserted_id)
        return recorded

    def record_execution(
        self,
        *,
        schedule_id: Any,
        kind: Any,
        trigger_time: Any,
        status: Any,
        duration_ms: Any = None,
        error: Any = None,
        result_id: Any = None,
        user_name: Any = None,
        metadata: Any = None,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        built = default_build_history_entry(
            schedule_id=schedule_id,
            kind=kind,
            trigger_time=trigger_time,
            status=status,
            duration_ms=duration_ms,
            error=error,
            result_id=result_id,
            user_name=user_name,
            metadata=metadata,
            now=now,
        )
        if built.get("skipped_reason") is not None or not built.get("entry"):
            return {
                "recorded": False,
                "entry": None,
                "skipped_reason": built.get("skipped_reason"),
            }
        recorded = self._persist_history_entry(built["entry"])
        return {"recorded": True, "entry": recorded, "skipped_reason": None}

    # -------------------- read ---------------------

    def list_executions(
        self,
        *,
        schedule_id: Optional[str] = None,
        kind: Optional[str] = None,
        user_name: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
        since: Any = None,
        until: Any = None,
    ) -> Dict[str, Any]:
        query, since_dt, until_dt = _build_executions_query(
            schedule_id=schedule_id,
            kind=kind,
            user_name=user_name,
            status=status,
            since=since,
            until=until,
        )
        limit_n = _normalize_execution_limit(limit)

        cursor = self._collection().find(query)
        try:
            cursor = cursor.sort("trigger_time", -1).limit(limit_n)
        except Exception:  # pragma: no cover - defensive for non-cursor fakes
            pass
        entries = [_clean_execution_doc(doc) for doc in cursor]
        return {
            "entries": entries,
            "count": len(entries),
            "query": {
                "schedule_id": query.get("schedule_id"),
                "kind": query.get("kind"),
                "user_name": query.get("user_name"),
                "status": query.get("status"),
                "since": _iso(since_dt),
                "until": _iso(until_dt),
                "limit": limit_n,
            },
        }

    # -------------------- summary ------------------

    def summarize(
        self,
        *,
        schedule_id: Optional[str] = None,
        kind: Optional[str] = None,
        user_name: Optional[str] = None,
        horizon_hours: Optional[int] = None,
        recent_failure_limit: int = 5,
        now: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        # Validate kind before we hit Mongo.
        if not _blank(kind):
            kk = str(kind).strip().lower()
            if kk not in VALID_KINDS:
                raise ValueError(f"kind must be one of {VALID_KINDS}")
        listing = self.list_executions(
            schedule_id=schedule_id,
            kind=kind,
            user_name=user_name,
            limit=1000,
        )
        summary = default_summarize_history(
            listing["entries"],
            horizon_hours=horizon_hours,
            now=now,
            recent_failure_limit=recent_failure_limit,
        )
        summary["filter"] = {
            "schedule_id": schedule_id if not _blank(schedule_id) else None,
            "kind": (str(kind).strip().lower() if not _blank(kind) else None),
            "user_name": user_name if not _blank(user_name) else None,
        }
        return summary
