"""Schedule conflict detection (ADR-014 deferred phase).

Provides a pure-function conflict detector and a thin `ScheduleService`
that loads active evaluation and suite schedules from MongoDB and feeds
them into the detector.

The pure function intentionally takes an injectable `cron_parser` so
tests and future callers can swap in a non-apscheduler backend without
forking the algorithm.
"""
from __future__ import annotations

import datetime as dt
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple


def _parse_with_apscheduler(cron: str, timezone: Optional[str]):
    """Default cron parser — returns an apscheduler CronTrigger.

    Accepts both the SEAL 6-field (second minute hour day month dow) and
    the standard 5-field (minute hour day month dow) forms. Blank or
    non-string timezones fall back to UTC.
    """
    from apscheduler.triggers.cron import CronTrigger

    fields = cron.split()
    tz = timezone if isinstance(timezone, str) and timezone.strip() else "UTC"
    if len(fields) == 6:
        second, minute, hour, day, month, day_of_week = fields
        return CronTrigger(
            second=second, minute=minute, hour=hour,
            day=day, month=month, day_of_week=day_of_week,
            timezone=tz,
        )
    if len(fields) == 5:
        return CronTrigger.from_crontab(cron, timezone=tz)
    raise ValueError(f"Unsupported cron field count ({len(fields)}); expected 5 or 6.")


def _fires_in_window(trigger, start_at: dt.datetime, end_at: dt.datetime, max_fires: int) -> List[dt.datetime]:
    fires: List[dt.datetime] = []
    cursor = start_at
    while len(fires) < max_fires:
        nxt = trigger.get_next_fire_time(None, cursor)
        if nxt is None or nxt > end_at:
            break
        fires.append(nxt)
        cursor = nxt + dt.timedelta(seconds=1)
    return fires


def _safe_iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _empty_result(horizon_hours: int, window_seconds: int) -> Dict[str, Any]:
    return {
        "conflicts": [],
        "conflicting_schedule_ids": [],
        "total_conflicts": 0,
        "total_candidates_checked": 0,
        "candidate_fires": 0,
        "horizon_hours": horizon_hours,
        "window_seconds": window_seconds,
        "skipped": [],
    }


def _parse_conflict_params(
    window_seconds: Any,
    horizon_hours: Any,
    max_fires_per_schedule: Any,
) -> Tuple[int, int, int]:
    try:
        window_seconds = int(window_seconds) if window_seconds is not None else 300
    except (TypeError, ValueError):
        window_seconds = 300
    if window_seconds < 0:
        window_seconds = 0
    try:
        horizon_hours = int(horizon_hours) if horizon_hours is not None else 168
    except (TypeError, ValueError):
        horizon_hours = 168
    try:
        max_fires_per_schedule = int(max_fires_per_schedule)
    except (TypeError, ValueError):
        max_fires_per_schedule = 50
    return window_seconds, horizon_hours, max_fires_per_schedule


def _normalize_start_at(starting_at: Optional[dt.datetime]) -> dt.datetime:
    start_at = starting_at or dt.datetime.now(dt.timezone.utc)
    if start_at.tzinfo is None:
        start_at = start_at.replace(tzinfo=dt.timezone.utc)
    return start_at


def _find_schedule_conflicts_for_entry(
    cand_fires: List[dt.datetime],
    entry: Dict[str, Any],
    *,
    parse: Callable[[str, Optional[str]], Any],
    start_at: dt.datetime,
    end_at: dt.datetime,
    max_fires_per_schedule: int,
    window_seconds: int,
) -> Tuple[List[Dict[str, Any]], Optional[str], Optional[Dict[str, Any]]]:
    e_cron = entry.get("cron")
    e_id = entry.get("id")
    if not isinstance(e_cron, str) or not e_cron.strip():
        return [], None, {
            "id": e_id,
            "name": entry.get("name"),
            "reason": "missing_or_blank_cron",
        }
    try:
        e_trigger = parse(e_cron.strip(), entry.get("timezone"))
    except Exception:
        return [], None, {
            "id": e_id,
            "name": entry.get("name"),
            "reason": "existing_cron_invalid",
        }
    try:
        e_fires = _fires_in_window(e_trigger, start_at, end_at, max_fires_per_schedule)
    except Exception:
        return [], None, {
            "id": e_id,
            "name": entry.get("name"),
            "reason": "fires_computation_failed",
        }
    if not e_fires:
        return [], e_id, None

    conflicts: List[Dict[str, Any]] = []
    for cand_t in cand_fires:
        for e_t in e_fires:
            delta = abs((cand_t - e_t).total_seconds())
            if delta <= window_seconds:
                conflicts.append({
                    "existing_id": e_id,
                    "existing_name": entry.get("name"),
                    "existing_kind": entry.get("kind"),
                    "candidate_fire_at": _safe_iso(cand_t),
                    "existing_fire_at": _safe_iso(e_t),
                    "delta_seconds": int(delta),
                })
    return conflicts, e_id, None


def _coerce_existing_schedules(
    existing: Optional[Iterable[Dict[str, Any]]],
) -> List[Dict[str, Any]]:
    if existing is None:
        return []
    try:
        return list(existing)
    except TypeError:
        return []


def _collect_conflicts_with_existing(
    cand_fires: List[dt.datetime],
    existing_list: List[Dict[str, Any]],
    *,
    cand_id: Any,
    parse: Callable[[str, Optional[str]], Any],
    start_at: dt.datetime,
    end_at: dt.datetime,
    max_fires_per_schedule: int,
    window_seconds: int,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str], int]:
    conflicts: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    conflicting_ids: List[str] = []
    total_checked = 0
    for entry in existing_list:
        if not isinstance(entry, dict):
            continue
        if cand_id is not None and entry.get("id") == cand_id:
            continue
        total_checked += 1
        entry_conflicts, e_id, skip = _find_schedule_conflicts_for_entry(
            cand_fires,
            entry,
            parse=parse,
            start_at=start_at,
            end_at=end_at,
            max_fires_per_schedule=max_fires_per_schedule,
            window_seconds=window_seconds,
        )
        if skip is not None:
            skipped.append(skip)
            continue
        if entry_conflicts:
            conflicts.extend(entry_conflicts)
            if e_id is not None and e_id not in conflicting_ids:
                conflicting_ids.append(e_id)
    return conflicts, skipped, conflicting_ids, total_checked


def default_detect_schedule_conflicts(
    candidate: Optional[Dict[str, Any]],
    existing: Optional[Iterable[Dict[str, Any]]],
    *,
    window_seconds: int = 300,
    horizon_hours: int = 168,
    max_fires_per_schedule: int = 50,
    starting_at: Optional[dt.datetime] = None,
    cron_parser: Optional[Callable[[str, Optional[str]], Any]] = None,
) -> Dict[str, Any]:
    """Detect firing-time collisions between a candidate and existing schedules.

    Args:
        candidate: ``{"cron": str, "timezone": str|None, "id": str|None,
            "name": str|None, "kind": str|None}``. Blank/invalid input
            returns an empty result (the candidate is also appended to
            the ``skipped`` list when the cron parses as invalid).
        existing: iterable of schedule dicts with the same shape as
            ``candidate``. Entries with blank/invalid cron, or with the
            same ``id`` as the candidate (self-edit case), are skipped.
        window_seconds: two firings are counted as a conflict when their
            timestamps are within this many seconds of each other.
        horizon_hours: how far ahead of ``starting_at`` to look.
        max_fires_per_schedule: cap on firings computed per schedule to
            bound runtime on very-frequent crons (e.g. ``* * * * * *``).
        starting_at: UTC anchor; defaults to ``datetime.now(UTC)``.
        cron_parser: injectable parser returning an object with
            ``get_next_fire_time(prev, current)`` semantics. Defaults to
            apscheduler's ``CronTrigger``.

    Returns:
        A JSON-serialisable dict:
        ``{conflicts, conflicting_schedule_ids, total_conflicts,
        total_candidates_checked, candidate_fires, horizon_hours,
        window_seconds, skipped}``.
    """
    window_seconds, horizon_hours, max_fires_per_schedule = _parse_conflict_params(
        window_seconds, horizon_hours, max_fires_per_schedule,
    )
    if horizon_hours <= 0 or max_fires_per_schedule <= 0:
        return _empty_result(horizon_hours, window_seconds)

    if not isinstance(candidate, dict):
        return _empty_result(horizon_hours, window_seconds)
    cand_cron = candidate.get("cron")
    if not isinstance(cand_cron, str) or not cand_cron.strip():
        return _empty_result(horizon_hours, window_seconds)

    parse = cron_parser or _parse_with_apscheduler
    try:
        cand_trigger = parse(cand_cron.strip(), candidate.get("timezone"))
    except Exception:
        result = _empty_result(horizon_hours, window_seconds)
        result["skipped"].append({
            "id": candidate.get("id"),
            "name": candidate.get("name"),
            "reason": "candidate_cron_invalid",
        })
        return result

    start_at = _normalize_start_at(starting_at)
    end_at = start_at + dt.timedelta(hours=horizon_hours)

    try:
        cand_fires = _fires_in_window(cand_trigger, start_at, end_at, max_fires_per_schedule)
    except Exception:
        return _empty_result(horizon_hours, window_seconds)

    base_result = _empty_result(horizon_hours, window_seconds)
    base_result["candidate_fires"] = len(cand_fires)
    if not cand_fires:
        return base_result

    existing_list = _coerce_existing_schedules(existing)
    cand_id = candidate.get("id")
    conflicts, skipped, conflicting_ids, total_checked = _collect_conflicts_with_existing(
        cand_fires,
        existing_list,
        cand_id=cand_id,
        parse=parse,
        start_at=start_at,
        end_at=end_at,
        max_fires_per_schedule=max_fires_per_schedule,
        window_seconds=window_seconds,
    )

    conflicts.sort(key=lambda c: (c["delta_seconds"], c["candidate_fire_at"]))

    return {
        "conflicts": conflicts,
        "conflicting_schedule_ids": conflicting_ids,
        "total_conflicts": len(conflicts),
        "total_candidates_checked": total_checked,
        "candidate_fires": len(cand_fires),
        "horizon_hours": horizon_hours,
        "window_seconds": window_seconds,
        "skipped": skipped,
    }


class ScheduleService:
    """Thin wrapper that loads active schedules from Mongo and detects conflicts."""

    def __init__(self, db=None):
        if db is None:
            from core.mongo_db import MongoDB
            self.db = MongoDB()
        else:
            self.db = db
        try:
            from core import config as _cfg  # type: ignore
            self.evaluation_collection_name = getattr(_cfg, "evaluation_collection", "eval_collection")
            self.suite_collection_name = getattr(_cfg, "suite_collection", "suite_collection")
        except Exception:
            self.evaluation_collection_name = "eval_collection"
            self.suite_collection_name = "suite_collection"

    def _schedule_doc_to_entry(
        self,
        doc: Dict[str, Any],
        *,
        kind: str,
        name_fields: Tuple[str, ...],
        exclude_id: Optional[str],
        exclude_kind: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        cron = doc.get("schedule")
        if not isinstance(cron, str) or not cron.strip():
            return None
        doc_id = str(doc.get("_id")) if doc.get("_id") is not None else None
        if exclude_id and exclude_kind == kind and doc_id == exclude_id:
            return None
        name = next((doc.get(f) for f in name_fields if doc.get(f)), doc.get("name"))
        return {
            "id": doc_id,
            "name": name,
            "cron": cron,
            "timezone": doc.get("timezone") or "UTC",
            "kind": kind,
        }

    def _load_existing(
        self,
        user_name: Optional[str],
        exclude_id: Optional[str],
        exclude_kind: Optional[str],
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        eval_col = self.db.get_collection(self.evaluation_collection_name)
        suite_col = self.db.get_collection(self.suite_collection_name)
        eval_query: Dict[str, Any] = {"is_schedule_active": True}
        suite_query: Dict[str, Any] = {"is_schedule_active": True}
        if user_name:
            eval_query["user_name"] = user_name
            suite_query["user_name"] = user_name
        for doc in eval_col.find(eval_query):
            entry = self._schedule_doc_to_entry(
                doc,
                kind="evaluation",
                name_fields=("evaluation_name", "name"),
                exclude_id=exclude_id,
                exclude_kind=exclude_kind,
            )
            if entry is not None:
                out.append(entry)
        for doc in suite_col.find(suite_query):
            entry = self._schedule_doc_to_entry(
                doc,
                kind="suite",
                name_fields=("suite_name", "name"),
                exclude_id=exclude_id,
                exclude_kind=exclude_kind,
            )
            if entry is not None:
                out.append(entry)
        return out

    def detect_conflicts(
        self,
        *,
        cron: str,
        timezone: str = "UTC",
        kind: str = "evaluation",
        exclude_id: Optional[str] = None,
        user_name: Optional[str] = None,
        window_seconds: int = 300,
        horizon_hours: int = 168,
        max_fires_per_schedule: int = 50,
        starting_at: Optional[dt.datetime] = None,
    ) -> Dict[str, Any]:
        if not isinstance(cron, str) or not cron.strip():
            raise ValueError("cron must be a non-blank string")
        if kind not in ("evaluation", "suite"):
            raise ValueError("kind must be 'evaluation' or 'suite'")
        existing = self._load_existing(user_name, exclude_id, kind)
        result = default_detect_schedule_conflicts(
            {"cron": cron, "timezone": timezone, "id": exclude_id, "kind": kind},
            existing,
            window_seconds=window_seconds,
            horizon_hours=horizon_hours,
            max_fires_per_schedule=max_fires_per_schedule,
            starting_at=starting_at,
        )
        result["kind"] = kind
        result["cron"] = cron
        result["timezone"] = timezone
        return result
