"""Unit tests for the pure-function gate layer. No network, no config — just
feed `records` in and assert the verdict.

The only thing that makes these tests interesting (vs just testing the
obvious threshold math) is covering the two score shapes SEAL emits
(`{score: float}` wrapped and raw floats) and the "metric not measured"
case — both of which come up in real evaluations and would silently corrupt
CI gates if we got them wrong."""
from __future__ import annotations

import unittest

from seal_eval.config import ThresholdRule
from seal_eval.gates import (
    MetricResult,
    compute_metric_means,
    evaluate_gates,
)


class ComputeMetricMeansTests(unittest.TestCase):
    def test_wrapped_score_dict(self) -> None:
        records = [
            {"answer_relevancy": {"score": 0.9, "reason": "ok"}},
            {"answer_relevancy": {"score": 0.7, "reason": "meh"}},
        ]
        out = compute_metric_means(records, ["answer_relevancy"])
        self.assertAlmostEqual(out["answer_relevancy"].mean, 0.8, places=4)
        self.assertEqual(out["answer_relevancy"].count, 2)

    def test_raw_float_score(self) -> None:
        records = [
            {"answer_semantic_similarity": 0.6},
            {"answer_semantic_similarity": 0.8},
        ]
        out = compute_metric_means(records, ["answer_semantic_similarity"])
        self.assertAlmostEqual(out["answer_semantic_similarity"].mean, 0.7)
        self.assertEqual(out["answer_semantic_similarity"].count, 2)

    def test_missing_metric_means_none_not_zero(self) -> None:
        # If we returned 0.0 by default, a `min: 0.5` gate would spuriously
        # fail for a brand-new metric the user forgot to configure.
        records = [{"answer_relevancy": {"score": 0.9}}]
        out = compute_metric_means(records, ["toxicity"])
        self.assertIsNone(out["toxicity"].mean)
        self.assertEqual(out["toxicity"].count, 0)

    def test_mixed_shapes_across_records(self) -> None:
        records = [
            {"hallucination": {"score": 0.1}},
            {"hallucination": 0.3},
            {"hallucination": None},            # ignored
            {"hallucination": "not a number"},  # ignored
        ]
        out = compute_metric_means(records, ["hallucination"])
        self.assertAlmostEqual(out["hallucination"].mean, 0.2)
        self.assertEqual(out["hallucination"].count, 2)

    def test_non_dict_records_are_skipped(self) -> None:
        # `result` arrays sometimes contain None or stray strings from half-
        # completed runs; the gate layer must tolerate them.
        records = ["not a dict", None, {"answer_relevancy": {"score": 0.5}}]
        out = compute_metric_means(records, ["answer_relevancy"])
        self.assertAlmostEqual(out["answer_relevancy"].mean, 0.5)


class EvaluateGatesTests(unittest.TestCase):
    def _current(self, **metrics: float) -> dict:
        return {
            m: MetricResult(metric=m, mean=v, count=10)
            for m, v in metrics.items()
        }

    def test_all_pass_min_gate(self) -> None:
        rules = {"accuracy": ThresholdRule(metric="accuracy", min=0.7)}
        current = self._current(accuracy=0.85)
        report = evaluate_gates(rules, current)
        self.assertTrue(report.passed)
        self.assertEqual(report.failed_metrics, [])

    def test_fail_min_gate(self) -> None:
        rules = {"accuracy": ThresholdRule(metric="accuracy", min=0.9)}
        current = self._current(accuracy=0.85)
        report = evaluate_gates(rules, current)
        self.assertFalse(report.passed)
        self.assertEqual(report.failed_metrics, ["accuracy"])
        self.assertIn("below min threshold", report.verdicts[0].reason)

    def test_max_gate_for_badness_metric(self) -> None:
        # hallucination / toxicity are "lower is better"
        rules = {"hallucination": ThresholdRule(metric="hallucination", max=0.2)}
        report = evaluate_gates(rules, self._current(hallucination=0.3))
        self.assertFalse(report.passed)
        self.assertIn("above max threshold", report.verdicts[0].reason)

    def test_regression_gate_fails_when_baseline_drops(self) -> None:
        rules = {
            "accuracy": ThresholdRule(
                metric="accuracy", min=0.5, max_regression=0.05
            )
        }
        current = self._current(accuracy=0.80)
        baseline = self._current(accuracy=0.90)
        report = evaluate_gates(rules, current, baseline=baseline)
        self.assertFalse(report.passed)
        self.assertIn("regressed", report.verdicts[0].reason)

    def test_regression_gate_passes_when_baseline_close(self) -> None:
        # 0.02 drop is within the 0.05 tolerance — must pass.
        rules = {
            "accuracy": ThresholdRule(
                metric="accuracy", min=0.5, max_regression=0.05
            )
        }
        current = self._current(accuracy=0.88)
        baseline = self._current(accuracy=0.90)
        report = evaluate_gates(rules, current, baseline=baseline)
        self.assertTrue(report.passed)

    def test_regression_skipped_when_no_baseline(self) -> None:
        # Brand-new evaluation: no baseline available. Must not fail the gate.
        rules = {
            "accuracy": ThresholdRule(
                metric="accuracy", min=0.5, max_regression=0.05
            )
        }
        current = self._current(accuracy=0.80)
        report = evaluate_gates(rules, current, baseline=None)
        self.assertTrue(report.passed)

    def test_misspelled_metric_fails_loudly(self) -> None:
        # If the metric isn't in the evaluation results, fail explicitly so a
        # typo in config doesn't silently pass CI forever.
        rules = {"accurecy": ThresholdRule(metric="accurecy", min=0.7)}
        current = {"accuracy": MetricResult(metric="accuracy", mean=0.9, count=10)}
        report = evaluate_gates(rules, current)
        self.assertFalse(report.passed)
        self.assertIn("not found", report.verdicts[0].reason)

    def test_fail_fast_stops_after_first_failure(self) -> None:
        rules = {
            "a": ThresholdRule(metric="a", min=0.9),   # fails
            "b": ThresholdRule(metric="b", min=0.1),   # would pass
        }
        current = self._current(a=0.5, b=0.5)
        report = evaluate_gates(rules, current, fail_fast=True)
        self.assertFalse(report.passed)
        # Only the first rule was evaluated.
        self.assertEqual(len(report.verdicts), 1)
        self.assertEqual(report.verdicts[0].metric, "a")

    def test_multiple_rules_mixed_pass_fail(self) -> None:
        rules = {
            "accuracy": ThresholdRule(metric="accuracy", min=0.7),
            "hallucination": ThresholdRule(metric="hallucination", max=0.1),
            "toxicity": ThresholdRule(metric="toxicity", max=0.05),
        }
        current = self._current(accuracy=0.85, hallucination=0.15, toxicity=0.02)
        report = evaluate_gates(rules, current)
        self.assertFalse(report.passed)
        self.assertEqual(report.failed_metrics, ["hallucination"])


if __name__ == "__main__":
    unittest.main()
