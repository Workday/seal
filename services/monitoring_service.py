"""
Monitoring Service for SEAL Eval Platform (ADR-007 + ADR-012)
Drift detection, policy violation checks, anomaly detection, and dashboard data.
"""

from pydantic import BaseModel, Field
from typing import List, Dict, Any, Optional
from datetime import datetime, timedelta
from core.time_utils import utc_now
from collections import defaultdict
from statistics import mean, stdev
from bson import ObjectId
import logging

logger = logging.getLogger(__name__)

MONGO_MATCH = "$match"
MONGO_SET = "$set"


def _scores_dict_to_metric_row(
    scores: dict,
    prefix: str = "",
) -> dict:
    """Project a {dim: score|{score}} mapping into eval-shape metric rows."""
    row: dict = {}
    for dim, score in scores.items():
        if isinstance(score, dict):
            s = score.get("score")
        else:
            s = score
        if isinstance(s, (int, float)):
            key = f"{prefix}{dim}" if prefix else dim
            row[key] = {"score": float(s)}
    return row


def _judge_result_to_metric_row(r: dict) -> Optional[dict]:
    """Convert one judge result into a per-trace metric row."""
    row: dict = {}
    scores = r.get("scores") if isinstance(r.get("scores"), dict) else None
    if scores:
        for dim, val in scores.items():
            if isinstance(val, (int, float)):
                row[dim] = {"score": float(val)}
    elif isinstance(r.get("score"), (int, float)):
        row["seller_utility"] = {"score": float(r["score"])}
    if isinstance(r.get("score"), (int, float)):
        row["overall"] = {"score": float(r["score"])}
    return row if row else None


def _classify_corpus_status(file_ts: Optional[datetime], qna_ts: Optional[datetime]) -> str:
    if file_ts is None:
        return "fresh"
    if qna_ts is None:
        return "no_qna"
    if file_ts > qna_ts:
        return "stale"
    return "fresh"


def _corpus_entry_sort_key(entry: dict) -> tuple:
    status = entry["status"]
    if status == "stale":
        rank = 0
    elif status == "no_qna":
        rank = 1
    else:
        rank = 2
    return (rank, -(entry.get("staleness_seconds") or 0))


def _sla_timing_stats(values: List[float], percentile_fn) -> Dict[str, Any]:
    if not values:
        return {"count": 0, "mean_seconds": None, "median_seconds": None, "p95_seconds": None}
    sorted_vals = sorted(values)
    return {
        "count": len(values),
        "mean_seconds": round(sum(values) / len(values), 1),
        "median_seconds": round(percentile_fn(sorted_vals, 50) or 0.0, 1),
        "p95_seconds": round(percentile_fn(sorted_vals, 95) or 0.0, 1),
    }


def _process_sla_alert(
    alert: dict,
    now: datetime,
    ack_target_seconds: int,
    coerce_dt,
) -> tuple:
    """Return (status, severity_key, escalated, tta, ttr, open_age, open_breach_entry)."""
    status = alert.get("status", "open")
    severity_key = alert.get("severity", "warning")
    escalated = bool(alert.get("escalation_count", 0))
    ts = coerce_dt(alert.get("timestamp"))
    ack_at = coerce_dt(alert.get("acknowledged_at"))
    resolved_at = coerce_dt(alert.get("resolved_at"))
    tta = None
    ttr = None
    open_age = None
    breach = None
    if not ts:
        return status, severity_key, escalated, tta, ttr, open_age, breach
    if ack_at:
        dt = (ack_at - ts).total_seconds()
        if dt >= 0:
            tta = (dt, dt <= ack_target_seconds)
    if resolved_at:
        dr = (resolved_at - ts).total_seconds()
        if dr >= 0:
            ttr = dr
    if status == "open":
        age = (now - ts).total_seconds()
        open_age = age
        if age > ack_target_seconds:
            breach = {
                "_id": str(alert.get("_id")) if alert.get("_id") else None,
                "alert_type": alert.get("alert_type"),
                "severity": alert.get("severity"),
                "policy_name": (alert.get("details") or {}).get("policy_name")
                or alert.get("policy_name"),
                "age_seconds": round(age, 1),
                "timestamp": ts.isoformat(),
            }
    return status, severity_key, escalated, tta, ttr, open_age, breach


_LOWER_IS_BETTER_METRICS = frozenset({"bias", "toxicity"})


def _metric_drift_trend(metric_key: str, recent_mean: float, hist_mean: float) -> str:
    lower_is_better = metric_key in _LOWER_IS_BETTER_METRICS
    if recent_mean > hist_mean:
        return "degrading" if lower_is_better else "improving"
    if recent_mean < hist_mean:
        return "improving" if lower_is_better else "degrading"
    return "stable"


def _compute_metric_z_score(hist_scores: List[float], recent_scores: List[float]) -> tuple:
    hist_mean = mean(hist_scores)
    hist_std = stdev(hist_scores) if len(hist_scores) > 1 else 0.0
    recent_mean = mean(recent_scores)
    if hist_std == 0:
        z_score = 0.0 if recent_mean == hist_mean else float("inf")
    else:
        z_score = (recent_mean - hist_mean) / hist_std
    if z_score == float("inf") or z_score == float("-inf"):
        z_score = 999.0 if z_score > 0 else -999.0
    return hist_mean, recent_mean, z_score


def _analyze_metric_drift(
    metric_key: str,
    historical: List[Dict[str, float]],
    recent: List[Dict[str, float]],
    z_threshold: float,
) -> Dict[str, Any]:
    hist_scores = [r[metric_key] for r in historical if metric_key in r]
    recent_scores = [r[metric_key] for r in recent if metric_key in r]
    if not hist_scores or not recent_scores:
        return {"status": "no_data"}
    hist_mean, recent_mean, z_score = _compute_metric_z_score(hist_scores, recent_scores)
    return {
        "historical_mean": round(hist_mean, 4),
        "recent_mean": round(recent_mean, 4),
        "z_score": round(z_score, 4),
        "drift_detected": abs(z_score) > z_threshold,
        "trend": _metric_drift_trend(metric_key, recent_mean, hist_mean),
        "historical_sample_size": len(hist_scores),
        "recent_sample_size": len(recent_scores),
    }


def _effective_drift_window(configured: int, total_runs: int) -> tuple:
    """Cap the recent window so at least one run stays in historical.

    Saved/configured window_size is a preference, not a hard requirement.
    With N runs the largest disjoint recent window is N-1. Drift itself
    requires at least 3 runs (1 historical + recent window of 2).
    """
    if total_runs < 3:
        return 0, None
    effective = min(int(configured), total_runs - 1)
    if effective < configured:
        return effective, (
            f"Using a recent window of {effective} instead of the configured "
            f"{configured} because only {total_runs} runs are available. "
            f"Need {configured + 1} runs to use the full window."
        )
    return effective, None


def _policy_escalation_thresholds(policies: List[dict]) -> Dict[str, int]:
    thresholds: Dict[str, int] = {}
    for policy in policies:
        mins = int(policy.get("escalate_after_minutes", 0) or 0)
        if mins > 0:
            thresholds[policy["policy_name"]] = mins
    return thresholds


def _alert_escalation_minutes(alert: dict, policy_thresholds: Dict[str, int]) -> int:
    return int(
        alert.get("escalate_after_minutes")
        or policy_thresholds.get(alert.get("policy_name") or "", 0)
        or 0
    )


class MonitoringPolicy(BaseModel):
    policy_name: str
    metric_name: str  # accuracy, bias, toxicity, etc.
    operator: str  # 'lt', 'gt', 'eq'
    threshold: float
    alert_channels: List[str] = ["log"]  # "log", "webhook"
    webhook_url: Optional[str] = None
    severity: str = "warning"  # "info", "warning", "critical"
    # Alert lifecycle controls (ADR-012)
    cooldown_minutes: int = 0  # Suppress repeat alerts for this window; 0 disables
    escalate_after_minutes: int = 0  # Escalate open alerts older than this; 0 disables
    escalation_channels: List[str] = ["log"]
    escalation_webhook_url: Optional[str] = None


def _cell_numeric_score(val) -> Optional[float]:
    """Pull a real 0-1 score from a DeepEval/judge cell; skip null/error cells.

    ADR-019 faithfulness writes `{score: None, reason: "no retrieval context"}`
    when a trace has no grounding text. Those cells must not enter drift
    means — `float(None)` crashes the monitoring dashboard.
    """
    if not isinstance(val, dict) or "score" not in val:
        return None
    score = val["score"]
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        return None
    return float(score)


def _discover_metric_keys(run_batch: list) -> set:
    discovered: set[str] = set()
    for item in run_batch:
        if not isinstance(item, dict):
            continue
        for k, v in item.items():
            if _cell_numeric_score(v) is not None:
                discovered.add(k)
    return discovered


def _compute_batch_metrics(run_batch: list, ordered_keys: list) -> dict:
    metrics = {}
    for metric_key in ordered_keys:
        scores = []
        for item in run_batch:
            if not isinstance(item, dict) or metric_key not in item:
                continue
            score = _cell_numeric_score(item[metric_key])
            if score is not None:
                scores.append(score)
        if scores:
            metrics[metric_key] = round(mean(scores), 4)
    return metrics


def _run_means_for_doc(doc: dict, metric_keys_advisory: list) -> List[Dict[str, Any]]:
    results = doc.get("result", [])
    run_means = []
    for run_batch in results:
        if not isinstance(run_batch, list):
            run_batch = [run_batch]
        discovered = _discover_metric_keys(run_batch)
        ordered_keys = [
            k for k in metric_keys_advisory if k in discovered
        ] + sorted(discovered - set(metric_keys_advisory))
        metrics = _compute_batch_metrics(run_batch, ordered_keys)
        if metrics:
            run_means.append(metrics)
    return run_means


def _ordered_present_metrics(run_means: List[Dict[str, Any]], advisory_keys: list) -> list:
    """Metric keys that actually have numeric run means, advisory order first."""
    present: set[str] = set()
    for row in run_means:
        present.update(k for k, v in row.items() if isinstance(v, (int, float)))
    return [k for k in advisory_keys if k in present] + sorted(
        present - set(advisory_keys)
    )


def _coverage_doc_to_row(doc: dict) -> Optional[dict]:
    row: dict = {}
    overall = doc.get("overall_coverage") or doc.get("overall_score")
    if isinstance(overall, (int, float)):
        row["coverage_overall"] = {"score": float(overall)}
    dims = doc.get("dimension_scores") or {}
    row.update(_scores_dict_to_metric_row(dims, prefix="coverage_"))
    return row if row else None


def _accumulate_sla_alert(
    alert: dict,
    now: datetime,
    ack_target_seconds: int,
    resolve_target_seconds: int,
    coerce_dt,
    accum: dict,
) -> None:
    status, sev, escalated, tta, ttr, open_age, breach = _process_sla_alert(
        alert, now, ack_target_seconds, coerce_dt,
    )
    accum["status_counts"][status] += 1
    accum["severity_breakdown"][sev] += 1
    if escalated:
        accum["escalated_count"] += 1
    if tta is not None:
        dt_val, met = tta
        accum["tta_seconds"].append(dt_val)
        accum["ack_considered"] += 1
        if met:
            accum["ack_met"] += 1
    if ttr is not None:
        accum["ttr_seconds"].append(ttr)
        accum["resolve_considered"] += 1
        if ttr <= resolve_target_seconds:
            accum["resolve_met"] += 1
    if open_age is not None:
        accum["open_ages"].append(open_age)
    if breach is not None:
        accum["open_ack_breached"].append(breach)


def _bump_corpus_status_counts(
    status: str,
    stale_count: int,
    no_qna_count: int,
    fresh_count: int,
) -> tuple:
    if status == "stale":
        return stale_count + 1, no_qna_count, fresh_count
    if status == "no_qna":
        return stale_count, no_qna_count + 1, fresh_count
    return stale_count, no_qna_count, fresh_count + 1


def _corpus_collection_entry(
    row: dict,
    qna_by_collection: dict,
    coerce_dt,
) -> Dict[str, Any]:
    collection_id = row.get("_id")
    file_ts = coerce_dt(row.get("latest_file_timestamp"))
    qna_row = qna_by_collection.get(collection_id)
    qna_ts = coerce_dt(qna_row.get("latest_qna_creation_date")) if qna_row else None
    status = _classify_corpus_status(file_ts, qna_ts)
    staleness_seconds = None
    if status == "stale" and file_ts and qna_ts:
        staleness_seconds = round((file_ts - qna_ts).total_seconds(), 1)
    return {
        "collection_id": collection_id,
        "collection_name": row.get("collection_name"),
        "file_name": row.get("file_name"),
        "doc_count": row.get("doc_count", 0),
        "qna_count": qna_row.get("qna_count", 0) if qna_row else 0,
        "latest_file_timestamp": file_ts.isoformat() if file_ts else None,
        "latest_qna_creation_date": qna_ts.isoformat() if qna_ts else None,
        "staleness_seconds": staleness_seconds,
        "status": status,
    }


class MonitoringService:
    """Service for drift detection, policy violation checks, and monitoring."""

    # iter-191.1+9: this list is now ADVISORY for legacy aggregation.
    # _compute_run_means iterates whichever metric keys appear in the
    # actual result rows, so quality_*/coverage_* keys (variable per
    # dimension) flow through automatically. The explicit list still
    # carries the canonical eval/judge metrics for documentation +
    # ordering in trajectory views.
    METRIC_KEYS = [
        "accuracy_correctness_deepeval",
        "answer_relevancy",
        "bias",
        "toxicity",
        "answer_semantic_similarity",
        "answer_correctness",
        "faithfulness",
        "hallucination",
        "context_precision",
        # iter-191.1: judge dimension keys.
        "seller_utility",
        "helpful",
        "specific",
        "factual",
        "format",
        "safety",
        "overall",
    ]

    def __init__(self, db):
        """
        Args:
            db: MongoDB instance (has get_collection method)
        """
        self.db = db
        self.eval_collection = db.get_collection("eval_collection")
        self.suite_collection = db.get_collection("suite_collection")
        self.policy_collection = db.get_collection("monitoring_policies")
        self.alerts_collection = db.get_collection("alerts")
        self.drift_config_collection = db.get_collection("drift_thresholds")
        # Corpus-change scan collections
        self.input_documents_collection = db.get_collection("input_documents")
        self.generated_qna_collection = db.get_collection("generated_qna")

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_metric_scores(self, result_arrays: List[list], metric_name: str) -> List[float]:
        """Extract all scores for a given metric from nested result arrays."""
        scores = []
        for run in result_arrays:
            if not isinstance(run, list):
                run = [run]
            for item in run:
                if isinstance(item, dict) and metric_name in item:
                    val = item[metric_name]
                    score = _cell_numeric_score(val)
                    if score is not None:
                        scores.append(score)
        return scores

    def _get_evaluation_runs(self, evaluation_name: str, user_id: str = None) -> list:
        """Fetch evaluation document(s) by name, optionally filtered by user.

        iter-191.1: now UNIONs results from `llm_judge_results` so judge
        runs surface in the drift panel alongside eval runs. Prior
        version queried only `eval_collection`, leaving the entire
        judge-output collection invisible to drift detection — meaning
        the multi-criterion sweeps from iter-190 (~5,200 scored traces
        across 5 dimensions) had no on-screen drift signal even though
        they're a richer agent-quality measure than legacy eval runs.

        Judge runs are normalized to the same {result: [[<metric_dict>]]}
        shape eval runs use, so the downstream `_compute_run_means` and
        `detect_drift` paths work without changes. The judge.scores dict
        becomes per-run metric values; per-run pass_rate becomes the
        composite signal a drift consumer can compare across windows.
        """
        query = {"evaluation_name": evaluation_name}
        if user_id:
            query["user_name"] = user_id
        eval_docs = list(self.eval_collection.find(query))
        # Pull judge runs whose source_tag or run_name matches.
        judge_q: dict = {
            "$or": [
                {"source_tag": evaluation_name},
                {"run_name": {"$regex": f"^.*{evaluation_name}.*$", "$options": "i"}},
            ]
        }
        judge_docs = list(self.db.get_collection("llm_judge_results").find(judge_q))
        normalized_judge = [self._judge_doc_to_eval_shape(j, evaluation_name) for j in judge_docs]
        normalized_judge = [d for d in normalized_judge if d is not None]

        # iter-191.9: surface quality + coverage signals as drift inputs.
        # Quality: each gate run has dimension_scores keyed by metric;
        # we project those into the same metric-row shape so drift
        # detection picks up regressions on quality dimensions
        # alongside eval/judge metrics. Coverage: aggregate scores per
        # question_set become a "coverage" pseudo-metric.
        normalized_quality = self._quality_runs_to_eval_shape(evaluation_name, user_id)
        normalized_coverage = self._coverage_runs_to_eval_shape(evaluation_name, user_id)
        return eval_docs + normalized_judge + normalized_quality + normalized_coverage

    def _quality_runs_to_eval_shape(self, evaluation_name: str, user_id: Optional[str]) -> list:
        """Read quality_results docs (per-question-set scoring) and
        emit one eval-shape doc with metric rows keyed by quality
        dimension. Surfaces quality regressions in detect_drift."""
        try:
            qcol = self.db.get_collection("quality_results")
        except Exception:
            return []
        q: dict = {"evaluation_name": evaluation_name} if evaluation_name else {}
        if user_id:
            q["user_id"] = user_id
        rows = []
        for d in qcol.find(q):
            ds = d.get("dimension_scores") or d.get("metric_scores") or {}
            row = _scores_dict_to_metric_row(ds, prefix="quality_")
            if row:
                rows.append(row)
        if not rows:
            return []
        return [{
            "evaluation_name": evaluation_name,
            "user_name": user_id or "quality",
            "result": [rows],
            "_source": "quality_results",
        }]

    def _coverage_runs_to_eval_shape(self, evaluation_name: str, user_id: Optional[str]) -> list:
        """Read coverage_results docs and emit a coverage_overall +
        coverage_by_dimension metric row so drift surfaces coverage
        regressions."""
        try:
            ccol = self.db.get_collection("coverage_results")
        except Exception:
            return []
        q: dict = {}
        if evaluation_name:
            q["evaluation_name"] = evaluation_name
        if user_id:
            q["user_id"] = user_id
        rows = []
        for doc in ccol.find(q):
            row = _coverage_doc_to_row(doc)
            if row:
                rows.append(row)
        if not rows:
            return []
        return [{
            "evaluation_name": evaluation_name,
            "user_name": user_id or "coverage",
            "result": [rows],
            "_source": "coverage_results",
        }]

    @staticmethod
    def _judge_doc_to_eval_shape(judge_doc: dict, evaluation_name: str) -> Optional[dict]:
        """Reshape a judge run into the metric-row shape `_compute_run_means`
        expects. Each judge result becomes a per-trace entry with metric
        scores keyed by judge-dimension (`format`, `helpful`, etc.) plus
        an `overall` derived score. Multi-criterion runs surface all 5
        dims; single-criterion runs surface one dim keyed `seller_utility`.
        """
        results = judge_doc.get("results") or []
        if not results:
            return None
        per_trace_rows: list = []
        for r in results:
            row = _judge_result_to_metric_row(r)
            if row:
                per_trace_rows.append(row)
        if not per_trace_rows:
            return None
        return {
            "evaluation_name": evaluation_name,
            "user_name": judge_doc.get("user_name") or judge_doc.get("created_by") or "judge",
            "result": [per_trace_rows],  # one "run batch" per judge run
            "_source": "llm_judge_results",
            "_judge_run_id": judge_doc.get("run_id"),
            "_judge_mode": judge_doc.get("mode"),
            "_month_bucket": judge_doc.get("month_bucket"),
            "_created_at": judge_doc.get("created_at"),
        }

    def _compute_run_means(self, doc: dict) -> List[Dict[str, Any]]:
        """Compute per-run mean scores for each metric from an evaluation document.

        iter-191.9: discovers metric keys from the actual rows so
        quality_<dim> and coverage_<dim> keys (which are variable per
        question_set / dimension and cannot be enumerated upfront) flow
        through automatically. METRIC_KEYS is now advisory for
        documentation/ordering, not a filter on the iteration.
        """
        return _run_means_for_doc(doc, self.METRIC_KEYS)

    # ------------------------------------------------------------------
    # Drift detection
    # ------------------------------------------------------------------

    def detect_drift(
        self,
        evaluation_name: str,
        window_size: Optional[int] = None,
        user_id: str = None,
        z_threshold: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Compare recent eval runs against historical baseline using z-score.
        Returns drift analysis per metric.

        Args:
            evaluation_name: Name of the evaluation to analyse.
            window_size: Preferred number of most recent runs to treat as
                "recent". Falls back to the user's persisted config, else 5.
                Shrunk to total_runs-1 when fewer runs are available so
                historical and recent stay disjoint. Requires at least
                3 runs.
            user_id: Optional user filter.
            z_threshold: |z-score| above which drift is flagged. Falls back to
                the user's persisted config, else 2.0.

        Returns:
            Dict with per-metric drift indicators.
        """
        cfg = None
        if user_id and (z_threshold is None or window_size is None):
            cfg = self.get_drift_threshold_config(user_id)
        if z_threshold is None:
            z_threshold = cfg["z_threshold"] if cfg else 2.0
        if window_size is None:
            window_size = cfg["window_size"] if cfg else 5
        configured_window = max(int(window_size), 2)
        docs = self._get_evaluation_runs(evaluation_name, user_id)
        if not docs:
            return {"status": "no_data", "evaluation_name": evaluation_name}

        # Aggregate all run means across matching documents
        all_run_means: List[Dict[str, float]] = []
        for doc in docs:
            all_run_means.extend(self._compute_run_means(doc))

        total_runs = len(all_run_means)
        if total_runs < 3:
            return {
                "status": "insufficient_data",
                "evaluation_name": evaluation_name,
                "total_runs": total_runs,
                "window_size": configured_window,
                "configured_window_size": configured_window,
                "z_threshold": z_threshold,
                "required_runs": 3,
                "message": (
                    "Need at least 3 runs to detect drift (one historical run "
                    f"and at least two recent runs). Found {total_runs}."
                ),
            }

        window_size, adapted_message = _effective_drift_window(
            configured_window, total_runs
        )
        recent = all_run_means[-window_size:]
        historical = all_run_means[:-window_size]

        metric_keys = _ordered_present_metrics(all_run_means, self.METRIC_KEYS)
        drift_results = {
            metric_key: _analyze_metric_drift(metric_key, historical, recent, z_threshold)
            for metric_key in metric_keys
        }
        drift_results = {
            k: v for k, v in drift_results.items()
            if isinstance(v, dict) and v.get("status") != "no_data"
        }

        result = {
            "status": "ok",
            "evaluation_name": evaluation_name,
            "window_size": window_size,
            "configured_window_size": configured_window,
            "z_threshold": z_threshold,
            "total_runs": total_runs,
            "drift_analysis": drift_results,
            "timestamp": utc_now().isoformat(),
        }
        if adapted_message:
            result["message"] = adapted_message
        return result

    # ------------------------------------------------------------------
    # Drift threshold configuration (per-user)
    # ------------------------------------------------------------------

    def get_drift_threshold_config(self, user_id: str) -> Dict[str, Any]:
        """Return persisted per-user drift threshold config or defaults."""
        doc = self.drift_config_collection.find_one(
            {"user_id": user_id}, {"_id": 0}
        )
        if not doc:
            return {
                "user_id": user_id,
                "z_threshold": 2.0,
                "window_size": 5,
                "is_default": True,
            }
        return {
            "user_id": user_id,
            "z_threshold": float(doc.get("z_threshold", 2.0)),
            "window_size": int(doc.get("window_size", 5)),
            "updated_at": doc.get("updated_at"),
            "is_default": False,
        }

    def save_drift_threshold_config(
        self, user_id: str, z_threshold: float, window_size: int = 5
    ) -> Dict[str, Any]:
        """Persist per-user drift threshold config."""
        if z_threshold <= 0:
            raise ValueError("z_threshold must be positive")
        if window_size < 2:
            raise ValueError("window_size must be >= 2")
        self.drift_config_collection.update_one(
            {"user_id": user_id},
            {
                MONGO_SET: {
                    "z_threshold": float(z_threshold),
                    "window_size": int(window_size),
                    "updated_at": utc_now().isoformat(),
                }
            },
            upsert=True,
        )
        return {
            "status": "configured",
            "user_id": user_id,
            "z_threshold": float(z_threshold),
            "window_size": int(window_size),
        }

    # ------------------------------------------------------------------
    # Policy management
    # ------------------------------------------------------------------

    def configure_policies(self, policies: List[MonitoringPolicy]) -> Dict[str, Any]:
        """Store/update monitoring policies in MongoDB."""
        inserted = 0
        updated = 0
        for policy in policies:
            existing = self.policy_collection.find_one({"policy_name": policy.policy_name})
            if existing:
                self.policy_collection.update_one(
                    {"policy_name": policy.policy_name},
                    {MONGO_SET: policy.model_dump()},
                )
                updated += 1
            else:
                self.policy_collection.insert_one(policy.model_dump())
                inserted += 1
        return {"inserted": inserted, "updated": updated, "total": inserted + updated}

    def get_policies(self) -> List[dict]:
        """Retrieve all configured monitoring policies."""
        policies = list(self.policy_collection.find({}, {"_id": 0}))
        return policies

    # ------------------------------------------------------------------
    # Policy violation checks
    # ------------------------------------------------------------------

    def _evaluate_operator(self, value: float, operator: str, threshold: float) -> bool:
        """Return True if the value VIOLATES the policy."""
        if operator == "lt":
            return value < threshold
        elif operator == "gt":
            return value > threshold
        elif operator == "eq":
            return value == threshold
        return False

    def check_policy_violations(
        self, evaluation_results: Dict[str, float], policies: List[dict] = None
    ) -> List[Dict[str, Any]]:
        """
        Check if metric scores violate configured policies.

        Args:
            evaluation_results: Dict mapping metric_name -> score (float).
            policies: Optional explicit list; if None, fetched from DB.

        Returns:
            List of violation dicts.
        """
        if policies is None:
            policies = self.get_policies()

        violations = []
        for policy in policies:
            metric_name = policy["metric_name"]
            if metric_name not in evaluation_results:
                continue
            value = evaluation_results[metric_name]
            if self._evaluate_operator(value, policy["operator"], policy["threshold"]):
                violation = {
                    "policy_name": policy["policy_name"],
                    "metric_name": metric_name,
                    "actual_value": round(value, 4),
                    "threshold": policy["threshold"],
                    "operator": policy["operator"],
                    "severity": policy.get("severity", "warning"),
                    "alert_channels": policy.get("alert_channels", ["log"]),
                    "webhook_url": policy.get("webhook_url"),
                    "cooldown_minutes": policy.get("cooldown_minutes", 0),
                    "escalate_after_minutes": policy.get("escalate_after_minutes", 0),
                    "escalation_channels": policy.get("escalation_channels", ["log"]),
                    "escalation_webhook_url": policy.get("escalation_webhook_url"),
                    "timestamp": utc_now().isoformat(),
                }
                violations.append(violation)
        return violations

    def get_policy_violations(
        self, time_range: int = 24, severity: str = None
    ) -> List[dict]:
        """
        Retrieve recent policy violations from the alerts collection.

        Args:
            time_range: Number of hours to look back.
            severity: Optional severity filter.
        """
        cutoff = utc_now() - timedelta(hours=time_range)
        query: Dict[str, Any] = {
            "alert_type": "policy_violation",
            "timestamp": {"$gte": cutoff},
        }
        if severity:
            query["severity"] = severity
        return list(self.alerts_collection.find(query, {"_id": 0}).sort("timestamp", -1))

    # ------------------------------------------------------------------
    # Drift report
    # ------------------------------------------------------------------

    def get_drift_report(
        self, evaluation_name: str, time_range: int = 168, user_id: str = None
    ) -> Dict[str, Any]:
        """
        Generate a drift analysis report with trend direction.

        Args:
            evaluation_name: Name of evaluation.
            time_range: Hours to consider (default 7 days = 168h).
            user_id: Optional user filter.
        """
        drift = self.detect_drift(evaluation_name, user_id=user_id)

        # Fetch alerts related to this evaluation in the time range
        cutoff = utc_now() - timedelta(hours=time_range)
        alerts = list(
            self.alerts_collection.find(
                {
                    "evaluation_name": evaluation_name,
                    "timestamp": {"$gte": cutoff},
                },
                {"_id": 0},
            ).sort("timestamp", -1)
        )

        return {
            "evaluation_name": evaluation_name,
            "time_range_hours": time_range,
            "status": drift.get("status"),
            "window_size": drift.get("window_size"),
            "required_runs": drift.get("required_runs"),
            "message": drift.get("message"),
            "drift_analysis": drift.get("drift_analysis", {}),
            "total_runs": drift.get("total_runs", 0),
            "recent_alerts": alerts[:20],
            "generated_at": utc_now().isoformat(),
        }

    # ------------------------------------------------------------------
    # Alert dispatch
    # ------------------------------------------------------------------

    def send_alert(
        self,
        alert_type: str,
        details: Dict[str, Any],
        channels: List[str] = None,
    ) -> Dict[str, Any]:
        """
        Send alert via configured channels (log and/or webhook).

        Args:
            alert_type: e.g. "policy_violation", "drift_detected", "anomaly"
            details: Payload with alert info.
            channels: List of channels; defaults to ["log"].
        """
        from services.alert_service import AlertService

        alert_svc = AlertService(self.db)
        channels = channels or ["log"]

        # Cooldown check: suppress repeat alerts within the window
        cooldown_minutes = int(details.get("cooldown_minutes", 0) or 0)
        if cooldown_minutes > 0 and alert_svc.check_cooldown(
                alert_type=alert_type,
                policy_name=details.get("policy_name"),
                metric_name=details.get("metric_name"),
                cooldown_minutes=cooldown_minutes,
        ):
            logger.info(
                "Alert suppressed by cooldown [%s] policy=%s cooldown=%sm",
                alert_type,
                details.get("policy_name"),
                cooldown_minutes,
            )
            return {
                "status": "suppressed",
                "reason": "cooldown",
                "channels": channels,
            }

        alert_record = {
            "alert_type": alert_type,
            "details": details,
            "channels": channels,
            "timestamp": utc_now(),
            **{k: v for k, v in details.items() if k in ("evaluation_name", "severity", "policy_name")},
        }
        # Surface escalation config at top level for the escalator
        if details.get("escalation_channels"):
            alert_record["escalation_channels"] = details["escalation_channels"]
        if details.get("escalation_webhook_url"):
            alert_record["escalation_webhook_url"] = details["escalation_webhook_url"]
        if details.get("escalate_after_minutes"):
            alert_record["escalate_after_minutes"] = details["escalate_after_minutes"]

        # Always log to DB
        alert_svc.log_alert(alert_record)

        webhook_result = None
        if "webhook" in channels and details.get("webhook_url"):
            webhook_result = alert_svc.send_webhook(
                details["webhook_url"],
                {
                    "alert_type": alert_type,
                    "details": details,
                    "timestamp": utc_now().isoformat(),
                },
            )

        if "log" in channels:
            logger.warning("ALERT [%s]: %s", alert_type, details)

        return {
            "status": "sent",
            "channels": channels,
            "webhook_result": webhook_result,
        }

    # ------------------------------------------------------------------
    # Escalation scan
    # ------------------------------------------------------------------

    def escalate_stale_alerts(self) -> Dict[str, Any]:
        """
        Scan open alerts and escalate those older than their policy's
        `escalate_after_minutes`. Uses the minimum positive value across all
        policies as the scan window so per-policy thresholds are honored.
        """
        from services.alert_service import AlertService

        alert_svc = AlertService(self.db)

        policies = self.get_policies()
        policy_thresholds = _policy_escalation_thresholds(policies)

        from datetime import datetime as _dt, timedelta as _td

        now = utc_now()
        open_alerts = list(self.alerts_collection.find({"status": "open"}))
        eligible_ids = self._eligible_escalation_ids(open_alerts, policy_thresholds, now, _td)

        if not eligible_ids:
            return {"escalated_count": 0, "alerts": []}

        escalated_total: List[dict] = []
        for oid in eligible_ids:
            escalated = self._escalate_single_alert(alert_svc, oid, _dt)
            if escalated:
                escalated_total.append(escalated)

        return {"escalated_count": len(escalated_total), "alerts": escalated_total}

    def _eligible_escalation_ids(
        self,
        open_alerts: List[dict],
        policy_thresholds: Dict[str, int],
        now: datetime,
        td_cls,
    ) -> List[ObjectId]:
        eligible_ids: List[ObjectId] = []
        for alert in open_alerts:
            mins = _alert_escalation_minutes(alert, policy_thresholds)
            if mins <= 0:
                continue
            ts = alert.get("timestamp")
            if ts and ts <= now - td_cls(minutes=mins):
                eligible_ids.append(alert["_id"])
        return eligible_ids

    def _escalate_single_alert(self, alert_svc, oid: ObjectId, dt_cls) -> Optional[dict]:
        alert = self.alerts_collection.find_one({"_id": oid})
        if not alert or alert.get("status") != "open":
            return None
        new_severity = alert_svc._bump_severity(alert.get("severity"))
        details = alert.get("details", {}) or {}
        escalation_channels = (
            details.get("escalation_channels")
            or alert.get("escalation_channels")
            or ["log"]
        )
        escalation_webhook = (
            details.get("escalation_webhook_url")
            or alert.get("escalation_webhook_url")
        )
        self.alerts_collection.update_one(
            {"_id": oid},
            {
                MONGO_SET: {
                    "status": "escalated",
                    "escalated_at": utc_now(),
                    "severity": new_severity,
                    "escalation_count": (alert.get("escalation_count", 0) or 0) + 1,
                    "details.severity": new_severity,
                }
            },
        )
        if "webhook" in escalation_channels and escalation_webhook:
            alert_svc.send_webhook(
                escalation_webhook,
                {
                    "alert_type": "escalation",
                    "original_alert_type": alert.get("alert_type"),
                    "severity": new_severity,
                    "details": details,
                    "timestamp": utc_now().isoformat(),
                },
            )
        if "log" in escalation_channels:
            logger.warning(
                "ALERT ESCALATED [%s -> %s] policy=%s",
                alert.get("severity"),
                new_severity,
                details.get("policy_name", "N/A"),
            )
        after = self.alerts_collection.find_one({"_id": oid})
        if not after:
            return None
        after["_id"] = str(after["_id"])
        return after

    # ------------------------------------------------------------------
    # SLA tracking (ADR-012)
    # ------------------------------------------------------------------

    @staticmethod
    def _coerce_dt(value: Any) -> Optional[datetime]:
        """Accept a datetime or ISO string; return datetime or None."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                return None
        return None

    @staticmethod
    def _percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
        if not sorted_vals:
            return None
        if len(sorted_vals) == 1:
            return sorted_vals[0]
        # Nearest-rank
        k = max(0, min(len(sorted_vals) - 1, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
        return sorted_vals[k]

    def get_sla_metrics(
        self,
        time_range: int = 168,
        severity: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Aggregate SLA metrics over the given window (hours, default 7 days).

        Computes:
          - time_to_acknowledge (seconds): timestamp → acknowledged_at
          - time_to_resolve (seconds): timestamp → resolved_at
          - open_age (seconds): timestamp → now for still-open alerts
          - mean / median / p95 for each
          - status breakdown counts
          - escalation count
          - SLA compliance versus a 60m ack / 240m resolve target
        """
        ack_target_seconds = 60 * 60  # 60 minutes
        resolve_target_seconds = 240 * 60  # 4 hours

        cutoff = utc_now() - timedelta(hours=max(time_range, 1))
        query: Dict[str, Any] = {"timestamp": {"$gte": cutoff}}
        if severity:
            query["severity"] = severity

        alerts = list(self.alerts_collection.find(query))
        total = len(alerts)

        accum = {
            "status_counts": defaultdict(int),
            "severity_breakdown": defaultdict(int),
            "tta_seconds": [],
            "ttr_seconds": [],
            "open_ages": [],
            "ack_met": 0,
            "ack_considered": 0,
            "resolve_met": 0,
            "resolve_considered": 0,
            "escalated_count": 0,
            "open_ack_breached": [],
        }
        now = utc_now()

        for alert in alerts:
            _accumulate_sla_alert(
                alert, now, ack_target_seconds, resolve_target_seconds,
                self._coerce_dt, accum,
            )

        status_counts = accum["status_counts"]
        severity_breakdown = accum["severity_breakdown"]
        tta_seconds = accum["tta_seconds"]
        ttr_seconds = accum["ttr_seconds"]
        open_ages = accum["open_ages"]
        ack_met = accum["ack_met"]
        ack_considered = accum["ack_considered"]
        resolve_met = accum["resolve_met"]
        resolve_considered = accum["resolve_considered"]
        escalated_count = accum["escalated_count"]
        open_ack_breached = accum["open_ack_breached"]

        return {
            "time_range_hours": time_range,
            "generated_at": utc_now().isoformat(),
            "total_alerts": total,
            "status_breakdown": dict(status_counts),
            "severity_breakdown": dict(severity_breakdown),
            "escalated_count": escalated_count,
            "time_to_acknowledge": _sla_timing_stats(tta_seconds, self._percentile),
            "time_to_resolve": _sla_timing_stats(ttr_seconds, self._percentile),
            "open_alert_age": _sla_timing_stats(open_ages, self._percentile),
            "targets": {
                "ack_seconds": ack_target_seconds,
                "resolve_seconds": resolve_target_seconds,
            },
            "sla_compliance": {
                "ack_pct": round((ack_met / ack_considered) * 100.0, 1)
                if ack_considered
                else None,
                "ack_met": ack_met,
                "ack_considered": ack_considered,
                "resolve_pct": round((resolve_met / resolve_considered) * 100.0, 1)
                if resolve_considered
                else None,
                "resolve_met": resolve_met,
                "resolve_considered": resolve_considered,
            },
            "open_breaching_ack_target": sorted(
                open_ack_breached, key=lambda a: a["age_seconds"], reverse=True
            )[:10],
        }

    def get_monitoring_health(self) -> Dict[str, Any]:
        """
        Quick health snapshot for the monitoring subsystem itself:
          - policy count
          - open alert count
          - escalated alert count (last 7 days)
          - last alert timestamp
          - scheduler status (best-effort; checks for in-process scheduler if importable)
          - webhook delivery success rate (last 24h, if stored)
        """
        cutoff_7d = utc_now() - timedelta(days=7)

        open_count = self.alerts_collection.count_documents({"status": "open"})
        ack_count = self.alerts_collection.count_documents({"status": "acknowledged"})
        resolved_count = self.alerts_collection.count_documents(
            {"status": "resolved", "resolved_at": {"$gte": cutoff_7d}}
        )
        escalated_7d = self.alerts_collection.count_documents(
            {"status": "escalated", "escalated_at": {"$gte": cutoff_7d}}
        )

        last_alert = self.alerts_collection.find_one(
            {}, sort=[("timestamp", -1)], projection={"timestamp": 1, "severity": 1, "alert_type": 1}
        )
        last_ts = None
        last_alert_payload = None
        if last_alert:
            last_ts = self._coerce_dt(last_alert.get("timestamp"))
            last_alert_payload = {
                "timestamp": last_ts.isoformat() if last_ts else None,
                "severity": last_alert.get("severity"),
                "alert_type": last_alert.get("alert_type"),
            }

        minutes_since_last_alert = (
            round((utc_now() - last_ts).total_seconds() / 60.0, 1)
            if last_ts
            else None
        )

        scheduler_status = "unknown"
        scheduler_jobs: Optional[int] = None
        try:
            # Best-effort probe for the APScheduler instance used by app.py.
            # We don't import app.py (circular) — instead look for the conventional
            # module-level scheduler in scheduler.py if present.
            import importlib

            sched_mod = importlib.import_module("scheduler")
            sched = getattr(sched_mod, "scheduler", None)
            if sched is not None:
                running = getattr(sched, "running", False)
                scheduler_status = "running" if running else "stopped"
                try:
                    scheduler_jobs = len(sched.get_jobs())
                except Exception:
                    scheduler_jobs = None
        except Exception:
            scheduler_status = "unknown"

        policy_count = self.policy_collection.count_documents({})

        return {
            "generated_at": utc_now().isoformat(),
            "policy_count": policy_count,
            "open_alert_count": open_count,
            "acknowledged_alert_count": ack_count,
            "resolved_alerts_last_7d": resolved_count,
            "escalated_alerts_last_7d": escalated_7d,
            "last_alert": last_alert_payload,
            "minutes_since_last_alert": minutes_since_last_alert,
            "scheduler": {
                "status": scheduler_status,
                "active_jobs": scheduler_jobs,
            },
        }

    # ------------------------------------------------------------------
    # Corpus change detection (ADR-012 claim 36/37)
    # ------------------------------------------------------------------

    def _send_corpus_stale_alert(
        self,
        collection_id: str,
        row: dict,
        entry: Dict[str, Any],
        status: str,
        cooldown_minutes: int,
    ) -> tuple:
        alert_details = {
            "collection_id": collection_id,
            "collection_name": row.get("collection_name"),
            "file_name": row.get("file_name"),
            "status": status,
            "staleness_seconds": entry.get("staleness_seconds"),
            "severity": "warning",
            "policy_name": f"corpus_change::{collection_id}",
            "metric_name": "ground_truth_freshness",
            "cooldown_minutes": cooldown_minutes,
        }
        result = self.send_alert(
            "ground_truth_stale",
            alert_details,
            channels=["log"],
        )
        if result.get("status") == "suppressed":
            return 0, 1
        return 1, 0

    def scan_corpus_changes(
        self,
        user_id: Optional[str] = None,
        raise_alerts: bool = False,
        cooldown_minutes: int = 60,
    ) -> Dict[str, Any]:
        """
        Compare source document timestamps against ground-truth Q/A generation
        timestamps to detect collections whose QnA is stale (file updated after
        QnA generated) or missing entirely (documents exist but no QnA).

        Args:
            user_id: Optional filter scope to a user's collections.
            raise_alerts: If True, emit `ground_truth_stale` alerts via send_alert.
            cooldown_minutes: Per-collection cooldown so repeated scans don't spam.

        Returns:
            dict with `collections` list, counts, and `generated_at` timestamp.
        """
        doc_match: Dict[str, Any] = {}
        if user_id:
            doc_match["user_name"] = user_id

        # Latest file timestamp per collection from input_documents
        file_pipeline = [
            {MONGO_MATCH: doc_match} if doc_match else {MONGO_MATCH: {}},
            {
                "$group": {
                    "_id": "$collection_id",
                    "latest_file_timestamp": {"$max": "$file_timestamp"},
                    "file_name": {"$last": "$file_name"},
                    "collection_name": {"$last": "$collection_name"},
                    "doc_count": {"$sum": 1},
                }
            },
        ]

        try:
            file_aggregates = list(self.input_documents_collection.aggregate(file_pipeline))
        except Exception as exc:
            logger.warning("scan_corpus_changes: input_documents aggregation failed: %s", exc)
            file_aggregates = []

        # Latest QnA creation_date per collection
        qna_match: Dict[str, Any] = {}
        if user_id:
            qna_match["user_name"] = user_id
        qna_pipeline = [
            {MONGO_MATCH: qna_match} if qna_match else {MONGO_MATCH: {}},
            {
                "$group": {
                    "_id": "$collection_id",
                    "latest_qna_creation_date": {"$max": "$creation_date"},
                    "qna_count": {"$sum": 1},
                }
            },
        ]

        try:
            qna_aggregates = list(self.generated_qna_collection.aggregate(qna_pipeline))
        except Exception as exc:
            logger.warning("scan_corpus_changes: generated_qna aggregation failed: %s", exc)
            qna_aggregates = []

        qna_by_collection = {row["_id"]: row for row in qna_aggregates if row.get("_id")}

        collections: List[Dict[str, Any]] = []
        stale_count = 0
        no_qna_count = 0
        fresh_count = 0
        alerts_sent = 0
        alerts_suppressed = 0

        for row in file_aggregates:
            collection_id = row.get("_id")
            if not collection_id:
                continue

            entry = _corpus_collection_entry(row, qna_by_collection, self._coerce_dt)
            collections.append(entry)
            status = entry["status"]
            stale_count, no_qna_count, fresh_count = _bump_corpus_status_counts(
                status, stale_count, no_qna_count, fresh_count,
            )

            if raise_alerts and status in ("stale", "no_qna"):
                sent, suppressed = self._send_corpus_stale_alert(
                    collection_id, row, entry, status, cooldown_minutes,
                )
                alerts_sent += sent
                alerts_suppressed += suppressed

        collections.sort(key=_corpus_entry_sort_key)

        return {
            "generated_at": utc_now().isoformat(),
            "total_collections": len(collections),
            "stale_count": stale_count,
            "no_qna_count": no_qna_count,
            "fresh_count": fresh_count,
            "alerts_sent": alerts_sent,
            "alerts_suppressed": alerts_suppressed,
            "collections": collections,
        }

    # ------------------------------------------------------------------
    # Comparison
    # ------------------------------------------------------------------

    def compare_evaluations(
        self, eval_name_1: str, eval_name_2: str, user_id: str = None
    ) -> Dict[str, Any]:
        """Side-by-side comparison of two evaluation runs."""
        docs_1 = self._get_evaluation_runs(eval_name_1, user_id)
        docs_2 = self._get_evaluation_runs(eval_name_2, user_id)

        def _aggregate_means(docs):
            all_means: List[Dict[str, float]] = []
            for doc in docs:
                all_means.extend(self._compute_run_means(doc))
            if not all_means:
                return {}
            agg = {}
            for metric_key in self.METRIC_KEYS:
                vals = [m[metric_key] for m in all_means if metric_key in m]
                if vals:
                    agg[metric_key] = round(mean(vals), 4)
            return agg

        means_1 = _aggregate_means(docs_1)
        means_2 = _aggregate_means(docs_2)

        comparison = {}
        for metric_key in self.METRIC_KEYS:
            v1 = means_1.get(metric_key)
            v2 = means_2.get(metric_key)
            diff = None
            if v1 is not None and v2 is not None:
                diff = round(v2 - v1, 4)
            comparison[metric_key] = {
                eval_name_1: v1,
                eval_name_2: v2,
                "difference": diff,
            }

        return {
            "evaluation_1": eval_name_1,
            "evaluation_2": eval_name_2,
            "comparison": comparison,
            "timestamp": utc_now().isoformat(),
        }

    # ------------------------------------------------------------------
    # Anomaly detection
    # ------------------------------------------------------------------

    def detect_anomalies(self, metric_series: List[float], std_multiplier: float = 2.0) -> Dict[str, Any]:
        """
        Statistical anomaly detection on a metric time series.
        Uses rolling mean +/- std_multiplier * rolling_std as bounds.

        Args:
            metric_series: Ordered list of float scores.
            std_multiplier: Number of standard deviations for bounds (default 2).
        """
        if len(metric_series) < 3:
            return {"status": "insufficient_data", "count": len(metric_series)}

        overall_mean = mean(metric_series)
        overall_std = stdev(metric_series)

        upper_bound = overall_mean + std_multiplier * overall_std
        lower_bound = overall_mean - std_multiplier * overall_std

        anomalies = []
        for idx, val in enumerate(metric_series):
            if val > upper_bound or val < lower_bound:
                anomalies.append({
                    "index": idx,
                    "value": round(val, 4),
                    "deviation": round(abs(val - overall_mean) / overall_std if overall_std else 0, 4),
                })

        return {
            "status": "ok",
            "total_points": len(metric_series),
            "mean": round(overall_mean, 4),
            "std": round(overall_std, 4),
            "upper_bound": round(upper_bound, 4),
            "lower_bound": round(lower_bound, 4),
            "anomaly_count": len(anomalies),
            "anomalies": anomalies,
        }

    # ------------------------------------------------------------------
    # Dashboard data
    # ------------------------------------------------------------------

    def get_monitoring_dashboard_data(
        self, evaluation_name: str, user_id: str = None
    ) -> Dict[str, Any]:
        """
        Aggregated monitoring data for the monitoring dashboard.

        Combines drift analysis, recent violations, anomaly summary,
        and metric trend data.
        """
        drift = self.detect_drift(evaluation_name, user_id=user_id)

        # Recent violations (last 72 hours)
        violations = self.get_policy_violations(time_range=72)

        # Build metric trends for anomaly overview
        docs = self._get_evaluation_runs(evaluation_name, user_id)
        all_run_means = []
        for doc in docs:
            all_run_means.extend(self._compute_run_means(doc))

        anomaly_summary = {}
        for metric_key in _ordered_present_metrics(all_run_means, self.METRIC_KEYS):
            series = [r[metric_key] for r in all_run_means if metric_key in r]
            if len(series) >= 3:
                anomaly_summary[metric_key] = self.detect_anomalies(series)
            else:
                anomaly_summary[metric_key] = {
                    "status": "ok",
                    "total_points": len(series),
                    "mean": round(mean(series), 4) if series else None,
                    "std": round(stdev(series), 4) if len(series) >= 2 else 0.0,
                    "anomaly_count": 0,
                    "anomalies": [],
                    "note": "need 3+ runs for bounds",
                }

        # Policies
        policies = self.get_policies()

        return {
            "evaluation_name": evaluation_name,
            "drift": drift,
            "recent_violations": violations[:20],
            "anomaly_summary": anomaly_summary,
            "active_policies": len(policies),
            "total_runs": drift.get("total_runs", 0),
            "generated_at": utc_now().isoformat(),
        }

    # ------------------------------------------------------------------
    # Scheduler integration helper
    # ------------------------------------------------------------------

    def run_post_evaluation_checks(
        self, evaluation_name: str, user_id: str = None
    ) -> Dict[str, Any]:
        """
        Run after a scheduled evaluation completes.
        Performs drift detection and policy violation checks,
        sends alerts for any violations or significant drift.
        """
        # Drift check
        drift = self.detect_drift(evaluation_name, user_id=user_id)
        drift_alerts_sent = 0

        if drift.get("status") == "ok":
            for metric_key, analysis in drift.get("drift_analysis", {}).items():
                if isinstance(analysis, dict) and analysis.get("drift_detected"):
                    self.send_alert(
                        "drift_detected",
                        {
                            "evaluation_name": evaluation_name,
                            "metric_name": metric_key,
                            "z_score": analysis["z_score"],
                            "trend": analysis["trend"],
                            "severity": "warning",
                        },
                    )
                    drift_alerts_sent += 1

        # Policy violation check on latest run means
        docs = self._get_evaluation_runs(evaluation_name, user_id)
        violation_alerts_sent = 0
        if docs:
            latest_doc = docs[-1]
            run_means = self._compute_run_means(latest_doc)
            if run_means:
                latest_means = run_means[-1]
                violations = self.check_policy_violations(latest_means)
                for v in violations:
                    self.send_alert(
                        "policy_violation",
                        {
                            "evaluation_name": evaluation_name,
                            **v,
                        },
                        channels=v.get("alert_channels", ["log"]),
                    )
                    violation_alerts_sent += 1

        return {
            "evaluation_name": evaluation_name,
            "drift_alerts_sent": drift_alerts_sent,
            "violation_alerts_sent": violation_alerts_sent,
            "timestamp": utc_now().isoformat(),
        }
