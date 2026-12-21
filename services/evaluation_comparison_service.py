"""Evaluation comparison — side-by-side diff (ADR-006 deferred phase).

Produces a structured diff between two completed evaluation runs so the
frontend (or a CI gate) can render "baseline vs candidate" view without
doing the arithmetic itself. Complements iter 63's regression_service
which focuses on the simulation subsystem — this one operates on
regular evaluation results.

Input normalisation: callers pass evaluation data in this shape::

    {
        "evaluation_id": str,
        "label": str | None,
        "metrics": {metric_name: float, ...},   # aggregate per-metric
        "results": [
            {
                "qa_id": str,
                "question": str | None,
                "groundtruth": str | None,
                "response": str | None,
                "metrics": {metric_name: float, ...},
            },
            ...
        ],
    }

The pure helpers operate on this normalised shape so they can be
exercised without loading anything from Mongo. The service persists
computed diffs to ``evaluation_comparisons`` for later retrieval by a
saved-comparisons UI.

Module is stdlib-only and import-safe without ``databricks_langchain``
/ pandas / NumPy at module scope.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_diff_metrics",
    "default_diff_results",
    "default_summarize_comparison",
    "EvaluationComparisonService",
    "REGRESSION",
    "IMPROVEMENT",
    "STABLE",
    "MISSING",
]


REGRESSION = "regression"
IMPROVEMENT = "improvement"
STABLE = "stable"
MISSING = "missing"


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


def _as_float(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def _classify_delta(
    base: Optional[float],
    candidate: Optional[float],
    threshold: float,
    *,
    higher_is_better: bool = True,
) -> str:
    """Classify a metric delta against a threshold.

    ``higher_is_better=True`` (default) means +delta is improvement.
    ``False`` inverts (used for toxicity/bias/faithfulness-error where
    low scores are good).
    """
    if base is None or candidate is None:
        return MISSING
    delta = candidate - base
    if abs(delta) <= threshold:
        return STABLE
    if higher_is_better:
        return IMPROVEMENT if delta > 0 else REGRESSION
    return IMPROVEMENT if delta < 0 else REGRESSION


def default_diff_metrics(
    base_metrics: Optional[Dict[str, Any]],
    candidate_metrics: Optional[Dict[str, Any]],
    *,
    threshold: float = 0.05,
    lower_is_better: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Per-metric delta with regression/improvement flag.

    Returns a list sorted by metric name. Each entry::

        {
            "metric": str,
            "baseline": float | None,
            "candidate": float | None,
            "delta": float | None,
            "status": "regression" | "improvement" | "stable" | "missing",
            "higher_is_better": bool,
        }

    Metrics present in only one side get ``status=missing`` and
    ``delta=None``.
    """
    base = base_metrics if isinstance(base_metrics, dict) else {}
    cand = candidate_metrics if isinstance(candidate_metrics, dict) else {}
    lib_set = set()
    if lower_is_better:
        lib_set = {
            s.strip().lower()
            for s in lower_is_better
            if isinstance(s, str) and s.strip()
        }
    names = sorted(set(base.keys()) | set(cand.keys()))
    out: List[Dict[str, Any]] = []
    for name in names:
        b = _as_float(base.get(name))
        c = _as_float(cand.get(name))
        higher = name.lower() not in lib_set
        status = _classify_delta(b, c, threshold, higher_is_better=higher)
        delta: Optional[float] = None
        if b is not None and c is not None:
            delta = round(c - b, 6)
        out.append({
            "metric": name,
            "baseline": b,
            "candidate": c,
            "delta": delta,
            "status": status,
            "higher_is_better": higher,
        })
    return out


def _index_results_by_key(
    results: Optional[Iterable[Dict[str, Any]]],
    match_key: str,
) -> Dict[str, Dict[str, Any]]:
    indexed: Dict[str, Dict[str, Any]] = {}
    if not results:
        return indexed
    for item in results:
        if not isinstance(item, dict):
            continue
        key = item.get(match_key)
        if not isinstance(key, str) or not key.strip():
            continue
        indexed[key.strip()] = item
    return indexed


def _diff_presence(base: Optional[dict], candidate: Optional[dict]) -> str:
    if base is not None and candidate is not None:
        return "both"
    if base is not None:
        return "base_only"
    return "candidate_only"


def _diff_field_value(b: Optional[dict], c: Optional[dict], name: str) -> Any:
    if c is not None and c.get(name) is not None:
        return c.get(name)
    if b is not None and b.get(name) is not None:
        return b.get(name)
    return None


def _per_metric_diffs(
    b_metrics: dict,
    c_metrics: dict,
    lib_set: set,
    threshold: float,
) -> tuple:
    per_metric: List[Dict[str, Any]] = []
    worst = STABLE
    metric_names = sorted(set(b_metrics.keys()) | set(c_metrics.keys()))
    for mname in metric_names:
        bv = _as_float(b_metrics.get(mname))
        cv = _as_float(c_metrics.get(mname))
        higher = mname.lower() not in lib_set
        status = _classify_delta(bv, cv, threshold, higher_is_better=higher)
        worst = _escalate_status(worst, status)
        per_metric.append({
            "metric": mname,
            "baseline": bv,
            "candidate": cv,
            "delta": round(cv - bv, 6) if bv is not None and cv is not None else None,
            "status": status,
            "higher_is_better": higher,
        })
    return per_metric, worst


def _diff_result_entry(
    key: str,
    base_map: Dict[str, dict],
    cand_map: Dict[str, dict],
    match_key: str,
    lib_set: set,
    threshold: float,
) -> Dict[str, Any]:
    b = base_map.get(key)
    c = cand_map.get(key)
    presence = _diff_presence(b, c)
    b_metrics = (b or {}).get("metrics") if isinstance(b, dict) else {}
    c_metrics = (c or {}).get("metrics") if isinstance(c, dict) else {}
    if not isinstance(b_metrics, dict):
        b_metrics = {}
    if not isinstance(c_metrics, dict):
        c_metrics = {}
    per_metric, worst = _per_metric_diffs(b_metrics, c_metrics, lib_set, threshold)
    return {
        match_key: key,
        "presence": presence,
        "question": _diff_field_value(b, c, "question"),
        "groundtruth": _diff_field_value(b, c, "groundtruth"),
        "base_response": b.get("response") if isinstance(b, dict) else None,
        "candidate_response": c.get("response") if isinstance(c, dict) else None,
        "per_metric": per_metric,
        "worst_status": MISSING if presence != "both" else worst,
    }


def default_diff_results(
    base_results: Optional[Iterable[Dict[str, Any]]],
    candidate_results: Optional[Iterable[Dict[str, Any]]],
    *,
    match_key: str = "qa_id",
    threshold: float = 0.05,
    lower_is_better: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Per-item side-by-side diff keyed by ``match_key``.

    Items present in only one side are emitted with
    ``presence=base_only`` or ``presence=candidate_only``.
    """
    lib_set = set()
    if lower_is_better:
        lib_set = {
            s.strip().lower()
            for s in lower_is_better
            if isinstance(s, str) and s.strip()
        }
    base_map = _index_results_by_key(base_results, match_key)
    cand_map = _index_results_by_key(candidate_results, match_key)
    keys = sorted(set(base_map.keys()) | set(cand_map.keys()))
    return [
        _diff_result_entry(key, base_map, cand_map, match_key, lib_set, threshold)
        for key in keys
    ]


def _escalate_status(current: str, incoming: str) -> str:
    """Return the worse of two statuses (regression > missing > improvement > stable)."""
    order = {REGRESSION: 3, MISSING: 2, IMPROVEMENT: 1, STABLE: 0}
    if order.get(incoming, 0) > order.get(current, 0):
        return incoming
    return current


def _metric_diff_summary(metric_diff: Optional[Iterable[Dict[str, Any]]]) -> tuple:
    metric_stats = {REGRESSION: 0, IMPROVEMENT: 0, STABLE: 0, MISSING: 0}
    regressed_metrics: List[str] = []
    improved_metrics: List[str] = []
    for row in metric_diff or []:
        if not isinstance(row, dict):
            continue
        status = row.get("status")
        if isinstance(status, str) and status in metric_stats:
            metric_stats[status] += 1
        if status == REGRESSION and isinstance(row.get("metric"), str):
            regressed_metrics.append(row["metric"])
        if status == IMPROVEMENT and isinstance(row.get("metric"), str):
            improved_metrics.append(row["metric"])
    return metric_stats, sorted(regressed_metrics), sorted(improved_metrics)


def _result_diff_summary(result_diff: Optional[Iterable[Dict[str, Any]]]) -> Dict[str, int]:
    result_stats = {
        "total": 0,
        "both": 0,
        "base_only": 0,
        "candidate_only": 0,
        "regression_items": 0,
        "improvement_items": 0,
        "stable_items": 0,
        "missing_items": 0,
    }
    for row in result_diff or []:
        if not isinstance(row, dict):
            continue
        result_stats["total"] += 1
        presence = row.get("presence")
        if presence in ("both", "base_only", "candidate_only"):
            result_stats[presence] += 1
        worst = row.get("worst_status")
        if worst == REGRESSION:
            result_stats["regression_items"] += 1
        elif worst == IMPROVEMENT:
            result_stats["improvement_items"] += 1
        elif worst == STABLE:
            result_stats["stable_items"] += 1
        elif worst == MISSING:
            result_stats["missing_items"] += 1
    return result_stats


def default_summarize_comparison(
    metric_diff: Optional[Iterable[Dict[str, Any]]],
    result_diff: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate metric + result diffs into a compact summary."""
    metric_stats, regressed_metrics, improved_metrics = _metric_diff_summary(metric_diff)
    result_stats = _result_diff_summary(result_diff)
    overall_pass = metric_stats[REGRESSION] == 0 and result_stats["regression_items"] == 0
    return {
        "overall_pass": overall_pass,
        "metric_stats": metric_stats,
        "regressed_metrics": regressed_metrics,
        "improved_metrics": improved_metrics,
        "result_stats": result_stats,
    }


def _clean_eval(payload: Any, *, field: str) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError(f"{field} must be a dict, got {type(payload).__name__}")
    evid = payload.get("evaluation_id")
    if _blank(evid) or not isinstance(evid, str):
        raise ValueError(f"{field}.evaluation_id is required")
    metrics = payload.get("metrics")
    if metrics is not None and not isinstance(metrics, dict):
        raise ValueError(f"{field}.metrics must be a dict when provided")
    results = payload.get("results")
    if results is not None and not isinstance(results, (list, tuple)):
        raise ValueError(f"{field}.results must be a list when provided")
    label = payload.get("label")
    if label is not None and not isinstance(label, str):
        raise ValueError(f"{field}.label must be a string when provided")
    return {
        "evaluation_id": evid.strip(),
        "label": label.strip() if isinstance(label, str) and label.strip() else None,
        "metrics": dict(metrics) if isinstance(metrics, dict) else {},
        "results": list(results) if isinstance(results, (list, tuple)) else [],
    }


class EvaluationComparisonService:
    """Side-by-side comparison of two evaluation runs.

    Collections:
      - ``evaluation_comparisons`` : persisted diffs (optional)
    """

    COMPARISONS_COLLECTION = "evaluation_comparisons"
    DEFAULT_THRESHOLD = 0.05

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # local import

            self.db = MongoDB()
        else:
            self.db = db

    # ---- live comparison -------------------------------------------

    def compare(
        self,
        *,
        baseline: Any,
        candidate: Any,
        threshold: Any = None,
        match_key: Any = "qa_id",
        lower_is_better: Any = None,
    ) -> Dict[str, Any]:
        base = _clean_eval(baseline, field="baseline")
        cand = _clean_eval(candidate, field="candidate")
        thr = self._coerce_threshold(threshold)
        mkey = self._coerce_match_key(match_key)
        lib = self._coerce_lib(lower_is_better)
        m_diff = default_diff_metrics(
            base["metrics"],
            cand["metrics"],
            threshold=thr,
            lower_is_better=lib,
        )
        r_diff = default_diff_results(
            base["results"],
            cand["results"],
            match_key=mkey,
            threshold=thr,
            lower_is_better=lib,
        )
        summary = default_summarize_comparison(m_diff, r_diff)
        return {
            "baseline": {
                "evaluation_id": base["evaluation_id"],
                "label": base["label"],
            },
            "candidate": {
                "evaluation_id": cand["evaluation_id"],
                "label": cand["label"],
            },
            "threshold": thr,
            "match_key": mkey,
            "lower_is_better": sorted(lib),
            "metric_diff": m_diff,
            "result_diff": r_diff,
            "summary": summary,
        }

    def compare_and_save(
        self,
        *,
        baseline: Any,
        candidate: Any,
        threshold: Any = None,
        match_key: Any = "qa_id",
        lower_is_better: Any = None,
        note: Any = None,
        created_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        diff = self.compare(
            baseline=baseline,
            candidate=candidate,
            threshold=threshold,
            match_key=match_key,
            lower_is_better=lower_is_better,
        )
        now_dt = _to_utc(now) or _utcnow()
        comp_id = str(uuid.uuid4())
        doc = {
            "comparison_id": comp_id,
            "baseline_evaluation_id": diff["baseline"]["evaluation_id"],
            "candidate_evaluation_id": diff["candidate"]["evaluation_id"],
            "baseline_label": diff["baseline"]["label"],
            "candidate_label": diff["candidate"]["label"],
            "threshold": diff["threshold"],
            "match_key": diff["match_key"],
            "lower_is_better": diff["lower_is_better"],
            "metric_diff": diff["metric_diff"],
            "result_diff": diff["result_diff"],
            "summary": diff["summary"],
            "note": note.strip() if isinstance(note, str) and note.strip() else None,
            "created_by": (
                created_by.strip()
                if isinstance(created_by, str) and created_by.strip()
                else None
            ),
            "created_at": _iso(now_dt),
        }
        self.db.get_collection(self.COMPARISONS_COLLECTION).insert_one(dict(doc))
        return {"saved": True, "comparison_id": comp_id, "comparison": doc}

    # ---- persistence -----------------------------------------------

    @staticmethod
    def _apply_string_filter(query: Dict[str, Any], field: str, value: Any, label: str) -> None:
        if value is None or _blank(value):
            return
        if not isinstance(value, str):
            raise ValueError(f"{label} must be a string")
        query[field] = value.strip()

    @staticmethod
    def _clamp_comparison_limit(limit: Any) -> int:
        try:
            lim = int(limit) if limit is not None else 50
        except (TypeError, ValueError):
            lim = 50
        return max(1, min(lim, 500))

    def list_comparisons(
        self,
        *,
        baseline_evaluation_id: Any = None,
        candidate_evaluation_id: Any = None,
        created_by: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        self._apply_string_filter(
            query, "baseline_evaluation_id", baseline_evaluation_id, "baseline_evaluation_id"
        )
        self._apply_string_filter(
            query, "candidate_evaluation_id", candidate_evaluation_id, "candidate_evaluation_id"
        )
        self._apply_string_filter(query, "created_by", created_by, "created_by")
        if since is not None:
            since_dt = _to_utc(since)
            if since_dt is None:
                raise ValueError(f"since could not be parsed: {since!r}")
            query["created_at"] = {"$gte": _iso(since_dt)}
        lim = self._clamp_comparison_limit(limit)
        docs = list(self.db.get_collection(self.COMPARISONS_COLLECTION).find(query))
        docs = [
            {k: v for k, v in d.items() if k != "_id"}
            for d in docs
            if isinstance(d, dict)
        ]
        docs.sort(key=lambda d: d.get("created_at") or "", reverse=True)
        return docs[:lim]

    def get_comparison(self, *, comparison_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(comparison_id) or not isinstance(comparison_id, str):
            raise ValueError("comparison_id is required")
        doc = self.db.get_collection(self.COMPARISONS_COLLECTION).find_one(
            {"comparison_id": comparison_id.strip()}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_comparison(self, *, comparison_id: Any) -> Dict[str, Any]:
        if _blank(comparison_id) or not isinstance(comparison_id, str):
            raise ValueError("comparison_id is required")
        cid = comparison_id.strip()
        existing = self.db.get_collection(self.COMPARISONS_COLLECTION).find_one(
            {"comparison_id": cid}
        )
        if existing is None:
            return {"deleted": False, "comparison_id": cid, "skipped_reason": "not_found"}
        self.db.get_collection(self.COMPARISONS_COLLECTION).delete_one({"comparison_id": cid})
        return {"deleted": True, "comparison_id": cid, "skipped_reason": None}

    # ---- summary ---------------------------------------------------

    def summarize(
        self,
        *,
        baseline_evaluation_id: Any = None,
        candidate_evaluation_id: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_comparisons(
            baseline_evaluation_id=baseline_evaluation_id,
            candidate_evaluation_id=candidate_evaluation_id,
            since=since,
            limit=500,
        )
        totals = self._summarize_comparison_entries(entries)
        totals["filter"] = self._summarize_filter(
            baseline_evaluation_id, candidate_evaluation_id, since
        )
        return totals

    @staticmethod
    def _summarize_comparison_entries(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
        total = 0
        passing = 0
        regressed = 0
        regressed_metric_counts: Dict[str, int] = {}
        for item in entries:
            total += 1
            summary = item.get("summary") or {}
            if summary.get("overall_pass"):
                passing += 1
            else:
                regressed += 1
            for m in summary.get("regressed_metrics") or []:
                if isinstance(m, str):
                    regressed_metric_counts[m] = regressed_metric_counts.get(m, 0) + 1
        return {
            "total": total,
            "passing_count": passing,
            "regressed_count": regressed,
            "pass_rate": (passing / total) if total else None,
            "regressed_metric_counts": regressed_metric_counts,
        }

    @staticmethod
    def _summarize_filter(
        baseline_evaluation_id: Any,
        candidate_evaluation_id: Any,
        since: Any,
    ) -> Dict[str, Any]:
        return {
            "baseline_evaluation_id": (
                baseline_evaluation_id.strip()
                if isinstance(baseline_evaluation_id, str) and baseline_evaluation_id.strip()
                else None
            ),
            "candidate_evaluation_id": (
                candidate_evaluation_id.strip()
                if isinstance(candidate_evaluation_id, str) and candidate_evaluation_id.strip()
                else None
            ),
            "since": _iso(_to_utc(since)) if since is not None else None,
        }

    # ---- helpers ---------------------------------------------------

    def _coerce_threshold(self, raw: Any) -> float:
        if raw is None:
            return self.DEFAULT_THRESHOLD
        v = _as_float(raw)
        if v is None or v < 0:
            raise ValueError(f"threshold must be a non-negative number, got {raw!r}")
        return v

    def _coerce_match_key(self, raw: Any) -> str:
        if raw is None:
            return "qa_id"
        if not isinstance(raw, str) or not raw.strip():
            raise ValueError("match_key must be a non-empty string")
        return raw.strip()

    def _coerce_lib(self, raw: Any) -> List[str]:
        if raw is None:
            return []
        if isinstance(raw, str):
            items = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            raise ValueError("lower_is_better must be a string or iterable of strings")
        out: List[str] = []
        seen: set = set()
        for item in items:
            if not isinstance(item, str):
                continue
            t = item.strip().lower()
            if not t or t in seen:
                continue
            seen.add(t)
            out.append(t)
        return out
