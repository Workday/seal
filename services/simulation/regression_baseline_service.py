"""Regression test baselines (ADR-015 deferred phase, iter 76).

Pin a canonical "green bar" of evaluation metrics as a *baseline*, then
compare future runs against it to detect performance regressions with
configurable per-metric tolerance.

Scope is intentionally narrow:
  - A baseline is an immutable snapshot: ``{metric_name: number}`` plus
    per-metric thresholds (``tolerance`` + ``direction``). No in-place
    mutation; retire-and-replace only.
  - Comparison is deterministic and stdlib-only: numeric deltas with
    a direction-aware verdict (``regression`` / ``improvement`` /
    ``within_tolerance`` / ``missing`` / ``new_metric``).
  - The overall run is ``pass`` iff no metrics regressed and no
    baseline metric is missing from the current run.

Persistence: ``regression_baselines`` collection holds named baseline
records so teams can pin a release-candidate metric set and compare
subsequent CI runs against it.

Stdlib-only (math, datetime, uuid, typing). Import-safe without
``databricks_langchain``.
"""
from __future__ import annotations

import datetime as dt
import math
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_normalize_metrics",
    "default_merge_thresholds",
    "default_compare_metrics",
    "default_summarize_baselines",
    "RegressionBaselineService",
    "DIRECTIONS",
    "VERDICTS",
    "DEFAULT_TOLERANCE",
    "DEFAULT_DIRECTION",
]


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DIRECTIONS: Tuple[str, ...] = ("higher_is_better", "lower_is_better")
VERDICTS: Tuple[str, ...] = (
    "within_tolerance",
    "regression",
    "improvement",
    "missing",
    "new_metric",
)
DEFAULT_TOLERANCE: float = 0.05
DEFAULT_DIRECTION: str = "higher_is_better"
# Small slack to keep floating-point boundary comparisons inclusive
# (e.g. abs(1.0 - 0.95) == 0.050000000000000044, but users mean 0.05).
_TOLERANCE_EPSILON: float = 1e-9


# ---------------------------------------------------------------------------
# Helpers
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


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _norm_str(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _coerce_number(value: Any) -> Optional[float]:
    """Return ``float(value)`` or ``None`` if value is non-finite/non-numeric."""
    if isinstance(value, bool):
        # booleans are ints in python; reject to avoid accidental True=1.0
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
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
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _norm_metric_key(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    t = value.strip()
    if not t:
        return None
    return t


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def default_normalize_metrics(raw: Any) -> Dict[str, float]:
    """Coerce a dict-like of metric values into ``{str: float}``.

    Non-dict input, empty strings, non-finite numbers, and
    non-numeric values are silently dropped. Callers that want
    validation should check for missing keys themselves.
    """
    out: Dict[str, float] = {}
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        key = _norm_metric_key(k)
        if key is None:
            continue
        val = _coerce_number(v)
        if val is None:
            continue
        out[key] = val
    return out


def _merge_threshold_entry(
    out: Dict[str, Dict[str, Any]],
    key: str,
    v: Dict[str, Any],
) -> None:
    record = dict(out.get(key) or {})
    if "tolerance" in v:
        tol = _coerce_number(v.get("tolerance"))
        if tol is not None and tol >= 0:
            record["tolerance"] = tol
    if "direction" in v:
        d = v.get("direction")
        if isinstance(d, str) and d.strip() in DIRECTIONS:
            record["direction"] = d.strip()
    if record:
        out[key] = record


def default_merge_thresholds(
    base: Any,
    override: Any = None,
) -> Dict[str, Dict[str, Any]]:
    """Merge two per-metric threshold dicts.

    Shape: ``{metric_name: {tolerance: float, direction: str}}``.
    Unknown directions are silently dropped. ``override`` wins per-metric.
    """
    out: Dict[str, Dict[str, Any]] = {}
    for src in (base, override):
        if not isinstance(src, dict):
            continue
        for k, v in src.items():
            key = _norm_metric_key(k)
            if key is None:
                continue
            if not isinstance(v, dict):
                continue
            _merge_threshold_entry(out, key, v)
    return out


def _resolve_threshold(
    thresholds: Dict[str, Dict[str, Any]],
    metric: str,
    *,
    default_tolerance: float,
    default_direction: str,
) -> Tuple[float, str]:
    entry = thresholds.get(metric) or {}
    tol = entry.get("tolerance") if isinstance(entry, dict) else None
    tol_f = _coerce_number(tol)
    if tol_f is None or tol_f < 0:
        tol_f = float(default_tolerance)
    direction = entry.get("direction") if isinstance(entry, dict) else None
    if not isinstance(direction, str) or direction not in DIRECTIONS:
        direction = default_direction
    return tol_f, direction


def _metric_comparison_verdict(
    base_val: Optional[float],
    curr_val: Optional[float],
    *,
    tol: float,
    direction: str,
) -> Tuple[str, Optional[float]]:
    if base_val is None:
        return "new_metric", None
    if curr_val is None:
        return "missing", None
    delta = curr_val - base_val
    if abs(delta) <= tol + _TOLERANCE_EPSILON:
        return "within_tolerance", delta
    if direction == "higher_is_better":
        verdict = "regression" if delta < 0 else "improvement"
    else:
        verdict = "regression" if delta > 0 else "improvement"
    return verdict, delta


def default_compare_metrics(
    baseline: Any,
    current: Any,
    *,
    thresholds: Any = None,
    default_tolerance: Any = DEFAULT_TOLERANCE,
    default_direction: Any = DEFAULT_DIRECTION,
) -> Dict[str, Any]:
    """Compare two metric dicts. Returns per-metric verdicts + summary.

    Verdicts:
      - ``within_tolerance``: ``abs(current-baseline) <= tolerance`` → pass
      - ``regression``: exceeds tolerance in the *worse* direction → fail
      - ``improvement``: exceeds tolerance in the *better* direction → pass
      - ``missing``: metric in baseline but not in current → fail
      - ``new_metric``: metric in current but not in baseline → informational

    Overall ``pass`` iff zero regressions and zero missing metrics.
    """
    base = default_normalize_metrics(baseline)
    curr = default_normalize_metrics(current)
    merged_thresholds = default_merge_thresholds(thresholds)
    default_tol = _coerce_number(default_tolerance)
    if default_tol is None or default_tol < 0:
        default_tol = DEFAULT_TOLERANCE
    default_dir = (
        default_direction
        if isinstance(default_direction, str) and default_direction in DIRECTIONS
        else DEFAULT_DIRECTION
    )
    metrics_out: List[Dict[str, Any]] = []
    counts = {v: 0 for v in VERDICTS}
    all_keys = set(base.keys()) | set(curr.keys())
    for key in sorted(all_keys):
        base_val = base.get(key)
        curr_val = curr.get(key)
        tol, direction = _resolve_threshold(
            merged_thresholds,
            key,
            default_tolerance=default_tol,
            default_direction=default_dir,
        )
        verdict, delta = _metric_comparison_verdict(
            base_val, curr_val, tol=tol, direction=direction,
        )
        counts[verdict] += 1
        metrics_out.append({
            "metric": key,
            "baseline": base_val,
            "current": curr_val,
            "delta": delta,
            "tolerance": tol,
            "direction": direction,
            "verdict": verdict,
        })
    overall_pass = counts["regression"] == 0 and counts["missing"] == 0
    return {
        "metrics": metrics_out,
        "summary": {
            "overall_pass": overall_pass,
            "counts": dict(counts),
            "regressions_count": counts["regression"],
            "missing_count": counts["missing"],
            "improvements_count": counts["improvement"],
            "within_tolerance_count": counts["within_tolerance"],
            "new_metrics_count": counts["new_metric"],
        },
    }


def _accumulate_baseline_row(
    row: Dict[str, Any],
    totals: Dict[str, int],
    by_suite: Dict[str, int],
    by_creator: Dict[str, int],
    by_tag: Dict[str, int],
) -> None:
    totals["baselines"] += 1
    metrics = row.get("metric_baseline") or {}
    if isinstance(metrics, dict):
        totals["metrics"] += len(metrics)
    suite = row.get("suite_id")
    if isinstance(suite, str) and suite.strip():
        by_suite[suite] = by_suite.get(suite, 0) + 1
    cb = row.get("created_by")
    if isinstance(cb, str) and cb.strip():
        by_creator[cb] = by_creator.get(cb, 0) + 1
    tags = row.get("tags") or []
    if isinstance(tags, list):
        for t in tags:
            if isinstance(t, str) and t.strip():
                by_tag[t] = by_tag.get(t, 0) + 1


def default_summarize_baselines(
    records: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate counts across saved baselines."""
    totals = {"baselines": 0, "metrics": 0}
    by_suite: Dict[str, int] = {}
    by_creator: Dict[str, int] = {}
    by_tag: Dict[str, int] = {}
    for row in records or []:
        if not isinstance(row, dict):
            continue
        _accumulate_baseline_row(row, totals, by_suite, by_creator, by_tag)
    return {
        "totals": totals,
        "by_suite": dict(sorted(by_suite.items())),
        "by_creator": dict(sorted(by_creator.items())),
        "by_tag": dict(sorted(by_tag.items())),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class RegressionBaselineService:
    """Regression baseline persistence + comparison (ADR-015).

    Collection:
      - ``regression_baselines`` : named snapshot of evaluation metrics
        used as a reference point for later runs.
    """

    COLLECTION = "regression_baselines"
    MAX_LIST_LIMIT = 500

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # lazy import

            self.db = MongoDB()
        else:
            self.db = db

    # ---- persistence ---------------------------------------------

    def save_baseline(
        self,
        *,
        name: Any,
        metric_baseline: Any,
        thresholds: Any = None,
        description: Any = None,
        source_evaluation_id: Any = None,
        suite_id: Any = None,
        tags: Any = None,
        created_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        nm = _norm_str(name)
        if nm is None:
            raise ValueError("name is required")
        metrics = default_normalize_metrics(metric_baseline)
        if not metrics:
            raise ValueError(
                "metric_baseline must be a non-empty dict of numeric values"
            )
        merged_thresholds = default_merge_thresholds(thresholds)
        norm_tags = _coerce_tags(tags)
        baseline_id = str(uuid.uuid4())
        now_dt = _to_utc(now) or _utcnow()
        record = {
            "baseline_id": baseline_id,
            "name": nm,
            "description": _norm_str(description),
            "source_evaluation_id": _norm_str(source_evaluation_id),
            "suite_id": _norm_str(suite_id),
            "tags": norm_tags,
            "created_by": _norm_str(created_by),
            "created_at": _iso(now_dt),
            "metric_baseline": metrics,
            "thresholds": merged_thresholds,
            "metric_count": len(metrics),
        }
        self.db.get_collection(self.COLLECTION).insert_one(dict(record))
        safe = {k: v for k, v in record.items() if k != "_id"}
        return {"saved": True, "baseline_id": baseline_id, "baseline": safe}

    def list_baselines(
        self,
        *,
        name: Any = None,
        suite_id: Any = None,
        source_evaluation_id: Any = None,
        created_by: Any = None,
        tag: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        nm = _norm_str(name)
        if nm is not None:
            query["name"] = nm
        sid = _norm_str(suite_id)
        if sid is not None:
            query["suite_id"] = sid
        eid = _norm_str(source_evaluation_id)
        if eid is not None:
            query["source_evaluation_id"] = eid
        cb = _norm_str(created_by)
        if cb is not None:
            query["created_by"] = cb
        if since is not None:
            since_dt = _to_utc(since)
            if since_dt is None:
                raise ValueError(f"since could not be parsed: {since!r}")
            query["created_at"] = {"$gte": _iso(since_dt)}
        lim = _coerce_list_limit(limit, max_limit=self.MAX_LIST_LIMIT)
        docs = list(self.db.get_collection(self.COLLECTION).find(query))
        tag_filter = _norm_str(tag)
        return _filter_baselines_by_tag(docs, tag_filter)[:lim]

    def get_baseline(self, *, baseline_id: Any) -> Optional[Dict[str, Any]]:
        bid = _norm_str(baseline_id)
        if bid is None:
            raise ValueError("baseline_id is required")
        doc = self.db.get_collection(self.COLLECTION).find_one(
            {"baseline_id": bid}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_baseline(self, *, baseline_id: Any) -> Dict[str, Any]:
        bid = _norm_str(baseline_id)
        if bid is None:
            raise ValueError("baseline_id is required")
        col = self.db.get_collection(self.COLLECTION)
        existing = col.find_one({"baseline_id": bid})
        if existing is None:
            return {
                "deleted": False,
                "baseline_id": bid,
                "skipped_reason": "not_found",
            }
        col.delete_one({"baseline_id": bid})
        return {"deleted": True, "baseline_id": bid, "skipped_reason": None}

    def list_baseline_names(
        self,
        *,
        suite_id: Any = None,
        created_by: Any = None,
    ) -> List[str]:
        """Distinct baseline names, useful for UI dropdowns."""
        rows = self.list_baselines(
            suite_id=suite_id,
            created_by=created_by,
            limit=self.MAX_LIST_LIMIT,
        )
        seen: set = set()
        out: List[str] = []
        for r in rows:
            nm = r.get("name")
            if isinstance(nm, str) and nm not in seen:
                seen.add(nm)
                out.append(nm)
        return sorted(out)

    # ---- comparison ----------------------------------------------

    def compare_to_baseline(
        self,
        *,
        baseline_id: Any,
        current_metrics: Any,
        threshold_overrides: Any = None,
        default_tolerance: Any = DEFAULT_TOLERANCE,
        default_direction: Any = DEFAULT_DIRECTION,
    ) -> Dict[str, Any]:
        baseline = self.get_baseline(baseline_id=baseline_id)
        if baseline is None:
            raise ValueError(f"baseline not found: {baseline_id!r}")
        merged_thresholds = default_merge_thresholds(
            baseline.get("thresholds"), threshold_overrides
        )
        result = default_compare_metrics(
            baseline.get("metric_baseline"),
            current_metrics,
            thresholds=merged_thresholds,
            default_tolerance=default_tolerance,
            default_direction=default_direction,
        )
        result["baseline_id"] = baseline.get("baseline_id")
        result["baseline_name"] = baseline.get("name")
        result["thresholds"] = merged_thresholds
        return result

    def compare_metrics(
        self,
        *,
        baseline_metrics: Any,
        current_metrics: Any,
        thresholds: Any = None,
        default_tolerance: Any = DEFAULT_TOLERANCE,
        default_direction: Any = DEFAULT_DIRECTION,
    ) -> Dict[str, Any]:
        """Ad-hoc compare two metric dicts without a persisted baseline."""
        base = default_normalize_metrics(baseline_metrics)
        if not base:
            raise ValueError(
                "baseline_metrics must be a non-empty dict of numeric values"
            )
        curr = default_normalize_metrics(current_metrics)
        if not curr:
            raise ValueError(
                "current_metrics must be a non-empty dict of numeric values"
            )
        return default_compare_metrics(
            base,
            curr,
            thresholds=thresholds,
            default_tolerance=default_tolerance,
            default_direction=default_direction,
        )

    # ---- aggregate ----------------------------------------------

    def summarize(
        self,
        *,
        name: Any = None,
        suite_id: Any = None,
        created_by: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_baselines(
            name=name,
            suite_id=suite_id,
            created_by=created_by,
            since=since,
            limit=self.MAX_LIST_LIMIT,
        )
        aggregate = default_summarize_baselines(entries)
        aggregate["filter"] = {
            "name": _norm_str(name),
            "suite_id": _norm_str(suite_id),
            "created_by": _norm_str(created_by),
            "since": _iso(_to_utc(since)) if since is not None else None,
        }
        return aggregate


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------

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


def _filter_baselines_by_tag(
    docs: List[Dict[str, Any]],
    tag_filter: Optional[str],
) -> List[Dict[str, Any]]:
    cleaned: List[Dict[str, Any]] = []
    for d in docs:
        if not isinstance(d, dict):
            continue
        if tag_filter is not None:
            tags = d.get("tags") or []
            if tag_filter not in tags:
                continue
        cleaned.append({k: v for k, v in d.items() if k != "_id"})
    cleaned.sort(key=lambda d: d.get("created_at") or "", reverse=True)
    return cleaned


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
