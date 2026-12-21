"""Multi-turn conversational evaluation service (ADR-025 Phase 1 + 2 + 3).

Phase 1 scope (2026-04-29):
- `Turn` + `Conversation` data shapes (dict-based so JSON round-trips are
  trivial)
- `TurnScorer` protocol + a default token-Jaccard scorer (pure function,
  deterministic, O(n) in turn length)
- `ConversationEvaluationService` with CRUD + turn-level evaluation,
  injectable scorer.

Phase 2 scope (2026-04-29):
- `compute_conversation_metrics(turns, scored_turn_results)` — three
  conversation-level metrics layered *on top of* the per-turn scores
  (the audit trail survives):
    * context_retention — avg Jaccard between each assistant turn and
      the immediately preceding user turn.  Low value means the
      assistant is drifting off-topic.
    * repetition_rate — fraction of assistant turns with >=0.7 Jaccard
      to the prior assistant turn.  High value means the agent is
      regurgitating.  Bounded to 0.0 when there are fewer than two
      assistant turns.
    * progression — first-half vs. second-half mean of scored turn
      scores; labelled improving / degrading / stable with a delta.
      Requires at least four scored turns; smaller samples are reported
      as `insufficient` rather than silently defaulting to stable.
- Metrics appear in the evaluation summary under `conversation_metrics`
  and are persisted alongside the rest of `last_evaluation`, so existing
  Phase 1 consumers stay backwards-compatible (they ignore the new
  key).

Phase 3 start (2026-04-29) — cross-turn faithfulness:
- `ContradictionDetector` protocol + `default_contradiction_detector`
  (deterministic; flags numeric mismatches on shared-topic turns and
  negation-polarity flips on near-duplicate content).
- `compute_cross_turn_faithfulness(turns, detector)` layers a fourth
  field into `conversation_metrics`: a pair-level self-consistency
  check for assistant turns.  A `faithfulness_score` in [0, 1] where
  1.0 = no detected contradictions, plus a capped list of flagged
  pairs with the detector's reason.  Separate knob from the per-turn
  scorer so faithfulness judgement and answer grading can evolve
  independently.

Phase 3 (2026-04-29) — conversation quality drift monitoring:
- `compute_conversation_drift(docs, window_days)` — pure function that
  splits persisted conversation evaluations at the window midpoint and
  computes per-metric baseline-vs-recent means + deltas + trend labels.
  Mirrors ADR-007's drift-split pattern so dashboards can render the
  same chart affordances. Aggregates five metrics (aggregate_score,
  pass_rate, context_retention, repetition_rate, faithfulness_score);
  each gets its own trend direction because "higher = better" is the
  norm but repetition_rate inverts it.
- `ConversationEvaluationService.compute_drift(window_days, user_id)` —
  thin wrapper that pulls evaluated conversations from the collection,
  filters by evaluated_at, and hands them to the pure aggregator. Gates
  on < 2 evaluations with `overall_trend: "insufficient"`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from datetime import timedelta
from core.time_utils import utc_now
from typing import Callable, Dict, List, Optional, Any
from uuid import uuid4

from core import config
from core.mongo_db import MongoDB


CONVERSATION_COLLECTION = "conversation_sets"

VALID_ROLES = {"system", "user", "assistant"}

# Tokenisation: lower-case words, drop punctuation.  Good enough for the
# default Jaccard scorer; Phase 2 plug-ins can ignore it entirely.
_WORD_RE = re.compile(r"[A-Za-z0-9']+")


def _tokenize(text: str) -> List[str]:
    if not text:
        return []
    return _WORD_RE.findall(text.lower())


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def jaccard_similarity(text_a: str, text_b: str) -> float:
    """Token-level Jaccard similarity in [0, 1]."""
    a, b = set(_tokenize(text_a)), set(_tokenize(text_b))
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def default_turn_scorer(actual: str, expected: str) -> Dict[str, float]:
    """Deterministic scorer for the assistant's actual response vs. the
    expected output.

    Returns:
        similarity: token Jaccard in [0, 1]
        length_ratio: min(|a|, |b|) / max(|a|, |b|) — captures gross
            under/over-answering without punishing reasonable rewording
        score: geometric mean of the two so both must be decent to pass
    """
    sim = jaccard_similarity(actual, expected)
    ta = _tokenize(actual)
    te = _tokenize(expected)
    if not ta and not te:
        length_ratio = 1.0
    elif not ta or not te:
        length_ratio = 0.0
    else:
        length_ratio = min(len(ta), len(te)) / max(len(ta), len(te))
    # Geometric mean so a near-zero component drags the score down.
    score = (sim * length_ratio) ** 0.5
    return {
        "similarity": round(sim, 4),
        "length_ratio": round(length_ratio, 4),
        "score": round(score, 4),
    }


# `scorer(actual, expected) -> dict with at least a "score" key`
TurnScorer = Callable[[str, str], Dict[str, float]]


# ---------------------------------------------------------------------------
# Conversation-level metrics (Phase 2)
# ---------------------------------------------------------------------------

REPETITION_THRESHOLD = 0.7  # Jaccard at/above this flags a repeated turn.
PROGRESSION_DELTA = 0.1     # Min half-to-half delta to leave "stable".

# Cross-turn faithfulness (Phase 3 start).
# Two turns must share at least this much token overlap to be considered
# "about the same thing" — below that, any numeric or negation difference
# is noise, not contradiction.
FAITHFULNESS_SUBJECT_OVERLAP = 0.25
# Negation polarity only counts as a contradiction when the two turns
# are otherwise very similar — otherwise "Paris is beautiful" vs
# "Rome is not nice" would fire for trivial token overlap.
FAITHFULNESS_NEGATION_OVERLAP = 0.5
# Faithfulness verdict thresholds.  Kept strict — a single contradiction
# across three assistant pairs should pull the label out of "consistent".
FAITHFULNESS_CONSISTENT_THRESHOLD = 0.9
FAITHFULNESS_PARTIAL_THRESHOLD = 0.6
# Cap the flagged-pairs list so a catastrophically inconsistent
# conversation doesn't blow up the response payload.  10 is generous —
# anything more is "fix the model, not the report".
FAITHFULNESS_MAX_FLAGGED_PAIRS = 10

_NEGATION_TOKENS = {
    "not", "no", "never", "cannot", "cant", "isnt", "wasnt", "arent",
    "werent", "wont", "doesnt", "didnt", "havent", "hasnt",
}
_NUMBER_RE = re.compile(r"\b\d+(?:\.\d+)?\b")


def _numbers_in(text: str) -> set:
    return set(_NUMBER_RE.findall(text or ""))


def _has_negation(text: str) -> bool:
    return bool(set(_tokenize(text)) & _NEGATION_TOKENS)


def _progression_label(first_half_mean: float, second_half_mean: float) -> str:
    delta = second_half_mean - first_half_mean
    if delta >= PROGRESSION_DELTA:
        return "improving"
    if delta <= -PROGRESSION_DELTA:
        return "degrading"
    return "stable"


# `detector(turn_a, turn_b) -> dict with at least {"contradicts": bool}`.
# Optional keys: "reason" (str), "overlap" (float).  Kept duck-typed so
# LLM-judge implementations can decorate the return with extra fields
# (evidence quotes, confidence, etc.) without a protocol break.
ContradictionDetector = Callable[[str, str], Dict[str, Any]]


def default_contradiction_detector(
    turn_a: str,
    turn_b: str,
    subject_overlap_threshold: float = FAITHFULNESS_SUBJECT_OVERLAP,
    negation_overlap_threshold: float = FAITHFULNESS_NEGATION_OVERLAP,
) -> Dict[str, Any]:
    """Deterministic contradiction detector for two assistant utterances.

    Only fires when the two utterances are *about* the same thing
    (token-Jaccard at/above `subject_overlap_threshold`).  Fires on:

    1. `numeric_mismatch` — both turns cite numbers and the sets differ
       (e.g. "The tower was built in 1889" vs "The tower was built in
       1899").  Symmetric difference is reported in the reason so
       reviewers can eyeball the offending tokens.
    2. `negation_polarity` — exactly one of the two turns contains a
       negation marker (`not`, `never`, `cannot`, …) and the overall
       Jaccard is high (`>= negation_overlap_threshold`).  The high
       bar prevents "Paris is beautiful" vs "Rome is not nice" from
       being flagged on trivial overlap.

    Anything else returns `contradicts: False`.  Returning the overlap
    score regardless lets callers surface "we thought about this pair
    but found no contradiction" without a second call.
    """
    overlap = jaccard_similarity(turn_a, turn_b)
    result = {
        "contradicts": False,
        "reason": None,
        "overlap": round(overlap, 4),
    }
    if overlap < subject_overlap_threshold:
        return result

    nums_a, nums_b = _numbers_in(turn_a), _numbers_in(turn_b)
    if nums_a and nums_b and nums_a != nums_b:
        diff = sorted(nums_a ^ nums_b)
        result["contradicts"] = True
        # Cap the diff list at 3 values so the reason string stays
        # readable even for paragraph-long assistant turns.
        result["reason"] = "numeric_mismatch:" + ",".join(diff[:3])
        return result

    neg_a, neg_b = _has_negation(turn_a), _has_negation(turn_b)
    if neg_a != neg_b and overlap >= negation_overlap_threshold:
        polarity = "only_a" if neg_a else "only_b"
        result["contradicts"] = True
        result["reason"] = "negation_polarity:" + polarity
        return result

    return result


def _faithfulness_label(score: float) -> str:
    if score >= FAITHFULNESS_CONSISTENT_THRESHOLD:
        return "consistent"
    if score >= FAITHFULNESS_PARTIAL_THRESHOLD:
        return "partial"
    return "inconsistent"


def compute_cross_turn_faithfulness(
    turns: List[Dict[str, Any]],
    detector: Optional[ContradictionDetector] = None,
) -> Dict[str, Any]:
    """Self-consistency check across assistant turns of a conversation.

    For every *ordered* pair of assistant turns (a, b) with a_index <
    b_index, ask the detector whether b contradicts a.  The score is
    `1.0 - contradictions / pair_count`; absent any assistant pairs
    (fewer than two assistant turns) the metric returns `insufficient`.

    Pure function — no IO, deterministic for identical input + detector.
    The detector is injectable so tenants with stricter requirements can
    plug in an LLM-judge without touching the aggregation maths.
    """
    det = detector or default_contradiction_detector
    assistant = [t for t in (turns or []) if t.get("role") == "assistant"]

    if len(assistant) < 2:
        return {
            "faithfulness_score": 1.0,
            "contradiction_count": 0,
            "assistant_pair_count": 0,
            "flagged_pairs": [],
            "label": "insufficient",
        }

    flagged: List[Dict[str, Any]] = []
    contradictions = 0
    pair_count = 0
    for i in range(len(assistant)):
        for j in range(i + 1, len(assistant)):
            pair_count += 1
            a, b = assistant[i], assistant[j]
            verdict = det(a.get("content", ""), b.get("content", ""))
            if not verdict.get("contradicts"):
                continue
            contradictions += 1
            # Record the first N contradictions; the rest still count
            # toward the score but are omitted from the UI list.
            if len(flagged) < FAITHFULNESS_MAX_FLAGGED_PAIRS:
                flagged.append({
                    "turn_index_a": a.get("turn_index"),
                    "turn_index_b": b.get("turn_index"),
                    "reason": verdict.get("reason"),
                    "overlap": verdict.get("overlap"),
                })

    # pair_count guaranteed >= 1 when len(assistant) >= 2.
    score = 1.0 - contradictions / pair_count

    return {
        "faithfulness_score": round(score, 4),
        "contradiction_count": contradictions,
        "assistant_pair_count": pair_count,
        "flagged_pairs": flagged,
        "flagged_pairs_truncated": contradictions > len(flagged),
        "label": _faithfulness_label(score),
    }


def _previous_user_turn(turns: List[Dict[str, Any]], idx: int) -> Optional[Dict[str, Any]]:
    for j in range(idx - 1, -1, -1):
        if turns[j].get("role") == "user":
            return turns[j]
    return None


def _compute_context_retention(turns: List[Dict[str, Any]]) -> float:
    retention_samples: List[float] = []
    for i, turn in enumerate(turns):
        if turn.get("role") != "assistant":
            continue
        prev_user = _previous_user_turn(turns, i)
        if prev_user is None:
            continue
        retention_samples.append(
            jaccard_similarity(turn.get("content", ""), prev_user.get("content", ""))
        )
    if not retention_samples:
        return 0.0
    return sum(retention_samples) / len(retention_samples)


def _compute_repetition_rate(assistant_turns: List[Dict[str, Any]]) -> float:
    if len(assistant_turns) < 2:
        return 0.0
    repeats = 0
    for prev, cur in zip(assistant_turns, assistant_turns[1:]):
        sim = jaccard_similarity(prev.get("content", ""), cur.get("content", ""))
        if sim >= REPETITION_THRESHOLD:
            repeats += 1
    return repeats / (len(assistant_turns) - 1)


def _compute_progression(scored_turn_results: List[Dict[str, Any]]) -> Dict[str, Any]:
    scores = [
        float(r.get("metrics", {}).get("score", 0.0))
        for r in scored_turn_results
        if r.get("status") == "scored"
    ]
    if len(scores) < 4:
        return {
            "first_half_mean": None,
            "second_half_mean": None,
            "delta": None,
            "label": "insufficient",
        }
    mid = len(scores) // 2
    first_half = scores[:mid]
    second_half = scores[mid:]
    first_mean = sum(first_half) / len(first_half)
    second_mean = sum(second_half) / len(second_half)
    return {
        "first_half_mean": round(first_mean, 4),
        "second_half_mean": round(second_mean, 4),
        "delta": round(second_mean - first_mean, 4),
        "label": _progression_label(first_mean, second_mean),
    }


def compute_conversation_metrics(
    turns: List[Dict[str, Any]],
    scored_turn_results: List[Dict[str, Any]],
    contradiction_detector: Optional[ContradictionDetector] = None,
) -> Dict[str, Any]:
    """Three conversation-level metrics layered on top of per-turn scores.

    Pure function — no IO, no side effects, deterministic for identical
    input so the UI can display the same numbers regardless of when the
    evaluation ran.

    `scored_turn_results` must be the subset of `turn_results` from
    `evaluate_conversation` with `status == "scored"` — its elements are
    expected to carry `turn_index` and `metrics.score`.
    """
    turns = turns or []
    scored_turn_results = scored_turn_results or []

    assistant_turns = [t for t in turns if t.get("role") == "assistant"]
    context_retention = _compute_context_retention(turns)
    repetition_rate = _compute_repetition_rate(assistant_turns)
    progression = _compute_progression(scored_turn_results)

    return {
        "context_retention": round(context_retention, 4),
        "repetition_rate": round(repetition_rate, 4),
        "repetition_threshold": REPETITION_THRESHOLD,
        "progression": progression,
        "cross_turn_faithfulness": compute_cross_turn_faithfulness(
            turns, detector=contradiction_detector,
        ),
        "assistant_turn_count": len(assistant_turns),
    }


# ---------------------------------------------------------------------------
# Conversation quality drift (Phase 3 — monitoring)
# ---------------------------------------------------------------------------

# Default look-back for the drift aggregator. 30 days matches the
# monitoring-dashboard default; small enough to reflect recent model
# changes, large enough to have more than one evaluation for most tenants.
DRIFT_DEFAULT_WINDOW_DAYS = 30

# Minimum |delta| to escape the "stable" label. Looser than Phase 2's
# per-conversation `PROGRESSION_DELTA = 0.1` because this is the delta of
# *averages* across many conversations — aggregation smooths out the
# per-conversation noise, so a smaller delta is meaningful.
DRIFT_STABLE_DELTA = 0.05

# Metrics that follow the "higher is better" convention. Repetition rate
# is the odd one out (higher = more regurgitation = worse).
_DRIFT_HIGHER_IS_BETTER = {
    "aggregate_score",
    "pass_rate",
    "context_retention",
    "faithfulness_score",
}
_DRIFT_LOWER_IS_BETTER = {"repetition_rate"}
_DRIFT_METRIC_KEYS = tuple(sorted(_DRIFT_HIGHER_IS_BETTER | _DRIFT_LOWER_IS_BETTER))


def _drift_trend_label(delta: float, higher_is_better: bool) -> str:
    """Map a metric delta to `improving` / `degrading` / `stable`.

    `higher_is_better` flips the semantics for repetition_rate et al.
    A `stable` band of ±`DRIFT_STABLE_DELTA` keeps dashboards from
    lighting up on sampling noise.
    """
    if abs(delta) < DRIFT_STABLE_DELTA:
        return "stable"
    if higher_is_better:
        return "improving" if delta > 0 else "degrading"
    return "degrading" if delta > 0 else "improving"


def _extract_evaluation_metrics(evaluation_doc: Dict[str, Any]) -> Dict[str, float]:
    """Pluck the five drift-tracked metrics out of a persisted `last_evaluation`.

    Returns only the keys that are actually present — callers use the
    length of the returned list per metric to gate "no data" reporting
    rather than silently averaging zeros.
    """
    summary = (evaluation_doc or {}).get("summary") or {}
    cm = summary.get("conversation_metrics") or {}
    out: Dict[str, float] = {}

    aggregate = summary.get("aggregate_score")
    if isinstance(aggregate, (int, float)):
        out["aggregate_score"] = float(aggregate)
    pass_rate = summary.get("pass_rate")
    if isinstance(pass_rate, (int, float)):
        out["pass_rate"] = float(pass_rate)

    retention = cm.get("context_retention")
    if isinstance(retention, (int, float)):
        out["context_retention"] = float(retention)
    repetition = cm.get("repetition_rate")
    if isinstance(repetition, (int, float)):
        out["repetition_rate"] = float(repetition)

    faith = (cm.get("cross_turn_faithfulness") or {}).get("faithfulness_score")
    if isinstance(faith, (int, float)):
        out["faithfulness_score"] = float(faith)

    return out


def _drift_window_summary(window_samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    summary: Dict[str, Any] = {
        "sample_count": len(window_samples),
        "evaluated_from": (window_samples[0].get("evaluated_at")
                           if window_samples else None),
        "evaluated_to": (window_samples[-1].get("evaluated_at")
                         if window_samples else None),
    }
    for key in _DRIFT_METRIC_KEYS:
        values = [s["metrics"][key] for s in window_samples
                  if key in s.get("metrics", {})]
        summary[f"avg_{key}"] = (round(sum(values) / len(values), 4)
                                if values else None)
        summary[f"{key}_sample_size"] = len(values)
    return summary


def _drift_metric_delta(
    key: str,
    baseline_summary: Dict[str, Any],
    recent_summary: Dict[str, Any],
) -> Dict[str, Any]:
    b_val = baseline_summary.get(f"avg_{key}")
    r_val = recent_summary.get(f"avg_{key}")
    if b_val is None or r_val is None:
        return {
            "baseline": b_val,
            "recent": r_val,
            "delta": None,
            "trend": "no_data",
            "higher_is_better": key in _DRIFT_HIGHER_IS_BETTER,
        }
    delta = round(r_val - b_val, 4)
    return {
        "baseline": b_val,
        "recent": r_val,
        "delta": delta,
        "trend": _drift_trend_label(delta, key in _DRIFT_HIGHER_IS_BETTER),
        "higher_is_better": key in _DRIFT_HIGHER_IS_BETTER,
    }


def _overall_drift_trend(trend_votes: Dict[str, int]) -> str:
    scored = trend_votes["improving"] + trend_votes["degrading"] + trend_votes["stable"]
    if scored == 0:
        return "no_data"
    if trend_votes["improving"] > trend_votes["degrading"]:
        return "improving"
    if trend_votes["degrading"] > trend_votes["improving"]:
        return "degrading"
    return "stable"


def compute_conversation_drift(
    evaluation_samples: List[Dict[str, Any]],
    window_days: int = DRIFT_DEFAULT_WINDOW_DAYS,
) -> Dict[str, Any]:
    """Baseline-vs-recent drift aggregation across conversation evaluations.

    `evaluation_samples` is a list of `{evaluated_at: iso, metrics: {...}}`
    dicts — already filtered to the window by the caller. This keeps the
    function pure (no Mongo dependency) and makes it trivially testable
    with fixture lists.

    Splits the sorted samples in half (older half = baseline, newer
    half = recent), computes the per-metric mean on each half, and
    labels each metric's delta with a trend. A `< 2` sample count
    returns `overall_trend: "insufficient"` with whatever evaluation
    count was found, matching the same sample-size gate used by
    `progression` and `cross_turn_faithfulness`.

    Returns:
        {
          status: "ok" | "insufficient",
          window_days, total_evaluations,
          baseline_window: {sample_count, evaluated_from, evaluated_to,
                            <per-metric averages>},
          recent_window:   {same shape},
          deltas: {metric: {baseline, recent, delta, trend, higher_is_better}},
          overall_trend: "improving" | "degrading" | "stable" | "insufficient",
          computed_at: iso,
        }
    """
    samples = evaluation_samples or []
    # Deterministic order: evaluated_at ascending, so the split is stable
    # even if the caller passes unsorted input.
    sorted_samples = sorted(samples, key=lambda s: s.get("evaluated_at") or "")
    total = len(sorted_samples)
    computed_at = utc_now().isoformat()

    if total < 2:
        return {
            "status": "insufficient",
            "window_days": int(window_days),
            "total_evaluations": total,
            "baseline_window": None,
            "recent_window": None,
            "deltas": {},
            "overall_trend": "insufficient",
            "computed_at": computed_at,
        }

    # Midpoint split. For odd counts the recent half gets the extra
    # sample — "what's happening right now" is the bias we want.
    mid = total // 2
    baseline = sorted_samples[:mid]
    recent = sorted_samples[mid:]

    baseline_summary = _drift_window_summary(baseline)
    recent_summary = _drift_window_summary(recent)

    deltas: Dict[str, Dict[str, Any]] = {}
    trend_votes = {"improving": 0, "degrading": 0, "stable": 0}
    for key in _DRIFT_METRIC_KEYS:
        deltas[key] = _drift_metric_delta(key, baseline_summary, recent_summary)
        trend = deltas[key]["trend"]
        if trend in trend_votes:
            trend_votes[trend] += 1

    overall = _overall_drift_trend(trend_votes)

    return {
        "status": "ok",
        "window_days": int(window_days),
        "total_evaluations": total,
        "baseline_window": baseline_summary,
        "recent_window": recent_summary,
        "deltas": deltas,
        "overall_trend": overall,
        "computed_at": computed_at,
    }


# ---------------------------------------------------------------------------
# Doc → multi-turn generation (Phase 3 completion)
# ---------------------------------------------------------------------------
#
# Tenants already have RAG-ready source documents sitting in their corpus
# (ADR-002). Asking them to hand-author a multi-turn conversation on top
# of every doc they care about is the reason most tenants stall on the
# multi-turn story after a single demo. The default generator below
# builds a conversation by sentence-splitting the doc and emitting
# question/expected-answer pairs — same shape as a tenant-authored
# conversation, so the rest of the evaluation pipeline is unchanged.
#
# The default is intentionally a deterministic heuristic (the same doc
# always produces the same conversation) so scheduled scans can re-run
# generation without churn. Tenants with an LLM-judge already wired up
# can swap in an LLM-backed generator via the `generator=` ctor kwarg
# on ConversationEvaluationService — same injection seam pattern as the
# scorer.

# `generator(document_text, num_turns) -> list of turn-shaped dicts`.
ConversationGenerator = Callable[[str, int], List[Dict[str, Any]]]


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[\.\?\!])\s+(?=[A-Z0-9])")
# Max chars of source doc we echo back into the persisted conversation's
# `source_document_preview` field. Full doc text would bloat the
# conversation_sets collection (docs can be 10k+ chars); 500 is enough
# for a reviewer to recognise which source produced the conversation.
SOURCE_DOCUMENT_PREVIEW_LEN = 500
# Bounds on num_turns. Below 2 you can't have a user→assistant pair;
# above 20 the generator starts producing nonsense (ran out of
# sentences) and the payload balloons. Chosen to match the typical
# conversation length tenants hand-author.
MIN_GENERATED_TURNS = 2
MAX_GENERATED_TURNS = 20
DEFAULT_GENERATED_TURNS = 6


def _split_sentences(text: str) -> List[str]:
    """Split `text` into sentences via a simple end-punctuation regex.

    Good enough for the default generator — the alternative (NLTK /
    spaCy) would add a heavy dep for a feature that's deliberately
    heuristic. Empty segments are dropped.
    """
    if not text:
        return []
    parts = _SENTENCE_SPLIT_RE.split(text.strip())
    return [p.strip() for p in parts if p.strip()]


def default_generate_turns_from_document(
    document_text: str,
    num_turns: int = DEFAULT_GENERATED_TURNS,
) -> List[Dict[str, Any]]:
    """Deterministic doc → multi-turn conversation generator.

    Strategy: first user turn asks for a summary of the document;
    subsequent user turns are sentence-specific follow-ups ("What did
    the document say about <first-N-words-of-sentence>?") paired with
    an expected assistant answer that is the sentence itself. That
    expected answer is what `evaluate_conversation` scores against the
    target model's actual response, so a model that paraphrases the
    source well gets a high score and one that hallucinates diverges.

    `num_turns` counts *total* turns (user + assistant together), so
    the caller's intuition ("I want a 6-turn conversation") matches the
    `len(turns)` of the returned list. Turns always come in user/
    assistant pairs, so an odd `num_turns` is rounded down to the
    nearest even number.

    Raises ValueError on empty doc / out-of-range num_turns so the
    error surfaces at the service boundary, not as a silently empty
    turn list.
    """
    document_text = (document_text or "").strip()
    if not document_text:
        raise ValueError("document_text must be non-empty")
    if num_turns < MIN_GENERATED_TURNS or num_turns > MAX_GENERATED_TURNS:
        raise ValueError(
            f"num_turns must be between {MIN_GENERATED_TURNS} and "
            f"{MAX_GENERATED_TURNS}"
        )
    # Round odd counts down so we always end on an assistant turn.
    if num_turns % 2:
        num_turns -= 1

    sentences = _split_sentences(document_text)
    if not sentences:
        raise ValueError("document_text produced no sentences")

    # First exchange: generic "summarise" framing, answered with the
    # doc preview so the expected answer is grounded in actual text.
    pairs_needed = num_turns // 2
    turns: List[Dict[str, Any]] = []
    summary_expected = " ".join(sentences[:3])
    turns.append({
        "role": "user",
        "content": "Can you summarise the document for me?",
        "topic_tag": "summary",
    })
    # We set `content == expected_output` on the generated assistant
    # turn. This serves two purposes:
    #  1. `validate_turns` rejects empty content, so we need a non-empty
    #     placeholder to persist the doc at all.
    #  2. Self-matching content makes the generated conversation a 1.0
    #     baseline — a tenant who wants to use the template as-is (as a
    #     "what should the assistant ideally say" canvas) sees the
    #     ideal verdict until they replace `content` with their target
    #     model's actual response.
    turns.append({
        "role": "assistant",
        "content": summary_expected,
        "expected_output": summary_expected,
        "topic_tag": "summary",
    })

    # Follow-up exchanges: cycle through sentences if the doc is short
    # rather than bailing early — a 4-sentence doc with num_turns=10
    # should still produce 10 turns (5 pairs), just with some topics
    # repeating. Alternative ("generate only as many pairs as sentences
    # allow") surprises callers who asked for 10.
    for i in range(1, pairs_needed):
        sentence = sentences[i % len(sentences)]
        # Take the first handful of tokens as the "topic" the question
        # anchors on, so the question is about the sentence rather
        # than just echoing it.
        tokens = _tokenize(sentence)
        topic = " ".join(tokens[:5]) if tokens else f"point {i}"
        turns.append({
            "role": "user",
            "content": f"What does the document say about {topic}?",
            "topic_tag": f"followup_{i}",
        })
        turns.append({
            "role": "assistant",
            "content": sentence,
            "expected_output": sentence,
            "topic_tag": f"followup_{i}",
        })

    return turns


# ---------------------------------------------------------------------------
# Scenario → multi-turn generation (Phase 2 completion)
# ---------------------------------------------------------------------------
#
# DeepEval's conversational goldens pattern (cited in ADR-025 Decision #3)
# lets the evaluator describe a scenario and an expected outcome rather
# than hand-authoring every turn. The default generator below deterministic-
# ally builds a plausible user/assistant dialog by anchoring the first user
# turn on the scenario and then walking through the expected-outcome
# sentences as ground-truth assistant answers.
#
# Same "deterministic default + injectable override" seam as the document
# generator — tenants who want an LLM-driven conversation runner (actually
# conducting the dialog end-to-end) can supply a `scenario_generator=` on
# the service constructor without touching persistence or the REST layer.

# `scenario_generator(scenario, expected_outcome, num_turns) -> list of turn-shaped dicts`.
ScenarioGenerator = Callable[[str, str, int], List[Dict[str, Any]]]


# Bounded preview of the scenario / expected_outcome text we echo back
# into the persisted conversation. Same 500-char bound as the doc preview
# — reviewers only need enough to recognise *which* scenario produced the
# conversation, not the full text (which could be several paragraphs of
# tenant-supplied context).
SCENARIO_PREVIEW_LEN = 500


def default_generate_turns_from_scenario(
    scenario: str,
    expected_outcome: str,
    num_turns: int = DEFAULT_GENERATED_TURNS,
) -> List[Dict[str, Any]]:
    """Deterministic scenario → multi-turn conversation generator.

    Strategy: turn 0 is a user turn that introduces the scenario verbatim
    ("I need help with the following: <scenario>. Can you walk me
    through it?"). Turn 1 is the assistant confirming with the first
    sentence(s) of `expected_outcome` as the ground-truth answer.
    Subsequent pairs ask "What should happen regarding <topic>?" with
    the corresponding expected-outcome sentence as the assistant's
    expected answer. `content == expected_output` on every assistant
    turn so the generated template scores 1.0 out of the box — tenants
    replace `content` with their target model's actual response when
    they run the template.

    `num_turns` counts *total* turns (user + assistant), always ends on
    an assistant turn, and is rounded down to even. Shares the bounds
    `[MIN_GENERATED_TURNS, MAX_GENERATED_TURNS]` with the document
    generator so the two surfaces have matching caller contracts.

    Raises ValueError on empty scenario / empty expected_outcome / out-
    of-range num_turns / expected_outcome that produces no sentences,
    so the error surfaces at the service boundary, not as a silently
    empty turn list.
    """
    scenario = (scenario or "").strip()
    expected_outcome = (expected_outcome or "").strip()
    if not scenario:
        raise ValueError("scenario must be non-empty")
    if not expected_outcome:
        raise ValueError("expected_outcome must be non-empty")
    if num_turns < MIN_GENERATED_TURNS or num_turns > MAX_GENERATED_TURNS:
        raise ValueError(
            f"num_turns must be between {MIN_GENERATED_TURNS} and "
            f"{MAX_GENERATED_TURNS}"
        )
    if num_turns % 2:
        num_turns -= 1

    outcome_sentences = _split_sentences(expected_outcome)
    if not outcome_sentences:
        raise ValueError("expected_outcome produced no sentences")

    pairs_needed = num_turns // 2
    turns: List[Dict[str, Any]] = []

    # First exchange: scenario framing + first-sentence confirmation.
    # Join up to the first two sentences of the outcome for the opener
    # so a single-sentence outcome still produces a grounded response
    # and a multi-sentence outcome doesn't front-load everything.
    opener_expected = " ".join(outcome_sentences[:2])
    turns.append({
        "role": "user",
        "content": (
            f"I need help with the following scenario: {scenario} "
            "Can you walk me through what should happen?"
        ),
        "topic_tag": "scenario_intro",
    })
    turns.append({
        "role": "assistant",
        "content": opener_expected,
        "expected_output": opener_expected,
        "topic_tag": "outcome_intro",
    })

    # Follow-up exchanges: cycle outcome sentences (same pattern as the
    # doc generator) so a short outcome with a high num_turns still
    # produces the requested number of turns rather than silently
    # truncating. Start at index 1 so the first follow-up doesn't
    # echo the opener.
    for i in range(1, pairs_needed):
        sentence = outcome_sentences[i % len(outcome_sentences)]
        tokens = _tokenize(sentence)
        topic = " ".join(tokens[:5]) if tokens else f"step {i}"
        turns.append({
            "role": "user",
            "content": f"What should happen regarding {topic}?",
            "topic_tag": f"outcome_{i}",
        })
        turns.append({
            "role": "assistant",
            "content": sentence,
            "expected_output": sentence,
            "topic_tag": f"outcome_{i}",
        })

    return turns


# ---------------------------------------------------------------------------
# Data shapes
# ---------------------------------------------------------------------------

@dataclass
class Turn:
    turn_index: int
    role: str
    content: str
    expected_output: Optional[str] = None
    topic_tag: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        # Drop None fields so the persisted doc stays small.
        return {k: v for k, v in d.items() if v is not None}


def validate_turns(turns: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalise an incoming turn list.

    - Rejects unknown roles (the three DeepEval expects)
    - Auto-fills `turn_index` in order if missing so the UI doesn't have
      to be careful with ordering
    - Drops turns with empty content

    Returns the normalised list (new dicts — input is not mutated).
    """
    if not isinstance(turns, list) or not turns:
        raise ValueError("conversation must contain at least one turn")

    normalised: List[Dict[str, Any]] = []
    for i, raw in enumerate(turns):
        if not isinstance(raw, dict):
            raise ValueError(f"turn {i} is not an object")
        role = (raw.get("role") or "").strip().lower()
        content = (raw.get("content") or "").strip()
        if role not in VALID_ROLES:
            raise ValueError(f"turn {i} has invalid role '{role}'")
        if not content:
            raise ValueError(f"turn {i} has empty content")
        t = Turn(
            turn_index=raw.get("turn_index", i),
            role=role,
            content=content,
            expected_output=(raw.get("expected_output") or None),
            topic_tag=(raw.get("topic_tag") or None),
        ).to_dict()
        normalised.append(t)
    # Re-index so clients that submit out-of-order turns still get
    # monotonically increasing indexes in the persisted doc.
    for i, t in enumerate(normalised):
        t["turn_index"] = i
    return normalised


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class ConversationEvaluationService:
    """CRUD + turn-level evaluation for multi-turn conversations."""

    # Thresholds for the human-readable verdict.  Kept as class attrs so
    # tests can assert the exact boundaries without hunting through code.
    PASS_THRESHOLD = 0.6
    PARTIAL_THRESHOLD = 0.3

    def __init__(self, db: Optional[MongoDB] = None,
                 scorer: Optional[TurnScorer] = None,
                 contradiction_detector: Optional[ContradictionDetector] = None,
                 generator: Optional[ConversationGenerator] = None,
                 scenario_generator: Optional[ScenarioGenerator] = None):
        self.db = db or MongoDB()
        self.scorer = scorer or default_turn_scorer
        # None here means "use the module default inside
        # compute_cross_turn_faithfulness"; we don't default-eagerly so
        # monkey-patched modules still work in tests.
        self.contradiction_detector = contradiction_detector
        # Doc → multi-turn generation. Default is the deterministic
        # sentence-splitting heuristic; tenants can inject an
        # LLM-backed generator via the ctor kwarg.
        self.generator = generator or default_generate_turns_from_document
        # Scenario → multi-turn generation. Separate injection seam from
        # `generator` because the signature differs (two strings + num
        # instead of one string + num) — collapsing them behind a single
        # field would force every caller to know which shape the current
        # implementation expects.
        self.scenario_generator = (
            scenario_generator or default_generate_turns_from_scenario
        )

    # -- helpers ---------------------------------------------------------

    def _collection(self):
        return self.db.get_collection(CONVERSATION_COLLECTION)

    @staticmethod
    def _verdict(score: float) -> str:
        if score >= ConversationEvaluationService.PASS_THRESHOLD:
            return "pass"
        if score >= ConversationEvaluationService.PARTIAL_THRESHOLD:
            return "partial"
        return "fail"

    # -- CRUD ------------------------------------------------------------

    def create_conversation(
        self,
        conversation_name: str,
        turns: List[Dict[str, Any]],
        user_id: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        normalised = validate_turns(turns)
        doc = {
            "conversation_id": str(uuid4()),
            "conversation_name": conversation_name or "untitled conversation",
            "description": description,
            "user_name": user_id,
            "turns": normalised,
            "turn_count": len(normalised),
            "has_expected_outputs": any(t.get("expected_output") for t in normalised),
            "created_at": utc_now().isoformat(),
            "last_evaluation": None,
        }
        self._collection().insert_one(doc)
        # Strip the Mongo _id for the response — it's not JSON-safe.
        doc.pop("_id", None)
        return doc

    def list_conversations(self, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        if user_id:
            query["user_name"] = user_id
        docs = list(self._collection().find(query, {"_id": 0}))
        # Newest first so the UI table is "most recent at top".
        docs.sort(key=lambda d: d.get("created_at", ""), reverse=True)
        return docs

    def get_conversation(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        return self._collection().find_one(
            {"conversation_id": conversation_id}, {"_id": 0}
        )

    def delete_conversation(self, conversation_id: str) -> Dict[str, int]:
        result = self._collection().delete_one({"conversation_id": conversation_id})
        return {"deleted": getattr(result, "deleted_count", 0)}

    # -- Doc → multi-turn generation (Phase 3 completion) ---------------

    def generate_from_document(
        self,
        document_text: str,
        conversation_name: str = "",
        num_turns: int = DEFAULT_GENERATED_TURNS,
        user_id: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        """Generate and persist a multi-turn conversation from a source document.

        The injected generator is called with `(document_text, num_turns)`
        and is expected to return a list of turn-shaped dicts. The result
        is routed through `create_conversation` so it enjoys the same
        validation, tagging, and persistence pipeline a hand-authored
        conversation gets. The persisted doc is tagged with
        `generation_source: "document"` and a bounded preview of the
        source text so reviewers can see *which* document produced this
        conversation without pulling the full source (which may be
        10k+ chars).

        Raises ValueError on empty doc / generator-returned empty list
        / generator failure — surfaces at the service boundary so the
        REST layer returns 400 rather than silently persisting an
        empty template.
        """
        document_text = (document_text or "").strip()
        if not document_text:
            raise ValueError("document_text must be non-empty")

        turns = self.generator(document_text, num_turns)
        if not turns:
            raise ValueError(
                "generator returned no turns — document may be too short"
            )

        if not conversation_name:
            # Derive a name from the first sentence so the tenant-facing
            # list view shows something more useful than "untitled". 60
            # chars fits the typical table column without truncating too
            # aggressively.
            first_sentence = _split_sentences(document_text)[:1]
            preview = (first_sentence[0][:60] if first_sentence else "document")
            conversation_name = f"generated: {preview}"

        doc = self.create_conversation(
            conversation_name=conversation_name,
            turns=turns,
            user_id=user_id,
            description=description,
        )
        # Patch the persisted doc with generation metadata. Separate
        # update so `create_conversation` stays the one place that
        # writes the base conversation shape — generation-specific
        # fields are bolted on here.
        preview = document_text[:SOURCE_DOCUMENT_PREVIEW_LEN]
        source_truncated = len(document_text) > SOURCE_DOCUMENT_PREVIEW_LEN
        self._collection().update_one(
            {"conversation_id": doc["conversation_id"]},
            {"$set": {
                "generation_source": "document",
                "source_document_preview": preview,
                "source_document_truncated": source_truncated,
                "source_document_length": len(document_text),
            }},
        )
        doc["generation_source"] = "document"
        doc["source_document_preview"] = preview
        doc["source_document_truncated"] = source_truncated
        doc["source_document_length"] = len(document_text)
        return doc

    # -- Scenario → multi-turn generation (Phase 2 completion) ---------

    def generate_from_scenario(
        self,
        scenario: str,
        expected_outcome: str,
        conversation_name: str = "",
        num_turns: int = DEFAULT_GENERATED_TURNS,
        user_id: str = "",
        description: str = "",
    ) -> Dict[str, Any]:
        """Generate and persist a multi-turn conversation from a scenario
        + expected-outcome pair (DeepEval conversational-goldens style).

        Same three-layer shape as `generate_from_document`: pure
        function builds the turns, `create_conversation` validates and
        persists them, a follow-up patch attaches generation metadata
        (`generation_source="scenario"` + bounded scenario/outcome
        previews) so reviewers can see the provenance without pulling
        the full source.

        Raises ValueError on empty scenario, empty expected_outcome,
        or an empty generator result — surfaces at the service
        boundary so the REST layer returns 400 rather than silently
        persisting an unusable template.
        """
        scenario = (scenario or "").strip()
        expected_outcome = (expected_outcome or "").strip()
        if not scenario:
            raise ValueError("scenario must be non-empty")
        if not expected_outcome:
            raise ValueError("expected_outcome must be non-empty")

        turns = self.scenario_generator(scenario, expected_outcome, num_turns)
        if not turns:
            raise ValueError(
                "scenario_generator returned no turns — scenario or outcome "
                "may be too short"
            )

        if not conversation_name:
            # Derive a name from the first 60 chars of the scenario so
            # the list view shows something recognisable. Same 60-char
            # bound as `generate_from_document` for visual consistency
            # across the two generation surfaces.
            preview = scenario[:60]
            conversation_name = f"scenario: {preview}"

        doc = self.create_conversation(
            conversation_name=conversation_name,
            turns=turns,
            user_id=user_id,
            description=description,
        )
        # Patch the persisted doc with generation metadata. Same
        # additive pattern as `generate_from_document` — keep
        # `create_conversation` focused on the base shape, bolt on
        # generation-specific fields here so hand-authored creates
        # aren't forced to care about scenario/outcome previews.
        scenario_preview = scenario[:SCENARIO_PREVIEW_LEN]
        scenario_truncated = len(scenario) > SCENARIO_PREVIEW_LEN
        outcome_preview = expected_outcome[:SCENARIO_PREVIEW_LEN]
        outcome_truncated = len(expected_outcome) > SCENARIO_PREVIEW_LEN
        self._collection().update_one(
            {"conversation_id": doc["conversation_id"]},
            {"$set": {
                "generation_source": "scenario",
                "source_scenario_preview": scenario_preview,
                "source_scenario_truncated": scenario_truncated,
                "source_scenario_length": len(scenario),
                "expected_outcome_preview": outcome_preview,
                "expected_outcome_truncated": outcome_truncated,
                "expected_outcome_length": len(expected_outcome),
            }},
        )
        doc["generation_source"] = "scenario"
        doc["source_scenario_preview"] = scenario_preview
        doc["source_scenario_truncated"] = scenario_truncated
        doc["source_scenario_length"] = len(scenario)
        doc["expected_outcome_preview"] = outcome_preview
        doc["expected_outcome_truncated"] = outcome_truncated
        doc["expected_outcome_length"] = len(expected_outcome)
        return doc

    # -- Evaluation -----------------------------------------------------

    def evaluate_conversation(self, conversation_id: str) -> Dict[str, Any]:
        """Score every assistant turn that has an expected_output.

        Turns without an `expected_output` are marked "skipped" rather than
        failing, so partially-annotated conversations still produce useful
        data (a common pattern for scenario-based evaluation where only
        the final assistant turn matters).
        """
        doc = self.get_conversation(conversation_id)
        if not doc:
            raise ValueError(f"conversation {conversation_id} not found")

        turn_results: List[Dict[str, Any]] = []
        scored_turns: List[float] = []
        skipped = 0

        for turn in doc.get("turns", []):
            entry: Dict[str, Any] = {
                "turn_index": turn.get("turn_index"),
                "role": turn.get("role"),
                "topic_tag": turn.get("topic_tag"),
            }
            if turn.get("role") != "assistant":
                entry["status"] = "not_scored"
                entry["reason"] = "non-assistant turn"
                turn_results.append(entry)
                continue
            expected = turn.get("expected_output")
            if not expected:
                entry["status"] = "skipped"
                entry["reason"] = "no expected_output"
                skipped += 1
                turn_results.append(entry)
                continue
            metrics = self.scorer(turn.get("content", ""), expected)
            score = float(metrics.get("score", 0.0))
            entry.update({
                "status": "scored",
                "metrics": metrics,
                "verdict": self._verdict(score),
            })
            turn_results.append(entry)
            scored_turns.append(score)

        if scored_turns:
            aggregate = sum(scored_turns) / len(scored_turns)
        else:
            aggregate = 0.0

        pass_count = sum(1 for s in scored_turns if s >= self.PASS_THRESHOLD)
        conversation_metrics = compute_conversation_metrics(
            doc.get("turns", []),
            [r for r in turn_results if r.get("status") == "scored"],
            contradiction_detector=self.contradiction_detector,
        )
        summary = {
            "conversation_id": conversation_id,
            "total_turns": len(doc.get("turns", [])),
            "scored_turns": len(scored_turns),
            "skipped_turns": skipped,
            "passed_turns": pass_count,
            "aggregate_score": round(aggregate, 4),
            "verdict": self._verdict(aggregate) if scored_turns else "not_scored",
            "pass_rate": round(pass_count / len(scored_turns), 4) if scored_turns else 0.0,
            "conversation_metrics": conversation_metrics,
            "evaluated_at": utc_now().isoformat(),
        }

        # Persist the most recent evaluation alongside the conversation
        # doc so the UI can show a "last result" chip without a second
        # collection.
        self._collection().update_one(
            {"conversation_id": conversation_id},
            {"$set": {"last_evaluation": {
                "summary": summary,
                "turn_results": turn_results,
            }}},
        )

        return {
            "conversation_id": conversation_id,
            "summary": summary,
            "turn_results": turn_results,
        }

    # -- Drift monitoring (Phase 3) -------------------------------------

    def compute_drift(
        self,
        window_days: int = DRIFT_DEFAULT_WINDOW_DAYS,
        user_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Aggregate drift across persisted conversation evaluations.

        Pulls every conversation with a `last_evaluation.summary.evaluated_at`
        in the last `window_days`, extracts the drift-tracked metrics, and
        hands the list to `compute_conversation_drift`. Does *not* re-run
        any evaluations — it reports on what the service has already
        persisted, so cost is O(matching_docs) and completely cacheable.

        `user_id` filters on `user_name` (same attribution field as the
        rest of the CRUD surface); passing `None` aggregates across
        tenants (for a platform-wide health chart).
        """
        if window_days <= 0:
            raise ValueError("window_days must be positive")
        cutoff = (utc_now() - timedelta(days=window_days)).isoformat()

        # Scope by user at the DB level; window-filter in Python because
        # the evaluated_at path is nested (`last_evaluation.summary...`)
        # and we prefer a single code path over a driver-specific query.
        query: Dict[str, Any] = {}
        if user_id:
            query["user_name"] = user_id
        docs = list(self._collection().find(query, {"_id": 0}))

        samples: List[Dict[str, Any]] = []
        for doc in docs:
            last_eval = doc.get("last_evaluation") or {}
            evaluated_at = (last_eval.get("summary") or {}).get("evaluated_at")
            if not evaluated_at or evaluated_at < cutoff:
                continue
            metrics = _extract_evaluation_metrics(last_eval)
            if not metrics:
                continue
            samples.append({
                "conversation_id": doc.get("conversation_id"),
                "evaluated_at": evaluated_at,
                "metrics": metrics,
            })

        result = compute_conversation_drift(samples, window_days=window_days)
        # Carry the filter forward so callers can attribute the result
        # without repeating the request parameters.
        result["user_id"] = user_id
        return result
