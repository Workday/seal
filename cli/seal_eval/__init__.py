"""seal-eval — CI-friendly CLI and Python SDK for SEAL evaluation suites.

ADR-024 Phase 1: `seal-eval` CLI for CI/CD gates.
ADR-024 Phase 3: Python SDK (`seal_eval.SealEval`) for third-party automation.
"""

__version__ = "0.2.0"

from .client import APIError, SealClient
from .sdk import (
    DriftSummary,
    EvaluationResult,
    MetricMean,
    RedteamSummary,
    SealEval,
    compute_metric_means,
)

__all__ = [
    "__version__",
    "APIError",
    "DriftSummary",
    "EvaluationResult",
    "MetricMean",
    "RedteamSummary",
    "SealClient",
    "SealEval",
    "compute_metric_means",
]
