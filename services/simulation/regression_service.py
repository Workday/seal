"""Regression testing service for detecting performance regressions across model versions.

Captures baselines from suite runs, re-runs suites, and compares results
against baselines with configurable thresholds per metric.

ADR-015 Phase 1: Regression Testing
"""

from core.time_utils import utc_now
from typing import Dict, List, Optional
from bson import ObjectId
from bson.errors import InvalidId

from core import config
from core.mongo_db import MongoDB
from services.suite_service import SuiteService

REGRESSION_BASELINES_COLLECTION = "regression_baselines"
SIMULATION_RUNS_COLLECTION = "simulation_runs"
DIALOG_RUNS_COLLECTION = "simulation_dialog_runs"

# Default regression thresholds — a metric is flagged if it drops by more than this fraction
DEFAULT_THRESHOLDS = {
    "accuracy_correctness_deepeval": 0.05,
    "answer_relevancy": 0.05,
    "answer_correctness": 0.05,
    "answer_semantic_similarity": 0.05,
    "bias": 0.10,
    "toxicity": 0.10,
}

# Dialog-run baselines use pass/fail metrics instead of DeepEval metrics
DIALOG_RUN_THRESHOLDS = {
    "pass_rate": 0.05,
    "failure_rate": 0.05,
}

ERR_BASELINE_NOT_FOUND = "Baseline not found"
ERR_NO_DIALOG_RUN = (
    "No completed dialog simulation to compare against — run a dialog simulation first"
)


def _parse_object_id(value: str) -> Optional[ObjectId]:
    if not value:
        return None
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _finite_float(value, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def _sanitize_json_numbers(obj):
    if isinstance(obj, dict):
        return {key: _sanitize_json_numbers(val) for key, val in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_json_numbers(item) for item in obj]
    if isinstance(obj, float) and (obj != obj or obj in (float("inf"), float("-inf"))):
        return None
    return obj


def _is_dialog_baseline(baseline: dict) -> bool:
    return baseline.get("source_type") == "dialog_run" or (
        not baseline.get("suite_id") and bool(baseline.get("run_id"))
    )


def _dialog_scores_from_summary(summary: Optional[dict]) -> Dict[str, float]:
    summary = summary or {}
    pass_rate = _finite_float(summary.get("pass_rate"))
    failure_rate = summary.get("failure_rate")
    if failure_rate is None:
        failure_rate = 1.0 - pass_rate
    else:
        failure_rate = _finite_float(failure_rate)
    return {
        "pass_rate": round(pass_rate, 4),
        "failure_rate": round(failure_rate, 4),
    }


def _collect_record_metric_scores(
    record: Dict[str, object],
    metric_values: Dict[str, List[float]],
) -> None:
    for key, value in record.items():
        if not isinstance(value, dict) or "score" not in value:
            continue
        score = value["score"]
        if isinstance(score, (int, float)):
            metric_values.setdefault(key, []).append(score)


def _average_metric_scores(metric_values: Dict[str, List[float]]) -> Dict[str, float]:
    return {
        metric: round(sum(scores) / len(scores), 4)
        for metric, scores in metric_values.items()
        if scores
    }


class RegressionService:
    def __init__(self, db: MongoDB = None):
        self.db = db or MongoDB()
        self.suite_service = SuiteService(self.db)

    # ------------------------------------------------------------------
    # Baseline management
    # ------------------------------------------------------------------

    def capture_baseline(self, suite_id: str, model_version: str = "",
                         description: str = "", user_name: str = "",
                         thresholds: Optional[Dict[str, float]] = None) -> dict:
        """Capture the latest suite run results as a regression baseline."""
        suite_oid = _parse_object_id(suite_id)
        if not suite_oid:
            return {"error": "Invalid suite_id"}

        suite_col = self.db.get_collection(config.suite_collection)
        suite = suite_col.find_one({"_id": suite_oid})
        if not suite:
            return {"error": "Suite not found"}

        suite_results = suite.get("suite_result", [])
        if not suite_results:
            return {"error": "Suite has no results to baseline — run the suite first"}

        # Take the most recent suite run
        latest_run = suite_results[-1]

        # Extract per-evaluation metric averages
        baseline_scores = self._extract_scores(latest_run)

        baseline_doc = {
            "suite_id": suite_id,
            "suite_name": suite.get("suite_name", ""),
            "model_version": model_version,
            "description": description,
            "user_name": user_name,
            "captured_at": utc_now(),
            "scores": baseline_scores,
            "thresholds": thresholds or DEFAULT_THRESHOLDS,
            "raw_results": latest_run,
        }

        baselines_col = self.db.get_collection(REGRESSION_BASELINES_COLLECTION)
        result = baselines_col.insert_one(baseline_doc)
        baseline_doc["_id"] = str(result.inserted_id)
        baseline_doc["captured_at"] = baseline_doc["captured_at"].isoformat()

        return {"status": "baseline_captured", "baseline": baseline_doc}

    def list_baselines(self, suite_id: str = None) -> List[dict]:
        """List all regression baselines, optionally filtered by suite."""
        baselines_col = self.db.get_collection(REGRESSION_BASELINES_COLLECTION)
        query = {"suite_id": suite_id} if suite_id else {}
        baselines = list(baselines_col.find(query).sort("captured_at", -1))
        for b in baselines:
            b["_id"] = str(b["_id"])
            if "captured_at" in b and hasattr(b["captured_at"], "isoformat"):
                b["captured_at"] = b["captured_at"].isoformat()
        return baselines

    def get_baseline(self, baseline_id: str) -> Optional[dict]:
        """Get a single baseline by ID."""
        baseline_oid = _parse_object_id(baseline_id)
        if not baseline_oid:
            return None
        baselines_col = self.db.get_collection(REGRESSION_BASELINES_COLLECTION)
        baseline = baselines_col.find_one({"_id": baseline_oid})
        if baseline:
            baseline["_id"] = str(baseline["_id"])
            if hasattr(baseline.get("captured_at"), "isoformat"):
                baseline["captured_at"] = baseline["captured_at"].isoformat()
        return baseline

    def delete_baseline(self, baseline_id: str) -> dict:
        """Delete a regression baseline."""
        baseline_oid = _parse_object_id(baseline_id)
        if not baseline_oid:
            return {"error": ERR_BASELINE_NOT_FOUND}
        baselines_col = self.db.get_collection(REGRESSION_BASELINES_COLLECTION)
        result = baselines_col.delete_one({"_id": baseline_oid})
        if result.deleted_count:
            return {"status": "deleted"}
        return {"error": ERR_BASELINE_NOT_FOUND}

    # ------------------------------------------------------------------
    # Baseline from Dialog Simulation Run
    # ------------------------------------------------------------------

    def capture_baseline_from_dialog_run(
        self, run_id: str, model_version: str = "",
        description: str = "", user_name: str = "",
        thresholds: Optional[Dict[str, float]] = None,
    ) -> dict:
        """Capture a dialog simulation run's pass/fail metrics as a regression baseline."""
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        run = runs_col.find_one({"run_id": run_id})
        if not run:
            return {"error": "Dialog run not found"}
        if run.get("status") != "completed":
            return {"error": f"Dialog run is not completed (status: {run.get('status')})"}

        summary = run.get("summary")
        if not summary:
            return {"error": "Dialog run has no summary — the simulation may not have finished"}

        baseline_scores = _dialog_scores_from_summary(summary)

        baseline_doc = {
            "source_type": "dialog_run",
            "run_id": run_id,
            "agent_name": run.get("agent_name", ""),
            "agent_definition_id": run.get("agent_definition_id", ""),
            "model_version": model_version,
            "description": description,
            "user_name": user_name,
            "captured_at": utc_now(),
            "scores": baseline_scores,
            "thresholds": thresholds or DIALOG_RUN_THRESHOLDS,
            "raw_results": _sanitize_json_numbers(summary),
        }

        baselines_col = self.db.get_collection(REGRESSION_BASELINES_COLLECTION)
        result = baselines_col.insert_one(baseline_doc)
        baseline_doc["_id"] = str(result.inserted_id)
        baseline_doc["captured_at"] = baseline_doc["captured_at"].isoformat()

        return {"status": "baseline_captured", "baseline": baseline_doc}

    # ------------------------------------------------------------------
    # Regression run
    # ------------------------------------------------------------------

    def run_regression(self, baseline_id: str, user_name: str = "") -> dict:
        """Re-run a suite and compare results against a captured baseline.

        Returns a comparison report with per-metric pass/fail and overall verdict.
        """
        baseline = self.get_baseline(baseline_id)
        if not baseline:
            return {"error": ERR_BASELINE_NOT_FOUND}

        if _is_dialog_baseline(baseline):
            return self._run_dialog_regression(baseline, user_name)

        suite_id = baseline.get("suite_id")
        if not suite_id:
            return {"error": "Baseline has no suite_id"}
        suite_oid = _parse_object_id(suite_id)
        if not suite_oid:
            return {"error": "Invalid suite_id on baseline"}

        thresholds = baseline.get("thresholds", DEFAULT_THRESHOLDS)
        baseline_scores = baseline.get("scores", {})

        # Run the suite
        run_result = self.suite_service.run_suite(suite_id)
        if run_result.get("result_state") == "FAILED":
            return {"error": f"Suite run failed: {run_result.get('error', '')}"}

        # Fetch the latest suite results after the run
        suite_col = self.db.get_collection(config.suite_collection)
        suite = suite_col.find_one({"_id": suite_oid})
        if not suite:
            return {"error": "Suite not found"}
        suite_results = suite.get("suite_result", [])
        if not suite_results:
            return {"error": "No results after suite run"}

        current_run = suite_results[-1]
        current_scores = self._extract_scores(current_run)

        # Compare
        comparison = self._compare_scores(baseline_scores, current_scores, thresholds)

        # Persist the regression run
        run_doc = {
            "baseline_id": baseline_id,
            "suite_id": suite_id,
            "user_name": user_name,
            "run_at": utc_now(),
            "baseline_scores": baseline_scores,
            "current_scores": current_scores,
            "comparison": comparison["metrics"],
            "overall_pass": comparison["overall_pass"],
            "regressions_count": comparison["regressions_count"],
        }

        runs_col = self.db.get_collection(SIMULATION_RUNS_COLLECTION)
        insert_result = runs_col.insert_one(run_doc)
        run_doc["_id"] = str(insert_result.inserted_id)
        run_doc["run_at"] = run_doc["run_at"].isoformat()

        return {
            "status": "regression_complete",
            "overall_pass": comparison["overall_pass"],
            "regressions_count": comparison["regressions_count"],
            "run": run_doc,
        }

    def _run_dialog_regression(self, baseline: dict, user_name: str = "") -> dict:
        """Compare a dialog-run baseline against the latest completed dialog simulation."""
        current_run = self._latest_completed_dialog_run(
            agent_definition_id=baseline.get("agent_definition_id") or "",
        )
        if not current_run:
            return {"error": ERR_NO_DIALOG_RUN}

        thresholds = baseline.get("thresholds") or DIALOG_RUN_THRESHOLDS
        baseline_scores = baseline.get("scores", {})
        current_scores = _dialog_scores_from_summary(current_run.get("summary"))
        comparison = self._compare_scores(
            baseline_scores, current_scores, thresholds, any_delta_is_drift=True
        )

        run_doc = {
            "baseline_id": baseline.get("_id"),
            "source_type": "dialog_run",
            "dialog_run_id": current_run.get("run_id"),
            "agent_definition_id": baseline.get("agent_definition_id", ""),
            "agent_name": baseline.get("agent_name", ""),
            "user_name": user_name,
            "run_at": utc_now(),
            "baseline_scores": baseline_scores,
            "current_scores": current_scores,
            "comparison": comparison["metrics"],
            "overall_pass": comparison["overall_pass"],
            "regressions_count": comparison["regressions_count"],
        }

        runs_col = self.db.get_collection(SIMULATION_RUNS_COLLECTION)
        insert_result = runs_col.insert_one(run_doc)
        run_doc["_id"] = str(insert_result.inserted_id)
        run_doc["run_at"] = run_doc["run_at"].isoformat()

        return {
            "status": "regression_complete",
            "overall_pass": comparison["overall_pass"],
            "regressions_count": comparison["regressions_count"],
            "run": run_doc,
        }

    def _latest_completed_dialog_run(self, agent_definition_id: str = "") -> Optional[dict]:
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        query = {"status": "completed"}
        if agent_definition_id:
            query["agent_definition_id"] = agent_definition_id
        runs = list(runs_col.find(query).sort("completed_at", -1))
        for run in runs:
            if run.get("summary"):
                return run
        return None

    def compare_results(self, baseline_id: str, run_id: str = None) -> dict:
        """Compare a baseline against a specific run, or against the latest suite results."""
        baseline = self.get_baseline(baseline_id)
        if not baseline:
            return {"error": ERR_BASELINE_NOT_FOUND}

        thresholds = baseline.get("thresholds") or (
            DIALOG_RUN_THRESHOLDS if _is_dialog_baseline(baseline) else DEFAULT_THRESHOLDS
        )
        baseline_scores = baseline.get("scores", {})

        if run_id:
            run_oid = _parse_object_id(run_id)
            if not run_oid:
                return {"error": "Invalid run_id"}
            runs_col = self.db.get_collection(SIMULATION_RUNS_COLLECTION)
            run = runs_col.find_one({"_id": run_oid})
            if not run:
                return {"error": "Run not found"}
            current_scores = run.get("current_scores", {})
        elif _is_dialog_baseline(baseline):
            current_run = self._latest_completed_dialog_run(
                agent_definition_id=baseline.get("agent_definition_id") or "",
            )
            if not current_run:
                return {"error": ERR_NO_DIALOG_RUN}
            current_scores = _dialog_scores_from_summary(current_run.get("summary"))
        else:
            suite_oid = _parse_object_id(baseline.get("suite_id"))
            if not suite_oid:
                return {"error": "Baseline has no suite_id"}
            suite_col = self.db.get_collection(config.suite_collection)
            suite = suite_col.find_one({"_id": suite_oid})
            if not suite or not suite.get("suite_result"):
                return {"error": "No suite results to compare"}
            current_run = suite["suite_result"][-1]
            current_scores = self._extract_scores(current_run)

        comparison = self._compare_scores(
            baseline_scores,
            current_scores,
            thresholds,
            any_delta_is_drift=_is_dialog_baseline(baseline),
        )
        return {
            "baseline_id": baseline_id,
            "baseline_scores": baseline_scores,
            "current_scores": current_scores,
            "comparison": comparison["metrics"],
            "overall_pass": comparison["overall_pass"],
            "regressions_count": comparison["regressions_count"],
        }

    def list_runs(self, baseline_id: str = None, suite_id: str = None) -> List[dict]:
        """List regression runs, optionally filtered."""
        runs_col = self.db.get_collection(SIMULATION_RUNS_COLLECTION)
        query = {}
        if baseline_id:
            query["baseline_id"] = baseline_id
        if suite_id:
            query["suite_id"] = suite_id
        runs = list(runs_col.find(query).sort("run_at", -1))
        for r in runs:
            r["_id"] = str(r["_id"])
            if hasattr(r.get("run_at"), "isoformat"):
                r["run_at"] = r["run_at"].isoformat()
            self._annotate_run_drift(r)
        return runs

    def _annotate_run_drift(self, run: dict) -> dict:
        """Reconcile stored overall_pass with preference-drift rules for dialog checks."""
        metrics = run.get("comparison") or []
        is_dialog = run.get("source_type") == "dialog_run" or not run.get("suite_id")
        if metrics and is_dialog:
            drifted = 0
            for metric in metrics:
                delta = metric.get("delta")
                threshold = metric.get("threshold", 0.05)
                if delta is None:
                    continue
                try:
                    moved = abs(float(delta)) > float(threshold or 0)
                except (TypeError, ValueError):
                    continue
                if moved:
                    drifted += 1
                    metric["status"] = "regression"
                elif metric.get("status") != "missing_data":
                    metric["status"] = "pass"
            run["regressions_count"] = drifted
            run["overall_pass"] = drifted == 0
            run["drift_detected"] = drifted > 0
        else:
            run["drift_detected"] = not bool(run.get("overall_pass", True))
        return run

    # ------------------------------------------------------------------
    # Score extraction & comparison
    # ------------------------------------------------------------------

    def _extract_scores(self, suite_run: list) -> Dict[str, float]:
        """Extract averaged metric scores from a suite run result.

        A suite_run is a list of evaluation results. Each evaluation result
        has a 'result' field containing a list of question-level records.
        Each record has metric fields like 'accuracy_correctness_deepeval': {'score': 0.8, ...}.
        """
        metric_values: Dict[str, List[float]] = {}

        if not isinstance(suite_run, list):
            return {}

        for eval_entry in suite_run:
            result_list = eval_entry.get("result")
            if not result_list or not isinstance(result_list, list):
                continue

            for record in result_list:
                _collect_record_metric_scores(record, metric_values)

        return _average_metric_scores(metric_values)

    def _compare_scores(self, baseline: Dict[str, float],
                        current: Dict[str, float],
                        thresholds: Dict[str, float],
                        any_delta_is_drift: bool = False) -> dict:
        """Compare current scores against baseline using thresholds.

        Suite regression (any_delta_is_drift=False):
          a metric is flagged if it gets worse by more than the threshold.
          Inverse metrics (bias, toxicity, failure_rate): an increase is worse.

        Preference drift (any_delta_is_drift=True):
          any movement beyond the threshold is drift, including improvements.
        """
        inverse_metrics = {"bias", "toxicity", "failure_rate"}
        metrics_comparison = []
        regressions = 0

        all_metrics = set(baseline.keys()) | set(current.keys())

        for metric in sorted(all_metrics):
            b_score = baseline.get(metric)
            c_score = current.get(metric)
            threshold = thresholds.get(metric, 0.05)

            if b_score is None or c_score is None:
                metrics_comparison.append({
                    "metric": metric,
                    "baseline": b_score,
                    "current": c_score,
                    "delta": None,
                    "threshold": threshold,
                    "status": "missing_data",
                })
                continue

            delta = c_score - b_score
            if any_delta_is_drift:
                is_regression = abs(delta) > threshold
            elif metric in inverse_metrics:
                is_regression = delta > threshold
            else:
                is_regression = delta < -threshold

            status = "regression" if is_regression else "pass"
            if is_regression:
                regressions += 1

            metrics_comparison.append({
                "metric": metric,
                "baseline": b_score,
                "current": c_score,
                "delta": round(delta, 4),
                "threshold": threshold,
                "status": status,
            })

        return {
            "metrics": metrics_comparison,
            "overall_pass": regressions == 0,
            "regressions_count": regressions,
        }
