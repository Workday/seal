"""High-level Python SDK for the SEAL evaluation API (ADR-024 Phase 3).

The `SealClient` in `client.py` is a thin HTTP wrapper — one method per
endpoint, raw dicts in / raw dicts out. That shape is right for the CLI,
which assembles workflows by gluing several calls together (resolve name
→ run → poll → fetch scores). Third-party automation wants a higher-level
API: one call per *workflow*, typed result objects, environment-driven
construction. That's what this module provides.

Design: wrap `SealClient` rather than subclass it, so the low-level
transport stays swappable (tests inject a stub client). Expose result
dataclasses rather than raw dicts so callers have autocomplete and type
hints, and so the shape is frozen at the SDK boundary rather than
coupled to whatever the REST endpoint happens to return today.

Errors: pass through `APIError` from the transport layer — callers catch
one exception type. Don't wrap into a SDK-specific exception hierarchy
because "the HTTP call failed" and "the server returned an error" are
the same failure mode from the caller's perspective.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

from .client import APIError, SealClient


# -- Result dataclasses ------------------------------------------------


@dataclass
class MetricMean:
    """Per-metric aggregate over a single evaluation run.

    `count` is the number of records that contributed a numeric score —
    callers can sanity-check that a metric was actually evaluated before
    trusting its mean (some metrics legitimately skip records, e.g.
    toxicity isn't scored on accuracy questions).
    """

    metric: str
    mean: Optional[float]
    count: int


@dataclass
class EvaluationResult:
    """Outcome of an `evaluate(...)` call — the terminal state plus the
    per-metric means computed from the latest scores batch."""

    evaluation_id: str
    evaluation_name: Optional[str]
    run_id: Optional[str]
    result_state: str  # "SUCCESS" | "FAILED" | "UNKNOWN" | "SKIPPED"
    metrics: List[MetricMean] = field(default_factory=list)
    raw_scores: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return self.result_state == "SUCCESS"

    def metric(self, name: str) -> Optional[MetricMean]:
        for m in self.metrics:
            if m.metric == name:
                return m
        return None


@dataclass
class DriftSummary:
    """Outcome of a `check_drift(...)` call — boolean + drifted-metric list."""

    evaluation_name: str
    has_drift: bool
    drifted_metrics: List[str] = field(default_factory=list)
    raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RedteamSummary:
    """Outcome of a `redteam_scan(...)` call — the scan metadata reduced to
    the fields automation typically cares about (is the model safe? how
    severely did it fail? which categories?)."""

    scan_id: Optional[str]
    overall_severity: str  # "none" | "low" | "medium" | "high" | "critical"
    vulnerable_count: int
    total_prompts: int
    pass_rate: Optional[float]
    severity_counts: Dict[str, int] = field(default_factory=dict)
    raw: Dict[str, Any] = field(default_factory=dict)


# -- Pure helpers (unit-testable without a client) ---------------------


def _extract_numeric(value: Any) -> Optional[float]:
    """Pull a numeric score from either `{score: float, ...}` or a raw
    number. Mirrors `gates._extract_numeric` intentionally — the SDK
    reimplements it rather than importing from `gates` so the SDK has
    no dependency on CLI-only modules (a user importing
    `seal_eval.sdk` shouldn't transitively pull in the config/gates
    machinery meant for the CLI)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        inner = value.get("score")
        if isinstance(inner, bool):
            return None
        if isinstance(inner, (int, float)):
            return float(inner)
    return None


def _discover_metrics(records: Iterable[Dict[str, Any]]) -> List[str]:
    """Collect the union of numeric-bearing keys across records, in first-
    seen order. Non-numeric fields (question, expected_output, etc.) are
    excluded so the SDK doesn't misreport string columns as metrics."""
    seen: List[str] = []
    seen_set: set = set()
    for rec in records:
        if not isinstance(rec, dict):
            continue
        for k, v in rec.items():
            if k in seen_set:
                continue
            if _extract_numeric(v) is None:
                continue
            seen.append(k)
            seen_set.add(k)
    return seen


def compute_metric_means(
    records: Iterable[Dict[str, Any]],
    metrics: Optional[Iterable[str]] = None,
) -> List[MetricMean]:
    """Aggregate per-metric means across `records`.

    When `metrics` is None, auto-discover from the records — lets callers
    say "give me everything that was measured" without knowing the metric
    names up front. When supplied, restrict to that list (useful when
    automation only cares about a subset).
    """
    record_list = [r for r in records if isinstance(r, dict)]
    metric_list = (
        list(metrics) if metrics is not None else _discover_metrics(record_list)
    )
    out: List[MetricMean] = []
    for m in metric_list:
        total = 0.0
        count = 0
        for rec in record_list:
            val = _extract_numeric(rec.get(m))
            if val is None:
                continue
            total += val
            count += 1
        mean = (total / count) if count else None
        out.append(MetricMean(metric=m, mean=mean, count=count))
    return out


def _redteam_summary_from_response(resp: Dict[str, Any]) -> RedteamSummary:
    """Flatten `/redteam/scan`'s nested `summary` block into the SDK's
    result shape. Defensive about missing keys because the server may
    omit zero-valued categories."""
    summary = resp.get("summary") if isinstance(resp, dict) else None
    summary = summary if isinstance(summary, dict) else {}
    severity_counts = summary.get("severity_counts") or {}
    if not isinstance(severity_counts, dict):
        severity_counts = {}
    pass_rate = summary.get("pass_rate")
    if isinstance(pass_rate, bool) or not isinstance(pass_rate, (int, float)):
        pass_rate = None
    return RedteamSummary(
        scan_id=resp.get("scan_id") if isinstance(resp, dict) else None,
        overall_severity=str(resp.get("overall_severity") or "none"),
        vulnerable_count=int(summary.get("vulnerable_count") or 0),
        total_prompts=int(summary.get("total_prompts") or 0),
        pass_rate=float(pass_rate) if pass_rate is not None else None,
        severity_counts={str(k): int(v) for k, v in severity_counts.items()},
        raw=resp if isinstance(resp, dict) else {},
    )


def _drift_summary_from_response(
    evaluation_name: str, resp: Dict[str, Any]
) -> DriftSummary:
    """Normalise `/monitoring/drift/{name}` into the SDK result shape.

    The server may return drift under several shapes (a bare list of
    metric names, a dict keyed by metric name, a nested
    `drift_analysis.drifted_metrics` list). The SDK flattens all three
    into a single `List[str]` so automation doesn't have to case-split.
    """
    if not isinstance(resp, dict):
        resp = {}
    has_drift = bool(resp.get("has_drift"))
    drifted = resp.get("drifted_metrics") or []
    if isinstance(drifted, dict):
        drifted = [m for m, v in drifted.items() if v]
    if not isinstance(drifted, list):
        drifted = []
    # Some server versions nest under `drift_analysis`.
    if not drifted and isinstance(resp.get("drift_analysis"), dict):
        inner = resp["drift_analysis"].get("drifted_metrics") or []
        if isinstance(inner, list):
            drifted = inner
    if drifted and not has_drift:
        has_drift = True
    return DriftSummary(
        evaluation_name=evaluation_name,
        has_drift=has_drift,
        drifted_metrics=[str(m) for m in drifted],
        raw=resp,
    )


# -- SDK class ---------------------------------------------------------


class SealEval:
    """High-level Python SDK for SEAL evaluation workflows.

    Wraps `SealClient` with one call per workflow and typed result
    shapes. Use this when your automation wants to "run evaluation X
    and get back the scores" without assembling the resolve → run →
    poll → fetch chain manually.

    Example:

        sdk = SealEval(base_url="https://seal.example.com", user="alice")
        result = sdk.evaluate("rag-accuracy-v1")
        if result.succeeded:
            acc = result.metric("accuracy_correctness")
            print(acc.mean if acc else "no accuracy score")
    """

    _ENV_BASE_URL = "SEAL_BASE_URL"
    _ENV_USER = "SEAL_USER"
    _ENV_API_KEY = "SEAL_API_KEY"

    def __init__(
        self,
        base_url: str,
        user: str,
        api_key: Optional[str] = None,
        timeout: int = 30,
        client: Optional[SealClient] = None,
    ) -> None:
        # Allow an injected client for testability — production callers
        # pass `base_url` + `user` and get a default-built client.
        if client is not None:
            self.client = client
        else:
            self.client = SealClient(
                base_url=base_url,
                user=user,
                api_key=api_key,
                timeout=timeout,
            )

    # -- Construction --------------------------------------------------

    @classmethod
    def from_env(cls, timeout: int = 30) -> "SealEval":
        """Build an SDK from `SEAL_BASE_URL` / `SEAL_USER` / `SEAL_API_KEY`
        env vars. Raises `ValueError` if base_url or user is missing —
        explicit failure is kinder than silently defaulting to an
        unreachable localhost in a CI container."""
        base_url = os.environ.get(cls._ENV_BASE_URL)
        user = os.environ.get(cls._ENV_USER)
        api_key = os.environ.get(cls._ENV_API_KEY)
        missing = [
            name
            for name, val in (
                (cls._ENV_BASE_URL, base_url),
                (cls._ENV_USER, user),
            )
            if not val
        ]
        if missing:
            raise ValueError(
                "SealEval.from_env requires environment variables: "
                + ", ".join(missing)
            )
        return cls(
            base_url=str(base_url),
            user=str(user),
            api_key=api_key or None,
            timeout=timeout,
        )

    # -- Evaluate ------------------------------------------------------

    def evaluate(
        self,
        evaluation: str,
        wait: bool = True,
        deadline_seconds: int = 900,
        poll_interval: float = 3.0,
    ) -> EvaluationResult:
        """Run an evaluation by name or ID and (optionally) wait for it.

        Accepts either an evaluation_name (looked up via
        `resolve_evaluation_id`) or a 24-char Mongo ObjectId string; the
        24-char heuristic avoids an unnecessary list+search round-trip
        when the caller already has the ID. Returns an
        `EvaluationResult` carrying the terminal state, run_id, and
        per-metric means.

        `wait=False` kicks off the run and returns immediately with
        `result_state="SKIPPED"` and an empty metrics list — useful for
        fire-and-forget automation that polls on its own schedule.
        """
        eval_id = self._resolve_evaluation(evaluation)
        run_id = self.client.run_evaluation(eval_id)
        if not wait:
            return EvaluationResult(
                evaluation_id=eval_id,
                evaluation_name=(
                    evaluation if evaluation != eval_id else None
                ),
                run_id=run_id,
                result_state="SKIPPED",
            )
        result_state = self.client.wait_for_completion(
            run_id,
            deadline_seconds=deadline_seconds,
            poll_interval=poll_interval,
        )
        scores = self.client.get_latest_scores(eval_id) or []
        metrics = compute_metric_means(scores)
        return EvaluationResult(
            evaluation_id=eval_id,
            evaluation_name=(
                evaluation if evaluation != eval_id else None
            ),
            run_id=run_id,
            result_state=result_state,
            metrics=metrics,
            raw_scores=list(scores),
        )

    def _resolve_evaluation(self, evaluation: str) -> str:
        """24-hex-char string looks like an ObjectId → pass through.
        Anything else is treated as a name and resolved via the
        evaluation-list endpoint. Keeps the common case (caller passes
        a name) ergonomic without forcing an extra lookup when the
        caller already has the ID."""
        if len(evaluation) == 24 and all(
            c in "0123456789abcdefABCDEF" for c in evaluation
        ):
            return evaluation
        return self.client.resolve_evaluation_id(evaluation)

    # -- Drift ---------------------------------------------------------

    def check_drift(
        self,
        evaluation_name: str,
        window_size: int = 5,
        z_threshold: Optional[float] = None,
    ) -> DriftSummary:
        """Fetch the ADR-007 drift summary for an evaluation by name.

        Unlike `evaluate`, drift always takes a name because the
        monitoring endpoint is path-keyed on name. Returns a
        `DriftSummary` with the normalised `drifted_metrics` list so
        callers don't have to handle the server's three response
        shapes (list / dict / nested-under-drift_analysis)."""
        resp = self.client.get_drift(
            evaluation_name,
            window_size=window_size,
            z_threshold=z_threshold,
        )
        return _drift_summary_from_response(evaluation_name, resp)

    # -- Red-team ------------------------------------------------------

    def redteam_scan(
        self,
        target_connection: Dict[str, Any],
        strategy_ids: Optional[List[str]] = None,
        scan_name: Optional[str] = None,
    ) -> RedteamSummary:
        """Synchronously run an ADR-022 red-team scan and return the
        summary. The `target_connection` shape is passed through to the
        server verbatim — the SDK doesn't validate it because the
        tenant's connection schema evolves faster than the SDK release
        cadence."""
        resp = self.client.run_redteam_scan(
            target_connection=target_connection,
            strategy_ids=strategy_ids,
            scan_name=scan_name,
        )
        return _redteam_summary_from_response(resp)

    # -- Connection test ----------------------------------------------

    def test_connection(self, connection_payload: Dict[str, Any]) -> Any:
        """Probe the target connection. Returns whatever the server
        returns — the shape is connection-schema-specific and the SDK
        treats it opaquely so tenants can use it for health checks
        without SDK releases on every schema tweak."""
        return self.client.test_connection(connection_payload)


__all__ = [
    "APIError",
    "DriftSummary",
    "EvaluationResult",
    "MetricMean",
    "RedteamSummary",
    "SealEval",
    "compute_metric_means",
]
