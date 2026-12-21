"""Pass/fail gate evaluation — pure functions over score dicts.

A SEAL evaluation result is a list of per-record dicts where each metric is
either `{"score": float, ...}` or the raw float. This module normalises both
shapes into per-metric means and then compares them against `ThresholdRule`s
from the config. Keeping the gate logic pure (no I/O, no network) makes it
trivially unit-testable and keeps the CI exit code provably deterministic —
the CLI just prints the already-decided verdict.

Regression checks require a previous-run snapshot. The CLI supplies that by
loading the second-latest result batch if available; if the first baseline
doesn't exist (brand-new evaluation), regression checks are *skipped* rather
than failed, because the alternative would block every first-run PR.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .config import ThresholdRule


@dataclass
class MetricResult:
    metric: str
    mean: Optional[float]
    count: int  # number of records that had a numeric score for this metric


@dataclass
class GateVerdict:
    metric: str
    passed: bool
    reason: str  # human-readable explanation
    mean: Optional[float] = None
    baseline: Optional[float] = None


@dataclass
class GateReport:
    verdicts: List[GateVerdict] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(v.passed for v in self.verdicts)

    @property
    def failed_metrics(self) -> List[str]:
        return [v.metric for v in self.verdicts if not v.passed]


def _extract_numeric(value: Any) -> Optional[float]:
    """Pull a numeric score out of either `{score: float}` or a raw number.
    Handles the two result shapes SEAL emits (newer deepeval wraps scores,
    older accuracy_semantic_similarity emits a bare float)."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, dict):
        inner = value.get("score")
        if isinstance(inner, (int, float)) and not isinstance(inner, bool):
            return float(inner)
    return None


def compute_metric_means(
    records: Iterable[Dict[str, Any]],
    metrics: Iterable[str],
) -> Dict[str, MetricResult]:
    """Aggregate per-metric mean score across `records`.

    Records without a numeric value for a given metric are skipped for that
    metric (they may legitimately be missing — e.g. toxicity isn't scored on
    accuracy questions). A metric with zero valid records gets a None mean
    so the gate logic can distinguish "threshold failed" from "not measured"."""
    totals: Dict[str, float] = {m: 0.0 for m in metrics}
    counts: Dict[str, int] = {m: 0 for m in metrics}
    for rec in records:
        if not isinstance(rec, dict):
            continue
        for metric in totals:
            val = _extract_numeric(rec.get(metric))
            if val is None:
                continue
            totals[metric] += val
            counts[metric] += 1
    return {
        m: MetricResult(
            metric=m,
            mean=(totals[m] / counts[m]) if counts[m] else None,
            count=counts[m],
        )
        for m in totals
    }


def _check_rule(
    rule: ThresholdRule,
    current: MetricResult,
    baseline_mean: Optional[float],
) -> GateVerdict:
    # Metric wasn't measured at all — surface explicitly rather than silently
    # passing, so a misspelled metric name in config shows up loudly.
    if current.mean is None:
        return GateVerdict(
            metric=rule.metric,
            passed=False,
            reason=(
                f"metric '{rule.metric}' not found in evaluation results "
                f"(check spelling; METRIC_KEYS are listed in ADR-004/ADR-019)"
            ),
            mean=None,
            baseline=baseline_mean,
        )

    if rule.min is not None and current.mean < rule.min:
        return GateVerdict(
            metric=rule.metric,
            passed=False,
            reason=(
                f"mean {current.mean:.4f} below min threshold {rule.min:.4f}"
            ),
            mean=current.mean,
            baseline=baseline_mean,
        )

    if rule.max is not None and current.mean > rule.max:
        return GateVerdict(
            metric=rule.metric,
            passed=False,
            reason=(
                f"mean {current.mean:.4f} above max threshold {rule.max:.4f}"
            ),
            mean=current.mean,
            baseline=baseline_mean,
        )

    if rule.max_regression is not None and baseline_mean is not None:
        drop = baseline_mean - current.mean
        if drop > rule.max_regression:
            return GateVerdict(
                metric=rule.metric,
                passed=False,
                reason=(
                    f"regressed by {drop:.4f} from baseline {baseline_mean:.4f} "
                    f"(max allowed drop: {rule.max_regression:.4f})"
                ),
                mean=current.mean,
                baseline=baseline_mean,
            )

    return GateVerdict(
        metric=rule.metric,
        passed=True,
        reason=(
            f"mean {current.mean:.4f}"
            + (f" (baseline {baseline_mean:.4f})" if baseline_mean is not None else "")
        ),
        mean=current.mean,
        baseline=baseline_mean,
    )


def evaluate_gates(
    rules: Dict[str, ThresholdRule],
    current: Dict[str, MetricResult],
    baseline: Optional[Dict[str, MetricResult]] = None,
    fail_fast: bool = False,
) -> GateReport:
    """Run every rule, returning a full report. When `fail_fast` is True the
    report stops at the first failure — but the exit code is unchanged either
    way; fail_fast is purely a reporting / log-noise knob."""
    report = GateReport()
    for metric, rule in rules.items():
        cur = current.get(metric, MetricResult(metric=metric, mean=None, count=0))
        base_mean = None
        if baseline and metric in baseline:
            base_mean = baseline[metric].mean
        verdict = _check_rule(rule, cur, base_mean)
        report.verdicts.append(verdict)
        if fail_fast and not verdict.passed:
            break
    return report
