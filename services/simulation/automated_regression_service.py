"""Automated regression comparison (ADR-015 deferred phase, iter 78).

Bridges the gap between manual ``compare_to_baseline`` calls (iter 76) and
continuous CI-style automated regression detection. Teams register a
``regression_watch`` — a rule that pins a baseline to a suite/tag context
— and every subsequent run is compared against the chosen watch, with
the verdict persisted as a ``regression_comparison`` record.

Scope is intentionally narrow:
  - A *watch* is ``{watch_id, name, baseline_id, suite_id, tags[],
    default_tolerance, default_direction, threshold_overrides,
    status (active|paused), description, created_by, created_at}``.
  - A *comparison* is a frozen snapshot of one automated pass/fail
    check: the watch that selected it, the baseline, the current
    metrics, the per-metric verdicts from
    ``default_compare_metrics`` (reused from iter 76), and the
    overall pass/fail summary.
  - Watch selection is deterministic: explicit ``watch_id`` wins;
    otherwise pick the most-specific active watch matching
    ``(suite_id, tags)``. Ambiguity raises rather than picking
    silently.

Persistence:
  - ``regression_watches``  — registered rules
  - ``regression_comparisons`` — immutable verdict history

Stdlib-only (math, datetime, uuid, typing). Import-safe without
``databricks_langchain``. Reuses ``RegressionBaselineService`` via
composition so the compare logic stays in one place.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .regression_baseline_service import (
    DEFAULT_DIRECTION,
    DEFAULT_TOLERANCE,
    DIRECTIONS,
    RegressionBaselineService,
    default_merge_thresholds,
)

__all__ = [
    "WATCH_STATUSES",
    "DEFAULT_WATCH_STATUS",
    "default_select_watch",
    "default_summarize_comparisons",
    "AutomatedRegressionService",
]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

WATCH_STATUSES: Tuple[str, ...] = ("active", "paused")
DEFAULT_WATCH_STATUS: str = "active"


# ---------------------------------------------------------------------------
# Shared helpers (kept local — no cross-module leaking)
# ---------------------------------------------------------------------------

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


def _norm_str(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _norm_status(value: Any) -> Optional[str]:
    s = _norm_str(value)
    if s is None:
        return None
    low = s.lower()
    if low in WATCH_STATUSES:
        return low
    return None


def _coerce_tags(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple, set)):
        items = list(raw)
    else:
        return []
    out: List[str] = []
    seen: set = set()
    for item in items:
        if not isinstance(item, str):
            continue
        t = item.strip()
        if not t or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


def _coerce_number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        import math
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    if isinstance(value, str):
        t = value.strip()
        if not t:
            return None
        try:
            f = float(t)
        except ValueError:
            return None
        import math
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _watch_specificity_score(w: Dict[str, Any]) -> Tuple[int, int]:
    w_suite = _norm_str(w.get("suite_id"))
    w_tags = _coerce_tags(w.get("tags"))
    return (len(w_tags), 1 if w_suite is not None else 0)


def _watch_matches_context(
    w: Dict[str, Any],
    *,
    target_suite: Optional[str],
    target_tags: set,
    allow_paused: bool,
) -> bool:
    if not isinstance(w, dict):
        return False
    status = _norm_status(w.get("status")) or DEFAULT_WATCH_STATUS
    if status != "active" and not allow_paused:
        return False
    w_suite = _norm_str(w.get("suite_id"))
    if w_suite is not None and w_suite != target_suite:
        return False
    w_tags = set(_coerce_tags(w.get("tags")))
    return not w_tags or w_tags.issubset(target_tags)


def _accumulate_comparison_row(
    row: Dict[str, Any],
    totals: Dict[str, int],
    by_watch: Dict[str, Dict[str, int]],
    by_baseline: Dict[str, Dict[str, int]],
    by_suite: Dict[str, Dict[str, int]],
    bucket: Any,
) -> None:
    totals["comparisons"] += 1
    passed = bool(row.get("overall_pass"))
    if passed:
        totals["passes"] += 1
    else:
        totals["failures"] += 1
    totals["regressions"] += int(row.get("regressions_count") or 0)
    totals["missing"] += int(row.get("missing_count") or 0)
    totals["improvements"] += int(row.get("improvements_count") or 0)
    wid = row.get("watch_id")
    if isinstance(wid, str) and wid.strip():
        bucket(by_watch, wid.strip(), passed)
    bid = row.get("baseline_id")
    if isinstance(bid, str) and bid.strip():
        bucket(by_baseline, bid.strip(), passed)
    sid = row.get("suite_id")
    if isinstance(sid, str) and sid.strip():
        bucket(by_suite, sid.strip(), passed)


def _coerce_list_limit(limit: Any, *, default: int = 50, max_limit: int = 500) -> int:
    try:
        lim = int(limit) if limit is not None else default
    except (TypeError, ValueError):
        lim = default
    if lim < 1:
        lim = 1
    if lim > max_limit:
        lim = max_limit
    return lim


def _validate_watch_tolerance(default_tolerance: Any) -> Optional[float]:
    if default_tolerance is None:
        return None
    tol_f = _coerce_number(default_tolerance)
    if tol_f is None or tol_f < 0:
        raise ValueError("default_tolerance must be a non-negative number")
    return tol_f


def _validate_watch_direction(default_direction: Any) -> Optional[str]:
    if default_direction is None:
        return None
    s = _norm_str(default_direction)
    if s not in DIRECTIONS:
        raise ValueError(f"default_direction must be one of {DIRECTIONS!r}")
    return s


def default_select_watch(
    watches: Any,
    *,
    suite_id: Any = None,
    tags: Any = None,
    include_paused: Any = False,
) -> Dict[str, Any]:
    """Pick the most-specific matching watch for a given run context.

    Matching rules:
      1. Only active watches by default (``include_paused=True`` widens).
      2. A watch with ``suite_id`` matches only the same suite. A watch
         without ``suite_id`` is a generic catch-all and matches any.
      3. A watch's ``tags`` list must be a subset of the run's tags. A
         watch with no tags matches regardless of run tags.
      4. Specificity score: ``len(tags) * 10 + (1 if suite matches else 0)``.
         Highest-scoring match wins; ties → ``ambiguous``.

    Returns ``{"match": <watch|None>, "candidates": [...], "reason": str}``.
    Never raises.
    """
    target_suite = _norm_str(suite_id)
    target_tags = set(_coerce_tags(tags))
    allow_paused = bool(include_paused)

    if not isinstance(watches, (list, tuple)) or not watches:
        return {"match": None, "candidates": [], "reason": "no_watches"}

    eligible = [
        w for w in watches
        if _watch_matches_context(
            w,
            target_suite=target_suite,
            target_tags=target_tags,
            allow_paused=allow_paused,
        )
    ]

    if not eligible:
        return {"match": None, "candidates": [], "reason": "no_match"}

    scored = sorted(eligible, key=_watch_specificity_score, reverse=True)
    top = scored[0]
    top_score = _watch_specificity_score(top)
    ties = [w for w in scored if _watch_specificity_score(w) == top_score]
    if len(ties) > 1:
        return {
            "match": None,
            "candidates": ties,
            "reason": "ambiguous",
        }
    return {"match": top, "candidates": scored, "reason": "ok"}


def default_summarize_comparisons(
    records: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate pass/fail counts across persisted comparison records."""
    totals = {
        "comparisons": 0,
        "passes": 0,
        "failures": 0,
        "regressions": 0,
        "missing": 0,
        "improvements": 0,
    }
    by_watch: Dict[str, Dict[str, int]] = {}
    by_baseline: Dict[str, Dict[str, int]] = {}
    by_suite: Dict[str, Dict[str, int]] = {}

    def _bucket(table: Dict[str, Dict[str, int]], key: str, passed: bool) -> None:
        entry = table.setdefault(key, {"total": 0, "pass": 0, "fail": 0})
        entry["total"] += 1
        if passed:
            entry["pass"] += 1
        else:
            entry["fail"] += 1

    for row in records or []:
        if not isinstance(row, dict):
            continue
        _accumulate_comparison_row(row, totals, by_watch, by_baseline, by_suite, _bucket)
    pass_rate = (
        totals["passes"] / totals["comparisons"]
        if totals["comparisons"] > 0
        else None
    )
    return {
        "totals": totals,
        "pass_rate": pass_rate,
        "by_watch": dict(sorted(by_watch.items())),
        "by_baseline": dict(sorted(by_baseline.items())),
        "by_suite": dict(sorted(by_suite.items())),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class AutomatedRegressionService:
    """Persist automated regression *watches* and *comparison* history.

    Collections:
      - ``regression_watches``     : registered rules binding a baseline
                                     to a suite / tag context.
      - ``regression_comparisons`` : immutable verdict records from
                                     ``run_comparison`` calls.

    Uses :class:`RegressionBaselineService` to resolve baselines and
    perform the actual metric comparison — this service owns the
    *orchestration* (selection + persistence), not the arithmetic.
    """

    WATCHES_COLLECTION = "regression_watches"
    COMPARISONS_COLLECTION = "regression_comparisons"
    MAX_LIST_LIMIT = 500

    def __init__(
        self,
        db: Any = None,
        baseline_service: Optional[RegressionBaselineService] = None,
    ) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # lazy import

            self.db = MongoDB()
        else:
            self.db = db
        self.baselines = baseline_service or RegressionBaselineService(self.db)

    # ---- watches -------------------------------------------------

    def configure_watch(
        self,
        *,
        name: Any,
        baseline_id: Any,
        suite_id: Any = None,
        tags: Any = None,
        default_tolerance: Any = None,
        default_direction: Any = None,
        threshold_overrides: Any = None,
        status: Any = None,
        description: Any = None,
        created_by: Any = None,
        watch_id: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        nm = _norm_str(name)
        if nm is None:
            raise ValueError("name is required")
        bid = _norm_str(baseline_id)
        if bid is None:
            raise ValueError("baseline_id is required")
        baseline = self._resolve_baseline(bid)
        if baseline is None:
            raise ValueError(f"baseline not found: {bid!r}")
        if suite_id is None:
            suite_id = baseline.get("suite_id")

        tol_f = _validate_watch_tolerance(default_tolerance)
        dir_s = _validate_watch_direction(default_direction)
        norm_overrides = default_merge_thresholds(threshold_overrides)
        norm_tags = _coerce_tags(tags)
        st = _norm_status(status) or DEFAULT_WATCH_STATUS
        now_dt = _to_utc(now) or _utcnow()
        col = self.db.get_collection(self.WATCHES_COLLECTION)

        existing = None
        wid = _norm_str(watch_id)
        if wid is not None:
            existing = col.find_one({"watch_id": wid})
            if existing is None:
                raise ValueError(f"watch not found: {wid!r}")
        if existing is None:
            wid = str(uuid.uuid4())
            record = self._new_watch_record(
                wid=wid,
                nm=nm,
                bid=bid,
                baseline=baseline,
                suite_id=suite_id,
                norm_tags=norm_tags,
                tol_f=tol_f,
                dir_s=dir_s,
                norm_overrides=norm_overrides,
                st=st,
                description=description,
                created_by=created_by,
                now_dt=now_dt,
            )
            col.insert_one(dict(record))
            safe = {k: v for k, v in record.items() if k != "_id"}
            return {"saved": True, "created": True, "watch_id": wid, "watch": safe}

        merged = self._watch_update_fields(
            nm=nm,
            bid=bid,
            baseline=baseline,
            suite_id=suite_id,
            norm_tags=norm_tags,
            tol_f=tol_f,
            dir_s=dir_s,
            norm_overrides=norm_overrides,
            st=st,
            description=description,
            now_dt=now_dt,
        )
        col.update_one({"watch_id": wid}, {"$set": merged})
        refreshed = col.find_one({"watch_id": wid}) or {}
        safe = {k: v for k, v in refreshed.items() if k != "_id"}
        return {"saved": True, "created": False, "watch_id": wid, "watch": safe}

    def list_watches(
        self,
        *,
        suite_id: Any = None,
        status: Any = None,
        baseline_id: Any = None,
        tag: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        sid = _norm_str(suite_id)
        if sid is not None:
            query["suite_id"] = sid
        st = _norm_status(status)
        if st is not None:
            query["status"] = st
        bid = _norm_str(baseline_id)
        if bid is not None:
            query["baseline_id"] = bid
        lim = _coerce_list_limit(limit, max_limit=self.MAX_LIST_LIMIT)
        docs = list(self.db.get_collection(self.WATCHES_COLLECTION).find(query))
        tag_filter = _norm_str(tag)
        cleaned = self._filter_watches_by_tag(docs, tag_filter)
        return cleaned[:lim]

    def get_watch(self, *, watch_id: Any) -> Optional[Dict[str, Any]]:
        wid = _norm_str(watch_id)
        if wid is None:
            raise ValueError("watch_id is required")
        doc = self.db.get_collection(self.WATCHES_COLLECTION).find_one(
            {"watch_id": wid}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_watch(self, *, watch_id: Any) -> Dict[str, Any]:
        wid = _norm_str(watch_id)
        if wid is None:
            raise ValueError("watch_id is required")
        col = self.db.get_collection(self.WATCHES_COLLECTION)
        existing = col.find_one({"watch_id": wid})
        if existing is None:
            return {
                "deleted": False,
                "watch_id": wid,
                "skipped_reason": "not_found",
            }
        col.delete_one({"watch_id": wid})
        return {"deleted": True, "watch_id": wid, "skipped_reason": None}

    # ---- run a comparison ---------------------------------------

    def run_comparison(
        self,
        *,
        current_metrics: Any = None,
        watch_id: Any = None,
        suite_id: Any = None,
        tags: Any = None,
        run_label: Any = None,
        threshold_overrides: Any = None,
        created_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        """Execute a single automated regression check and persist it."""
        watch, selection_reason = self._resolve_watch_for_run(
            watch_id=watch_id, suite_id=suite_id, tags=tags,
        )
        self._ensure_watch_active(watch)

        if current_metrics is None:
            current_metrics = self._current_metrics_from_simulation(watch)
            if current_metrics is None:
                raise ValueError("current_metrics is required")

        merged_overrides = default_merge_thresholds(
            watch.get("threshold_overrides"), threshold_overrides
        )
        result = self._compare_watch_to_current(
            watch, current_metrics, merged_overrides
        )
        summary = result.get("summary") or {}

        comparison_id = str(uuid.uuid4())
        now_dt = _to_utc(now) or _utcnow()
        record = self._build_comparison_record(
            comparison_id=comparison_id,
            watch=watch,
            result=result,
            summary=summary,
            suite_id=suite_id,
            tags=tags,
            run_label=run_label,
            selection_reason=selection_reason,
            created_by=created_by,
            now_dt=now_dt,
        )
        self.db.get_collection(self.COMPARISONS_COLLECTION).insert_one(dict(record))
        safe = {k: v for k, v in record.items() if k != "_id"}
        return {"saved": True, "comparison_id": comparison_id, "comparison": safe}

    # ---- comparison history -------------------------------------

    def list_comparisons(
        self,
        *,
        watch_id: Any = None,
        baseline_id: Any = None,
        suite_id: Any = None,
        overall_pass: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        wid = _norm_str(watch_id)
        if wid is not None:
            query["watch_id"] = wid
        bid = _norm_str(baseline_id)
        if bid is not None:
            query["baseline_id"] = bid
        sid = _norm_str(suite_id)
        if sid is not None:
            query["suite_id"] = sid
        if overall_pass is not None:
            query["overall_pass"] = bool(overall_pass)
        if since is not None:
            since_dt = _to_utc(since)
            if since_dt is None:
                raise ValueError(f"since could not be parsed: {since!r}")
            query["created_at"] = {"$gte": _iso(since_dt)}
        lim = _coerce_list_limit(limit, max_limit=self.MAX_LIST_LIMIT)
        docs = list(self.db.get_collection(self.COMPARISONS_COLLECTION).find(query))
        cleaned: List[Dict[str, Any]] = []
        for d in docs:
            if not isinstance(d, dict):
                continue
            cleaned.append({k: v for k, v in d.items() if k != "_id"})
        if not any(
            key in query
            for key in ("watch_id", "baseline_id", "suite_id", "overall_pass", "created_at")
        ):
            cleaned.extend(self._simulation_runs_as_comparisons())
        cleaned.sort(key=lambda d: d.get("created_at") or "", reverse=True)
        return cleaned[:lim]

    def get_comparison(
        self, *, comparison_id: Any
    ) -> Optional[Dict[str, Any]]:
        cid = _norm_str(comparison_id)
        if cid is None:
            raise ValueError("comparison_id is required")
        doc = self.db.get_collection(self.COMPARISONS_COLLECTION).find_one(
            {"comparison_id": cid}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_comparison(self, *, comparison_id: Any) -> Dict[str, Any]:
        cid = _norm_str(comparison_id)
        if cid is None:
            raise ValueError("comparison_id is required")
        col = self.db.get_collection(self.COMPARISONS_COLLECTION)
        existing = col.find_one({"comparison_id": cid})
        if existing is None:
            return {
                "deleted": False,
                "comparison_id": cid,
                "skipped_reason": "not_found",
            }
        col.delete_one({"comparison_id": cid})
        return {
            "deleted": True,
            "comparison_id": cid,
            "skipped_reason": None,
        }

    # ---- aggregate ---------------------------------------------

    def summarize_comparisons(
        self,
        *,
        watch_id: Any = None,
        baseline_id: Any = None,
        suite_id: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_comparisons(
            watch_id=watch_id,
            baseline_id=baseline_id,
            suite_id=suite_id,
            since=since,
            limit=self.MAX_LIST_LIMIT,
        )
        aggregate = default_summarize_comparisons(entries)
        aggregate["filter"] = {
            "watch_id": _norm_str(watch_id),
            "baseline_id": _norm_str(baseline_id),
            "suite_id": _norm_str(suite_id),
            "since": _iso(_to_utc(since)) if since is not None else None,
        }
        return aggregate

    # ---- internal helpers ----------------------------------------

    @staticmethod
    def _new_watch_record(
        *,
        wid: str,
        nm: str,
        bid: str,
        baseline: Dict[str, Any],
        suite_id: Any,
        norm_tags: List[str],
        tol_f: Optional[float],
        dir_s: Optional[str],
        norm_overrides: Dict[str, Dict[str, Any]],
        st: str,
        description: Any,
        created_by: Any,
        now_dt: dt.datetime,
    ) -> Dict[str, Any]:
        return {
            "watch_id": wid,
            "name": nm,
            "baseline_id": bid,
            "baseline_name": baseline.get("name"),
            "source_type": baseline.get("source_type"),
            "agent_name": baseline.get("agent_name"),
            "suite_id": _norm_str(suite_id) or _norm_str(baseline.get("suite_id")),
            "tags": norm_tags,
            "default_tolerance": tol_f,
            "default_direction": dir_s,
            "threshold_overrides": norm_overrides,
            "status": st,
            "description": _norm_str(description),
            "created_by": _norm_str(created_by),
            "created_at": _iso(now_dt),
            "updated_at": _iso(now_dt),
        }

    @staticmethod
    def _watch_update_fields(
        *,
        nm: str,
        bid: str,
        baseline: Dict[str, Any],
        suite_id: Any,
        norm_tags: List[str],
        tol_f: Optional[float],
        dir_s: Optional[str],
        norm_overrides: Dict[str, Dict[str, Any]],
        st: str,
        description: Any,
        now_dt: dt.datetime,
    ) -> Dict[str, Any]:
        return {
            "name": nm,
            "baseline_id": bid,
            "baseline_name": baseline.get("name"),
            "source_type": baseline.get("source_type"),
            "agent_name": baseline.get("agent_name"),
            "suite_id": _norm_str(suite_id) or _norm_str(baseline.get("suite_id")),
            "tags": norm_tags,
            "default_tolerance": tol_f,
            "default_direction": dir_s,
            "threshold_overrides": norm_overrides,
            "status": st,
            "description": _norm_str(description),
            "updated_at": _iso(now_dt),
        }

    @staticmethod
    def _filter_watches_by_tag(
        docs: List[Dict[str, Any]],
        tag_filter: Optional[str],
    ) -> List[Dict[str, Any]]:
        cleaned: List[Dict[str, Any]] = []
        for d in docs:
            if not isinstance(d, dict):
                continue
            if tag_filter is not None:
                wtags = d.get("tags") or []
                if tag_filter not in wtags:
                    continue
            cleaned.append({k: v for k, v in d.items() if k != "_id"})
        cleaned.sort(
            key=lambda d: d.get("updated_at") or d.get("created_at") or "",
            reverse=True,
        )
        return cleaned

    def _resolve_baseline(self, bid: str) -> Optional[Dict[str, Any]]:
        named = self.baselines.get_baseline(baseline_id=bid)
        if named is not None:
            named.setdefault("source_type", "named")
            return named
        from services.simulation.regression_service import RegressionService

        sim = RegressionService(self.db).get_baseline(bid)
        if sim is None:
            return None
        source_type = sim.get("source_type") or (
            "dialog_run" if sim.get("run_id") and not sim.get("suite_id") else "suite"
        )
        name = (
            sim.get("description")
            or sim.get("model_version")
            or sim.get("agent_name")
            or sim.get("suite_name")
            or "Preferred baseline"
        )
        return {
            "baseline_id": sim.get("_id") or bid,
            "name": name,
            "metric_baseline": sim.get("scores") or {},
            "suite_id": sim.get("suite_id"),
            "source_type": source_type,
            "agent_name": sim.get("agent_name"),
            "agent_definition_id": sim.get("agent_definition_id"),
            "thresholds": sim.get("thresholds") or {},
        }

    def _compare_watch_to_current(
        self,
        watch: Dict[str, Any],
        current_metrics: Any,
        merged_overrides: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        source_type = watch.get("source_type")
        if source_type in {"dialog_run", "suite"}:
            from services.simulation.regression_baseline_service import (
                default_compare_metrics,
            )

            baseline = self._resolve_baseline(watch.get("baseline_id") or "")
            if baseline is None:
                raise ValueError(f"baseline not found: {watch.get('baseline_id')!r}")
            result = default_compare_metrics(
                baseline.get("metric_baseline"),
                current_metrics,
                thresholds=None,
                default_tolerance=watch.get("default_tolerance") or DEFAULT_TOLERANCE,
                default_direction=watch.get("default_direction") or DEFAULT_DIRECTION,
            )
            if source_type == "dialog_run":
                for metric in result.get("metrics") or []:
                    delta = metric.get("delta")
                    tolerance = (
                        metric.get("tolerance")
                        or watch.get("default_tolerance")
                        or DEFAULT_TOLERANCE
                    )
                    if delta is None:
                        continue
                    if abs(float(delta)) > float(tolerance):
                        metric["verdict"] = "regression"
                regressions = [
                    m
                    for m in (result.get("metrics") or [])
                    if m.get("verdict") == "regression"
                ]
                summary = result.setdefault("summary", {})
                summary["regressions_count"] = len(regressions)
                summary["overall_pass"] = len(regressions) == 0
            result["baseline_id"] = baseline.get("baseline_id")
            result["baseline_name"] = baseline.get("name")
            return result
        return self.baselines.compare_to_baseline(
            **self._compare_args_for_watch(watch, current_metrics, merged_overrides)
        )

    def _current_metrics_from_simulation(
        self, watch: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        bid = _norm_str(watch.get("baseline_id"))
        if bid is None:
            return None
        from services.simulation.regression_service import RegressionService

        compared = RegressionService(self.db).compare_results(baseline_id=bid)
        if compared.get("error"):
            return None
        return compared.get("current_scores") or None

    def _simulation_runs_as_comparisons(self) -> List[Dict[str, Any]]:
        from services.simulation.regression_service import RegressionService

        rows: List[Dict[str, Any]] = []
        for run in RegressionService(self.db).list_runs():
            created = run.get("run_at")
            if hasattr(created, "isoformat"):
                created = created.isoformat()
            source_type = run.get("source_type") or (
                "dialog_run" if not run.get("suite_id") else "suite"
            )
            rows.append({
                "comparison_id": f"sim-run-{run.get('_id')}",
                "watch_id": None,
                "watch_name": "Simulation drift check",
                "baseline_id": run.get("baseline_id"),
                "suite_id": run.get("suite_id"),
                "source_type": source_type,
                "agent_name": run.get("agent_name"),
                "run_label": run.get("dialog_run_id") or run.get("_id"),
                "overall_pass": bool(run.get("overall_pass")),
                "regressions_count": int(run.get("regressions_count") or 0),
                "missing_count": 0,
                "created_at": created,
                "origin": "simulation",
            })
        return rows

    def _resolve_watch_for_run(
        self,
        *,
        watch_id: Any,
        suite_id: Any,
        tags: Any,
    ) -> Tuple[Dict[str, Any], str]:
        wid = _norm_str(watch_id)
        if wid is not None:
            watch = self.get_watch(watch_id=wid)
            if watch is None:
                raise ValueError(f"watch not found: {wid!r}")
            return watch, "explicit"

        watches = self.list_watches(limit=self.MAX_LIST_LIMIT)
        selection = default_select_watch(watches, suite_id=suite_id, tags=tags)
        if selection["reason"] == "ambiguous":
            raise ValueError("multiple watches match this run — specify watch_id")
        watch = selection["match"]
        if watch is None:
            raise ValueError("no active watch matches this run (suite/tags)")
        return watch, "auto"

    @staticmethod
    def _ensure_watch_active(watch: Dict[str, Any]) -> None:
        status = _norm_status(watch.get("status")) or DEFAULT_WATCH_STATUS
        if status != "active":
            raise ValueError(
                f"watch {watch.get('watch_id')!r} is not active (status={status!r})"
            )

    @staticmethod
    def _compare_args_for_watch(
        watch: Dict[str, Any],
        current_metrics: Any,
        merged_overrides: Dict[str, Dict[str, Any]],
    ) -> Dict[str, Any]:
        compare_args: Dict[str, Any] = {
            "baseline_id": watch.get("baseline_id"),
            "current_metrics": current_metrics,
            "threshold_overrides": merged_overrides or None,
        }
        if watch.get("default_tolerance") is not None:
            compare_args["default_tolerance"] = watch.get("default_tolerance")
        if watch.get("default_direction") is not None:
            compare_args["default_direction"] = watch.get("default_direction")
        return compare_args

    @staticmethod
    def _build_comparison_record(
        *,
        comparison_id: str,
        watch: Dict[str, Any],
        result: Dict[str, Any],
        summary: Dict[str, Any],
        suite_id: Any,
        tags: Any,
        run_label: Any,
        selection_reason: str,
        created_by: Any,
        now_dt: dt.datetime,
    ) -> Dict[str, Any]:
        run_tags = (
            _coerce_tags(tags) if tags is not None else list(watch.get("tags") or [])
        )
        return {
            "comparison_id": comparison_id,
            "watch_id": watch.get("watch_id"),
            "watch_name": watch.get("name"),
            "baseline_id": result.get("baseline_id"),
            "baseline_name": result.get("baseline_name"),
            "suite_id": _norm_str(suite_id) or _norm_str(watch.get("suite_id")),
            "tags": run_tags,
            "run_label": _norm_str(run_label),
            "selection_reason": selection_reason,
            "overall_pass": bool(summary.get("overall_pass")),
            "regressions_count": int(summary.get("regressions_count") or 0),
            "missing_count": int(summary.get("missing_count") or 0),
            "improvements_count": int(summary.get("improvements_count") or 0),
            "within_tolerance_count": int(summary.get("within_tolerance_count") or 0),
            "new_metrics_count": int(summary.get("new_metrics_count") or 0),
            "metrics": result.get("metrics") or [],
            "thresholds": result.get("thresholds") or {},
            "created_by": _norm_str(created_by),
            "created_at": _iso(now_dt),
        }
