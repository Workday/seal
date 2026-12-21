"""Tests for the prompt optimization service (ADR-027 Phase 1 + Phase 2 start)."""
from __future__ import annotations

from typing import Any

import pytest

from services.prompt_optimization_service import (
    AGENT_DEFINITIONS_COLLECTION,
    FEW_SHOT_DIVERSITY_THRESHOLD,
    FEW_SHOT_MIN_SCORE,
    MAX_FEW_SHOT_EXAMPLES,
    SUGGESTION_MAX_CRITERIA,
    OptimizationCriterion,
    OptimizationSuggestion,
    PromptOptimizationService,
    compute_diff,
    default_best_versions_per_metric,
    default_compare_agent_versions,
    default_few_shot_bootstrapper,
    default_optimization_runs_timeline,
    default_prompt_optimizer,
    default_suggestion_from_evaluation,
    validate_criteria,
)


# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_TS_2026_04_29_10 = '2026-04-29T10:00:00'
_TS_2026_04_29_12 = '2026-04-29T12:00:00'
_TS_2026_04_29_11 = '2026-04-29T11:00:00'
_BE_WARMER_DOT = 'Be warmer.'
_Q_TWO_PLUS_TWO = 'What is 2+2?'
_TOO_HARSH = 'too harsh'
_LINE1_LINE2 = 'line1\nline2'
_BE_WARMER = 'Be warmer'
_V1_PROMPT = 'v1 prompt'

# ----------------------------------------------------------------------
# Criteria validation
# ----------------------------------------------------------------------

def test_validate_criteria_rejects_empty_list():
    with pytest.raises(ValueError):
        validate_criteria([])


def test_validate_criteria_rejects_missing_category():
    with pytest.raises(ValueError):
        validate_criteria([{"description": "tone"}])


def test_validate_criteria_rejects_missing_description():
    with pytest.raises(ValueError):
        validate_criteria([{"category": "tone"}])


def test_validate_criteria_rejects_unknown_severity():
    with pytest.raises(ValueError):
        validate_criteria([
            {"category": "tone", "description": _TOO_HARSH, "severity": "blocker"}
        ])


def test_validate_criteria_normalises_severity_case():
    out = validate_criteria([
        {"category": "tone", "description": _TOO_HARSH, "severity": "HIGH"}
    ])
    assert out[0].severity == "high"


def test_validate_criteria_defaults_severity_to_medium():
    out = validate_criteria([{"category": "tone", "description": _TOO_HARSH}])
    assert out[0].severity == "medium"


# ----------------------------------------------------------------------
# Default optimizer
# ----------------------------------------------------------------------

def test_default_optimizer_appends_block():
    result = default_prompt_optimizer(
        "You are a helpful agent.",
        [OptimizationCriterion("tone", "Avoid being overly formal.")],
    )
    assert "Address the following violations" in result["optimized_prompt"]
    assert "tone" in result["optimized_prompt"]
    assert result["addressed_violations"] == ["tone"]
    assert result["strategy"] == "append_constraints"


def test_default_optimizer_sorts_by_severity():
    result = default_prompt_optimizer(
        "base",
        [
            OptimizationCriterion("low_priority", "low", severity="low"),
            OptimizationCriterion("blocker", "critical stuff", severity="critical"),
            OptimizationCriterion("middle", "medium stuff", severity="medium"),
        ],
    )
    # Critical first, then medium, then low.
    assert result["addressed_violations"] == ["blocker", "middle", "low_priority"]
    prompt = result["optimized_prompt"]
    assert prompt.index("blocker") < prompt.index("middle") < prompt.index("low_priority")


def test_default_optimizer_is_idempotent_on_rerun():
    """Re-running with the same criteria should not stack the block."""
    first = default_prompt_optimizer(
        "base prompt.",
        [OptimizationCriterion("tone", "Be friendly.")],
    )
    second = default_prompt_optimizer(
        first["optimized_prompt"],
        [OptimizationCriterion("tone", "Be friendly.")],
    )
    # Second run produces the same output as the first — the block is
    # stripped and re-appended.
    assert second["optimized_prompt"] == first["optimized_prompt"]
    # And only ONE occurrence of the header.
    assert second["optimized_prompt"].count("Address the following") == 1


def test_default_optimizer_with_empty_criteria_strips_block():
    primed = default_prompt_optimizer(
        "base",
        [OptimizationCriterion("tone", _BE_WARMER_DOT)],
    )
    stripped = default_prompt_optimizer(primed["optimized_prompt"], [])
    assert "Address the following" not in stripped["optimized_prompt"]
    assert stripped["addressed_violations"] == []


# ----------------------------------------------------------------------
# Diff
# ----------------------------------------------------------------------

def test_compute_diff_identical_is_all_unchanged():
    segments = compute_diff("a\nb\nc", "a\nb\nc")
    assert len(segments) == 1
    assert segments[0]["type"] == "unchanged"


def test_compute_diff_addition_only():
    segments = compute_diff("line1", _LINE1_LINE2)
    types = [s["type"] for s in segments]
    assert "added" in types
    added = [s["text"] for s in segments if s["type"] == "added"]
    assert added == ["line2"]


def test_compute_diff_removal_only():
    segments = compute_diff(_LINE1_LINE2, "line1")
    types = [s["type"] for s in segments]
    assert "removed" in types
    removed = [s["text"] for s in segments if s["type"] == "removed"]
    assert removed == ["line2"]


def test_compute_diff_replace():
    segments = compute_diff("line1\nold\nline3", "line1\nnew\nline3")
    types = [s["type"] for s in segments]
    # Replace surfaces as a removed + added pair.
    assert "removed" in types and "added" in types


# ----------------------------------------------------------------------
# Service — optimize_agent_definition
# ----------------------------------------------------------------------

def _seed(fake_db, prompt="You are an agent.", version=1):
    col = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)
    result = col.insert_one({
        "name": "Test Agent",
        "system_prompt": prompt,
        "version": version,
    })
    return str(result.inserted_id)


def test_optimize_updates_prompt_and_bumps_version(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT, "severity": "high"}],
        user_id="alice",
    )
    assert out["version"] == 2
    assert out["parent_version"] == 1
    assert _BE_WARMER in out["after"]
    assert _BE_WARMER not in out["before"]
    assert out["addressed_violations"] == ["tone"]
    assert out["strategy"] == "append_constraints"
    # Persisted: current doc reflects the new prompt and version.
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc["system_prompt"] == out["after"]
    assert doc["version"] == 2
    assert doc["parent_version"] == 1


def test_optimize_snapshots_prior_state(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, prompt="original prompt")
    svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    history = doc.get("optimization_history", [])
    assert len(history) == 1
    assert history[0]["system_prompt"] == "original prompt"
    assert history[0]["version"] == 1
    assert history[0]["optimization_source"] == "append_constraints"
    assert history[0]["optimization_metrics"]["addressed_violations"] == ["tone"]


def test_optimize_returns_diff_segments(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, prompt=_LINE1_LINE2)
    out = svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    assert isinstance(out["diff"], list)
    assert any(s["type"] == "added" for s in out["diff"])


def test_optimize_rejects_missing_definition(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.optimize_agent_definition(
            "does-not-exist",
            [{"category": "tone", "description": _BE_WARMER_DOT}],
        )


def test_optimize_rejects_empty_criteria(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    with pytest.raises(ValueError):
        svc.optimize_agent_definition(defn_id, [])


def test_optimize_uses_injected_optimizer(fake_db):
    calls = []

    def stub(prompt, criteria):
        calls.append((prompt, [c.category for c in criteria]))
        return {
            "optimized_prompt": "REWRITTEN",
            "addressed_violations": ["all"],
            "strategy": "textgrad_stub",
        }

    svc = PromptOptimizationService(db=fake_db, optimizer=stub)
    defn_id = _seed(fake_db)
    out = svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    assert len(calls) == 1
    assert out["after"] == "REWRITTEN"
    assert out["strategy"] == "textgrad_stub"
    # The service trusts the optimizer's metadata so Phase 2 can report
    # whatever shape it wants.
    assert out["addressed_violations"] == ["all"]


def test_optimize_is_idempotent_when_re_run(fake_db):
    """Re-running with the same criteria should keep the current prompt
    stable while still recording a history entry each time — callers
    can tell the difference between 'we tried and nothing changed' and
    'we never ran'."""
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    first = svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    second = svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    # The system prompt is stable because the default optimizer strips
    # the prior block before re-appending.
    assert second["after"] == first["after"]
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc["system_prompt"] == first["after"]
    assert doc["version"] == 3  # two optimizations from v1
    assert len(doc.get("optimization_history", [])) == 2


# ----------------------------------------------------------------------
# Service — list_versions + revert_to_version
# ----------------------------------------------------------------------

def test_list_versions_returns_history(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, prompt=_V1_PROMPT)
    svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    listed = svc.list_versions(defn_id)
    assert listed["current_version"] == 2
    assert _BE_WARMER in listed["current_prompt"]
    assert len(listed["history"]) == 1
    assert listed["history"][0]["system_prompt"] == _V1_PROMPT


def test_list_versions_missing_definition_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_versions("does-not-exist")


def test_revert_restores_prior_prompt(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, prompt=_V1_PROMPT)
    svc.optimize_agent_definition(
        defn_id,
        [{"category": "tone", "description": _BE_WARMER_DOT}],
    )
    out = svc.revert_to_version(defn_id, target_version=1, user_id="alice")
    assert out["after"] == _V1_PROMPT
    assert out["strategy"] == "revert"
    assert out["version"] == 3  # v1 -> v2 (optimize) -> v3 (revert)
    # Current doc reflects the reverted prompt and the revert is
    # recorded in history.
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc["system_prompt"] == _V1_PROMPT
    assert len(doc["optimization_history"]) == 2


def test_revert_missing_version_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    with pytest.raises(ValueError):
        svc.revert_to_version(defn_id, target_version=99)


# ----------------------------------------------------------------------
# Phase 2 start — default_few_shot_bootstrapper
# ----------------------------------------------------------------------

def _cand(question, answer, score):
    return {"question": question, "answer": answer, "score": score}


def test_bootstrapper_filters_below_min_score():
    result = default_few_shot_bootstrapper(
        [
            _cand(_Q_TWO_PLUS_TWO, "4", 0.95),
            _cand("What is 3+3?", "6", 0.50),  # below default 0.7
            _cand("What is 5+5?", "10", 0.80),
        ],
        max_shots=3,
    )
    assert result["skipped_low_score"] == 1
    # Two survived the filter; diversity shouldn't skip them (disjoint numbers).
    assert len(result["selected_examples"]) == 2


def test_bootstrapper_ranks_by_score_desc():
    result = default_few_shot_bootstrapper(
        [
            _cand("alpha question", "A", 0.75),
            _cand("beta question", "B", 0.95),
            _cand("gamma question", "C", 0.85),
        ],
        max_shots=3,
        min_score=0.7,
    )
    scores = [c["score"] for c in result["selected_examples"]]
    assert scores == sorted(scores, reverse=True)
    assert result["selected_examples"][0]["answer"] == "B"


def test_bootstrapper_caps_at_max_shots():
    cands = [
        _cand(f"unique topic {i}", f"ans {i}", 0.9 - i * 0.01)
        for i in range(10)
    ]
    result = default_few_shot_bootstrapper(cands, max_shots=3, min_score=0.5)
    assert len(result["selected_examples"]) == 3
    assert result["candidate_count"] == 10


def test_bootstrapper_skips_near_duplicates():
    # Second candidate is a near-duplicate of the first — Jaccard should
    # sit above the default 0.7 threshold.
    result = default_few_shot_bootstrapper(
        [
            _cand("what is the capital of France", "Paris", 0.95),
            _cand("what is the capital of France please", "Paris", 0.90),
            _cand("what is the population of Mars", "zero", 0.85),
        ],
        max_shots=3,
        min_score=0.7,
    )
    selected_questions = [c["question"] for c in result["selected_examples"]]
    assert any("capital" in q for q in selected_questions)
    assert any("Mars" in q for q in selected_questions)
    # Only one of the two near-duplicate "capital of France" questions made it.
    assert sum(1 for q in selected_questions if "capital" in q) == 1
    assert result["skipped_duplicate"] == 1


def test_bootstrapper_empty_input_returns_empty_selection():
    # No candidates -> no exemplars, no crash.  The service layer
    # still catches empty lists before hitting the bootstrapper, but the
    # pure function has to be safe on its own.
    result = default_few_shot_bootstrapper([], max_shots=3)
    assert result["selected_examples"] == []
    assert result["candidate_count"] == 0


def test_bootstrapper_skips_malformed_candidates():
    # Missing question / answer / non-dict entries are silently
    # filtered — the validation message on the service layer is a
    # separate concern from the picker's robustness.
    result = default_few_shot_bootstrapper(
        [
            "not a dict",  # type: ignore[list-item]
            {"question": "", "answer": "A", "score": 0.9},
            {"question": "Q", "answer": "", "score": 0.9},
            {"question": "Real question", "answer": "Real answer", "score": 0.9},
        ],
        max_shots=3,
        min_score=0.5,
    )
    assert len(result["selected_examples"]) == 1
    assert result["selected_examples"][0]["question"] == "Real question"


def test_bootstrapper_is_deterministic_on_ties():
    # Two candidates with identical score — tie-break by question text
    # so repeated calls return the same order.
    cands = [
        _cand("zeta question", "Z", 0.9),
        _cand("alpha question", "A", 0.9),
    ]
    first = default_few_shot_bootstrapper(cands, max_shots=2, min_score=0.5)
    second = default_few_shot_bootstrapper(cands, max_shots=2, min_score=0.5)
    assert first["selected_examples"] == second["selected_examples"]
    # alpha sorts before zeta alphabetically.
    assert first["selected_examples"][0]["answer"] == "A"


# ----------------------------------------------------------------------
# Service — bootstrap_few_shot_examples
# ----------------------------------------------------------------------

def test_bootstrap_persists_examples_and_bumps_version(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            _cand(_Q_TWO_PLUS_TWO, "4", 0.95),
            _cand("What is the capital of France?", "Paris", 0.90),
        ],
        user_id="alice",
    )
    assert out["version"] == 2
    assert out["parent_version"] == 1
    assert len(out["selected_examples"]) == 2
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc["version"] == 2
    assert doc["few_shot_examples"] == out["selected_examples"]
    assert doc["last_optimization_source"] == "bootstrap_few_shot"


def test_bootstrap_records_history_entry(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand("Q", "A", 0.95)],
    )
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    history = doc.get("optimization_history", [])
    assert len(history) == 1
    assert history[0]["optimization_source"] == "bootstrap_few_shot"
    # Prior (empty) few-shot examples captured for audit trail.
    assert history[0]["few_shot_examples"] == []
    assert "run_metadata" in history[0]


def test_bootstrap_rejects_missing_definition(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.bootstrap_few_shot_examples(
            "does-not-exist",
            exemplar_candidates=[_cand("Q", "A", 0.95)],
        )


def test_bootstrap_rejects_empty_candidates(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    with pytest.raises(ValueError):
        svc.bootstrap_few_shot_examples(defn_id, exemplar_candidates=[])


def test_bootstrap_run_metadata_is_mlflow_shaped(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand("Q", "A", 0.95)],
        max_shots=5,
        min_score=0.8,
        diversity_threshold=0.6,
    )
    meta = out["run_metadata"]
    # MLflow shape: run_id + timestamps + params dict + metrics dict.
    assert set(meta.keys()) == {"run_id", "started_at", "completed_at", "params", "metrics"}
    assert meta["params"]["max_shots"] == 5
    assert meta["params"]["min_score"] == 0.8
    assert meta["params"]["diversity_threshold"] == 0.6
    # Metrics must be numeric-only so MLflow can log them as scalars.
    for v in meta["metrics"].values():
        assert isinstance(v, (int, float))
    assert meta["metrics"]["selected_count"] == 1.0
    assert meta["metrics"]["coverage_ratio"] == 1.0 / 5


def test_bootstrap_uses_injected_bootstrapper(fake_db):
    calls = []

    def stub(candidates, max_shots, min_score, diversity_threshold):
        calls.append((len(candidates), max_shots, min_score, diversity_threshold))
        return {
            "selected_examples": [{"question": "stub", "answer": "stub", "score": 1.0}],
            "strategy": "dspy_stub",
            "candidate_count": len(candidates),
            "skipped_low_score": 0,
            "skipped_duplicate": 0,
        }

    svc = PromptOptimizationService(db=fake_db, bootstrapper=stub)
    defn_id = _seed(fake_db)
    out = svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand("Q1", "A1", 0.9), _cand("Q2", "A2", 0.9)],
    )
    assert len(calls) == 1
    assert calls[0][0] == 2  # candidate count forwarded
    assert out["strategy"] == "dspy_stub"
    assert out["selected_examples"][0]["answer"] == "stub"


def test_bootstrap_second_run_replaces_previous_examples(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand(_Q_TWO_PLUS_TWO, "4", 0.95)],
    )
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand("What is 3+3?", "6", 0.95)],
    )
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    # Second run replaces (not appends) the current few_shot_examples —
    # history preserves the prior selection.
    assert len(doc["few_shot_examples"]) == 1
    assert doc["few_shot_examples"][0]["answer"] == "6"
    assert doc["version"] == 3
    history = doc.get("optimization_history", [])
    assert len(history) == 2
    # Second history entry snapshots the first run's selection.
    assert history[1]["few_shot_examples"][0]["answer"] == "4"


def test_bootstrap_coverage_ratio_reflects_underfilled_pool(fake_db):
    # Only 1 candidate passes min_score but max_shots=3 -> coverage 1/3.
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            _cand("one", "1", 0.95),
            _cand("two", "2", 0.50),
            _cand("three", "3", 0.40),
        ],
        max_shots=3,
        min_score=0.7,
    )
    assert out["run_metadata"]["metrics"]["coverage_ratio"] == pytest.approx(1 / 3)
    assert out["run_metadata"]["metrics"]["skipped_low_score"] == 2.0


# ----------------------------------------------------------------------
# Phase 3 start — default_suggestion_from_evaluation (pure function)
# ----------------------------------------------------------------------

def test_suggest_passing_rate_returns_no_action():
    # Pass rate above threshold → don't churn the prompt on green.
    out = default_suggestion_from_evaluation(
        {"pass_rate": 0.85, "metric_scores": {"accuracy": 0.55}},
        current_version=4,
    )
    assert out.should_optimize is False
    assert out.suggested_action == "no_action"
    assert out.triggering_metrics == []
    assert out.suggested_criteria == []
    assert out.confidence == 1.0
    # Even with a low accuracy score, we ignore it — the suite as a whole
    # passed, so an auto-optimization would be churn without signal.
    assert "no optimization recommended" in out.reason.lower()
    assert out.current_version == 4


def test_suggest_low_rate_with_metrics_recommends_optimize_with_criteria():
    # Scores picked to land inside severity buckets without floating-
    # point drift across the boundary (e.g. 0.6-0.45 != 0.15 in IEEE754).
    out = default_suggestion_from_evaluation(
        {
            "pass_rate": 0.40,
            "metric_scores": {
                "accuracy": 0.40,      # gap 0.20 → high
                "faithfulness": 0.58,  # gap 0.02 → low
                "tone": 0.75,          # not below min_metric_threshold
            },
        },
        current_version=2,
    )
    assert out.should_optimize is True
    assert out.suggested_action == "optimize_prompt"
    # Ordered lowest-score-first.
    assert out.triggering_metrics == ["accuracy", "faithfulness"]
    # Severity scales by gap.
    by_category = {c["category"]: c for c in out.suggested_criteria}
    assert by_category["accuracy"]["severity"] == "high"
    assert by_category["faithfulness"]["severity"] == "low"
    # Description is machine-readable enough to show in a diff.
    assert "metric accuracy scored 0.40" in by_category["accuracy"]["description"]


def test_suggest_low_rate_without_metrics_recommends_few_shot():
    # Pass rate is low but no metric crosses the min_metric_threshold:
    # that's the "variance / consistency" bucket — few-shot, not prompt.
    out = default_suggestion_from_evaluation(
        {"pass_rate": 0.45, "metric_scores": {"accuracy": 0.70}},
        current_version=1,
    )
    assert out.should_optimize is True
    assert out.suggested_action == "bootstrap_few_shot"
    assert out.triggering_metrics == []
    assert out.suggested_criteria == []
    # Confidence halved relative to optimize_prompt case because the
    # signal is coarser.
    assert 0.0 < out.confidence < 1.0


def test_suggest_confidence_scales_with_gap():
    narrow = default_suggestion_from_evaluation(
        {"pass_rate": 0.65, "metric_scores": {"accuracy": 0.55}},
        current_version=1,
    )
    wide = default_suggestion_from_evaluation(
        {"pass_rate": 0.20, "metric_scores": {"accuracy": 0.30}},
        current_version=1,
    )
    # (0.7-0.65)*2 = 0.10 vs (0.7-0.20)*2 = 1.00 (clamped).
    assert narrow.confidence < wide.confidence
    assert wide.confidence == 1.0


def test_suggest_rejects_out_of_range_pass_threshold():
    with pytest.raises(ValueError):
        default_suggestion_from_evaluation(
            {"pass_rate": 0.5}, pass_threshold=1.5
        )


def test_suggest_rejects_non_numeric_min_metric_threshold():
    bad_threshold: Any = "high"
    with pytest.raises(ValueError):
        default_suggestion_from_evaluation(
            {"pass_rate": 0.5}, min_metric_threshold=bad_threshold
        )


def test_suggest_rejects_non_numeric_pass_rate():
    with pytest.raises(ValueError):
        default_suggestion_from_evaluation({"pass_rate": "high"})


def test_suggest_rejects_bool_pass_rate():
    # bool is a subclass of int in Python — explicit guard keeps
    # `True` from slipping through as `1.0`.
    with pytest.raises(ValueError):
        default_suggestion_from_evaluation({"pass_rate": True})


def test_suggest_ignores_bool_in_metric_scores():
    # A boolean metric value shouldn't be coerced to 0.0 or 1.0; it's
    # indistinguishable from a typo, so the suggestion ignores it.
    out = default_suggestion_from_evaluation(
        {
            "pass_rate": 0.4,
            "metric_scores": {"weird_flag": True, "accuracy": 0.30},
        },
    )
    assert out.triggering_metrics == ["accuracy"]


def test_suggest_accepts_wrapped_score_shape():
    # Evaluation runner emits {metric: {"score": float, "reason": str}}.
    out = default_suggestion_from_evaluation(
        {
            "pass_rate": 0.4,
            "metric_scores": {
                "accuracy": {"score": 0.30, "reason": "x"},
                "faithfulness": {"score": 0.55, "reason": "y"},
            },
        },
    )
    assert out.triggering_metrics == ["accuracy", "faithfulness"]


def test_suggest_caps_criteria_at_max():
    # 7 below-threshold metrics → only SUGGESTION_MAX_CRITERIA kept.
    scores = {f"m{i}": 0.1 + 0.01 * i for i in range(7)}
    out = default_suggestion_from_evaluation(
        {"pass_rate": 0.1, "metric_scores": scores},
    )
    assert len(out.suggested_criteria) == SUGGESTION_MAX_CRITERIA
    # The lowest-scoring metrics are kept (m0..m4).
    assert out.triggering_metrics == [f"m{i}" for i in range(SUGGESTION_MAX_CRITERIA)]


def test_suggest_tie_breaks_alphabetically():
    # Two metrics tied at the same score — alphabetical order is
    # deterministic so the UI sees the same result on refresh.
    out = default_suggestion_from_evaluation(
        {
            "pass_rate": 0.3,
            "metric_scores": {"zulu": 0.2, "alpha": 0.2},
        },
    )
    assert out.triggering_metrics == ["alpha", "zulu"]


def test_suggestion_to_dict_round_trip():
    out = default_suggestion_from_evaluation({"pass_rate": 0.9}, current_version=3)
    d = out.to_dict()
    assert set(d.keys()) >= {
        "should_optimize",
        "confidence",
        "reason",
        "suggested_action",
        "triggering_metrics",
        "suggested_criteria",
        "pass_rate",
        "pass_threshold",
        "current_version",
    }
    assert d["current_version"] == 3
    assert isinstance(d["triggering_metrics"], list)


# ----------------------------------------------------------------------
# Phase 3 — service wrapper: suggest_from_evaluation
# ----------------------------------------------------------------------

def test_service_suggest_happy_path(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, version=7)
    out = svc.suggest_from_evaluation(
        defn_id,
        evaluation_summary={
            "pass_rate": 0.40,
            "metric_scores": {"accuracy": 0.45},
        },
    )
    # Returned as dict (JSON-ready for REST), not as a dataclass.
    assert isinstance(out, dict)
    assert out["definition_id"] == defn_id
    assert out["current_version"] == 7  # read off the current doc
    assert out["should_optimize"] is True
    assert out["suggested_action"] == "optimize_prompt"
    assert out["triggering_metrics"] == ["accuracy"]


def test_service_suggest_missing_definition_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError) as exc:
        svc.suggest_from_evaluation(
            "507f1f77bcf86cd799439099",
            evaluation_summary={"pass_rate": 0.4},
        )
    assert "not found" in str(exc.value)


def test_service_suggest_does_not_mutate_definition(fake_db):
    # suggest is read-only: it MUST NOT bump version, write history,
    # or touch system_prompt — the UI's "Apply & Re-run" button is
    # what issues the write by calling /optimize afterward.
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db, version=3)
    svc.suggest_from_evaluation(
        defn_id,
        evaluation_summary={
            "pass_rate": 0.30,
            "metric_scores": {"accuracy": 0.20},
        },
    )
    doc = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc["version"] == 3
    assert doc.get("optimization_history", []) == []
    # system_prompt unchanged from seed value
    assert doc["system_prompt"] == "You are an agent."


def test_service_suggest_forwards_thresholds(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    # Loose threshold (0.5) → a rate of 0.6 counts as passing.
    out = svc.suggest_from_evaluation(
        defn_id,
        evaluation_summary={
            "pass_rate": 0.60,
            "metric_scores": {"accuracy": 0.45},
        },
        pass_threshold=0.5,
        min_metric_threshold=0.5,
    )
    assert out["should_optimize"] is False
    assert out["pass_threshold"] == 0.5


# ----------------------------------------------------------------------
# Phase 3 version comparison — pure function
# ----------------------------------------------------------------------


def _snap(**kw):
    """Minimal snapshot builder for pure-function tests."""
    base = {
        "version": 1,
        "system_prompt": "",
        "few_shot_examples": [],
        "optimization_source": None,
        "optimization_metrics": {},
        "run_metadata": None,
        "created_at": None,
    }
    base.update(kw)
    return base


def test_compare_identical_snapshots_flags_identical():
    a = _snap(version=2, system_prompt="hello")
    b = _snap(version=2, system_prompt="hello")
    out = default_compare_agent_versions(a, b)
    assert out["identical"] is True
    # `prompt_diff` still renders the unchanged content so the UI can
    # display both panes — `identical=True` is what the UI keys off of.
    assert all(seg["type"] == "unchanged" for seg in out["prompt_diff"])
    assert out["few_shot_diff"]["added"] == []
    assert out["few_shot_diff"]["removed"] == []


def test_compare_reports_added_and_removed_lines():
    a = _snap(version=1, system_prompt="You are an agent.\nBe concise.")
    b = _snap(version=2, system_prompt="You are an agent.\nAlways cite sources.")
    out = default_compare_agent_versions(a, b)
    assert out["identical"] is False
    types = [seg["type"] for seg in out["prompt_diff"]]
    assert "removed" in types
    assert "added" in types


def test_compare_few_shot_added_removed_shared():
    a = _snap(version=1, few_shot_examples=[
        {"question": "Q1", "answer": "A1"},
        {"question": "Q2", "answer": "A2"},
    ])
    b = _snap(version=2, few_shot_examples=[
        {"question": "Q2", "answer": "A2 updated"},  # shared (same question)
        {"question": "Q3", "answer": "A3"},          # added
    ])
    out = default_compare_agent_versions(a, b)
    assert out["few_shot_diff"]["added"] == ["q3"]
    assert out["few_shot_diff"]["removed"] == ["q1"]
    assert out["few_shot_diff"]["shared"] == ["q2"]
    assert out["few_shot_diff"]["count_a"] == 2
    assert out["few_shot_diff"]["count_b"] == 2


def test_compare_few_shot_keys_are_case_and_whitespace_normalised():
    a = _snap(few_shot_examples=[{"question": "  What is 2+2?  ", "answer": "4"}])
    b = _snap(few_shot_examples=[{"question": "WHAT IS 2+2?", "answer": "4"}])
    out = default_compare_agent_versions(a, b)
    assert out["few_shot_diff"]["added"] == []
    assert out["few_shot_diff"]["removed"] == []
    assert out["few_shot_diff"]["shared"] == ["what is 2+2?"]


def test_compare_metric_deltas_higher_is_better_flagged_improved():
    a = _snap(version=1, run_metadata={"metrics": {"avg_score": 0.70}})
    b = _snap(version=2, run_metadata={"metrics": {"avg_score": 0.85}})
    out = default_compare_agent_versions(a, b)
    md = out["metric_deltas"]["avg_score"]
    assert md["delta"] == pytest.approx(0.15)
    assert md["improved"] is True


def test_compare_metric_deltas_lower_is_better_flagged_improved():
    # `skipped_low_score` going down is an improvement.
    a = _snap(version=1, run_metadata={"metrics": {"skipped_low_score": 7.0}})
    b = _snap(version=2, run_metadata={"metrics": {"skipped_low_score": 2.0}})
    out = default_compare_agent_versions(a, b)
    md = out["metric_deltas"]["skipped_low_score"]
    assert md["delta"] == pytest.approx(-5.0)
    assert md["improved"] is True


def test_compare_metric_deltas_unknown_metric_has_none_improved():
    a = _snap(run_metadata={"metrics": {"mystery": 1.0}})
    b = _snap(run_metadata={"metrics": {"mystery": 5.0}})
    out = default_compare_agent_versions(a, b)
    md = out["metric_deltas"]["mystery"]
    assert md["delta"] == pytest.approx(4.0)
    # Unknown direction — UI should render raw delta without colouring.
    assert md["improved"] is None


def test_compare_metric_deltas_zero_delta_not_improved():
    a = _snap(run_metadata={"metrics": {"avg_score": 0.8}})
    b = _snap(run_metadata={"metrics": {"avg_score": 0.8}})
    out = default_compare_agent_versions(a, b)
    assert out["metric_deltas"]["avg_score"]["improved"] is False


def test_compare_metric_deltas_missing_on_one_side_has_none_delta():
    a = _snap(run_metadata={"metrics": {"avg_score": 0.8}})
    b = _snap(run_metadata={"metrics": {}})
    out = default_compare_agent_versions(a, b)
    md = out["metric_deltas"]["avg_score"]
    assert md["a"] == pytest.approx(0.8)
    assert md["b"] is None
    assert md["delta"] is None
    assert md["improved"] is None


def test_compare_metrics_prefer_run_metadata_over_optimization_metrics():
    # `run_metadata.metrics` is the canonical MLflow shape; the
    # `optimization_metrics` fallback should only fill in gaps.
    a = _snap(
        run_metadata={"metrics": {"avg_score": 0.9}},
        optimization_metrics={"avg_score": 0.1, "extra": 0.5},
    )
    b = _snap(run_metadata={"metrics": {"avg_score": 0.95}})
    out = default_compare_agent_versions(a, b)
    assert out["metric_deltas"]["avg_score"]["a"] == pytest.approx(0.9)
    # `extra` came via the fallback on the A side only.
    assert "extra" in out["metric_deltas"]
    assert out["metric_deltas"]["extra"]["a"] == pytest.approx(0.5)


def test_compare_metrics_ignore_booleans():
    a = _snap(run_metadata={"metrics": {"succeeded": True, "avg_score": 0.8}})
    b = _snap(run_metadata={"metrics": {"succeeded": False, "avg_score": 0.9}})
    out = default_compare_agent_versions(a, b)
    assert "succeeded" not in out["metric_deltas"]
    assert "avg_score" in out["metric_deltas"]


def test_compare_time_delta_computed_when_both_timestamps_parseable():
    a = _snap(created_at=_TS_2026_04_29_10)
    b = _snap(created_at="2026-04-29T10:05:30")
    out = default_compare_agent_versions(a, b)
    assert out["time_delta_seconds"] == 330


def test_compare_time_delta_is_none_when_timestamp_missing():
    a = _snap(created_at=_TS_2026_04_29_10)
    b = _snap(created_at=None)
    out = default_compare_agent_versions(a, b)
    assert out["time_delta_seconds"] is None


def test_compare_time_delta_is_none_when_timestamp_unparseable():
    a = _snap(created_at="yesterday")
    b = _snap(created_at="today")
    out = default_compare_agent_versions(a, b)
    assert out["time_delta_seconds"] is None


def test_compare_echoes_version_numbers_and_sources():
    a = _snap(version=3, optimization_source="custom")
    b = _snap(version=5, optimization_source="bootstrap_few_shot")
    out = default_compare_agent_versions(a, b)
    assert out["version_a"] == 3
    assert out["version_b"] == 5
    assert out["source_a"] == "custom"
    assert out["source_b"] == "bootstrap_few_shot"


def test_compare_rejects_non_dict_snapshots():
    with pytest.raises(ValueError):
        default_compare_agent_versions(None, _snap())  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        default_compare_agent_versions(_snap(), "nope")  # type: ignore[arg-type]


def test_compare_tolerates_non_dict_examples_inside_lists():
    a = _snap(few_shot_examples=[{"question": "Q1", "answer": "A"}, "garbage", None])
    b = _snap(few_shot_examples=[{"question": "Q1", "answer": "A"}])
    out = default_compare_agent_versions(a, b)
    # `garbage` / None should be ignored, not blow up.
    assert out["few_shot_diff"]["shared"] == ["q1"]
    assert out["few_shot_diff"]["count_a"] == 1


# ----------------------------------------------------------------------
# Phase 3 version comparison — service-level
# ----------------------------------------------------------------------


def test_service_compare_missing_definition_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.compare_versions("does-not-exist", version_a=1, version_b=1)


def test_service_compare_unknown_version_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    with pytest.raises(ValueError):
        svc.compare_versions(defn_id, version_a=1, version_b=99)


def test_service_compare_non_integer_version_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    bad_version: Any = "first"
    with pytest.raises(ValueError):
        svc.compare_versions(defn_id, version_a=bad_version, version_b=1)


def test_service_compare_head_against_history(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    # Optimize once — creates v1 snapshot in history, v2 on head.
    svc.optimize_agent_definition(
        defn_id,
        criteria=[{"category": "tone", "description": "be concise"}],
    )
    out = svc.compare_versions(defn_id, version_a=1, version_b=2)
    assert out["version_a"] == 1
    assert out["version_b"] == 2
    assert out["identical"] is False
    assert out["definition_id"] == defn_id
    # v2 is the head — `source_b` is whatever strategy the default
    # optimizer reports (`append_constraints` for the in-tree default).
    assert out["source_b"] == "append_constraints"


def test_service_compare_same_version_is_identical(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.compare_versions(defn_id, version_a=1, version_b=1)
    assert out["identical"] is True
    assert all(seg["type"] == "unchanged" for seg in out["prompt_diff"])
    assert out["few_shot_diff"]["added"] == []


def test_service_compare_bootstrap_history_vs_head(fake_db):
    """Bootstrap-then-compare exercises the few_shot_examples path
    end-to-end: v1 has no examples, v2 has the bootstrapped set."""
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[_cand("Q1", "A1", 0.95), _cand("Q2", "A2", 0.90)],
    )
    out = svc.compare_versions(defn_id, version_a=1, version_b=2)
    # v1 had zero examples → both Q1 and Q2 show as "added" at v2.
    assert set(out["few_shot_diff"]["added"]) == {"q1", "q2"}
    assert out["few_shot_diff"]["removed"] == []
    assert out["few_shot_diff"]["count_a"] == 0
    assert out["few_shot_diff"]["count_b"] == 2


def test_service_compare_does_not_mutate_definition(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.optimize_agent_definition(
        defn_id,
        criteria=[{"category": "tone", "description": "be concise"}],
    )
    doc_before = dict(fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0])
    svc.compare_versions(defn_id, version_a=1, version_b=2)
    doc_after = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc_before["version"] == doc_after["version"]
    assert doc_before["system_prompt"] == doc_after["system_prompt"]


# ======================================================================
# Phase 2 MLflow-style runs timeline — pure function
# ======================================================================


def _run_meta(run_id="abc", started_at=None, completed_at=None,
              params=None, metrics=None):
    """Build a run_metadata envelope for tests — defaults match the
    MLflow shape emitted by `_mlflow_run_metadata`."""
    return {
        "run_id": run_id,
        "started_at": started_at or _TS_2026_04_29_10,
        "completed_at": completed_at or "2026-04-29T10:00:05",
        "params": params or {},
        "metrics": metrics or {},
    }


def test_timeline_empty_doc_returns_empty_shape():
    out = default_optimization_runs_timeline({})
    assert out["runs"] == []
    assert out["metric_series"] == {}
    assert out["total_runs"] == 0
    assert out["sources"] == {}
    assert out["first_run_at"] is None
    assert out["last_run_at"] is None


def test_timeline_non_dict_doc_returns_empty():
    assert default_optimization_runs_timeline(None)["total_runs"] == 0  # type: ignore[arg-type]
    assert default_optimization_runs_timeline([])["total_runs"] == 0  # type: ignore[arg-type]


def test_timeline_non_list_history_returns_empty():
    out = default_optimization_runs_timeline({"optimization_history": "oops"})
    assert out["total_runs"] == 0


def test_timeline_non_dict_history_entries_skipped_defensively():
    doc = {
        "optimization_history": [
            None,
            "string",
            42,
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
                "run_metadata": _run_meta(metrics={"avg_score": 0.8}),
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert out["total_runs"] == 1
    assert out["runs"][0]["optimization_source"] == "bootstrap_few_shot"


def test_timeline_bootstrap_run_pulls_metrics_from_run_metadata():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "parent_version": None,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
                "run_metadata": _run_meta(
                    run_id="run-1",
                    params={"max_shots": 3, "min_score": 0.7},
                    metrics={"avg_score": 0.85, "selected_count": 3.0},
                ),
                # optimization_metrics here too — run_metadata.metrics should win.
                "optimization_metrics": {"avg_score": 99.0},
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    run = out["runs"][0]
    assert run["run_id"] == "run-1"
    assert run["params"] == {"max_shots": 3, "min_score": 0.7}
    assert run["metrics"] == {"avg_score": 0.85, "selected_count": 3.0}


def test_timeline_optimizer_run_without_run_metadata_uses_optimization_metrics():
    # optimize_agent_definition doesn't write run_metadata; optimization_metrics
    # carries {criteria_count, criteria_by_severity (dict, dropped),
    # addressed_violations (list, dropped)}. Only numeric scalars survive.
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "append_constraints",
                "created_at": _TS_2026_04_29_10,
                "optimization_metrics": {
                    "criteria_count": 5,
                    "criteria_by_severity": {"high": 3, "medium": 2},
                    "addressed_violations": ["a", "b"],
                },
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    run = out["runs"][0]
    # No run_metadata → run_id/started_at/completed_at all None.
    assert run["run_id"] is None
    assert run["started_at"] is None
    assert run["completed_at"] is None
    assert run["params"] == {}
    # Only criteria_count is numeric; list + dict shapes are filtered out.
    assert run["metrics"] == {"criteria_count": 5.0}


def test_timeline_runs_sorted_by_created_at_ascending():
    doc = {
        "optimization_history": [
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_12,
                "run_metadata": _run_meta(run_id="r3"),
            },
            {
                "version": 1,
                "optimization_source": "append_constraints",
                "created_at": _TS_2026_04_29_10,
                "run_metadata": _run_meta(run_id="r1"),
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_11,
                "run_metadata": _run_meta(run_id="r2"),
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert [r["run_id"] for r in out["runs"]] == ["r1", "r2", "r3"]


def test_timeline_unparseable_timestamps_sort_to_end():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "created_at": "not a timestamp",
                "run_metadata": _run_meta(run_id="junk"),
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
                "run_metadata": _run_meta(run_id="good"),
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert [r["run_id"] for r in out["runs"]] == ["good", "junk"]


def test_timeline_sources_counted_across_mixed_runs():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "append_constraints",
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_11,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert out["sources"] == {
        "append_constraints": 1,
        "bootstrap_few_shot": 2,
    }


def test_timeline_missing_optimization_source_becomes_unknown():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "created_at": _TS_2026_04_29_10,
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert out["runs"][0]["optimization_source"] == "unknown"
    assert out["sources"] == {"unknown": 1}


def test_timeline_metric_series_indexed_by_name_with_all_points():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
                "run_metadata": _run_meta(
                    run_id="r1",
                    metrics={"avg_score": 0.6, "coverage_ratio": 0.5},
                ),
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_11,
                "run_metadata": _run_meta(
                    run_id="r2",
                    metrics={"avg_score": 0.75, "coverage_ratio": 1.0},
                ),
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert set(out["metric_series"].keys()) == {"avg_score", "coverage_ratio"}
    avg_series = out["metric_series"]["avg_score"]
    assert [point["value"] for point in avg_series] == [0.6, 0.75]
    assert [point["version"] for point in avg_series] == [1, 2]
    # Source tag on every point so the chart can colour-code by source.
    assert all(p["source"] == "bootstrap_few_shot" for p in avg_series)


def test_timeline_first_and_last_run_at_drawn_from_parseable_timestamps_only():
    doc = {
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "created_at": "not a timestamp",
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert out["first_run_at"] == _TS_2026_04_29_10
    assert out["last_run_at"] == _TS_2026_04_29_12


def test_timeline_version_coerces_from_string():
    doc = {
        "optimization_history": [
            {
                "version": "5",  # stringified (defensive)
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": "not-a-number",
                "optimization_source": "bootstrap_few_shot",
                "created_at": _TS_2026_04_29_11,
            },
        ],
    }
    out = default_optimization_runs_timeline(doc)
    assert out["runs"][0]["version"] == 5
    assert out["runs"][1]["version"] is None  # garbage → None, not a crash


def test_timeline_empty_history_lists_no_runs_but_returns_shape():
    out = default_optimization_runs_timeline({"optimization_history": []})
    assert out["total_runs"] == 0
    assert out["metric_series"] == {}
    assert out["sources"] == {}


def test_timeline_does_not_mutate_input_doc():
    history_entry = {
        "version": 1,
        "optimization_source": "bootstrap_few_shot",
        "created_at": _TS_2026_04_29_10,
        "run_metadata": _run_meta(
            params={"max_shots": 3},
            metrics={"avg_score": 0.9},
        ),
    }
    doc = {"optimization_history": [history_entry]}
    snapshot_before = {
        "keys": list(history_entry.keys()),
        "params": dict(history_entry["run_metadata"]["params"]),
        "metrics": dict(history_entry["run_metadata"]["metrics"]),
    }
    default_optimization_runs_timeline(doc)
    assert list(history_entry.keys()) == snapshot_before["keys"]
    assert history_entry["run_metadata"]["params"] == snapshot_before["params"]
    assert history_entry["run_metadata"]["metrics"] == snapshot_before["metrics"]


# ======================================================================
# Phase 2 MLflow-style runs timeline — service wrapper
# ======================================================================


def test_runs_timeline_service_missing_definition_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.optimization_runs_timeline("000000000000000000000000")


def test_runs_timeline_service_empty_definition_returns_shape(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.optimization_runs_timeline(defn_id)
    assert out["definition_id"] == defn_id
    assert out["current_version"] == 1
    assert out["total_runs"] == 0


def test_runs_timeline_service_reflects_persisted_history(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    # One optimize run, one bootstrap run — different sources, different
    # metrics shapes end up in the timeline.
    svc.optimize_agent_definition(
        defn_id,
        criteria=[
            {"category": "tone", "description": _BE_WARMER_DOT, "severity": "high"},
        ],
    )
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            {"question": "Q1?", "answer": "A1", "score": 0.9},
            {"question": "Q2?", "answer": "A2", "score": 0.8},
        ],
    )
    out = svc.optimization_runs_timeline(defn_id)
    assert out["total_runs"] == 2
    assert out["sources"].get("bootstrap_few_shot") == 1
    # append_constraints is the default optimizer's strategy label.
    assert out["sources"].get("append_constraints") == 1
    assert out["current_version"] == 3
    # bootstrap run should contribute avg_score to the metric series.
    assert "avg_score" in out["metric_series"]


def test_runs_timeline_service_does_not_mutate_definition(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            {"question": "Q1?", "answer": "A1", "score": 0.9},
        ],
    )
    doc_before = dict(fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0])
    svc.optimization_runs_timeline(defn_id)
    doc_after = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc_before["version"] == doc_after["version"]
    assert doc_before["system_prompt"] == doc_after["system_prompt"]
    assert len(doc_before.get("optimization_history", [])) == len(
        doc_after.get("optimization_history", [])
    )


# ======================================================================
# Phase 2 best-version-per-metric — pure function
# ======================================================================


def test_best_versions_empty_doc_returns_empty_shape():
    out = default_best_versions_per_metric({})
    assert out["best_by_metric"] == {}
    assert out["current_version"] == 1
    assert out["total_metrics"] == 0
    assert out["metrics_where_current_is_best"] == 0
    assert out["metrics_with_known_direction"] == 0


def test_best_versions_non_dict_doc_returns_empty():
    out = default_best_versions_per_metric("not a doc")
    assert out["best_by_metric"] == {}
    assert out["current_version"] == 0


def test_best_versions_non_list_history_returns_empty_but_keeps_current_version():
    out = default_best_versions_per_metric({
        "version": 5,
        "optimization_history": "garbage",
    })
    assert out["best_by_metric"] == {}
    # defensive — non-list history shouldn't poison current_version echo
    assert out["current_version"] == 5


def test_best_versions_non_dict_entries_skipped():
    out = default_best_versions_per_metric({
        "version": 3,
        "optimization_history": [
            "not a dict",
            None,
            42,
            {
                "version": 1,
                "optimization_source": "append_constraints",
                "run_metadata": _run_meta(metrics={"avg_score": 0.7}),
                "created_at": _TS_2026_04_29_10,
            },
        ],
    })
    assert out["best_by_metric"]["avg_score"]["produced_version"] == 2
    assert out["total_metrics"] == 1


def test_best_versions_entries_without_metrics_skipped():
    # An entry without a numeric-metric shape shouldn't register a best.
    out = default_best_versions_per_metric({
        "version": 3,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "append_constraints",
                "optimization_metrics": {
                    "addressed_violations": ["tone:too-harsh"],  # list, not numeric
                    "criteria_by_severity": {"high": 1},  # dict, not numeric
                },
                "created_at": _TS_2026_04_29_10,
            },
        ],
    })
    assert out["best_by_metric"] == {}
    assert out["total_metrics"] == 0


def test_best_versions_entries_with_non_int_version_skipped():
    out = default_best_versions_per_metric({
        "version": 2,
        "optimization_history": [
            {
                "version": "not-a-number",
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.9}),
                "created_at": _TS_2026_04_29_10,
            },
        ],
    })
    assert out["best_by_metric"] == {}


def test_best_versions_higher_is_better_picks_max():
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.7}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.9}),
                "created_at": _TS_2026_04_29_11,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.8}),
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    best = out["best_by_metric"]["avg_score"]
    assert best["produced_version"] == 3  # version 2 + 1
    assert best["source_version"] == 2
    assert best["value"] == 0.9
    assert best["direction"] == "higher_is_better"
    assert best["current_version_is_best"] is False  # current is 4, best is 3


def test_best_versions_lower_is_better_picks_min():
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"skipped_low_score": 10}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"skipped_low_score": 2}),
                "created_at": _TS_2026_04_29_11,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"skipped_low_score": 7}),
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    best = out["best_by_metric"]["skipped_low_score"]
    assert best["produced_version"] == 3  # version 2 produced the min of 2
    assert best["value"] == 2
    assert best["direction"] == "lower_is_better"


def test_best_versions_unknown_metric_picks_max_but_flags_direction():
    doc = {
        "version": 3,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"experimental_signal": 0.3}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"experimental_signal": 0.9}),
                "created_at": _TS_2026_04_29_11,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    best = out["best_by_metric"]["experimental_signal"]
    # Unknown direction defaults to max.
    assert best["value"] == 0.9
    assert best["direction"] == "unknown"
    assert out["metrics_with_known_direction"] == 0
    assert out["total_metrics"] == 1


def test_best_versions_tie_later_entry_wins():
    # Both runs produce the same avg_score; "later wins on tie" means
    # we recommend the later version, matching "don't revert if no
    # improvement" intuition.
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_11,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    # Latest (version 3 → produced 4) wins the tie.
    assert out["best_by_metric"]["avg_score"]["produced_version"] == 4


def test_best_versions_current_version_is_best_flag_set_correctly():
    # Latest run produced version 4; head is at 4 → current IS best.
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.7}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.9}),
                "created_at": _TS_2026_04_29_11,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    assert out["best_by_metric"]["avg_score"]["current_version_is_best"] is True
    assert out["metrics_where_current_is_best"] == 1


def test_best_versions_mixed_metrics_multiple_bests():
    # Different versions win different metrics — avg_score and
    # skipped_low_score disagree, so the report carries both.
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={
                    "avg_score": 0.95,  # best
                    "skipped_low_score": 8,
                }),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={
                    "avg_score": 0.80,
                    "skipped_low_score": 1,  # best (lower is better)
                }),
                "created_at": _TS_2026_04_29_11,
            },
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={
                    "avg_score": 0.85,
                    "skipped_low_score": 5,
                }),
                "created_at": _TS_2026_04_29_12,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    assert out["total_metrics"] == 2
    assert out["metrics_with_known_direction"] == 2
    assert out["best_by_metric"]["avg_score"]["produced_version"] == 2
    assert out["best_by_metric"]["skipped_low_score"]["produced_version"] == 3


def test_best_versions_prefers_run_metadata_over_optimization_metrics():
    # Same shared-pure-function rule as compare + timeline:
    # run_metadata.metrics wins when both are present.
    doc = {
        "version": 2,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "optimization_metrics": {"avg_score": 0.5},
                "run_metadata": _run_meta(metrics={"avg_score": 0.9}),
                "created_at": _TS_2026_04_29_10,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    assert out["best_by_metric"]["avg_score"]["value"] == 0.9


def test_best_versions_sorts_entries_by_created_at_before_tiebreak():
    # History list order is reversed from chronological; the tiebreak
    # should still pick the CHRONOLOGICALLY later entry, not the
    # list-last entry.
    doc = {
        "version": 4,
        "optimization_history": [
            {
                "version": 3,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_12,  # latest
            },
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.85}),
                "created_at": _TS_2026_04_29_11,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    # Chronologically latest (version 3 → produced 4) wins the tie even
    # though list order put it first.
    assert out["best_by_metric"]["avg_score"]["produced_version"] == 4


def test_best_versions_echoes_source_and_created_at():
    doc = {
        "version": 3,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.8}),
                "created_at": _TS_2026_04_29_10,
            },
            {
                "version": 2,
                "optimization_source": "append_constraints",
                "optimization_metrics": {"avg_score": 0.9},
                "created_at": _TS_2026_04_29_11,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    best = out["best_by_metric"]["avg_score"]
    assert best["source"] == "append_constraints"
    assert best["created_at"] == _TS_2026_04_29_11


def test_best_versions_missing_source_becomes_unknown():
    doc = {
        "version": 2,
        "optimization_history": [
            {
                "version": 1,
                # no optimization_source
                "run_metadata": _run_meta(metrics={"avg_score": 0.8}),
                "created_at": _TS_2026_04_29_10,
            },
        ],
    }
    out = default_best_versions_per_metric(doc)
    assert out["best_by_metric"]["avg_score"]["source"] == "unknown"


def test_best_versions_does_not_mutate_input_doc():
    import copy
    doc = {
        "version": 3,
        "optimization_history": [
            {
                "version": 1,
                "optimization_source": "bootstrap_few_shot",
                "run_metadata": _run_meta(metrics={"avg_score": 0.8}),
                "created_at": _TS_2026_04_29_10,
            },
        ],
    }
    snapshot = copy.deepcopy(doc)
    default_best_versions_per_metric(doc)
    assert doc == snapshot


# ======================================================================
# Phase 2 best-version-per-metric — service wrapper
# ======================================================================


def test_best_versions_service_missing_definition_raises(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.best_versions_per_metric("000000000000000000000000")


def test_best_versions_service_empty_definition_returns_shape(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    out = svc.best_versions_per_metric(defn_id)
    assert out["definition_id"] == defn_id
    assert out["current_version"] == 1
    assert out["total_metrics"] == 0
    assert out["best_by_metric"] == {}


def test_best_versions_service_reflects_bootstrap_history(fake_db):
    # One bootstrap run — the produced version should be flagged as the
    # best for every metric since there's only one measurement.
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            {"question": "Q1?", "answer": "A1", "score": 0.9},
            {"question": "Q2?", "answer": "A2", "score": 0.7},
        ],
    )
    out = svc.best_versions_per_metric(defn_id)
    # Head bumped from 1 → 2; the run's metrics describe version 2.
    assert out["current_version"] == 2
    assert "avg_score" in out["best_by_metric"]
    # The only measured version IS the current version.
    assert out["best_by_metric"]["avg_score"]["produced_version"] == 2
    assert out["best_by_metric"]["avg_score"]["current_version_is_best"] is True


def test_best_versions_service_does_not_mutate_definition(fake_db):
    svc = PromptOptimizationService(db=fake_db)
    defn_id = _seed(fake_db)
    svc.bootstrap_few_shot_examples(
        defn_id,
        exemplar_candidates=[
            {"question": "Q1?", "answer": "A1", "score": 0.9},
        ],
    )
    doc_before = dict(fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0])
    svc.best_versions_per_metric(defn_id)
    doc_after = fake_db.get_collection(AGENT_DEFINITIONS_COLLECTION)._docs[0]
    assert doc_before["version"] == doc_after["version"]
    assert doc_before["system_prompt"] == doc_after["system_prompt"]
    assert len(doc_before.get("optimization_history", [])) == len(
        doc_after.get("optimization_history", [])
    )
