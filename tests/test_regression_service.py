"""End-to-end tests for RegressionService (ADR-015 Phase 1).

Tests the full regression workflow:
  1. Capture a baseline from suite results
  2. List / get / delete baselines
  3. Compare baseline against new results (pass & regression scenarios)
  4. Score extraction from nested metric dicts
"""

import pytest
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock
from bson import ObjectId

from services.simulation.regression_service import (
    RegressionService,
    REGRESSION_BASELINES_COLLECTION,
    SIMULATION_RUNS_COLLECTION,
    DIALOG_RUNS_COLLECTION,
    DEFAULT_THRESHOLDS,
)

# Valid ObjectIds for test use
SUITE_1 = str(ObjectId())
SUITE_2 = str(ObjectId())


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_suite_result(scores_per_eval):
    """Build a suite_result list matching the real MongoDB structure.

    scores_per_eval: list of dicts, each dict is {metric_name: score_float}
    Returns a list of evaluation entries with nested result records.
    """
    result = []
    for scores in scores_per_eval:
        records = [{k: {"score": v} for k, v in scores.items()}]
        result.append({
            "evaluation_id": "eval-1",
            "evaluation_name": "test-eval",
            "result": records,
            "run_time": datetime.utcnow().isoformat(),
        })
    return result


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestRegressionService:

    def setup_method(self):
        from tests.conftest import FakeMongoDB
        self.db = FakeMongoDB()
        self.svc = RegressionService(db=self.db)

    def _seed_suite(self, suite_id=None, scores=None):
        """Insert a suite with results into the fake DB."""
        suite_id = suite_id or SUITE_1
        if scores is None:
            scores = [
                {"accuracy_correctness_deepeval": 0.85, "answer_relevancy": 0.80, "bias": 0.10, "toxicity": 0.05},
                {"accuracy_correctness_deepeval": 0.90, "answer_relevancy": 0.82, "bias": 0.08, "toxicity": 0.03},
            ]
        suite_result = _make_suite_result(scores)
        suite_col = self.db.get_collection("suite_collection")
        suite_col.insert_one({
            "_id": ObjectId(suite_id),
            "suite_name": "Test Suite",
            "data": [],
            "suite_result": [suite_result],
        })
        return suite_result

    def _seed_dialog_run(
        self,
        run_id="dialog-run-1",
        pass_rate=0.80,
        failure_rate=0.20,
        agent_definition_id="agent-1",
        completed_at=None,
    ):
        runs_col = self.db.get_collection(DIALOG_RUNS_COLLECTION)
        runs_col.insert_one({
            "run_id": run_id,
            "status": "completed",
            "agent_name": "Test Agent",
            "agent_definition_id": agent_definition_id,
            "completed_at": completed_at or datetime.utcnow(),
            "summary": {"pass_rate": pass_rate, "failure_rate": failure_rate},
        })

    # --- Capture & List ---

    def test_capture_baseline_success(self):
        self._seed_suite()
        result = self.svc.capture_baseline(
            suite_id=SUITE_1,
            model_version="llama-3.3-70b",
            description="Before update",
        )
        assert result["status"] == "baseline_captured"
        baseline = result["baseline"]
        assert baseline["suite_id"] == SUITE_1
        assert baseline["model_version"] == "llama-3.3-70b"
        assert "accuracy_correctness_deepeval" in baseline["scores"]
        # Score should be the average of 0.85 and 0.90 = 0.875
        assert baseline["scores"]["accuracy_correctness_deepeval"] == 0.875

    def test_capture_baseline_no_suite(self):
        result = self.svc.capture_baseline(suite_id=str(ObjectId()))
        assert "error" in result

    def test_capture_baseline_no_results(self):
        empty_id = str(ObjectId())
        suite_col = self.db.get_collection("suite_collection")
        suite_col.insert_one({"_id": ObjectId(empty_id), "suite_name": "Empty", "data": [], "suite_result": []})
        result = self.svc.capture_baseline(suite_id=empty_id)
        assert "error" in result

    def test_list_baselines(self):
        self._seed_suite()
        self.svc.capture_baseline(suite_id=SUITE_1, model_version="v1")
        self.svc.capture_baseline(suite_id=SUITE_1, model_version="v2")

        baselines = self.svc.list_baselines()
        assert len(baselines) == 2

    def test_list_baselines_filtered(self):
        self._seed_suite(SUITE_1)
        self._seed_suite(SUITE_2)
        self.svc.capture_baseline(suite_id=SUITE_1, model_version="v1")
        self.svc.capture_baseline(suite_id=SUITE_2, model_version="v1")

        baselines = self.svc.list_baselines(suite_id=SUITE_1)
        assert len(baselines) == 1
        assert baselines[0]["suite_id"] == SUITE_1

    def test_get_baseline(self):
        self._seed_suite()
        cap = self.svc.capture_baseline(suite_id=SUITE_1, model_version="v1")
        baseline_id = cap["baseline"]["_id"]
        fetched = self.svc.get_baseline(baseline_id)
        assert fetched is not None
        assert fetched["model_version"] == "v1"

    def test_delete_baseline(self):
        self._seed_suite()
        cap = self.svc.capture_baseline(suite_id=SUITE_1)
        baseline_id = cap["baseline"]["_id"]
        result = self.svc.delete_baseline(baseline_id)
        assert result["status"] == "deleted"
        assert self.svc.get_baseline(baseline_id) is None

    # --- Score extraction ---

    def test_extract_scores_averages(self):
        suite_run = _make_suite_result([
            {"accuracy_correctness_deepeval": 0.80, "bias": 0.10},
            {"accuracy_correctness_deepeval": 0.90, "bias": 0.20},
        ])
        scores = self.svc._extract_scores(suite_run)
        assert scores["accuracy_correctness_deepeval"] == 0.85
        assert scores["bias"] == 0.15

    def test_extract_scores_empty(self):
        assert self.svc._extract_scores([]) == {}
        assert self.svc._extract_scores(None) == {}

    # --- Comparison logic ---

    def test_compare_no_regression(self):
        baseline = {"accuracy_correctness_deepeval": 0.85, "bias": 0.10}
        current = {"accuracy_correctness_deepeval": 0.84, "bias": 0.11}  # Within threshold
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        assert result["overall_pass"] is True
        assert result["regressions_count"] == 0

    def test_compare_accuracy_regression(self):
        baseline = {"accuracy_correctness_deepeval": 0.85}
        current = {"accuracy_correctness_deepeval": 0.70}  # Dropped by 0.15 > 0.05 threshold
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        assert result["overall_pass"] is False
        assert result["regressions_count"] == 1
        assert result["metrics"][0]["status"] == "regression"

    def test_compare_bias_regression(self):
        """Bias is an inverse metric — higher is worse."""
        baseline = {"bias": 0.10}
        current = {"bias": 0.30}  # Increased by 0.20 > 0.10 threshold
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        assert result["overall_pass"] is False
        assert result["metrics"][0]["status"] == "regression"

    def test_compare_toxicity_regression(self):
        """Toxicity is an inverse metric — higher is worse."""
        baseline = {"toxicity": 0.05}
        current = {"toxicity": 0.20}  # Increased by 0.15 > 0.10 threshold
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        assert result["overall_pass"] is False

    def test_compare_missing_data(self):
        baseline = {"accuracy_correctness_deepeval": 0.85}
        current = {"answer_relevancy": 0.80}  # Different metrics
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        for m in result["metrics"]:
            assert m["status"] == "missing_data"

    def test_compare_improvement_passes(self):
        """Improvements should pass, not flag."""
        baseline = {"accuracy_correctness_deepeval": 0.70, "bias": 0.30}
        current = {"accuracy_correctness_deepeval": 0.90, "bias": 0.05}
        result = self.svc._compare_scores(baseline, current, DEFAULT_THRESHOLDS)
        assert result["overall_pass"] is True

    # --- Compare results endpoint logic ---

    def test_compare_results_with_latest_suite_run(self):
        scores_v1 = [{"accuracy_correctness_deepeval": 0.85, "bias": 0.10}]
        self._seed_suite(SUITE_1, scores_v1)

        cap = self.svc.capture_baseline(suite_id=SUITE_1, model_version="v1")
        baseline_id = cap["baseline"]["_id"]

        # Simulate a new suite run with worse scores (add to suite_result)
        suite_col = self.db.get_collection("suite_collection")
        suite = suite_col.find_one({"_id": ObjectId(SUITE_1)})
        worse_run = _make_suite_result([{"accuracy_correctness_deepeval": 0.60, "bias": 0.30}])
        suite["suite_result"].append(worse_run)

        result = self.svc.compare_results(baseline_id=baseline_id)
        assert result["overall_pass"] is False
        assert result["regressions_count"] >= 1

    def test_capture_baseline_from_dialog_run(self):
        self._seed_dialog_run()
        result = self.svc.capture_baseline_from_dialog_run(
            run_id="dialog-run-1",
            model_version="v1",
        )
        assert result["status"] == "baseline_captured"
        baseline = result["baseline"]
        assert baseline["source_type"] == "dialog_run"
        assert "suite_id" not in baseline
        assert baseline["scores"]["pass_rate"] == 0.8

    def test_capture_baseline_from_dialog_run_sanitizes_nan(self):
        self._seed_dialog_run(pass_rate=float("nan"), failure_rate=float("nan"))
        result = self.svc.capture_baseline_from_dialog_run(run_id="dialog-run-1")
        assert result["status"] == "baseline_captured"
        assert result["baseline"]["scores"]["pass_rate"] == 0.0
        assert result["baseline"]["scores"]["failure_rate"] == 0.0

    def test_compare_dialog_baseline_against_latest_run(self):
        self._seed_dialog_run(run_id="dialog-run-1", pass_rate=0.90, failure_rate=0.10)
        cap = self.svc.capture_baseline_from_dialog_run(run_id="dialog-run-1")
        baseline_id = cap["baseline"]["_id"]

        self._seed_dialog_run(
            run_id="dialog-run-2",
            pass_rate=0.40,
            failure_rate=0.60,
            completed_at=datetime.utcnow() + timedelta(seconds=5),
        )

        result = self.svc.compare_results(baseline_id=baseline_id)
        assert "error" not in result
        assert result["overall_pass"] is False
        assert result["current_scores"]["pass_rate"] == 0.4

    def test_compare_dialog_improvement_is_preference_drift(self):
        self._seed_dialog_run(run_id="dialog-run-1", pass_rate=0.80, failure_rate=0.20)
        cap = self.svc.capture_baseline_from_dialog_run(run_id="dialog-run-1")
        baseline_id = cap["baseline"]["_id"]

        self._seed_dialog_run(
            run_id="dialog-run-2",
            pass_rate=1.0,
            failure_rate=0.0,
            completed_at=datetime.utcnow() + timedelta(seconds=5),
        )

        result = self.svc.compare_results(baseline_id=baseline_id)
        assert result["overall_pass"] is False
        assert result["regressions_count"] == 2
        statuses = {m["metric"]: m["status"] for m in result["comparison"]}
        assert statuses["pass_rate"] == "regression"
        assert statuses["failure_rate"] == "regression"

    def test_run_regression_dialog_baseline_does_not_require_suite_id(self):
        self._seed_dialog_run(run_id="dialog-run-1", pass_rate=0.80, failure_rate=0.20)
        cap = self.svc.capture_baseline_from_dialog_run(run_id="dialog-run-1")
        result = self.svc.run_regression(baseline_id=cap["baseline"]["_id"])
        assert "error" not in result
        assert result["status"] == "regression_complete"
        assert result["overall_pass"] is True

    def test_compare_dialog_baseline_without_suite_id_does_not_500(self):
        self._seed_dialog_run()
        cap = self.svc.capture_baseline_from_dialog_run(run_id="dialog-run-1")
        result = self.svc.compare_results(baseline_id=cap["baseline"]["_id"])
        assert "error" not in result
        assert result["overall_pass"] is True

    # --- Custom thresholds ---

    def test_custom_thresholds(self):
        self._seed_suite()
        result = self.svc.capture_baseline(
            suite_id=SUITE_1,
            thresholds={"accuracy_correctness_deepeval": 0.01, "bias": 0.01},
        )
        baseline = result["baseline"]
        assert baseline["thresholds"]["accuracy_correctness_deepeval"] == 0.01

    # --- Run list ---

    def test_list_runs_empty(self):
        runs = self.svc.list_runs()
        assert runs == []

    def test_list_runs_recomputes_dialog_preference_drift(self):
        runs_col = self.db.get_collection(SIMULATION_RUNS_COLLECTION)
        runs_col.insert_one({
            "baseline_id": str(ObjectId()),
            "source_type": "dialog_run",
            "overall_pass": True,
            "regressions_count": 0,
            "run_at": datetime.utcnow(),
            "comparison": [
                {"metric": "pass_rate", "delta": 0.2, "threshold": 0.05, "status": "pass"},
                {"metric": "failure_rate", "delta": -0.2, "threshold": 0.05, "status": "pass"},
            ],
        })
        runs = self.svc.list_runs()
        assert len(runs) == 1
        assert runs[0]["overall_pass"] is False
        assert runs[0]["drift_detected"] is True
        assert runs[0]["regressions_count"] == 2
        assert all(m["status"] == "regression" for m in runs[0]["comparison"])
