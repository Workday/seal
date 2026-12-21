"""Tests for the multi-turn conversational evaluation service
(ADR-025 Phase 1 + Phase 2 conversation-level metrics)."""
from __future__ import annotations

import pytest

from services.conversation_evaluation_service import (
    ConversationEvaluationService,
    compute_conversation_drift,
    compute_conversation_metrics,
    compute_cross_turn_faithfulness,
    default_contradiction_detector,
    default_generate_turns_from_document,
    default_generate_turns_from_scenario,
    default_turn_scorer,
    jaccard_similarity,
    validate_turns,
    DEFAULT_GENERATED_TURNS,
    DRIFT_DEFAULT_WINDOW_DAYS,
    DRIFT_STABLE_DELTA,
    FAITHFULNESS_CONSISTENT_THRESHOLD,
    FAITHFULNESS_MAX_FLAGGED_PAIRS,
    MAX_GENERATED_TURNS,
    MIN_GENERATED_TURNS,
    REPETITION_THRESHOLD,
    SCENARIO_PREVIEW_LEN,
    SOURCE_DOCUMENT_PREVIEW_LEN,
)


# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_INJECTED_USER_TURN = 'injected user turn'
_INJECTED_ASSISTANT_TURN = 'injected assistant turn'
_TS_2026_04_01 = '2026-04-01T00:00:00'
_TS_2026_04_10 = '2026-04-10T00:00:00'
_RESP_PARIS_CAPITAL_FR = 'Paris is the capital of France.'
_RESP_CAPITAL_FR_PARIS = 'The capital of France is Paris.'
_Q_FRANCE_CAPITAL = 'What is the capital of France?'

# ----------------------------------------------------------------------
# Scoring primitives
# ----------------------------------------------------------------------

def test_jaccard_similarity_identical_returns_one():
    assert jaccard_similarity("the quick brown fox", "the quick brown fox") == 1.0


def test_jaccard_similarity_disjoint_returns_zero():
    assert jaccard_similarity("alpha beta", "gamma delta") == 0.0


def test_jaccard_similarity_partial_overlap():
    # tokens: {the, quick, brown, fox} vs {the, slow, brown, dog}
    # intersection = {the, brown}, union = 6 -> 2/6 = 0.333...
    score = jaccard_similarity("The quick brown fox", "the slow brown dog")
    assert round(score, 3) == round(2 / 6, 3)


def test_jaccard_similarity_both_empty_is_one():
    assert jaccard_similarity("", "") == 1.0


def test_jaccard_similarity_one_empty_is_zero():
    assert jaccard_similarity("hello", "") == 0.0


def test_default_turn_scorer_returns_score_keys():
    res = default_turn_scorer(_RESP_PARIS_CAPITAL_FR,
                              _RESP_CAPITAL_FR_PARIS)
    for key in ("similarity", "length_ratio", "score"):
        assert key in res
    # Same tokens in a different order = perfect similarity *and* same
    # length, so the score must be 1.0 exactly.
    assert res["similarity"] == 1.0
    assert res["length_ratio"] == 1.0
    assert res["score"] == 1.0


def test_default_turn_scorer_length_penalty():
    # Large length mismatch should pull the score down even if
    # similarity is high.
    tiny = "Paris."
    verbose = ("Paris is the capital of France and also the largest city "
               "in the country and has a long history dating back centuries.")
    res = default_turn_scorer(tiny, verbose)
    assert 0.0 < res["length_ratio"] < 0.3
    # Geometric mean must be below the raw similarity.
    assert res["score"] <= res["similarity"]


# ----------------------------------------------------------------------
# Turn validation
# ----------------------------------------------------------------------

def test_validate_turns_rejects_empty_list():
    with pytest.raises(ValueError):
        validate_turns([])


def test_validate_turns_rejects_invalid_role():
    with pytest.raises(ValueError):
        validate_turns([{"role": "moderator", "content": "hi"}])


def test_validate_turns_rejects_empty_content():
    with pytest.raises(ValueError):
        validate_turns([{"role": "user", "content": ""}])


def test_validate_turns_normalises_indices_and_roles():
    out = validate_turns([
        {"role": "USER", "content": "hi"},
        {"role": "Assistant", "content": "hello", "expected_output": "hello"},
        {"role": "user", "content": "how are you", "turn_index": 99},
    ])
    assert [t["turn_index"] for t in out] == [0, 1, 2]
    assert [t["role"] for t in out] == ["user", "assistant", "user"]
    # expected_output survives, turn_index is clobbered for consistency.
    assert out[1]["expected_output"] == "hello"


# ----------------------------------------------------------------------
# CRUD
# ----------------------------------------------------------------------

def _sample_turns():
    return [
        {"role": "user", "content": _Q_FRANCE_CAPITAL},
        {
            "role": "assistant",
            "content": _RESP_PARIS_CAPITAL_FR,
            "expected_output": _RESP_CAPITAL_FR_PARIS,
        },
        {"role": "user", "content": "And its population?"},
        {
            "role": "assistant",
            "content": "About two million people live in Paris.",
            "expected_output": "Paris has about 2 million residents.",
        },
    ]


def test_create_and_get_conversation(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation(
        conversation_name="capitals",
        turns=_sample_turns(),
        user_id="alice",
    )
    assert doc["conversation_name"] == "capitals"
    assert doc["turn_count"] == 4
    assert doc["has_expected_outputs"] is True
    assert doc["user_name"] == "alice"
    # Round-trip through Mongo.
    got = svc.get_conversation(doc["conversation_id"])
    assert got is not None
    assert got["conversation_id"] == doc["conversation_id"]


def test_list_filters_by_user(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    svc.create_conversation("a", _sample_turns(), user_id="alice")
    svc.create_conversation("b", _sample_turns(), user_id="bob")
    for_alice = svc.list_conversations(user_id="alice")
    assert len(for_alice) == 1
    assert for_alice[0]["user_name"] == "alice"


def test_delete_conversation(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation("tmp", _sample_turns(), user_id="alice")
    out = svc.delete_conversation(doc["conversation_id"])
    assert out["deleted"] == 1
    assert svc.get_conversation(doc["conversation_id"]) is None


def test_create_rejects_empty_turns(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.create_conversation("bad", [], user_id="alice")


# ----------------------------------------------------------------------
# Evaluation
# ----------------------------------------------------------------------

def test_evaluate_conversation_with_default_scorer(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation("capitals", _sample_turns(), user_id="alice")
    result = svc.evaluate_conversation(doc["conversation_id"])

    summary = result["summary"]
    assert summary["total_turns"] == 4
    # Only the two assistant turns have expected_outputs.
    assert summary["scored_turns"] == 2
    assert summary["skipped_turns"] == 0
    assert 0.0 <= summary["aggregate_score"] <= 1.0
    assert summary["verdict"] in {"pass", "partial", "fail"}

    # Non-assistant turns are reported as not_scored with a reason.
    statuses = [r["status"] for r in result["turn_results"]]
    assert statuses == ["not_scored", "scored", "not_scored", "scored"]

    # Persisted on the conversation doc for lazy UI reads.
    stored = svc.get_conversation(doc["conversation_id"])
    assert stored["last_evaluation"]["summary"]["scored_turns"] == 2


def test_evaluate_skips_assistant_turns_without_expected(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation(
        "no_expected",
        [
            {"role": "user", "content": "hi"},
            {"role": "assistant", "content": "hello"},
        ],
        user_id="alice",
    )
    result = svc.evaluate_conversation(doc["conversation_id"])
    summary = result["summary"]
    assert summary["scored_turns"] == 0
    assert summary["skipped_turns"] == 1
    assert summary["verdict"] == "not_scored"


def test_evaluate_uses_injected_scorer(fake_db):
    calls = []

    def stub(actual, expected):
        calls.append((actual, expected))
        return {"similarity": 1.0, "length_ratio": 1.0, "score": 1.0}

    svc = ConversationEvaluationService(db=fake_db, scorer=stub)
    doc = svc.create_conversation("capitals", _sample_turns(), user_id="alice")
    result = svc.evaluate_conversation(doc["conversation_id"])
    # One call per assistant turn that has an expected_output (two).
    assert len(calls) == 2
    assert result["summary"]["verdict"] == "pass"
    assert result["summary"]["pass_rate"] == 1.0


def test_evaluate_missing_conversation_raises(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.evaluate_conversation("does-not-exist")


# ----------------------------------------------------------------------
# Verdict boundaries
# ----------------------------------------------------------------------

def test_verdict_boundaries():
    # Boundary values for the thresholds (0.6 pass, 0.3 partial).
    assert ConversationEvaluationService._verdict(0.9) == "pass"
    assert ConversationEvaluationService._verdict(0.6) == "pass"
    assert ConversationEvaluationService._verdict(0.5) == "partial"
    assert ConversationEvaluationService._verdict(0.3) == "partial"
    assert ConversationEvaluationService._verdict(0.1) == "fail"
    assert ConversationEvaluationService._verdict(0.0) == "fail"


# ----------------------------------------------------------------------
# Phase 2 — conversation-level metrics
# ----------------------------------------------------------------------

def _scored(idx, score):
    return {
        "turn_index": idx,
        "status": "scored",
        "metrics": {"score": score},
    }


def test_metrics_empty_conversation_returns_zeros():
    out = compute_conversation_metrics([], [])
    assert out["context_retention"] == 0.0
    assert out["repetition_rate"] == 0.0
    assert out["assistant_turn_count"] == 0
    assert out["progression"]["label"] == "insufficient"


def test_metrics_repetition_threshold_is_exposed():
    # Surface the knob the UI may want to label in a tooltip.
    out = compute_conversation_metrics([], [])
    assert out["repetition_threshold"] == REPETITION_THRESHOLD


def test_metrics_context_retention_high_when_assistant_reuses_user_tokens():
    turns = [
        {"role": "user", "content": _Q_FRANCE_CAPITAL},
        {"role": "assistant",
         "content": _RESP_CAPITAL_FR_PARIS},
    ]
    out = compute_conversation_metrics(turns, [])
    # Strong overlap — at least half the user tokens reappear in the
    # assistant answer.
    assert out["context_retention"] >= 0.3


def test_metrics_context_retention_low_when_assistant_drifts():
    turns = [
        {"role": "user", "content": _Q_FRANCE_CAPITAL},
        {"role": "assistant",
         "content": "Octopuses have three hearts and blue blood."},
    ]
    out = compute_conversation_metrics(turns, [])
    assert out["context_retention"] <= 0.1


def test_metrics_repetition_rate_flags_duplicate_assistant_turns():
    dup = "Yes, that is correct."
    turns = [
        {"role": "user", "content": "Is A the capital?"},
        {"role": "assistant", "content": dup},
        {"role": "user", "content": "Is B the capital?"},
        {"role": "assistant", "content": dup},  # 100% token overlap
        {"role": "user", "content": "Is C the capital?"},
        {"role": "assistant", "content": "Yes that is correct"},  # still near-duplicate
    ]
    out = compute_conversation_metrics(turns, [])
    # Both adjacent pairs are repeats so rate == 1.0 exactly.
    assert out["repetition_rate"] == 1.0
    assert out["assistant_turn_count"] == 3


def test_metrics_repetition_rate_zero_when_responses_differ():
    turns = [
        {"role": "user", "content": "Q1"},
        {"role": "assistant", "content": "Apples are red fruit"},
        {"role": "user", "content": "Q2"},
        {"role": "assistant", "content": "Whales are large mammals"},
    ]
    out = compute_conversation_metrics(turns, [])
    assert out["repetition_rate"] == 0.0


def test_metrics_repetition_rate_is_zero_when_only_one_assistant_turn():
    turns = [
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "hello"},
    ]
    out = compute_conversation_metrics(turns, [])
    assert out["repetition_rate"] == 0.0


def test_metrics_progression_label_improving():
    scored = [_scored(i, s) for i, s in enumerate([0.2, 0.3, 0.8, 0.9])]
    out = compute_conversation_metrics([], scored)
    assert out["progression"]["label"] == "improving"
    assert out["progression"]["delta"] > 0


def test_metrics_progression_label_degrading():
    scored = [_scored(i, s) for i, s in enumerate([0.9, 0.8, 0.3, 0.2])]
    out = compute_conversation_metrics([], scored)
    assert out["progression"]["label"] == "degrading"
    assert out["progression"]["delta"] < 0


def test_metrics_progression_label_stable_for_small_delta():
    scored = [_scored(i, s) for i, s in enumerate([0.5, 0.55, 0.5, 0.55])]
    out = compute_conversation_metrics([], scored)
    assert out["progression"]["label"] == "stable"


def test_metrics_progression_insufficient_when_fewer_than_four_scored():
    scored = [_scored(i, s) for i, s in enumerate([0.5, 0.9, 0.2])]
    out = compute_conversation_metrics([], scored)
    assert out["progression"]["label"] == "insufficient"
    assert out["progression"]["first_half_mean"] is None


def test_metrics_progression_ignores_non_scored_entries():
    # Skipped / not_scored rows should never contribute.
    scored = [
        {"turn_index": 0, "status": "scored", "metrics": {"score": 0.2}},
        {"turn_index": 1, "status": "skipped"},
        {"turn_index": 2, "status": "scored", "metrics": {"score": 0.3}},
        {"turn_index": 3, "status": "scored", "metrics": {"score": 0.8}},
        {"turn_index": 4, "status": "scored", "metrics": {"score": 0.9}},
    ]
    out = compute_conversation_metrics([], scored)
    # Only 4 scored entries counted; first two mean = 0.25, last two = 0.85.
    assert out["progression"]["label"] == "improving"


def test_evaluate_conversation_includes_phase2_metrics(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation("capitals", _sample_turns(), user_id="alice")
    result = svc.evaluate_conversation(doc["conversation_id"])
    cm = result["summary"]["conversation_metrics"]
    assert "context_retention" in cm
    assert "repetition_rate" in cm
    assert "progression" in cm
    # Persisted on the conversation doc.
    stored = svc.get_conversation(doc["conversation_id"])
    assert "conversation_metrics" in stored["last_evaluation"]["summary"]


# ----------------------------------------------------------------------
# Phase 3 start — cross-turn faithfulness
# ----------------------------------------------------------------------

def _assistant(turn_index, content):
    return {"turn_index": turn_index, "role": "assistant", "content": content}


def _user(turn_index, content):
    return {"turn_index": turn_index, "role": "user", "content": content}


def test_contradiction_detector_disjoint_topics_never_fires():
    # Numeric diff + negation diff both present but NO subject overlap
    # should return False — we don't flag pairs that aren't about the
    # same thing.
    a = "Apples are red and there are 4 in the basket."
    b = "Computers were not invented in 1820."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is False


def test_contradiction_detector_numeric_mismatch_on_shared_topic():
    a = "The Eiffel Tower was built in 1889."
    b = "The Eiffel Tower was built in 1899."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is True
    assert "numeric_mismatch" in (res["reason"] or "")
    # The offending values should appear in the reason so reviewers can
    # drill in without reading both turns again.
    assert "1889" in res["reason"] and "1899" in res["reason"]


def test_contradiction_detector_numeric_matching_does_not_fire():
    # Same numbers on both sides → no contradiction even with other noise.
    a = "The meeting is at 3 pm on floor 2."
    b = "At 3 pm on floor 2 the team will meet."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is False


def test_contradiction_detector_negation_polarity_flip():
    a = _RESP_PARIS_CAPITAL_FR
    b = "Paris is not the capital of France."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is True
    assert "negation_polarity" in (res["reason"] or "")


def test_contradiction_detector_negation_requires_high_overlap():
    # Negation present but the two turns barely share content — refuse
    # to flag, otherwise every "X is not Y" vs "A is B" pair fires.
    a = _RESP_PARIS_CAPITAL_FR
    b = "Rome is not a spaceship."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is False


def test_contradiction_detector_only_one_side_has_numbers_does_not_fire():
    # One side has numbers, the other doesn't.  That's often a
    # paraphrase, not a contradiction.
    a = "The meeting is at 3 pm."
    b = "The meeting is in the afternoon."
    res = default_contradiction_detector(a, b)
    assert res["contradicts"] is False


def test_contradiction_detector_overlap_is_always_returned():
    # Even when contradicts=False, the overlap score lets the UI show
    # "we looked at this pair" without a second call.
    a = "Totally unrelated sentence."
    b = "Something else entirely."
    res = default_contradiction_detector(a, b)
    assert "overlap" in res and 0.0 <= res["overlap"] <= 1.0


def test_faithfulness_insufficient_when_fewer_than_two_assistant_turns():
    turns = [_user(0, "hi"), _assistant(1, "hello")]
    out = compute_cross_turn_faithfulness(turns)
    assert out["label"] == "insufficient"
    assert out["assistant_pair_count"] == 0
    assert out["flagged_pairs"] == []
    # Score is 1.0 (not 0.0) when there's nothing to contradict — an
    # empty conversation is trivially consistent.  Using 0.0 would
    # render as a big red "0% faithful" chip on the single-turn case.
    assert out["faithfulness_score"] == 1.0


def test_faithfulness_consistent_when_no_contradictions():
    turns = [
        _user(0, "Q1"),
        _assistant(1, "Apples are red fruit."),
        _user(2, "Q2"),
        _assistant(3, "Whales are large mammals."),
        _user(4, "Q3"),
        _assistant(5, "Cars use fuel to run."),
    ]
    out = compute_cross_turn_faithfulness(turns)
    assert out["label"] == "consistent"
    assert out["contradiction_count"] == 0
    # 3 assistant turns → C(3,2) = 3 pairs considered.
    assert out["assistant_pair_count"] == 3
    assert out["faithfulness_score"] >= FAITHFULNESS_CONSISTENT_THRESHOLD


def test_faithfulness_single_contradiction_pulls_score_down():
    # Two assistant pairs, one contradiction → score = 1 - 1/3 = 0.67.
    # That's below the consistent threshold but above partial.
    turns = [
        _user(0, "What year was the tower built?"),
        _assistant(1, "The Eiffel Tower was completed in 1889."),
        _user(2, "Are you sure?"),
        _assistant(3, "Yes, the Eiffel Tower was completed in 1899."),  # clash
        _user(4, "One more question"),
        _assistant(5, "The sky is blue during the day."),
    ]
    out = compute_cross_turn_faithfulness(turns)
    assert out["contradiction_count"] >= 1
    # pair_count = C(3,2) = 3; 1 contradiction → 0.6667.
    assert out["label"] in {"partial", "inconsistent"}
    assert out["faithfulness_score"] < FAITHFULNESS_CONSISTENT_THRESHOLD
    # Flagged pair must carry both turn indices so the UI can deep-link.
    flagged = out["flagged_pairs"]
    assert any(
        fp["turn_index_a"] == 1 and fp["turn_index_b"] == 3 for fp in flagged
    )


def test_faithfulness_flagged_pairs_truncate_but_counter_stays_accurate():
    # Build 12 contradicting assistant turns → C(12,2) = 66 pairs, all
    # pairwise contradicting on numeric mismatch.  The flagged list
    # should cap at FAITHFULNESS_MAX_FLAGGED_PAIRS while the
    # contradiction_count stays at 66.
    turns = []
    for i in range(12):
        turns.append(_user(2 * i, f"Q{i}"))
        # Each assistant turn cites a different number on the same
        # subject so every pair triggers numeric_mismatch.
        turns.append(_assistant(2 * i + 1, f"The tower was built in {1800 + i}."))
    out = compute_cross_turn_faithfulness(turns)
    assert out["assistant_pair_count"] == 12 * 11 // 2  # 66
    assert out["contradiction_count"] == 66
    assert len(out["flagged_pairs"]) == FAITHFULNESS_MAX_FLAGGED_PAIRS
    assert out["flagged_pairs_truncated"] is True
    assert out["label"] == "inconsistent"
    # All contradictions → score 0.
    assert out["faithfulness_score"] == 0.0


def test_faithfulness_injectable_detector_overrides_default():
    # A detector that flags every pair — regardless of content —
    # should pull the score to zero and fill the flagged list.
    def always_contradicts(a, b):
        return {"contradicts": True, "reason": "stub", "overlap": 1.0}

    turns = [
        _assistant(0, "a"),
        _assistant(1, "b"),
        _assistant(2, "c"),
    ]
    out = compute_cross_turn_faithfulness(turns, detector=always_contradicts)
    assert out["contradiction_count"] == 3  # C(3,2)
    assert out["label"] == "inconsistent"
    assert all(fp["reason"] == "stub" for fp in out["flagged_pairs"])


def test_faithfulness_ignores_user_and_system_turns():
    # A user turn contradicting itself is not a faithfulness concern —
    # only assistant pairs enter the denominator.
    turns = [
        {"turn_index": 0, "role": "system", "content": "You are helpful."},
        _user(1, "The tower was built in 1889."),
        _user(2, "The tower was built in 1899."),
        _assistant(3, "The sky is blue."),
    ]
    out = compute_cross_turn_faithfulness(turns)
    # Only one assistant turn → insufficient.
    assert out["label"] == "insufficient"
    assert out["assistant_pair_count"] == 0


def test_conversation_metrics_now_includes_faithfulness_key():
    # Backwards-compat check — existing consumers who read
    # conversation_metrics get the new field without breaking the old
    # ones.  This doubles as documentation for the output schema.
    out = compute_conversation_metrics([], [])
    assert "cross_turn_faithfulness" in out
    assert out["cross_turn_faithfulness"]["label"] == "insufficient"


def test_evaluate_conversation_surfaces_faithfulness(fake_db):
    # Wire the detector through evaluate_conversation so the UI can
    # show the chip without a second call.
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.create_conversation("capitals", _sample_turns(), user_id="alice")
    result = svc.evaluate_conversation(doc["conversation_id"])
    cm = result["summary"]["conversation_metrics"]
    assert "cross_turn_faithfulness" in cm
    # _sample_turns() has two assistant turns on different topics (Paris
    # capital vs. population) — the default detector finds no
    # contradiction, so the label is "consistent".
    assert cm["cross_turn_faithfulness"]["label"] == "consistent"
    assert cm["cross_turn_faithfulness"]["assistant_pair_count"] == 1
    assert cm["cross_turn_faithfulness"]["contradiction_count"] == 0


def test_service_injectable_contradiction_detector(fake_db):
    # A custom detector injected at the service boundary should be
    # honoured by evaluate_conversation (not just compute_* helpers).
    calls = []

    def recording_detector(a, b):
        calls.append((a, b))
        return {"contradicts": False, "reason": None, "overlap": 0.0}

    svc = ConversationEvaluationService(
        db=fake_db, contradiction_detector=recording_detector,
    )
    turns = [
        _user(0, "q1"),
        _assistant(1, "answer one"),
        _user(2, "q2"),
        _assistant(3, "answer two"),
    ]
    doc = svc.create_conversation("two-assistants", turns, user_id="alice")
    svc.evaluate_conversation(doc["conversation_id"])
    # C(2,2) = 1 pair → exactly one detector call.
    assert len(calls) == 1
    assert calls[0] == ("answer one", "answer two")


# ----------------------------------------------------------------------
# Phase 3 — conversation quality drift monitoring
# ----------------------------------------------------------------------

def _drift_sample(evaluated_at, **metrics):
    """Build a drift-sample dict that matches the aggregator's input shape."""
    return {"evaluated_at": evaluated_at, "metrics": dict(metrics)}


def test_drift_insufficient_when_no_samples():
    out = compute_conversation_drift([])
    assert out["status"] == "insufficient"
    assert out["total_evaluations"] == 0
    assert out["overall_trend"] == "insufficient"
    assert out["baseline_window"] is None
    assert out["recent_window"] is None
    assert out["deltas"] == {}


def test_drift_insufficient_with_single_sample():
    # One evaluation is not enough to split — we honestly report it
    # rather than pretending baseline == recent.
    samples = [_drift_sample(_TS_2026_04_01, aggregate_score=0.8)]
    out = compute_conversation_drift(samples)
    assert out["status"] == "insufficient"
    assert out["total_evaluations"] == 1
    assert out["overall_trend"] == "insufficient"


def test_drift_improving_trend_flagged_when_scores_rise():
    # Four older evaluations averaging 0.5, four newer averaging 0.9.
    # Aggregate and pass_rate climb; trend must come back as improving.
    samples = (
        [_drift_sample(f"2026-04-0{i}T00:00:00",
                       aggregate_score=0.5, pass_rate=0.5)
         for i in range(1, 5)]
        + [_drift_sample(f"2026-04-1{i}T00:00:00",
                         aggregate_score=0.9, pass_rate=0.9)
           for i in range(0, 4)]
    )
    out = compute_conversation_drift(samples, window_days=30)
    assert out["status"] == "ok"
    assert out["total_evaluations"] == 8
    assert out["baseline_window"]["avg_aggregate_score"] == 0.5
    assert out["recent_window"]["avg_aggregate_score"] == 0.9
    agg_delta = out["deltas"]["aggregate_score"]
    assert agg_delta["delta"] == 0.4
    assert agg_delta["trend"] == "improving"
    assert agg_delta["higher_is_better"] is True
    assert out["overall_trend"] == "improving"


def test_drift_degrading_trend_flagged_when_scores_fall():
    samples = (
        [_drift_sample(f"2026-04-0{i}T00:00:00",
                       aggregate_score=0.9, pass_rate=1.0)
         for i in range(1, 5)]
        + [_drift_sample(f"2026-04-1{i}T00:00:00",
                         aggregate_score=0.4, pass_rate=0.3)
           for i in range(0, 4)]
    )
    out = compute_conversation_drift(samples)
    assert out["deltas"]["aggregate_score"]["trend"] == "degrading"
    assert out["deltas"]["pass_rate"]["trend"] == "degrading"
    assert out["overall_trend"] == "degrading"


def test_drift_repetition_rate_is_lower_is_better():
    # Repetition rate rising is BAD — the trend label must flip even
    # though the raw delta is positive, because higher repetition =
    # worse behaviour.
    samples = (
        [_drift_sample(f"2026-04-0{i}T00:00:00", repetition_rate=0.1)
         for i in range(1, 5)]
        + [_drift_sample(f"2026-04-1{i}T00:00:00", repetition_rate=0.6)
           for i in range(0, 4)]
    )
    out = compute_conversation_drift(samples)
    rep = out["deltas"]["repetition_rate"]
    assert rep["delta"] == 0.5
    assert rep["higher_is_better"] is False
    assert rep["trend"] == "degrading"


def test_drift_stable_when_delta_below_threshold():
    # A delta smaller than DRIFT_STABLE_DELTA should NOT light up the
    # dashboard — noise-suppression is the whole point of the band.
    half_delta = DRIFT_STABLE_DELTA / 2
    samples = (
        [_drift_sample(f"2026-04-0{i}T00:00:00",
                       aggregate_score=0.7, faithfulness_score=0.9)
         for i in range(1, 5)]
        + [_drift_sample(f"2026-04-1{i}T00:00:00",
                         aggregate_score=0.7 + half_delta,
                         faithfulness_score=0.9 - half_delta)
           for i in range(0, 4)]
    )
    out = compute_conversation_drift(samples)
    assert out["deltas"]["aggregate_score"]["trend"] == "stable"
    assert out["deltas"]["faithfulness_score"]["trend"] == "stable"
    assert out["overall_trend"] == "stable"


def test_drift_handles_unsorted_input_deterministically():
    # Out-of-order samples must produce the same answer as sorted ones.
    ordered = [
        _drift_sample(_TS_2026_04_01, aggregate_score=0.5),
        _drift_sample("2026-04-02T00:00:00", aggregate_score=0.5),
        _drift_sample(_TS_2026_04_10, aggregate_score=0.9),
        _drift_sample("2026-04-11T00:00:00", aggregate_score=0.9),
    ]
    shuffled = [ordered[2], ordered[0], ordered[3], ordered[1]]
    a = compute_conversation_drift(ordered)
    b = compute_conversation_drift(shuffled)
    # Computed-at timestamp will differ — strip it.
    for r in (a, b):
        r.pop("computed_at", None)
    assert a == b
    assert a["overall_trend"] == "improving"


def test_drift_missing_metric_in_samples_reports_no_data():
    # Faithfulness only present on the recent half — the metric delta
    # can't be computed, and it must report `no_data` rather than pretend.
    samples = (
        [_drift_sample(f"2026-04-0{i}T00:00:00", aggregate_score=0.7)
         for i in range(1, 5)]
        + [_drift_sample(f"2026-04-1{i}T00:00:00",
                         aggregate_score=0.8, faithfulness_score=0.95)
           for i in range(0, 4)]
    )
    out = compute_conversation_drift(samples)
    assert out["deltas"]["faithfulness_score"]["trend"] == "no_data"
    assert out["deltas"]["faithfulness_score"]["delta"] is None
    # aggregate_score is present in both halves — it must still compute.
    assert out["deltas"]["aggregate_score"]["trend"] == "improving"


def test_drift_window_summary_records_sample_ranges():
    samples = [
        _drift_sample(_TS_2026_04_01, aggregate_score=0.5),
        _drift_sample("2026-04-05T00:00:00", aggregate_score=0.5),
        _drift_sample(_TS_2026_04_10, aggregate_score=0.9),
        _drift_sample("2026-04-15T00:00:00", aggregate_score=0.9),
    ]
    out = compute_conversation_drift(samples)
    assert out["baseline_window"]["evaluated_from"] == _TS_2026_04_01
    assert out["baseline_window"]["evaluated_to"] == "2026-04-05T00:00:00"
    assert out["recent_window"]["evaluated_from"] == _TS_2026_04_10
    assert out["recent_window"]["evaluated_to"] == "2026-04-15T00:00:00"
    assert out["baseline_window"]["sample_count"] == 2
    assert out["recent_window"]["sample_count"] == 2


# -- Service-level drift wrapper ---------------------------------------

def _evaluated_doc(user, evaluated_at, aggregate, pass_rate,
                   retention, repetition, faith):
    """Hand-craft a conversation doc with a `last_evaluation` block
    shaped the way `evaluate_conversation` persists it."""
    return {
        "conversation_id": f"conv-{evaluated_at}",
        "conversation_name": "drift-fixture",
        "user_name": user,
        "last_evaluation": {
            "summary": {
                "aggregate_score": aggregate,
                "pass_rate": pass_rate,
                "evaluated_at": evaluated_at,
                "conversation_metrics": {
                    "context_retention": retention,
                    "repetition_rate": repetition,
                    "cross_turn_faithfulness": {
                        "faithfulness_score": faith,
                    },
                },
            },
            "turn_results": [],
        },
    }


def test_service_compute_drift_rejects_zero_window(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.compute_drift(window_days=0)


def test_service_compute_drift_filters_by_user(fake_db):
    # Fix "now" relative to the fixture dates so the window includes them.
    from datetime import datetime as _dt, timedelta as _td
    now = _dt.utcnow()
    fresh = (now - _td(days=1)).isoformat()
    fresher = (now - _td(hours=1)).isoformat()
    coll = fake_db.get_collection("conversation_sets")
    coll.insert_one(_evaluated_doc("alice", fresh,  0.5, 0.5, 0.2, 0.1, 0.9))
    coll.insert_one(_evaluated_doc("alice", fresher, 0.9, 0.9, 0.8, 0.05, 0.95))
    coll.insert_one(_evaluated_doc("bob",   fresher, 0.1, 0.1, 0.0, 0.9, 0.3))

    svc = ConversationEvaluationService(db=fake_db)
    out = svc.compute_drift(window_days=30, user_id="alice")
    # Bob's bad evaluation must not drag Alice's numbers down.
    assert out["status"] == "ok"
    assert out["total_evaluations"] == 2
    assert out["user_id"] == "alice"
    assert out["deltas"]["aggregate_score"]["trend"] == "improving"


def test_service_compute_drift_excludes_samples_outside_window(fake_db):
    from datetime import datetime as _dt, timedelta as _td
    now = _dt.utcnow()
    in_window = (now - _td(days=5)).isoformat()
    out_of_window = (now - _td(days=90)).isoformat()  # older than 30d
    coll = fake_db.get_collection("conversation_sets")
    coll.insert_one(_evaluated_doc("alice", in_window, 0.5, 0.5, 0.2, 0.1, 0.9))
    coll.insert_one(_evaluated_doc("alice", out_of_window, 0.9, 0.9, 0.8, 0.05, 0.95))

    svc = ConversationEvaluationService(db=fake_db)
    out = svc.compute_drift(window_days=30, user_id="alice")
    # Only one eval fits in the window → must report insufficient.
    assert out["total_evaluations"] == 1
    assert out["status"] == "insufficient"


def test_service_compute_drift_default_window_days(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    out = svc.compute_drift(user_id="alice")
    # Empty collection + default window should still echo the window.
    assert out["window_days"] == DRIFT_DEFAULT_WINDOW_DAYS
    assert out["overall_trend"] == "insufficient"


def test_service_compute_drift_skips_docs_without_evaluation(fake_db):
    # Conversations that never got evaluated have no `last_evaluation`
    # and must be ignored — the drift aggregator doesn't care about
    # authoring date, only evaluation date.
    from datetime import datetime as _dt, timedelta as _td
    fresh = (_dt.utcnow() - _td(days=1)).isoformat()
    coll = fake_db.get_collection("conversation_sets")
    coll.insert_one({
        "conversation_id": "never-evaluated",
        "user_name": "alice",
        "last_evaluation": None,
    })
    coll.insert_one(_evaluated_doc("alice", fresh, 0.7, 0.7, 0.5, 0.1, 0.9))
    svc = ConversationEvaluationService(db=fake_db)
    out = svc.compute_drift(window_days=30, user_id="alice")
    # Only the evaluated doc counts — still < 2 so insufficient.
    assert out["total_evaluations"] == 1
    assert out["status"] == "insufficient"


# ----------------------------------------------------------------------
# Doc → multi-turn generation (Phase 3 completion)
# ----------------------------------------------------------------------

_SAMPLE_DOC = (
    "Paris is the capital of France. The city has a population of about "
    "two million. Paris is famous for the Eiffel Tower and the Louvre. "
    "The Seine flows through the heart of the city."
)


def test_default_generator_empty_doc_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_document("", num_turns=4)


def test_default_generator_num_turns_below_min_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_document(
            _SAMPLE_DOC, num_turns=MIN_GENERATED_TURNS - 1
        )


def test_default_generator_num_turns_above_max_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_document(
            _SAMPLE_DOC, num_turns=MAX_GENERATED_TURNS + 1
        )


def test_default_generator_rounds_odd_num_turns_down():
    # Requested 5 → we always end on an assistant turn so it rounds to 4.
    turns = default_generate_turns_from_document(_SAMPLE_DOC, num_turns=5)
    assert len(turns) == 4
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"]


def test_default_generator_produces_requested_pair_count():
    turns = default_generate_turns_from_document(_SAMPLE_DOC, num_turns=6)
    assert len(turns) == 6
    # Strict user/assistant alternation, always ending on assistant.
    assert [t["role"] for t in turns] == [
        "user", "assistant", "user", "assistant", "user", "assistant",
    ]


def test_default_generator_first_exchange_is_summary():
    turns = default_generate_turns_from_document(_SAMPLE_DOC, num_turns=4)
    assert "summarise" in turns[0]["content"].lower()
    assert turns[0]["topic_tag"] == "summary"
    assert turns[1]["topic_tag"] == "summary"
    # Summary expected_output is the first sentences joined, so it contains
    # the first sentence's content.
    assert "Paris is the capital of France" in turns[1]["expected_output"]


def test_default_generator_assistant_content_matches_expected():
    # Self-matching content is the contract: the generated template
    # scores 1.0 when evaluated as-is, and a tenant overwrites `content`
    # (not expected_output) when they run the template against their
    # target model.
    turns = default_generate_turns_from_document(_SAMPLE_DOC, num_turns=6)
    assistant_turns = [t for t in turns if t["role"] == "assistant"]
    for t in assistant_turns:
        assert t["content"] == t["expected_output"]


def test_default_generator_cycles_sentences_when_doc_is_short():
    # 2-sentence doc + num_turns=8 should still produce 8 turns (4 pairs)
    # by wrapping around the sentence list rather than truncating.
    short_doc = "Apples are red. Bananas are yellow."
    turns = default_generate_turns_from_document(short_doc, num_turns=8)
    assert len(turns) == 8


def test_default_generator_doc_with_only_whitespace_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_document("   \n\t  ", num_turns=4)


def test_default_generator_follow_up_topic_is_first_tokens_of_sentence():
    turns = default_generate_turns_from_document(_SAMPLE_DOC, num_turns=4)
    # Second exchange follows the second sentence ("The city has a population...").
    follow_up_question = turns[2]["content"]
    assert follow_up_question.startswith("What does the document say about")
    # Topic tokens come from the second sentence.
    assert "population" in follow_up_question or "city" in follow_up_question


def test_service_generate_from_document_persists_with_source_metadata(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_document(
        document_text=_SAMPLE_DOC,
        user_id="alice",
        num_turns=4,
    )
    assert doc["user_name"] == "alice"
    assert doc["turn_count"] == 4
    assert doc["has_expected_outputs"] is True
    assert doc["generation_source"] == "document"
    assert doc["source_document_length"] == len(_SAMPLE_DOC)
    assert doc["source_document_truncated"] is False
    assert "Paris" in doc["source_document_preview"]
    # Conversation name was derived from the first sentence.
    assert doc["conversation_name"].startswith("generated: ")


def test_service_generate_from_document_persists_to_collection(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_document(
        document_text=_SAMPLE_DOC,
        user_id="alice",
        num_turns=4,
    )
    # Round-trip through the CRUD surface — the generated conversation
    # must be indistinguishable from a hand-authored one for all the
    # list/get/delete/evaluate paths downstream.
    got = svc.get_conversation(doc["conversation_id"])
    assert got is not None
    assert got["generation_source"] == "document"
    assert got["turn_count"] == 4


def test_service_generate_from_document_truncates_long_source(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    long_doc = "This is a sentence. " * 500  # ~10k chars
    doc = svc.generate_from_document(
        document_text=long_doc,
        user_id="alice",
        num_turns=4,
    )
    assert doc["source_document_truncated"] is True
    assert len(doc["source_document_preview"]) == SOURCE_DOCUMENT_PREVIEW_LEN
    # Service strips leading/trailing whitespace before persisting so preview
    # and length stay consistent — compare against the stripped length.
    assert doc["source_document_length"] == len(long_doc.strip())


def test_service_generate_from_document_uses_injected_generator(fake_db):
    calls = []

    def stub_gen(text, n):
        calls.append((text, n))
        return [
            {"role": "user", "content": _INJECTED_USER_TURN},
            {
                "role": "assistant",
                "content": _INJECTED_ASSISTANT_TURN,
                "expected_output": _INJECTED_ASSISTANT_TURN,
            },
        ]

    svc = ConversationEvaluationService(db=fake_db, generator=stub_gen)
    doc = svc.generate_from_document(
        document_text="anything",
        user_id="alice",
        num_turns=6,
    )
    assert len(calls) == 1
    assert calls[0] == ("anything", 6)
    assert doc["turn_count"] == 2
    assert doc["turns"][0]["content"] == _INJECTED_USER_TURN


def test_service_generate_from_document_rejects_empty_doc(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.generate_from_document(document_text="", user_id="alice")


def test_service_generate_from_document_rejects_empty_generator_result(fake_db):
    # An LLM-backed generator that returns [] (e.g. model refused) must
    # surface as ValueError at the service boundary rather than
    # persisting an empty conversation that looks valid in list views.
    svc = ConversationEvaluationService(
        db=fake_db, generator=lambda text, n: [],
    )
    with pytest.raises(ValueError):
        svc.generate_from_document(document_text=_SAMPLE_DOC, user_id="alice")


def test_service_generate_from_document_respects_explicit_name(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_document(
        document_text=_SAMPLE_DOC,
        conversation_name="my-template",
        user_id="alice",
        num_turns=4,
    )
    # Explicit name overrides the auto-derived one.
    assert doc["conversation_name"] == "my-template"


def test_service_generate_is_deterministic(fake_db):
    # Same doc + same num_turns + default generator must produce the
    # same turn shape — otherwise scheduled re-generation churns the
    # conversation_sets collection on every run.
    svc1 = ConversationEvaluationService(db=fake_db)
    svc2 = ConversationEvaluationService(db=fake_db)
    doc1 = svc1.generate_from_document(
        _SAMPLE_DOC, user_id="alice", num_turns=6,
    )
    doc2 = svc2.generate_from_document(
        _SAMPLE_DOC, user_id="alice", num_turns=6,
    )
    # UUIDs and timestamps differ; the turn content must not.
    assert [(t["role"], t["content"]) for t in doc1["turns"]] == \
           [(t["role"], t["content"]) for t in doc2["turns"]]


def test_default_generated_turns_constant_is_within_bounds():
    # Guardrail against a config change that would break callers
    # defaulting to DEFAULT_GENERATED_TURNS.
    assert MIN_GENERATED_TURNS <= DEFAULT_GENERATED_TURNS <= MAX_GENERATED_TURNS


# ----------------------------------------------------------------------
# Scenario → multi-turn generation (Phase 2 completion)
# ----------------------------------------------------------------------

_SAMPLE_SCENARIO = (
    "A customer wants to upgrade their subscription from Basic to Pro "
    "and is asking about the new features they'll get access to."
)
_SAMPLE_OUTCOME = (
    "The agent confirms the upgrade path from Basic to Pro. "
    "The agent lists the three Pro-tier features. "
    "The agent quotes the new monthly price. "
    "The agent processes the payment and issues a confirmation."
)


def test_default_scenario_generator_empty_scenario_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario("", _SAMPLE_OUTCOME, num_turns=4)


def test_default_scenario_generator_empty_outcome_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario(_SAMPLE_SCENARIO, "", num_turns=4)


def test_default_scenario_generator_whitespace_only_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario(
            "   \n\t  ", _SAMPLE_OUTCOME, num_turns=4
        )


def test_default_scenario_generator_num_turns_below_min_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario(
            _SAMPLE_SCENARIO, _SAMPLE_OUTCOME,
            num_turns=MIN_GENERATED_TURNS - 1,
        )


def test_default_scenario_generator_num_turns_above_max_raises():
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario(
            _SAMPLE_SCENARIO, _SAMPLE_OUTCOME,
            num_turns=MAX_GENERATED_TURNS + 1,
        )


def test_default_scenario_generator_rounds_odd_num_turns_down():
    # 5 → 4 (always ends on an assistant turn, same rule as doc gen).
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=5,
    )
    assert len(turns) == 4
    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"]


def test_default_scenario_generator_produces_requested_pair_count():
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=6,
    )
    assert len(turns) == 6
    assert [t["role"] for t in turns] == [
        "user", "assistant", "user", "assistant", "user", "assistant",
    ]


def test_default_scenario_generator_first_exchange_is_scenario_intro():
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=4,
    )
    # Opener must carry the scenario verbatim so reviewers can eyeball
    # that the generated template really is about the scenario.
    assert "customer wants to upgrade" in turns[0]["content"].lower()
    assert turns[0]["topic_tag"] == "scenario_intro"
    assert turns[1]["topic_tag"] == "outcome_intro"
    # Opener's assistant turn grounds in the first sentence(s) of the outcome.
    assert "upgrade path" in turns[1]["expected_output"].lower()


def test_default_scenario_generator_assistant_content_matches_expected():
    # Same self-matching contract as the doc generator — a generated
    # template scores 1.0 against default_turn_scorer out of the box.
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=8,
    )
    assistant_turns = [t for t in turns if t["role"] == "assistant"]
    for t in assistant_turns:
        assert t["content"] == t["expected_output"]


def test_default_scenario_generator_cycles_outcome_sentences():
    # 2-sentence outcome + num_turns=8 should still produce 8 turns
    # (cycle through sentences rather than truncating).
    short_outcome = "The agent resolves the issue. The agent logs the ticket."
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, short_outcome, num_turns=8,
    )
    assert len(turns) == 8


def test_default_scenario_generator_follow_up_questions_anchor_on_topic():
    turns = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=6,
    )
    # Second user turn is a follow-up — its content should start with
    # the "What should happen regarding" framing so the evaluator can
    # see the structure without re-reading the generator.
    assert turns[2]["content"].startswith("What should happen regarding")
    assert turns[2]["topic_tag"] == "outcome_1"


def test_default_scenario_generator_deterministic():
    turns1 = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=6,
    )
    turns2 = default_generate_turns_from_scenario(
        _SAMPLE_SCENARIO, _SAMPLE_OUTCOME, num_turns=6,
    )
    assert turns1 == turns2


def test_default_scenario_generator_outcome_with_no_sentences_raises():
    # Outcome that's non-empty but contains no sentence-terminator
    # punctuation collapses to a single "sentence"; the real failure
    # mode is an outcome that's effectively empty after stripping.
    # This test documents that whitespace-only outcomes raise.
    with pytest.raises(ValueError):
        default_generate_turns_from_scenario(
            _SAMPLE_SCENARIO, "   ", num_turns=4,
        )


def test_service_generate_from_scenario_persists_with_metadata(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_scenario(
        scenario=_SAMPLE_SCENARIO,
        expected_outcome=_SAMPLE_OUTCOME,
        user_id="alice",
        num_turns=6,
    )
    assert doc["user_name"] == "alice"
    assert doc["turn_count"] == 6
    assert doc["has_expected_outputs"] is True
    assert doc["generation_source"] == "scenario"
    assert doc["source_scenario_length"] == len(_SAMPLE_SCENARIO)
    assert doc["expected_outcome_length"] == len(_SAMPLE_OUTCOME)
    assert doc["source_scenario_truncated"] is False
    assert doc["expected_outcome_truncated"] is False
    assert "customer wants to upgrade" in doc["source_scenario_preview"].lower()
    assert "upgrade path" in doc["expected_outcome_preview"].lower()
    # Auto-derived name from first 60 chars of scenario.
    assert doc["conversation_name"].startswith("scenario: ")


def test_service_generate_from_scenario_round_trips_through_crud(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_scenario(
        scenario=_SAMPLE_SCENARIO,
        expected_outcome=_SAMPLE_OUTCOME,
        user_id="alice",
        num_turns=4,
    )
    got = svc.get_conversation(doc["conversation_id"])
    assert got is not None
    assert got["generation_source"] == "scenario"
    assert got["turn_count"] == 4


def test_service_generate_from_scenario_truncates_long_source(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    long_scenario = "A customer calls. " * 300  # ~5400 chars
    long_outcome = "The agent helps them. " * 300
    doc = svc.generate_from_scenario(
        scenario=long_scenario,
        expected_outcome=long_outcome,
        user_id="alice",
        num_turns=4,
    )
    assert doc["source_scenario_truncated"] is True
    assert doc["expected_outcome_truncated"] is True
    assert len(doc["source_scenario_preview"]) == SCENARIO_PREVIEW_LEN
    assert len(doc["expected_outcome_preview"]) == SCENARIO_PREVIEW_LEN


def test_service_generate_from_scenario_uses_injected_generator(fake_db):
    calls = []

    def stub_gen(scenario, outcome, n):
        calls.append((scenario, outcome, n))
        return [
            {"role": "user", "content": _INJECTED_USER_TURN},
            {
                "role": "assistant",
                "content": _INJECTED_ASSISTANT_TURN,
                "expected_output": _INJECTED_ASSISTANT_TURN,
            },
        ]

    svc = ConversationEvaluationService(db=fake_db, scenario_generator=stub_gen)
    doc = svc.generate_from_scenario(
        scenario="anything",
        expected_outcome="something else",
        user_id="alice",
        num_turns=6,
    )
    assert len(calls) == 1
    assert calls[0] == ("anything", "something else", 6)
    assert doc["turn_count"] == 2
    assert doc["turns"][0]["content"] == _INJECTED_USER_TURN


def test_service_generate_from_scenario_rejects_empty_scenario(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.generate_from_scenario(
            scenario="",
            expected_outcome=_SAMPLE_OUTCOME,
            user_id="alice",
        )


def test_service_generate_from_scenario_rejects_empty_outcome(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    with pytest.raises(ValueError):
        svc.generate_from_scenario(
            scenario=_SAMPLE_SCENARIO,
            expected_outcome="",
            user_id="alice",
        )


def test_service_generate_from_scenario_rejects_empty_generator_result(fake_db):
    svc = ConversationEvaluationService(
        db=fake_db,
        scenario_generator=lambda s, o, n: [],
    )
    with pytest.raises(ValueError):
        svc.generate_from_scenario(
            scenario=_SAMPLE_SCENARIO,
            expected_outcome=_SAMPLE_OUTCOME,
            user_id="alice",
        )


def test_service_generate_from_scenario_respects_explicit_name(fake_db):
    svc = ConversationEvaluationService(db=fake_db)
    doc = svc.generate_from_scenario(
        scenario=_SAMPLE_SCENARIO,
        expected_outcome=_SAMPLE_OUTCOME,
        conversation_name="my-scenario-template",
        user_id="alice",
        num_turns=4,
    )
    assert doc["conversation_name"] == "my-scenario-template"


def test_service_generate_from_scenario_is_deterministic(fake_db):
    # Same inputs → same turn content, matching the doc-gen guarantee so
    # scheduled re-generation doesn't churn the collection.
    svc1 = ConversationEvaluationService(db=fake_db)
    svc2 = ConversationEvaluationService(db=fake_db)
    doc1 = svc1.generate_from_scenario(
        scenario=_SAMPLE_SCENARIO,
        expected_outcome=_SAMPLE_OUTCOME,
        user_id="alice",
        num_turns=6,
    )
    doc2 = svc2.generate_from_scenario(
        scenario=_SAMPLE_SCENARIO,
        expected_outcome=_SAMPLE_OUTCOME,
        user_id="alice",
        num_turns=6,
    )
    assert [(t["role"], t["content"]) for t in doc1["turns"]] == \
           [(t["role"], t["content"]) for t in doc2["turns"]]


def test_scenario_preview_len_is_reasonable():
    # Guardrail: if someone widens the preview to a huge value the
    # Mongo doc bloat will surprise them — this test fails loudly
    # rather than waiting for a production incident.
    assert 100 <= SCENARIO_PREVIEW_LEN <= 2000
