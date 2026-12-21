"""Prompt optimization service (ADR-027 Phase 1 + Phase 2 start).

Provides a versioned optimize-agent-definition pipeline with a
deterministic default optimizer so the UX can be exercised without
pulling PromptNexus' TextGrad into SEAL's runtime.  The optimizer is
injectable via the service constructor, so Phase 2 can swap in a
TextGrad or DSPy implementation without touching storage, REST, or UI.

Phase 1 scope
-------------
- `OptimizationCriterion` data shape capturing a violation category,
  description, and severity
- `default_prompt_optimizer(system_prompt, criteria)` — appends a
  numbered "Address the following" block to the system prompt keyed off
  the supplied criteria.  Pure function, deterministic, O(n) in the
  number of criteria.
- `compute_diff(before, after)` — line-level diff returning a list of
  {type, text} segments so the UI can render a before/after comparison
  without a diff-lib dependency.
- `PromptOptimizationService.optimize_agent_definition(...)` — loads the
  current agent definition, snapshots the pre-optimization state into an
  embedded `optimization_history` array, writes the new system prompt,
  bumps the `version` counter, returns the diff + metrics.

Phase 2 start — few-shot bootstrapping
--------------------------------------
- `FewShotBootstrapper` protocol — `(candidates, max_shots, min_score,
  diversity_threshold) -> {selected_examples, strategy, skipped_*}`
- `default_few_shot_bootstrapper` — deterministic greedy-diversity
  picker: filters by `min_score`, sorts by score descending, and picks
  exemplars one at a time, rejecting any candidate whose question has
  Jaccard similarity above `diversity_threshold` with any already-picked
  exemplar.  This is DSPy BootstrapFewShot's key heuristic — high-scoring
  but diverse — without requiring DSPy as a runtime dep.
- `PromptOptimizationService.bootstrap_few_shot_examples(...)` — runs
  the bootstrapper, persists the selection as a `few_shot_examples`
  array on the definition doc, bumps the version, and returns an
  MLflow-compatible `run_metadata` envelope so the future DSPy/MLflow
  adapter can forward the payload verbatim.

Future phases can either a) replace the default optimizer/bootstrapper
with TextGrad/DSPy via the constructor args, or b) split
`optimization_history` off into its own collection once history
queries become a read-pattern.  The current shape is a straightforward
embed-then-split migration.
"""
from __future__ import annotations

import difflib
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime
from core.time_utils import utc_now
from typing import Any, Callable, Dict, Iterable, List, Optional

from bson import ObjectId

from core import config
from core.mongo_db import MongoDB


AGENT_DEFINITIONS_COLLECTION = "agent_definitions"

VALID_SEVERITIES = {"low", "medium", "high", "critical"}

# Few-shot bootstrapper tunables — exposed as module constants so the
# REST layer and tests can reference the same defaults.
MAX_FEW_SHOT_EXAMPLES = 3
FEW_SHOT_MIN_SCORE = 0.7
FEW_SHOT_DIVERSITY_THRESHOLD = 0.7


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------


@dataclass
class OptimizationCriterion:
    """A single violation / feedback item that the optimizer should
    address.

    - `category`: short tag (e.g. "pricing_disclosure", "tone")
    - `description`: one-sentence explanation of the violation
    - `severity`: one of VALID_SEVERITIES.  Surfaced to the optimizer so
      higher-severity items can be prioritised; the default optimizer
      uses it to sort addressed clauses.
    """

    category: str
    description: str
    severity: str = "medium"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def validate_criteria(raw: List[Dict[str, Any]]) -> List[OptimizationCriterion]:
    """Normalise an incoming criteria list from the REST body.

    Rejects empty lists, missing category/description, and unknown
    severity values.  Returns a list of OptimizationCriterion instances.
    """
    if not isinstance(raw, list) or not raw:
        raise ValueError("at least one optimization criterion is required")
    out: List[OptimizationCriterion] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ValueError(f"criterion {i} is not an object")
        category = (item.get("category") or "").strip()
        description = (item.get("description") or "").strip()
        severity = (item.get("severity") or "medium").strip().lower()
        if not category:
            raise ValueError(f"criterion {i} is missing 'category'")
        if not description:
            raise ValueError(f"criterion {i} is missing 'description'")
        if severity not in VALID_SEVERITIES:
            raise ValueError(
                f"criterion {i} has invalid severity '{severity}'"
            )
        out.append(OptimizationCriterion(
            category=category,
            description=description,
            severity=severity,
        ))
    return out


# ---------------------------------------------------------------------------
# Diffing
# ---------------------------------------------------------------------------


def compute_diff(before: str, after: str) -> List[Dict[str, str]]:
    """Return a line-level diff as a list of {type, text} segments.

    `type` is one of: "unchanged", "added", "removed".  Adjacent
    same-type lines are coalesced so the UI doesn't have to re-group
    them.  No external diff-lib dependency — stdlib `difflib` suffices.
    """
    before_lines = before.splitlines()
    after_lines = after.splitlines()
    matcher = difflib.SequenceMatcher(a=before_lines, b=after_lines)
    segments: List[Dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            segments.append({
                "type": "unchanged",
                "text": "\n".join(before_lines[i1:i2]),
            })
        elif tag == "replace":
            segments.append({
                "type": "removed",
                "text": "\n".join(before_lines[i1:i2]),
            })
            segments.append({
                "type": "added",
                "text": "\n".join(after_lines[j1:j2]),
            })
        elif tag == "delete":
            segments.append({
                "type": "removed",
                "text": "\n".join(before_lines[i1:i2]),
            })
        elif tag == "insert":
            segments.append({
                "type": "added",
                "text": "\n".join(after_lines[j1:j2]),
            })
    # Strip empty-text segments that sneak in from adjacent newlines.
    return [s for s in segments if s["text"]]


# ---------------------------------------------------------------------------
# Optimizer
# ---------------------------------------------------------------------------


# `optimizer(system_prompt, criteria) -> {"optimized_prompt": str, ...}`
Optimizer = Callable[[str, List[OptimizationCriterion]], Dict[str, Any]]


# Severity ordering used by the default optimizer to sort clauses.
_SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def default_prompt_optimizer(
    system_prompt: str,
    criteria: List[OptimizationCriterion],
) -> Dict[str, Any]:
    """Deterministic prompt refiner — appends an "Address the following"
    block to the system prompt enumerating each criterion.

    The block is idempotent: re-running with the same criteria won't
    duplicate it (the header is pattern-matched and the old block
    stripped before re-append).  This lets the UI show a fresh diff on
    every run without the prompt ballooning.

    Returns:
        optimized_prompt: the new system prompt
        addressed_violations: list of category strings (for metrics)
        strategy: "append_constraints" — distinguishes this from a
            future TextGrad-style rewrite
    """
    base = _strip_prior_block(system_prompt or "").rstrip()
    sorted_crits = sorted(
        criteria,
        key=lambda c: (_SEVERITY_RANK.get(c.severity, 99), c.category),
    )
    addressed = [c.category for c in sorted_crits]
    if not sorted_crits:
        return {
            "optimized_prompt": base,
            "addressed_violations": [],
            "strategy": "append_constraints",
        }
    lines = [
        base,
        "",
        _BLOCK_HEADER,
    ]
    for i, c in enumerate(sorted_crits, start=1):
        lines.append(
            f"{i}. [{c.severity}] {c.category}: {c.description}"
        )
    optimized = "\n".join(lines).rstrip() + "\n"
    return {
        "optimized_prompt": optimized,
        "addressed_violations": addressed,
        "strategy": "append_constraints",
    }


_BLOCK_HEADER = (
    "Address the following violations uncovered during evaluation:"
)


def _strip_prior_block(system_prompt: str) -> str:
    """Remove a prior default-optimizer block so we don't stack them on
    re-runs.  Looks for the header verbatim at line start — anything
    from there to EOF is treated as the old block.
    """
    idx = system_prompt.find(_BLOCK_HEADER)
    if idx == -1:
        return system_prompt
    return system_prompt[:idx]


# ---------------------------------------------------------------------------
# Few-shot bootstrapper (Phase 2 start)
# ---------------------------------------------------------------------------


# `bootstrapper(candidates, max_shots, min_score, diversity_threshold) -> dict`
FewShotBootstrapper = Callable[
    [List[Dict[str, Any]], int, float, float],
    Dict[str, Any],
]


def _tokenize_question(text: str) -> set:
    """Bag-of-words tokenizer used for Jaccard similarity between
    exemplar questions.  Lowercases, strips non-alphanumerics, drops
    empty tokens.  Kept local so we don't tug in
    `conversation_evaluation_service` just for this; the two have
    different tokenization needs (this one is structural, the other is
    semantic)."""
    if not text:
        return set()
    out: set = set()
    buf: List[str] = []
    for ch in text.lower():
        if ch.isalnum():
            buf.append(ch)
        else:
            if buf:
                out.add("".join(buf))
                buf = []
    if buf:
        out.add("".join(buf))
    return out


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _coerce_metric_score(value) -> Optional[float]:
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


def _collect_numeric_metrics(source: Dict[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not isinstance(source, dict):
        return out
    for k, v in source.items():
        score = _coerce_metric_score(v)
        if score is not None:
            out[str(k)] = score
    return out


def _filter_few_shot_candidate(
    candidate: Any, min_score: float,
) -> Optional[Dict[str, Any]]:
    if not isinstance(candidate, dict):
        return None
    q = (candidate.get("question") or "").strip()
    a = (candidate.get("answer") or "").strip()
    if not q or not a:
        return None
    try:
        score = float(candidate.get("score", 0.0))
    except (TypeError, ValueError):
        score = 0.0
    if score < min_score:
        return None
    return {**candidate, "question": q, "answer": a, "score": score}


def _greedy_select_few_shot(
    valid: List[Dict[str, Any]],
    max_shots: int,
    diversity_threshold: float,
) -> tuple:
    selected: List[Dict[str, Any]] = []
    selected_tokens: List[set] = []
    skipped_duplicate = 0
    for c in valid:
        if len(selected) >= max_shots:
            break
        tokens = _tokenize_question(c["question"])
        is_duplicate = any(
            _jaccard(tokens, prev) >= diversity_threshold
            for prev in selected_tokens
        )
        if is_duplicate:
            skipped_duplicate += 1
            continue
        selected.append(c)
        selected_tokens.append(tokens)
    return selected, skipped_duplicate


def _metric_delta_improved(name: str, delta: Optional[float]) -> Optional[bool]:
    if delta is None or delta == 0.0:
        return None if delta is None else False
    if name in _HIGHER_IS_BETTER:
        return delta > 0
    if name in _LOWER_IS_BETTER:
        return delta < 0
    return None


def _build_metric_deltas(
    metrics_a: Dict[str, float], metrics_b: Dict[str, float],
) -> Dict[str, Dict[str, Any]]:
    metric_deltas: Dict[str, Dict[str, Any]] = {}
    for name in sorted(set(metrics_a) | set(metrics_b)):
        a_val = metrics_a.get(name)
        b_val = metrics_b.get(name)
        delta = (b_val - a_val) if a_val is not None and b_val is not None else None
        metric_deltas[name] = {
            "a": a_val,
            "b": b_val,
            "delta": delta,
            "improved": _metric_delta_improved(name, delta),
        }
    return metric_deltas


def _parse_timeline_entry(entry: dict) -> Optional[Dict[str, Any]]:
    if not isinstance(entry, dict):
        return None
    raw_run_meta = entry.get("run_metadata")
    run_meta = raw_run_meta if isinstance(raw_run_meta, dict) else {}
    metrics = _metrics_from_snapshot(entry)
    source = entry.get("optimization_source") or "unknown"
    version_raw = entry.get("version")
    try:
        version_int: Optional[int] = int(version_raw) if version_raw is not None else None
    except (TypeError, ValueError):
        version_int = None
    return {
        "version": version_int,
        "parent_version": entry.get("parent_version"),
        "optimization_source": source,
        "created_at": entry.get("created_at"),
        "started_at": run_meta.get("started_at"),
        "completed_at": run_meta.get("completed_at"),
        "run_id": run_meta.get("run_id"),
        "params": dict(run_meta.get("params") or {}),
        "metrics": metrics,
        "_source": source,
    }


def _timeline_sort_key(run: Dict[str, Any]) -> tuple:
    ts = _parse_iso(run.get("created_at"))
    ts_value = ts.timestamp() if ts else float("inf")
    version = run.get("version")
    version_value = version if isinstance(version, int) else 0
    return (ts_value, version_value)


def _metric_direction(name: str) -> str:
    if name in _HIGHER_IS_BETTER:
        return "higher_is_better"
    if name in _LOWER_IS_BETTER:
        return "lower_is_better"
    return "unknown"


def _should_replace_best_metric(
    direction: str, value: float, cur: Optional[Dict[str, Any]],
) -> bool:
    if cur is None:
        return True
    prev_value = cur["value"]
    if direction == "lower_is_better":
        return value <= prev_value
    return value >= prev_value


def default_few_shot_bootstrapper(
    candidates: List[Dict[str, Any]],
    max_shots: int = MAX_FEW_SHOT_EXAMPLES,
    min_score: float = FEW_SHOT_MIN_SCORE,
    diversity_threshold: float = FEW_SHOT_DIVERSITY_THRESHOLD,
) -> Dict[str, Any]:
    """Deterministic greedy-diversity picker for few-shot exemplars.

    Reproduces DSPy BootstrapFewShot's core heuristic — "high-scoring
    examples that are also mutually diverse" — without pulling DSPy or
    an LLM into the runtime.  Pipeline:

        1. Filter: drop candidates with `score < min_score` or missing
           `question` / `answer`.
        2. Rank: sort by score descending (ties broken by question text
           for determinism).
        3. Greedy pick: walk the ranked list, accept a candidate iff its
           question's Jaccard similarity vs every already-picked
           question is strictly below `diversity_threshold`.  Stop at
           `max_shots`.

    Returns the selection plus bookkeeping so callers (and MLflow) can
    see how many candidates were discarded at each stage:

        {
            "selected_examples": [{question, answer, score, ...}, ...],
            "strategy": "greedy_diversity",
            "candidate_count": int,
            "skipped_low_score": int,
            "skipped_duplicate": int,
        }

    Idempotent on the input — this function never mutates the
    candidates list.
    """
    if not isinstance(candidates, list):
        raise ValueError("candidates must be a list")
    max_shots = max(1, int(max_shots))
    min_score = float(min_score)
    diversity_threshold = float(diversity_threshold)

    total = len(candidates)
    valid: List[Dict[str, Any]] = []
    skipped_low_score = 0
    for c in candidates:
        prepared = _filter_few_shot_candidate(c, min_score)
        if prepared is None:
            if isinstance(c, dict) and (c.get("question") or "").strip() and (c.get("answer") or "").strip():
                skipped_low_score += 1
            continue
        valid.append(prepared)

    valid.sort(key=lambda c: (-c["score"], c["question"]))
    selected, skipped_duplicate = _greedy_select_few_shot(
        valid, max_shots, diversity_threshold,
    )

    return {
        "selected_examples": selected,
        "strategy": "greedy_diversity",
        "candidate_count": total,
        "skipped_low_score": skipped_low_score,
        "skipped_duplicate": skipped_duplicate,
    }


def _mlflow_run_metadata(
    started_at: str,
    completed_at: str,
    params: Dict[str, Any],
    metrics: Dict[str, Any],
) -> Dict[str, Any]:
    """Build an MLflow-compatible `run_metadata` envelope.

    The shape matches what `mlflow.start_run` + `mlflow.log_params` +
    `mlflow.log_metrics` would persist, so the future DSPy/MLflow
    adapter can forward the payload verbatim without reshaping.  We
    generate the `run_id` locally (UUID4) rather than calling MLflow —
    Phase 2 sprint will replace this helper with the real SDK call,
    keeping the same output keys.
    """
    return {
        "run_id": uuid.uuid4().hex,
        "started_at": started_at,
        "completed_at": completed_at,
        "params": params,
        "metrics": metrics,
    }


# ---------------------------------------------------------------------------
# Phase 3 closed-loop automation — suggestion from evaluation
# ---------------------------------------------------------------------------


# Defaults for the suggestion pure function.  Exposed as module constants
# so the REST layer echoes the same values the pure function used.
SUGGESTION_PASS_THRESHOLD = 0.7
SUGGESTION_MIN_METRIC_THRESHOLD = 0.6
SUGGESTION_MAX_CRITERIA = 5


SuggestionAction = str  # "optimize_prompt" | "bootstrap_few_shot" | "no_action"


@dataclass
class OptimizationSuggestion:
    """A recommended next action after an evaluation run.

    Produced by `default_suggestion_from_evaluation` and surfaced to the
    UI as "after a regression, here's what to try."  The UI's
    "Apply & Re-run" button takes the `suggested_criteria` and POSTs
    them to the existing `/agent-definitions/{id}/optimize` endpoint —
    so the suggestion engine is *additive*: it doesn't replace the
    optimization flow, it just pre-fills the criteria list that the
    tenant would otherwise have to author by hand.
    """

    should_optimize: bool
    confidence: float  # 0.0 – 1.0
    reason: str
    suggested_action: SuggestionAction
    triggering_metrics: List[str]
    suggested_criteria: List[Dict[str, Any]]
    pass_rate: float
    pass_threshold: float
    current_version: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "should_optimize": self.should_optimize,
            "confidence": self.confidence,
            "reason": self.reason,
            "suggested_action": self.suggested_action,
            "triggering_metrics": list(self.triggering_metrics),
            "suggested_criteria": list(self.suggested_criteria),
            "pass_rate": self.pass_rate,
            "pass_threshold": self.pass_threshold,
            "current_version": self.current_version,
        }


def _metric_scores_from_summary(
    evaluation_summary: Dict[str, Any],
) -> Dict[str, float]:
    """Extract per-metric numeric scores from an evaluation-summary blob.

    Accepts either a flat `{metric: float}` dict under `metric_scores`
    or a `{metric: {"score": float, ...}}` wrapped dict.  The server
    emits both shapes depending on where in the pipeline the summary
    came from (evaluation runner vs. trace aggregation) — pushing the
    flattening into one place keeps the suggestion logic itself free
    of shape-switching.
    """
    if not isinstance(evaluation_summary, dict):
        return {}
    raw = evaluation_summary.get("metric_scores") or {}
    return _collect_numeric_metrics(raw if isinstance(raw, dict) else {})


def _severity_for_gap(gap: float) -> str:
    """Map a below-threshold gap (0.0-1.0) to a severity bucket.

    Buckets calibrated against `VALID_SEVERITIES` so the criteria
    produced here are directly consumable by `default_prompt_optimizer`
    without a translation layer.  Wider gap → higher severity:
    <0.05 → low, <0.15 → medium, <0.30 → high, else critical.
    """
    if gap < 0.05:
        return "low"
    if gap < 0.15:
        return "medium"
    if gap < 0.30:
        return "high"
    return "critical"


def default_suggestion_from_evaluation(
    evaluation_summary: Dict[str, Any],
    current_version: int = 1,
    pass_threshold: float = SUGGESTION_PASS_THRESHOLD,
    min_metric_threshold: float = SUGGESTION_MIN_METRIC_THRESHOLD,
) -> OptimizationSuggestion:
    """Pure function: analyse an evaluation summary and recommend a next
    action.

    Decision table:
        pass_rate >= pass_threshold
            → no_action (the suite is passing — don't optimize on green)
        pass_rate < pass_threshold AND ≥1 metric below min_metric_threshold
            → optimize_prompt with criteria derived from each
              below-threshold metric (severity scaled by gap)
        pass_rate < pass_threshold AND no metric-level signal
            → bootstrap_few_shot (rate-level failure without a specific
              metric to target is usually consistency/variance, which
              few-shot examples address better than prompt edits)

    Confidence is `min(1.0, (pass_threshold - pass_rate) * 2)` for the
    optimize cases and halved for the few-shot case (less certain we
    have the right fix).  Returns a deterministic `OptimizationSuggestion`
    so the UI sees the same recommendation on refresh.

    Raises `ValueError` on non-numeric pass_rate or thresholds outside
    [0, 1] — defensive at the pure-function boundary so the REST layer
    doesn't have to revalidate.
    """
    for name, val in (
        ("pass_threshold", pass_threshold),
        ("min_metric_threshold", min_metric_threshold),
    ):
        if not isinstance(val, (int, float)) or isinstance(val, bool):
            raise ValueError(f"{name} must be numeric")
        if not (0.0 <= float(val) <= 1.0):
            raise ValueError(f"{name} must be between 0 and 1")

    pass_rate_raw = evaluation_summary.get("pass_rate") if isinstance(
        evaluation_summary, dict
    ) else None
    if isinstance(pass_rate_raw, bool) or not isinstance(
        pass_rate_raw, (int, float)
    ):
        raise ValueError(
            "evaluation_summary.pass_rate must be a number in [0, 1]"
        )
    pass_rate = float(pass_rate_raw)
    if not (0.0 <= pass_rate <= 1.0):
        raise ValueError("pass_rate must be between 0 and 1")

    # Passing — don't churn the prompt when there's no signal of a
    # problem.  Returning a "no_action" suggestion rather than raising
    # means the UI can always call this endpoint unconditionally and get
    # back a renderable response; the tenant sees a green "no
    # optimization needed" chip instead of a 400.
    if pass_rate >= pass_threshold:
        return OptimizationSuggestion(
            should_optimize=False,
            confidence=1.0,
            reason=(
                f"pass_rate {pass_rate:.2f} meets threshold "
                f"{pass_threshold:.2f}; no optimization recommended"
            ),
            suggested_action="no_action",
            triggering_metrics=[],
            suggested_criteria=[],
            pass_rate=pass_rate,
            pass_threshold=pass_threshold,
            current_version=int(current_version),
        )

    metric_scores = _metric_scores_from_summary(evaluation_summary)
    below = sorted(
        (
            (metric, score)
            for metric, score in metric_scores.items()
            if score < min_metric_threshold
        ),
        key=lambda ms: (ms[1], ms[0]),  # lowest score first, tie-break by name
    )[:SUGGESTION_MAX_CRITERIA]

    gap = max(0.0, pass_threshold - pass_rate)
    base_confidence = min(1.0, gap * 2.0)

    if not below:
        # Pass-rate-level failure with no single metric to blame —
        # usually a variance/consistency issue.  Recommend bootstrapping
        # few-shot examples; halve confidence because we don't have a
        # metric-level signal to justify a prompt edit.
        return OptimizationSuggestion(
            should_optimize=True,
            confidence=round(base_confidence * 0.5, 4),
            reason=(
                f"pass_rate {pass_rate:.2f} below threshold "
                f"{pass_threshold:.2f}; no metric below "
                f"{min_metric_threshold:.2f} — bootstrap few-shot "
                "examples to tighten consistency"
            ),
            suggested_action="bootstrap_few_shot",
            triggering_metrics=[],
            suggested_criteria=[],
            pass_rate=pass_rate,
            pass_threshold=pass_threshold,
            current_version=int(current_version),
        )

    criteria: List[Dict[str, Any]] = []
    for metric, score in below:
        metric_gap = max(0.0, min_metric_threshold - score)
        criteria.append(
            {
                "category": str(metric),
                "description": (
                    f"metric {metric} scored {score:.2f}, below threshold "
                    f"{min_metric_threshold:.2f} (gap {metric_gap:.2f})"
                ),
                "severity": _severity_for_gap(metric_gap),
            }
        )
    triggering = [c["category"] for c in criteria]
    return OptimizationSuggestion(
        should_optimize=True,
        confidence=round(base_confidence, 4),
        reason=(
            f"pass_rate {pass_rate:.2f} below threshold "
            f"{pass_threshold:.2f}; {len(criteria)} metric"
            f"{'s' if len(criteria) != 1 else ''} below "
            f"{min_metric_threshold:.2f} — "
            f"{', '.join(triggering)}"
        ),
        suggested_action="optimize_prompt",
        triggering_metrics=triggering,
        suggested_criteria=criteria,
        pass_rate=pass_rate,
        pass_threshold=pass_threshold,
        current_version=int(current_version),
    )


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------


class PromptOptimizationService:
    """Versioned optimization of agent definitions.

    Keeps history embedded on the agent_definitions doc as an
    `optimization_history` array — same embed-then-split pattern as
    ADR-025's `last_evaluation`.  When Phase 2 introduces history views
    + trend queries, we can split it off without a UI rewrite.
    """

    def __init__(self, db: Optional[MongoDB] = None,
                 optimizer: Optional[Optimizer] = None,
                 bootstrapper: Optional[FewShotBootstrapper] = None):
        self.db = db or MongoDB()
        self.optimizer = optimizer or default_prompt_optimizer
        self.bootstrapper = bootstrapper or default_few_shot_bootstrapper

    def _collection(self):
        return self.db.get_collection(AGENT_DEFINITIONS_COLLECTION)

    @staticmethod
    def _coerce_id(definition_id: str):
        """Accept both ObjectId strings and raw values without choking
        on the FakeCollection tests (which use real ObjectIds generated
        from _next_id)."""
        try:
            return ObjectId(definition_id)
        except Exception:
            return definition_id

    def _load(self, definition_id: str) -> Optional[Dict[str, Any]]:
        return self._collection().find_one(
            {"_id": self._coerce_id(definition_id)}
        )

    # -- public ----------------------------------------------------------

    def optimize_agent_definition(
        self,
        definition_id: str,
        criteria: List[Dict[str, Any]],
        user_id: str = "",
    ) -> Dict[str, Any]:
        """Produce a new version of an agent definition's system prompt.

        Pipeline:
            1. Load the current doc.
            2. Validate the incoming criteria.
            3. Snapshot the pre-optimization state to `optimization_history`.
            4. Run the injected optimizer.
            5. Update the primary doc with the new prompt + bumped version.
            6. Return the before/after pair, diff segments, and metrics.

        Raises ValueError if the definition is missing or the criteria
        list is malformed — the REST layer maps this to 404 / 400.
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        crits = validate_criteria(criteria)

        before = doc.get("system_prompt", "")
        prior_version = int(doc.get("version", 1))

        result = self.optimizer(before, crits)
        after = result.get("optimized_prompt", before)
        addressed = result.get("addressed_violations", [])
        strategy = result.get("strategy", "custom")

        now = utc_now().isoformat()
        new_version = prior_version + 1
        history_entry = {
            "version": prior_version,
            "parent_version": doc.get("parent_version"),
            "system_prompt": before,
            "optimization_source": strategy,
            "optimization_metrics": {
                "addressed_violations": addressed,
                "criteria_count": len(crits),
                "criteria_by_severity": _bucket_by_severity(crits),
            },
            "optimized_by": user_id,
            "created_at": now,
        }
        new_history = list(doc.get("optimization_history", []) or [])
        new_history.append(history_entry)

        self._collection().update_one(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "system_prompt": after,
                    "version": new_version,
                    "parent_version": prior_version,
                    "last_optimization_source": strategy,
                    "updated_at": utc_now(),
                    "optimization_history": new_history,
                },
            },
        )

        diff_segments = compute_diff(before, after)

        return {
            "definition_id": str(doc["_id"]),
            "version": new_version,
            "parent_version": prior_version,
            "before": before,
            "after": after,
            "diff": diff_segments,
            "addressed_violations": addressed,
            "strategy": strategy,
            "criteria": [c.to_dict() for c in crits],
            "created_at": now,
        }

    def list_versions(self, definition_id: str) -> Dict[str, Any]:
        """Return the full optimization_history + current prompt."""
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        history = list(doc.get("optimization_history", []) or [])
        return {
            "definition_id": str(doc["_id"]),
            "current_version": int(doc.get("version", 1)),
            "current_prompt": doc.get("system_prompt", ""),
            "history": history,
        }

    def revert_to_version(
        self,
        definition_id: str,
        target_version: int,
        user_id: str = "",
    ) -> Dict[str, Any]:
        """Restore a previous system_prompt from history as the new head.

        We do not *remove* history entries — the current state is
        snapshotted into history before the revert, so the audit trail
        remains intact.  That matches how git revert works in practice.
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        history = doc.get("optimization_history", []) or []
        target = next(
            (h for h in history if int(h.get("version", 0)) == int(target_version)),
            None,
        )
        if not target:
            raise ValueError(f"version {target_version} not found in history")

        before = doc.get("system_prompt", "")
        after = target.get("system_prompt", "")
        prior_version = int(doc.get("version", 1))
        new_version = prior_version + 1
        now = utc_now().isoformat()
        snapshot = {
            "version": prior_version,
            "parent_version": doc.get("parent_version"),
            "system_prompt": before,
            "optimization_source": "revert",
            "optimization_metrics": {
                "reverted_to_version": int(target_version),
            },
            "optimized_by": user_id,
            "created_at": now,
        }
        new_history = list(history)
        new_history.append(snapshot)
        self._collection().update_one(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "system_prompt": after,
                    "version": new_version,
                    "parent_version": prior_version,
                    "last_optimization_source": "revert",
                    "updated_at": utc_now(),
                    "optimization_history": new_history,
                },
            },
        )
        return {
            "definition_id": str(doc["_id"]),
            "version": new_version,
            "parent_version": prior_version,
            "before": before,
            "after": after,
            "diff": compute_diff(before, after),
            "strategy": "revert",
            "reverted_to_version": int(target_version),
            "created_at": now,
        }

    def bootstrap_few_shot_examples(
        self,
        definition_id: str,
        exemplar_candidates: List[Dict[str, Any]],
        max_shots: int = MAX_FEW_SHOT_EXAMPLES,
        min_score: float = FEW_SHOT_MIN_SCORE,
        diversity_threshold: float = FEW_SHOT_DIVERSITY_THRESHOLD,
        user_id: str = "",
    ) -> Dict[str, Any]:
        """Select + persist few-shot exemplars for an agent definition.

        Pipeline mirrors `optimize_agent_definition`:
            1. Load the current doc.
            2. Validate candidates list shape.
            3. Run the injected bootstrapper.
            4. Snapshot the pre-bootstrap state into `optimization_history`
               with `optimization_source: "bootstrap_few_shot"` so the
               history drawer shows bootstrap runs alongside optimizer runs.
            5. Write the new `few_shot_examples` array, bump the version.
            6. Return the selection plus MLflow-compatible `run_metadata`.

        Raises ValueError if the definition is missing or the candidates
        list is malformed.  The REST layer maps this to 404 / 400.
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        if not isinstance(exemplar_candidates, list) or not exemplar_candidates:
            raise ValueError("at least one exemplar candidate is required")

        started_at = utc_now().isoformat()
        result = self.bootstrapper(
            exemplar_candidates,
            max_shots,
            min_score,
            diversity_threshold,
        )
        completed_at = utc_now().isoformat()

        selected = result.get("selected_examples", []) or []
        strategy = result.get("strategy", "greedy_diversity")
        before_examples = list(doc.get("few_shot_examples", []) or [])
        prior_version = int(doc.get("version", 1))
        new_version = prior_version + 1

        # Metrics shape is MLflow-log-metrics-compatible: numeric values
        # only.  Coverage = selected / requested — gives a quick signal
        # when the candidate pool is too filtered to satisfy max_shots.
        selected_count = len(selected)
        avg_score = (
            sum(c.get("score", 0.0) for c in selected) / selected_count
            if selected_count else 0.0
        )
        coverage_ratio = (
            selected_count / max_shots if max_shots else 0.0
        )
        metrics = {
            "selected_count": float(selected_count),
            "avg_score": float(avg_score),
            "coverage_ratio": float(coverage_ratio),
            "skipped_low_score": float(result.get("skipped_low_score", 0)),
            "skipped_duplicate": float(result.get("skipped_duplicate", 0)),
        }
        params = {
            "max_shots": int(max_shots),
            "min_score": float(min_score),
            "diversity_threshold": float(diversity_threshold),
            "candidate_count": int(result.get("candidate_count", len(exemplar_candidates))),
            "strategy": strategy,
        }
        run_metadata = _mlflow_run_metadata(
            started_at=started_at,
            completed_at=completed_at,
            params=params,
            metrics=metrics,
        )

        history_entry = {
            "version": prior_version,
            "parent_version": doc.get("parent_version"),
            "system_prompt": doc.get("system_prompt", ""),
            "few_shot_examples": before_examples,
            "optimization_source": "bootstrap_few_shot",
            "optimization_metrics": metrics,
            "run_metadata": run_metadata,
            "optimized_by": user_id,
            "created_at": started_at,
        }
        new_history = list(doc.get("optimization_history", []) or [])
        new_history.append(history_entry)

        self._collection().update_one(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "few_shot_examples": selected,
                    "version": new_version,
                    "parent_version": prior_version,
                    "last_optimization_source": "bootstrap_few_shot",
                    "updated_at": utc_now(),
                    "optimization_history": new_history,
                },
            },
        )

        return {
            "definition_id": str(doc["_id"]),
            "version": new_version,
            "parent_version": prior_version,
            "strategy": strategy,
            "selected_examples": selected,
            "before_examples": before_examples,
            "candidate_count": result.get("candidate_count", len(exemplar_candidates)),
            "skipped_low_score": result.get("skipped_low_score", 0),
            "skipped_duplicate": result.get("skipped_duplicate", 0),
            "run_metadata": run_metadata,
            "created_at": started_at,
        }

    def suggest_from_evaluation(
        self,
        definition_id: str,
        evaluation_summary: Dict[str, Any],
        pass_threshold: float = SUGGESTION_PASS_THRESHOLD,
        min_metric_threshold: float = SUGGESTION_MIN_METRIC_THRESHOLD,
    ) -> Dict[str, Any]:
        """Closed-loop: recommend a next action based on an evaluation
        summary, without mutating the agent definition.

        Intentionally read-only — the UI re-calls `/optimize` or
        `/bootstrap-few-shot` with the suggested payload when the tenant
        clicks "Apply & Re-run".  Keeping suggest+apply split means the
        tenant always sees the recommendation before anything changes,
        which matches how every other production "closed-loop" system
        (GitHub Actions auto-merge, Renovate, etc.) treats agent-
        initiated writes.

        Raises ValueError for a missing definition (REST → 404) or
        malformed summary (REST → 400).
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        suggestion = default_suggestion_from_evaluation(
            evaluation_summary,
            current_version=int(doc.get("version", 1)),
            pass_threshold=pass_threshold,
            min_metric_threshold=min_metric_threshold,
        )
        result = suggestion.to_dict()
        result["definition_id"] = str(doc["_id"])
        return result

    def compare_versions(
        self,
        definition_id: str,
        version_a: int,
        version_b: int,
    ) -> Dict[str, Any]:
        """Return a side-by-side comparison of two versions.

        `version_a` and `version_b` are resolved against the union of
        (a) historical snapshots in `optimization_history` and (b) the
        live doc head — the current `version` is stored on the doc
        itself, never in history, so we synthesise a head snapshot on
        the fly to make it addressable.

        Requesting the same version for both sides is allowed (useful
        for the UI "compare to self" placeholder); `identical` will
        just come back True.
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        snapshots = _collect_version_snapshots(doc)
        try:
            va = int(version_a)
            vb = int(version_b)
        except (TypeError, ValueError):
            raise ValueError("version_a and version_b must be integers")
        if va not in snapshots:
            raise ValueError(f"version {va} not found")
        if vb not in snapshots:
            raise ValueError(f"version {vb} not found")
        report = default_compare_agent_versions(snapshots[va], snapshots[vb])
        report["definition_id"] = str(doc["_id"])
        return report

    def optimization_runs_timeline(
        self,
        definition_id: str,
    ) -> Dict[str, Any]:
        """Return the MLflow-style runs timeline for a definition.

        Pure read — no Mongo writes.  Delegates to
        `default_optimization_runs_timeline` which operates on the
        whole doc.  Raises ValueError on a missing definition; the REST
        layer maps that to 404 to stay consistent with the other
        read-shaped endpoints (list_versions, compare_versions).
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        timeline = default_optimization_runs_timeline(doc)
        timeline["definition_id"] = str(doc["_id"])
        timeline["current_version"] = int(doc.get("version", 1))
        return timeline

    def best_versions_per_metric(
        self,
        definition_id: str,
    ) -> Dict[str, Any]:
        """Return the per-metric best-version report for a definition.

        Pure read — no Mongo writes.  Delegates to
        `default_best_versions_per_metric` which operates on the whole
        doc.  Raises ValueError on a missing definition; the REST layer
        maps that to 404 to stay consistent with the other read-shaped
        endpoints.
        """
        doc = self._load(definition_id)
        if not doc:
            raise ValueError(f"agent definition {definition_id} not found")
        report = default_best_versions_per_metric(doc)
        report["definition_id"] = str(doc["_id"])
        return report


def _collect_version_snapshots(doc: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
    """Build a {version → snapshot-dict} map from an agent definition.

    History entries are used verbatim.  The current doc head is
    synthesised as a snapshot keyed by its `version` field so callers
    can compare "the thing that's live right now" against anything in
    history.  If a head version already exists in history (shouldn't
    happen in practice but guards against corrupted docs), the head
    wins — it's the ground-truth copy of that version."""
    out: Dict[int, Dict[str, Any]] = {}
    for entry in doc.get("optimization_history", []) or []:
        if not isinstance(entry, dict):
            continue
        try:
            v = int(entry.get("version", 0))
        except (TypeError, ValueError):
            continue
        out[v] = entry
    head_version = int(doc.get("version", 1))
    out[head_version] = {
        "version": head_version,
        "parent_version": doc.get("parent_version"),
        "system_prompt": doc.get("system_prompt", ""),
        "few_shot_examples": list(doc.get("few_shot_examples", []) or []),
        "optimization_source": doc.get("last_optimization_source"),
        "optimization_metrics": {},
        "run_metadata": None,
        "created_at": (
            doc.get("updated_at").isoformat()
            if hasattr(doc.get("updated_at"), "isoformat")
            else doc.get("updated_at")
        ),
    }
    return out


def _bucket_by_severity(criteria: List[OptimizationCriterion]) -> Dict[str, int]:
    out = {s: 0 for s in VALID_SEVERITIES}
    for c in criteria:
        out[c.severity] = out.get(c.severity, 0) + 1
    return out


# ---------------------------------------------------------------------------
# Phase 3 version comparison — side-by-side backend
# ---------------------------------------------------------------------------


# Metrics considered "higher is better" by default.  Anything else in
# `optimization_metrics` or `run_metadata.metrics` is reported with a
# raw delta but `improved` is left unset (None) so the UI can show the
# number without painting it green/red in the wrong direction.
_HIGHER_IS_BETTER = {
    "avg_score",
    "selected_count",
    "coverage_ratio",
}
_LOWER_IS_BETTER = {
    "skipped_low_score",
    "skipped_duplicate",
}


def _few_shot_key(example: Dict[str, Any]) -> str:
    """Normalised identity for a few-shot example — question text,
    whitespace-stripped, case-folded.  The `answer`/`score` fields can
    drift between bootstrap runs for the same underlying example; the
    question is the stable handle reviewers think in terms of."""
    if not isinstance(example, dict):
        return ""
    q = example.get("question") or ""
    return str(q).strip().lower()


def _metrics_from_snapshot(snapshot: Dict[str, Any]) -> Dict[str, float]:
    """Collect numeric metrics from a snapshot, preferring
    `run_metadata.metrics` when present (that's the canonical MLflow
    shape) and falling back to `optimization_metrics`.  Non-numeric
    entries are skipped silently — we only want numbers that can be
    deltaed."""
    out: Dict[str, float] = {}
    run_meta = snapshot.get("run_metadata") or {}
    if isinstance(run_meta, dict):
        out.update(_collect_numeric_metrics(run_meta.get("metrics") or {}))
    fallback = snapshot.get("optimization_metrics") or {}
    if isinstance(fallback, dict):
        for k, v in _collect_numeric_metrics(fallback).items():
            out.setdefault(k, v)
    return out


def _parse_iso(ts: Any) -> Optional[datetime]:
    if not isinstance(ts, str):
        return None
    try:
        # ISO-8601 without TZ, which is what `.isoformat()` emits here.
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def default_compare_agent_versions(
    snapshot_a: Dict[str, Any],
    snapshot_b: Dict[str, Any],
) -> Dict[str, Any]:
    """Side-by-side compare two version snapshots of an agent definition.

    Each snapshot is the dict shape stored in `optimization_history`
    (or synthesised from the live doc head):

        {
            "version": int,
            "system_prompt": str,
            "few_shot_examples": List[{question, answer, score, ...}],
            "optimization_source": str | None,
            "optimization_metrics": Dict[str, Any],
            "run_metadata": {..., "metrics": {...}} | None,
            "created_at": str | None,
        }

    Returns a JSON-serialisable report with:
        - `prompt_diff`: line-level segments via `compute_diff`
        - `few_shot_diff`: sets of added / removed / shared questions
        - `metric_deltas`: per-metric {a, b, delta, improved} triples
        - `source_a` / `source_b`: `optimization_source` strings
        - `time_delta_seconds`: B.created_at − A.created_at (None if
           either timestamp is missing or unparseable)
        - `identical`: True iff prompt and few-shot set match exactly
    """
    if not isinstance(snapshot_a, dict) or not isinstance(snapshot_b, dict):
        raise ValueError("snapshots must be dicts")

    before = str(snapshot_a.get("system_prompt") or "")
    after = str(snapshot_b.get("system_prompt") or "")

    fs_a_raw = snapshot_a.get("few_shot_examples") or []
    fs_b_raw = snapshot_b.get("few_shot_examples") or []
    fs_a = [x for x in fs_a_raw if isinstance(x, dict)]
    fs_b = [x for x in fs_b_raw if isinstance(x, dict)]
    keys_a = {_few_shot_key(x) for x in fs_a if _few_shot_key(x)}
    keys_b = {_few_shot_key(x) for x in fs_b if _few_shot_key(x)}
    added = sorted(keys_b - keys_a)
    removed = sorted(keys_a - keys_b)
    shared = sorted(keys_a & keys_b)

    metrics_a = _metrics_from_snapshot(snapshot_a)
    metrics_b = _metrics_from_snapshot(snapshot_b)
    metric_deltas = _build_metric_deltas(metrics_a, metrics_b)

    ts_a = _parse_iso(snapshot_a.get("created_at"))
    ts_b = _parse_iso(snapshot_b.get("created_at"))
    time_delta: Optional[int] = None
    if ts_a is not None and ts_b is not None:
        time_delta = int((ts_b - ts_a).total_seconds())

    identical = (before == after) and (keys_a == keys_b)

    return {
        "version_a": int(snapshot_a.get("version") or 0),
        "version_b": int(snapshot_b.get("version") or 0),
        "prompt_diff": compute_diff(before, after),
        "few_shot_diff": {
            "added": added,
            "removed": removed,
            "shared": shared,
            "count_a": len(fs_a),
            "count_b": len(fs_b),
        },
        "metric_deltas": metric_deltas,
        "source_a": snapshot_a.get("optimization_source"),
        "source_b": snapshot_b.get("optimization_source"),
        "created_at_a": snapshot_a.get("created_at"),
        "created_at_b": snapshot_b.get("created_at"),
        "time_delta_seconds": time_delta,
        "identical": identical,
    }


# ---------------------------------------------------------------------------
# Phase 2 MLflow-style runs timeline — cross-run introspection over
# `optimization_history`.  Feeds the "optimization runs" dashboard that
# the UI needs for metric-over-time charts (coverage_ratio climbing,
# avg_score plateauing, skipped_low_score spiking — the signals that
# tell an operator whether the optimizer is still helping).
# ---------------------------------------------------------------------------


def default_optimization_runs_timeline(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Walk `optimization_history` and produce a timeline view.

    Each history entry represents one optimization run: the doc was at
    `version` when the run started, and the run bumped it to `version +
    1` (which is either the current head or the `version` of a later
    history entry).  The `run_metadata` envelope, when present, carries
    MLflow-shaped `run_id`/`params`/`metrics` the UI can chart.

    Returns:
        {
            "runs": [                          # sorted by created_at asc
                {
                    "version": int,            # the version the run produced? no — the version it STARTED from; the new version is version+1
                    "parent_version": int | None,
                    "optimization_source": str,
                    "created_at": str | None,
                    "started_at": str | None,  # from run_metadata
                    "completed_at": str | None,
                    "run_id": str | None,
                    "params": {...},
                    "metrics": {name: float},  # numeric-only, run_metadata.metrics > optimization_metrics
                },
                ...
            ],
            "metric_series": {
                metric_name: [
                    {"version": int, "value": float, "created_at": str, "source": str},
                    ...
                ],
                ...
            },
            "total_runs": int,
            "sources": {source_name: count},
            "first_run_at": str | None,
            "last_run_at": str | None,
        }

    Pure function — no Mongo access, no mutation of the input doc.
    """
    if not isinstance(doc, dict):
        return _empty_timeline()

    history = doc.get("optimization_history") or []
    if not isinstance(history, list):
        return _empty_timeline()

    runs: List[Dict[str, Any]] = []
    sources: Dict[str, int] = {}
    for entry in history:
        run = _parse_timeline_entry(entry)
        if run is None:
            continue
        source = run.pop("_source")
        runs.append(run)
        sources[source] = sources.get(source, 0) + 1

    runs.sort(key=_timeline_sort_key)

    metric_series: Dict[str, List[Dict[str, Any]]] = {}
    for run in runs:
        for metric_name, metric_value in run["metrics"].items():
            metric_series.setdefault(metric_name, []).append({
                "version": run["version"],
                "value": metric_value,
                "created_at": run["created_at"],
                "source": run["optimization_source"],
            })

    # first/last run are drawn from parseable timestamps only so we
    # don't misreport "last run" when the trailing entry has a corrupt
    # timestamp sorted to the end.
    parseable_runs = [r for r in runs if _parse_iso(r.get("created_at"))]
    first_run_at = parseable_runs[0]["created_at"] if parseable_runs else None
    last_run_at = parseable_runs[-1]["created_at"] if parseable_runs else None

    return {
        "runs": runs,
        "metric_series": metric_series,
        "total_runs": len(runs),
        "sources": sources,
        "first_run_at": first_run_at,
        "last_run_at": last_run_at,
    }


def _empty_timeline() -> Dict[str, Any]:
    return {
        "runs": [],
        "metric_series": {},
        "total_runs": 0,
        "sources": {},
        "first_run_at": None,
        "last_run_at": None,
    }


# ---------------------------------------------------------------------------
# Phase 2 best-version-per-metric report.  Layered on the timeline but
# asks a different question: "for each numeric metric the optimizer has
# ever recorded, which version of this agent definition scored best?"
# Feeds a UI surface that answers "should I revert?" at a glance —
# operators see (current_version, best_version, delta) per metric and
# decide whether to roll back or stay.
# ---------------------------------------------------------------------------


def _parse_best_version_entry(entry: Any) -> Optional[tuple]:
    if not isinstance(entry, dict):
        return None
    version_raw = entry.get("version")
    try:
        source_version = int(version_raw) if version_raw is not None else None
    except (TypeError, ValueError):
        source_version = None
    if source_version is None:
        return None
    metrics = _metrics_from_snapshot(entry)
    if not metrics:
        return None
    ts = _parse_iso(entry.get("created_at"))
    return entry, source_version, metrics, ts


def _entry_sort_key_for_best_versions(tup: tuple) -> tuple:
    _entry, source_version, _metrics, ts = tup
    ts_value = ts.timestamp() if ts else float("inf")
    return (ts_value, source_version)


def _update_best_metrics_from_entry(
    best: Dict[str, Dict[str, Any]],
    entry: Dict[str, Any],
    source_version: int,
    metrics: Dict[str, float],
    current_version: int,
) -> None:
    source = entry.get("optimization_source") or "unknown"
    created_at = entry.get("created_at")
    produced_version = source_version + 1
    for name, value in metrics.items():
        direction = _metric_direction(name)
        if _should_replace_best_metric(direction, value, best.get(name)):
            best[name] = {
                "produced_version": produced_version,
                "source_version": source_version,
                "value": value,
                "source": source,
                "created_at": created_at,
                "direction": direction,
                "current_version_is_best": produced_version == current_version,
            }


def default_best_versions_per_metric(doc: Dict[str, Any]) -> Dict[str, Any]:
    """For each metric recorded in `optimization_history`, identify the
    produced version that achieved the best value.

    Each history entry represents one optimization run: the doc was at
    `version` when the run kicked off, and the run bumped the doc to
    `version + 1`.  The metrics captured on that entry describe the
    run's outcome — the state of the NEW (produced) version.  So this
    function reports `produced_version = entry.version + 1` as the
    version that achieved each metric's best value; a reviewer reading
    "best produced_version for avg_score is 4" knows the prompt at
    version 4 is what they'd revert to.

    "Best" is direction-aware via the same `_HIGHER_IS_BETTER` /
    `_LOWER_IS_BETTER` registry used by `default_compare_agent_versions`:
    higher-is-better metrics pick the max value, lower-is-better pick
    the min.  For metrics outside both registries (direction "unknown")
    we pick the max value but flag the direction so the UI can decline
    to call it a "best" — unknown-direction metrics show the max for
    information, not recommendation.

    Ties on metric value are broken by iteration order after sorting
    entries by `created_at` ascending: the LATER entry wins on tie.
    That matches operator intuition — if two versions scored the same,
    there's no reason to recommend reverting to the older one.

    Returns:
        {
            "best_by_metric": {
                metric_name: {
                    "produced_version": int,
                    "source_version": int,       # entry.version (the start)
                    "value": float,
                    "source": str,                # optimization_source
                    "created_at": str | None,
                    "direction": "higher_is_better" | "lower_is_better" | "unknown",
                    "current_version_is_best": bool,
                },
                ...
            },
            "current_version": int,
            "total_metrics": int,
            "metrics_where_current_is_best": int,
            "metrics_with_known_direction": int,
        }

    Pure function — no Mongo access, no mutation of the input doc.
    Non-dict docs, non-list history, non-dict entries, entries with
    unparseable `version` values, and entries with no numeric metrics
    are all tolerated by filtering them out.
    """
    if not isinstance(doc, dict):
        return _empty_best_versions()

    try:
        current_version = int(doc.get("version", 1))
    except (TypeError, ValueError):
        current_version = 0

    history = doc.get("optimization_history") or []
    if not isinstance(history, list):
        # Non-list history on an otherwise valid doc: report empty
        # metrics but preserve the caller's current_version echo so the
        # UI doesn't flip to "version 0" on a corrupted history shape.
        empty = _empty_best_versions()
        empty["current_version"] = current_version
        return empty

    valid_entries = [
        parsed for entry in history
        if (parsed := _parse_best_version_entry(entry)) is not None
    ]
    valid_entries.sort(key=_entry_sort_key_for_best_versions)

    best: Dict[str, Dict[str, Any]] = {}
    for entry, source_version, metrics, _ts in valid_entries:
        _update_best_metrics_from_entry(
            best, entry, source_version, metrics, current_version,
        )

    metrics_where_current_is_best = sum(
        1 for v in best.values() if v["current_version_is_best"]
    )
    metrics_with_known_direction = sum(
        1 for v in best.values() if v["direction"] != "unknown"
    )

    return {
        "best_by_metric": best,
        "current_version": current_version,
        "total_metrics": len(best),
        "metrics_where_current_is_best": metrics_where_current_is_best,
        "metrics_with_known_direction": metrics_with_known_direction,
    }


def _empty_best_versions() -> Dict[str, Any]:
    return {
        "best_by_metric": {},
        "current_version": 0,
        "total_metrics": 0,
        "metrics_where_current_is_best": 0,
        "metrics_with_known_direction": 0,
    }
