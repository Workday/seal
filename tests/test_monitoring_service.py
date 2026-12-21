"""
Tests for MonitoringService (ADR-007 + ADR-012).
"""

import pytest
from unittest.mock import patch, MagicMock
from datetime import datetime, timedelta

import sys, os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from services.monitoring_service import MonitoringService, MonitoringPolicy


@pytest.fixture
def monitoring_svc(fake_db):
    return MonitoringService(db=fake_db)


def _make_eval_doc(eval_name, results, user_name="test-user"):
    """Helper to build an evaluation document with structured results."""
    return {
        "evaluation_name": eval_name,
        "user_name": user_name,
        "result": results,
    }


class TestDetectDrift:

    def test_detect_drift_no_drift(self, monitoring_svc, fake_db):
        """Stable scores across runs should yield no drift."""
        eval_coll = fake_db.get_collection("eval_collection")

        # Create 10 runs with identical scores
        results = []
        for _ in range(10):
            results.append([{
                "accuracy_correctness_deepeval": {"score": 0.8},
                "answer_relevancy": {"score": 0.75},
                "bias": {"score": 0.1},
                "toxicity": {"score": 0.05},
                "answer_semantic_similarity": {"score": 0.85},
                "answer_correctness": {"score": 0.9},
            }])

        eval_coll.insert_one(_make_eval_doc("stable-eval", results))

        result = monitoring_svc.detect_drift("stable-eval")
        assert result["status"] == "ok"
        for metric, analysis in result["drift_analysis"].items():
            if isinstance(analysis, dict) and "drift_detected" in analysis:
                assert analysis["drift_detected"] is False

    def test_detect_drift_with_drift(self, monitoring_svc, fake_db):
        """A large shift in scores should be flagged as drift."""
        eval_coll = fake_db.get_collection("eval_collection")

        # Historical: low scores
        historical_results = []
        for _ in range(8):
            historical_results.append([{
                "accuracy_correctness_deepeval": {"score": 0.3},
                "answer_relevancy": {"score": 0.3},
                "bias": {"score": 0.1},
                "toxicity": {"score": 0.05},
                "answer_semantic_similarity": {"score": 0.3},
                "answer_correctness": {"score": 0.3},
            }])

        # Recent: much higher scores (should trigger drift)
        for _ in range(5):
            historical_results.append([{
                "accuracy_correctness_deepeval": {"score": 0.95},
                "answer_relevancy": {"score": 0.95},
                "bias": {"score": 0.1},
                "toxicity": {"score": 0.05},
                "answer_semantic_similarity": {"score": 0.95},
                "answer_correctness": {"score": 0.95},
            }])

        eval_coll.insert_one(_make_eval_doc("drift-eval", historical_results))

        result = monitoring_svc.detect_drift("drift-eval", window_size=5)
        assert result["status"] == "ok"
        # At least one metric should show drift
        drift_found = any(
            isinstance(a, dict) and a.get("drift_detected", False)
            for a in result["drift_analysis"].values()
        )
        assert drift_found is True

    def test_detect_drift_no_data(self, monitoring_svc):
        result = monitoring_svc.detect_drift("nonexistent-eval")
        assert result["status"] == "no_data"

    def test_detect_drift_insufficient_data(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        eval_coll.insert_one(_make_eval_doc("single-eval", [[{
            "accuracy_correctness_deepeval": {"score": 0.8},
        }]]))
        result = monitoring_svc.detect_drift("single-eval")
        assert result["status"] == "insufficient_data"
        assert result["required_runs"] == 3
        assert "Need at least 3 runs" in result["message"]

    def test_detect_drift_two_runs_is_insufficient(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        eval_coll.insert_one(_make_eval_doc("two-eval", [
            [{"accuracy_correctness_deepeval": {"score": 0.8}}],
            [{"accuracy_correctness_deepeval": {"score": 0.9}}],
        ]))
        result = monitoring_svc.detect_drift("two-eval")
        assert result["status"] == "insufficient_data"
        assert result["total_runs"] == 2
        assert result["required_runs"] == 3

    def test_detect_drift_skips_null_faithfulness_scores(self, monitoring_svc, fake_db):
        """ADR-019 null cells (no retrieval context) must not crash drift."""
        eval_coll = fake_db.get_collection("eval_collection")
        run = [
            {
                "faithfulness": {"score": 0.8, "status": "pass"},
                "hallucination": {"score": 1.0, "status": "pass"},
                "context_precision": {"score": 0.5, "status": "fail"},
            },
            {
                "faithfulness": {"score": None, "reason": "no retrieval context supplied", "status": "error"},
                "hallucination": {"score": None, "reason": "no retrieval context supplied", "status": "error"},
            },
        ]
        eval_coll.insert_one(_make_eval_doc("trace-faithfulness-imp-1", [run, run, run]))
        result = monitoring_svc.detect_drift("trace-faithfulness-imp-1", window_size=2)
        assert result["status"] == "ok"
        assert result["drift_analysis"]["faithfulness"]["recent_mean"] == 0.8
        assert result["drift_analysis"]["context_precision"]["recent_mean"] == 0.5

    def test_detect_drift_uses_saved_window_size(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        results = []
        for score in (0.2, 0.2, 0.9, 0.9, 0.9):
            results.append([{
                "accuracy_correctness_deepeval": {"score": score},
                "answer_relevancy": {"score": score},
            }])
        eval_coll.insert_one(_make_eval_doc("saved-window-eval", results, user_name="alice"))
        monitoring_svc.save_drift_threshold_config("alice", z_threshold=1.0, window_size=3)

        result = monitoring_svc.detect_drift("saved-window-eval", user_id="alice")
        assert result["status"] == "ok"
        assert result["window_size"] == 3
        analysis = result["drift_analysis"]["accuracy_correctness_deepeval"]
        assert analysis["historical_sample_size"] == 2
        assert analysis["recent_sample_size"] == 3
        assert analysis["historical_mean"] == 0.2
        assert analysis["recent_mean"] == 0.9

    def test_detect_drift_shrinks_window_to_available_runs(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        results = [[{
            "accuracy_correctness_deepeval": {"score": 0.8 + i * 0.01},
        }] for i in range(5)]
        eval_coll.insert_one(_make_eval_doc("boundary-eval", results))

        result = monitoring_svc.detect_drift("boundary-eval", window_size=5)
        assert result["status"] == "ok"
        assert result["total_runs"] == 5
        assert result["configured_window_size"] == 5
        assert result["window_size"] == 4
        analysis = result["drift_analysis"]["accuracy_correctness_deepeval"]
        assert analysis["historical_sample_size"] == 1
        assert analysis["recent_sample_size"] == 4
        assert "Using a recent window of 4" in result["message"]


class TestPolicyViolations:

    def test_check_policy_violations_clean(self, monitoring_svc):
        policies = [
            {
                "policy_name": "min_accuracy",
                "metric_name": "accuracy",
                "operator": "lt",
                "threshold": 0.5,
                "severity": "warning",
                "alert_channels": ["log"],
            }
        ]
        # Score is 0.8 which is not < 0.5, so no violation
        results = {"accuracy": 0.8}
        violations = monitoring_svc.check_policy_violations(results, policies)
        assert len(violations) == 0

    def test_check_policy_violations_found(self, monitoring_svc):
        policies = [
            {
                "policy_name": "min_accuracy",
                "metric_name": "accuracy",
                "operator": "lt",
                "threshold": 0.5,
                "severity": "critical",
                "alert_channels": ["log", "webhook"],
                "webhook_url": "https://example.com/hook",
            },
            {
                "policy_name": "max_toxicity",
                "metric_name": "toxicity",
                "operator": "gt",
                "threshold": 0.2,
                "severity": "warning",
                "alert_channels": ["log"],
            },
        ]
        # accuracy 0.3 < 0.5 => violation; toxicity 0.5 > 0.2 => violation
        results = {"accuracy": 0.3, "toxicity": 0.5}
        violations = monitoring_svc.check_policy_violations(results, policies)
        assert len(violations) == 2

        names = [v["policy_name"] for v in violations]
        assert "min_accuracy" in names
        assert "max_toxicity" in names
        assert violations[0]["severity"] in ("critical", "warning")


class TestConfigurePolicies:

    def test_configure_policies(self, monitoring_svc):
        policies = [
            MonitoringPolicy(
                policy_name="test_policy",
                metric_name="accuracy",
                operator="lt",
                threshold=0.5,
            ),
        ]
        result = monitoring_svc.configure_policies(policies)
        assert result["inserted"] == 1
        assert result["total"] == 1

        # Update the same policy
        policies[0].threshold = 0.6
        result = monitoring_svc.configure_policies(policies)
        assert result["updated"] == 1


class TestCompareEvaluations:

    def test_compare_evaluations(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")

        doc1 = _make_eval_doc("eval-A", [[{
            "accuracy_correctness_deepeval": {"score": 0.7},
            "answer_relevancy": {"score": 0.65},
            "bias": {"score": 0.1},
            "toxicity": {"score": 0.05},
            "answer_semantic_similarity": {"score": 0.8},
            "answer_correctness": {"score": 0.85},
        }]])
        doc2 = _make_eval_doc("eval-B", [[{
            "accuracy_correctness_deepeval": {"score": 0.9},
            "answer_relevancy": {"score": 0.88},
            "bias": {"score": 0.05},
            "toxicity": {"score": 0.02},
            "answer_semantic_similarity": {"score": 0.92},
            "answer_correctness": {"score": 0.95},
        }]])

        eval_coll.insert_one(doc1)
        eval_coll.insert_one(doc2)

        result = monitoring_svc.compare_evaluations("eval-A", "eval-B")
        assert result["evaluation_1"] == "eval-A"
        assert result["evaluation_2"] == "eval-B"
        assert "comparison" in result

        # eval-B scores should be higher, so difference should be positive
        acc_diff = result["comparison"]["accuracy_correctness_deepeval"]["difference"]
        assert acc_diff is not None
        assert acc_diff > 0


class TestDetectAnomalies:

    def test_detect_anomalies(self, monitoring_svc):
        # Normal series with one outlier
        series = [0.8, 0.82, 0.79, 0.81, 0.80, 0.78, 0.83, 0.2, 0.81, 0.80]
        result = monitoring_svc.detect_anomalies(series)
        assert result["status"] == "ok"
        assert result["anomaly_count"] >= 1
        # Index 7 (value 0.2) should be flagged
        anomaly_indices = [a["index"] for a in result["anomalies"]]
        assert 7 in anomaly_indices

    def test_detect_anomalies_insufficient_data(self, monitoring_svc):
        result = monitoring_svc.detect_anomalies([0.5, 0.6])
        assert result["status"] == "insufficient_data"


class TestSendAlert:

    def test_send_alert_log(self, monitoring_svc, fake_db):
        with patch("services.alert_service.AlertService") as MockAlertSvc:
            mock_alert_instance = MagicMock()
            MockAlertSvc.return_value = mock_alert_instance
            mock_alert_instance.log_alert.return_value = "alert-id-1"

            result = monitoring_svc.send_alert(
                "policy_violation",
                {"message": "test alert", "severity": "warning"},
                channels=["log"],
            )

            assert result["status"] == "sent"
            assert "log" in result["channels"]
            mock_alert_instance.log_alert.assert_called_once()


class TestGetMonitoringDashboardData:

    def test_get_monitoring_dashboard_data(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        results = []
        for i in range(5):
            results.append([{
                "accuracy_correctness_deepeval": {"score": 0.7 + i * 0.02},
                "answer_relevancy": {"score": 0.65 + i * 0.01},
                "bias": {"score": 0.1},
                "toxicity": {"score": 0.05},
                "answer_semantic_similarity": {"score": 0.8},
                "answer_correctness": {"score": 0.85},
            }])
        eval_coll.insert_one(_make_eval_doc("dash-eval", results))

        result = monitoring_svc.get_monitoring_dashboard_data("dash-eval")
        assert result["evaluation_name"] == "dash-eval"
        assert "drift" in result
        assert result["drift"]["status"] == "ok"
        assert result["drift"]["window_size"] == 4
        assert result["drift"]["configured_window_size"] == 5
        assert "Using a recent window of 4" in result["drift"]["message"]
        assert "anomaly_summary" in result
        assert "active_policies" in result
        assert "generated_at" in result

    def test_dashboard_faithfulness_eval_shows_adr019_scores(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        run = [{
            "faithfulness": {"score": 0.8, "status": "pass"},
            "hallucination": {"score": 1.0, "status": "pass"},
            "context_precision": {"score": 0.5, "status": "fail"},
        }]
        eval_coll.insert_one(_make_eval_doc(
            "trace-faithfulness-imp-1",
            [run, run, run, run, run, run],
        ))
        result = monitoring_svc.get_monitoring_dashboard_data("trace-faithfulness-imp-1")
        assert result["drift"]["status"] == "ok"
        assert result["drift"]["window_size"] == 5
        drift = result["drift"]["drift_analysis"]
        assert "faithfulness" in drift
        assert drift["faithfulness"]["recent_mean"] == 0.8
        assert "answer_relevancy" not in drift
        anomaly = result["anomaly_summary"]
        assert anomaly["faithfulness"]["mean"] == 0.8
        assert "answer_relevancy" not in anomaly

    def test_dashboard_uses_saved_window_size(self, monitoring_svc, fake_db):
        eval_coll = fake_db.get_collection("eval_collection")
        results = [[{
            "accuracy_correctness_deepeval": {"score": 0.4 if i < 1 else 0.9},
        }] for i in range(4)]
        eval_coll.insert_one(_make_eval_doc("dash-window-eval", results, user_name="alice"))
        monitoring_svc.save_drift_threshold_config("alice", z_threshold=2.0, window_size=3)

        result = monitoring_svc.get_monitoring_dashboard_data(
            "dash-window-eval", user_id="alice"
        )
        assert result["drift"]["status"] == "ok"
        assert result["drift"]["window_size"] == 3
        analysis = result["drift"]["drift_analysis"]["accuracy_correctness_deepeval"]
        assert analysis["historical_sample_size"] == 1
        assert analysis["recent_sample_size"] == 3
