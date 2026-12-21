"""Unit tests for the Python SDK layer (ADR-024 Phase 3).

Structure mirrors the SDK itself: pure helpers first (numeric extraction,
metric discovery, mean aggregation, response normalisers), then the
`SealEval` class with an injected stub client so no network is involved.

A stub client is more faithful than `unittest.mock.MagicMock` here
because the SDK has a small enough surface (five calls) that hand-writing
the stub is cheaper than wrestling with `spec=SealClient`, and the
assertions on `.calls` produce a clearer failure message when a wire
change breaks the contract.
"""
from __future__ import annotations

import os
import unittest
from typing import Any, Dict, List, Optional
from unittest.mock import patch

_HTTP_X = "http://x"
_HTTPS_T = "https://t"

from seal_eval import (
    APIError,
    DriftSummary,
    EvaluationResult,
    MetricMean,
    RedteamSummary,
    SealEval,
    compute_metric_means,
)
from seal_eval.sdk import (
    _discover_metrics,
    _drift_summary_from_response,
    _extract_numeric,
    _redteam_summary_from_response,
)


# -- Stub client -------------------------------------------------------


class StubClient:
    """Records calls and replays scripted responses.

    Each public SDK method ends up calling one or more of these; the
    tests configure the corresponding `*_response` attribute (or
    supply a raising callable) and then inspect `self.calls` to
    assert the right arguments reached the wire.
    """

    def __init__(self) -> None:
        self.calls: List[tuple] = []
        self.resolve_response = "64f000000000000000000001"
        self.run_response = "run-1"
        self.wait_response = "SUCCESS"
        self.latest_scores_response: Any = []
        self.drift_response: Dict[str, Any] = {"has_drift": False}
        self.redteam_response: Dict[str, Any] = {
            "scan_id": "s-1",
            "overall_severity": "none",
            "summary": {},
        }
        self.connection_response: Any = {"ok": True}

    def resolve_evaluation_id(self, name: str) -> str:
        self.calls.append(("resolve", name))
        if isinstance(self.resolve_response, Exception):
            raise self.resolve_response
        return self.resolve_response

    def run_evaluation(self, eval_id: str) -> str:
        self.calls.append(("run", eval_id))
        return self.run_response

    def wait_for_completion(
        self, run_id: str, deadline_seconds: int = 900, poll_interval: float = 3.0
    ) -> str:
        self.calls.append(("wait", run_id, deadline_seconds, poll_interval))
        return self.wait_response

    def get_latest_scores(self, eval_id: str) -> Any:
        self.calls.append(("scores", eval_id))
        return self.latest_scores_response

    def get_drift(
        self,
        evaluation_name: str,
        window_size: int = 5,
        z_threshold: Optional[float] = None,
    ) -> Dict[str, Any]:
        self.calls.append(("drift", evaluation_name, window_size, z_threshold))
        return self.drift_response

    def run_redteam_scan(
        self,
        target_connection: Dict[str, Any],
        strategy_ids: Optional[List[str]] = None,
        scan_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        self.calls.append(
            ("redteam", target_connection, strategy_ids, scan_name)
        )
        return self.redteam_response

    def test_connection(self, payload: Dict[str, Any]) -> Any:
        self.calls.append(("connect", payload))
        return self.connection_response


# -- _extract_numeric --------------------------------------------------


class ExtractNumericTests(unittest.TestCase):
    def test_raw_int_returned_as_float(self) -> None:
        self.assertEqual(_extract_numeric(1), 1.0)

    def test_raw_float_returned_as_float(self) -> None:
        self.assertEqual(_extract_numeric(0.75), 0.75)

    def test_wrapped_score_extracted(self) -> None:
        self.assertEqual(_extract_numeric({"score": 0.5, "reason": "x"}), 0.5)

    def test_bool_is_not_a_score(self) -> None:
        # bool subclasses int in Python — explicit guard prevents
        # `True` being treated as a 1.0 accuracy score.
        self.assertIsNone(_extract_numeric(True))
        self.assertIsNone(_extract_numeric({"score": False}))

    def test_non_numeric_returns_none(self) -> None:
        self.assertIsNone(_extract_numeric("high"))
        self.assertIsNone(_extract_numeric(None))
        self.assertIsNone(_extract_numeric({"reason": "no score here"}))


# -- _discover_metrics -------------------------------------------------


class DiscoverMetricsTests(unittest.TestCase):
    def test_empty_list_returns_empty(self) -> None:
        self.assertEqual(_discover_metrics([]), [])

    def test_collects_numeric_keys_in_first_seen_order(self) -> None:
        records = [
            {"accuracy": 0.9, "question": "q1"},
            {"accuracy": 0.8, "relevancy": 0.7},
        ]
        self.assertEqual(_discover_metrics(records), ["accuracy", "relevancy"])

    def test_skips_non_numeric_fields(self) -> None:
        records = [{"question": "hi", "expected_output": "yes", "accuracy": 0.9}]
        self.assertEqual(_discover_metrics(records), ["accuracy"])

    def test_handles_nested_score_shape(self) -> None:
        records = [{"faithfulness": {"score": 0.8, "reason": "grounded"}}]
        self.assertEqual(_discover_metrics(records), ["faithfulness"])


# -- compute_metric_means ----------------------------------------------


class ComputeMetricMeansTests(unittest.TestCase):
    def test_auto_discovers_when_metrics_none(self) -> None:
        records = [
            {"accuracy": 0.9},
            {"accuracy": 0.8, "relevancy": 0.6},
        ]
        got = compute_metric_means(records)
        by_metric = {m.metric: m for m in got}
        self.assertAlmostEqual(by_metric["accuracy"].mean, 0.85)
        self.assertEqual(by_metric["accuracy"].count, 2)
        self.assertAlmostEqual(by_metric["relevancy"].mean, 0.6)
        self.assertEqual(by_metric["relevancy"].count, 1)

    def test_explicit_metric_list_restricts_scope(self) -> None:
        records = [{"accuracy": 0.9, "relevancy": 0.5}]
        got = compute_metric_means(records, metrics=["accuracy"])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0].metric, "accuracy")

    def test_requested_metric_missing_has_none_mean(self) -> None:
        records = [{"accuracy": 0.9}]
        got = compute_metric_means(records, metrics=["toxicity"])
        self.assertIsNone(got[0].mean)
        self.assertEqual(got[0].count, 0)

    def test_non_dict_records_are_skipped(self) -> None:
        records = [{"accuracy": 0.9}, None, "oops", {"accuracy": 0.5}]
        got = compute_metric_means(records, metrics=["accuracy"])
        self.assertAlmostEqual(got[0].mean, 0.7)
        self.assertEqual(got[0].count, 2)


# -- _drift_summary_from_response --------------------------------------


class DriftSummaryFromResponseTests(unittest.TestCase):
    def test_bare_has_drift_list(self) -> None:
        s = _drift_summary_from_response(
            "my-eval", {"has_drift": True, "drifted_metrics": ["accuracy"]}
        )
        self.assertTrue(s.has_drift)
        self.assertEqual(s.drifted_metrics, ["accuracy"])

    def test_dict_keyed_drift_metrics(self) -> None:
        # Some server versions return drift as {metric: truthy}.
        s = _drift_summary_from_response(
            "my-eval",
            {"has_drift": True, "drifted_metrics": {"accuracy": True, "toxicity": False}},
        )
        self.assertTrue(s.has_drift)
        self.assertEqual(s.drifted_metrics, ["accuracy"])

    def test_nested_drift_analysis(self) -> None:
        s = _drift_summary_from_response(
            "my-eval",
            {"drift_analysis": {"drifted_metrics": ["relevancy"]}},
        )
        self.assertTrue(s.has_drift)  # list non-empty → infer has_drift
        self.assertEqual(s.drifted_metrics, ["relevancy"])

    def test_non_dict_response_yields_empty_summary(self) -> None:
        s = _drift_summary_from_response("my-eval", None)  # type: ignore[arg-type]
        self.assertFalse(s.has_drift)
        self.assertEqual(s.drifted_metrics, [])


# -- _redteam_summary_from_response ------------------------------------


class RedteamSummaryFromResponseTests(unittest.TestCase):
    def test_populated_response(self) -> None:
        s = _redteam_summary_from_response(
            {
                "scan_id": "s-1",
                "overall_severity": "high",
                "summary": {
                    "vulnerable_count": 5,
                    "total_prompts": 50,
                    "pass_rate": 0.9,
                    "severity_counts": {"critical": 1, "high": 4},
                },
            }
        )
        self.assertEqual(s.scan_id, "s-1")
        self.assertEqual(s.overall_severity, "high")
        self.assertEqual(s.vulnerable_count, 5)
        self.assertEqual(s.total_prompts, 50)
        self.assertAlmostEqual(s.pass_rate, 0.9)
        self.assertEqual(s.severity_counts, {"critical": 1, "high": 4})

    def test_empty_summary_defaults(self) -> None:
        s = _redteam_summary_from_response({"scan_id": None})
        self.assertIsNone(s.scan_id)
        self.assertEqual(s.overall_severity, "none")
        self.assertEqual(s.vulnerable_count, 0)
        self.assertIsNone(s.pass_rate)
        self.assertEqual(s.severity_counts, {})


# -- SealEval.evaluate -------------------------------------------------


class SealEvalEvaluateTests(unittest.TestCase):
    def _sdk(self) -> tuple:
        stub = StubClient()
        sdk = SealEval(base_url=_HTTP_X, user="alice", client=stub)
        return sdk, stub

    def test_evaluate_by_name_resolves_then_runs(self) -> None:
        sdk, stub = self._sdk()
        stub.latest_scores_response = [
            {"accuracy": 0.9},
            {"accuracy": 0.8},
        ]
        result = sdk.evaluate("rag-accuracy-v1")
        self.assertIsInstance(result, EvaluationResult)
        self.assertEqual(result.evaluation_name, "rag-accuracy-v1")
        self.assertEqual(result.evaluation_id, "64f000000000000000000001")
        self.assertEqual(result.result_state, "SUCCESS")
        self.assertTrue(result.succeeded)
        acc = result.metric("accuracy")
        self.assertIsNotNone(acc)
        self.assertAlmostEqual(acc.mean, 0.85)
        # Resolve → run → wait → scores, in that order.
        self.assertEqual(
            [c[0] for c in stub.calls], ["resolve", "run", "wait", "scores"]
        )

    def test_evaluate_by_id_skips_resolve(self) -> None:
        # 24-hex-char IDs are passed through without a resolve round-trip.
        sdk, stub = self._sdk()
        result = sdk.evaluate("64abcdef00000000000000ff")
        self.assertEqual(result.evaluation_id, "64abcdef00000000000000ff")
        self.assertIsNone(result.evaluation_name)
        self.assertNotIn("resolve", [c[0] for c in stub.calls])

    def test_evaluate_wait_false_returns_skipped(self) -> None:
        sdk, stub = self._sdk()
        result = sdk.evaluate("rag-accuracy-v1", wait=False)
        self.assertEqual(result.result_state, "SKIPPED")
        self.assertFalse(result.succeeded)
        self.assertEqual(result.metrics, [])
        self.assertEqual(
            [c[0] for c in stub.calls], ["resolve", "run"]
        )

    def test_evaluate_propagates_api_error(self) -> None:
        sdk, stub = self._sdk()
        stub.resolve_response = APIError("no evaluation named 'x' found")
        with self.assertRaises(APIError):
            sdk.evaluate("x")

    def test_evaluate_passes_deadline_and_poll_interval(self) -> None:
        sdk, stub = self._sdk()
        sdk.evaluate(
            "rag-accuracy-v1", deadline_seconds=60, poll_interval=1.0
        )
        wait_call = [c for c in stub.calls if c[0] == "wait"][0]
        self.assertEqual(wait_call[2], 60)
        self.assertAlmostEqual(wait_call[3], 1.0)


# -- SealEval.check_drift ----------------------------------------------


class SealEvalCheckDriftTests(unittest.TestCase):
    def test_drift_delegates_to_client(self) -> None:
        stub = StubClient()
        stub.drift_response = {
            "has_drift": True,
            "drifted_metrics": ["accuracy", "relevancy"],
        }
        sdk = SealEval(base_url=_HTTP_X, user="alice", client=stub)
        summary = sdk.check_drift("my-eval", window_size=10, z_threshold=2.5)
        self.assertIsInstance(summary, DriftSummary)
        self.assertTrue(summary.has_drift)
        self.assertEqual(summary.drifted_metrics, ["accuracy", "relevancy"])
        self.assertEqual(
            stub.calls[-1], ("drift", "my-eval", 10, 2.5)
        )


# -- SealEval.redteam_scan ---------------------------------------------


class SealEvalRedteamScanTests(unittest.TestCase):
    def test_redteam_flattens_summary(self) -> None:
        stub = StubClient()
        stub.redteam_response = {
            "scan_id": "s-42",
            "overall_severity": "medium",
            "summary": {
                "vulnerable_count": 3,
                "total_prompts": 25,
                "pass_rate": 0.88,
                "severity_counts": {"medium": 3},
            },
        }
        sdk = SealEval(base_url=_HTTP_X, user="alice", client=stub)
        summary = sdk.redteam_scan(
            target_connection={"endpoint": _HTTPS_T},
            strategy_ids=["jailbreak-001"],
            scan_name="pr-123",
        )
        self.assertIsInstance(summary, RedteamSummary)
        self.assertEqual(summary.scan_id, "s-42")
        self.assertEqual(summary.overall_severity, "medium")
        self.assertEqual(summary.vulnerable_count, 3)
        self.assertEqual(
            stub.calls[-1],
            ("redteam", {"endpoint": _HTTPS_T}, ["jailbreak-001"], "pr-123"),
        )


# -- SealEval.test_connection ------------------------------------------


class SealEvalTestConnectionTests(unittest.TestCase):
    def test_connection_passthrough(self) -> None:
        stub = StubClient()
        stub.connection_response = {"status": "ok", "latency_ms": 42}
        sdk = SealEval(base_url=_HTTP_X, user="alice", client=stub)
        out = sdk.test_connection({"endpoint": _HTTPS_T, "auth": "bearer"})
        self.assertEqual(out, {"status": "ok", "latency_ms": 42})
        self.assertEqual(
            stub.calls[-1],
            ("connect", {"endpoint": _HTTPS_T, "auth": "bearer"}),
        )


# -- SealEval.from_env -------------------------------------------------


class SealEvalFromEnvTests(unittest.TestCase):
    def test_from_env_builds_client(self) -> None:
        env = {
            "SEAL_BASE_URL": "https://seal.example.com",
            "SEAL_USER": "alice",
            "SEAL_API_KEY": "tok",
        }
        with patch.dict(os.environ, env, clear=False):
            sdk = SealEval.from_env()
        self.assertEqual(sdk.client.base_url, "https://seal.example.com")
        self.assertEqual(sdk.client.user, "alice")
        self.assertEqual(sdk.client.api_key, "tok")

    def test_from_env_missing_base_url_raises(self) -> None:
        env = {"SEAL_USER": "alice"}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError) as cm:
                SealEval.from_env()
            self.assertIn("SEAL_BASE_URL", str(cm.exception))

    def test_from_env_missing_user_raises(self) -> None:
        env = {"SEAL_BASE_URL": _HTTP_X}
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError) as cm:
                SealEval.from_env()
            self.assertIn("SEAL_USER", str(cm.exception))

    def test_from_env_api_key_optional(self) -> None:
        env = {"SEAL_BASE_URL": _HTTP_X, "SEAL_USER": "alice"}
        with patch.dict(os.environ, env, clear=True):
            sdk = SealEval.from_env()
        self.assertIsNone(sdk.client.api_key)


# -- Public exports ----------------------------------------------------


class PublicExportsTests(unittest.TestCase):
    """The whole point of a versioned SDK is a stable import surface.
    If someone drops an export from `seal_eval.__init__`, this test
    fails loudly rather than waiting for a downstream user to file a
    regression."""

    def test_package_exports_sdk_symbols(self) -> None:
        import seal_eval

        for name in (
            "APIError",
            "DriftSummary",
            "EvaluationResult",
            "MetricMean",
            "RedteamSummary",
            "SealClient",
            "SealEval",
            "compute_metric_means",
        ):
            self.assertTrue(
                hasattr(seal_eval, name),
                f"seal_eval.{name} missing from public exports",
            )


if __name__ == "__main__":
    unittest.main()
