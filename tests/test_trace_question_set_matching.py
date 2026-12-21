"""Tests for trace ↔ question-set input-similarity matching (ADR-023 Phase 2)."""
from __future__ import annotations

import sys
import types
from typing import Any

# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_MLFLOW_TRACKING = 'mlflow.tracking'
_WHAT_IS_PYTHON = 'what is python'
_VALID_Q = 'valid q'
_WHAT_IS_PYTHON_PROG = 'what is python programming'
_ALPHA_BETA_GAMMA = 'alpha beta gamma'
_PYTHON_PROGRAMMING = 'python programming'


# mlflow and mlflow.tracking must be stubbed before importing trace_import_service
# (environment mlflow has an incompatible cachetools).
if "mlflow" not in sys.modules:
    _mlflow_stub = types.ModuleType("mlflow")
    _mlflow_stub.set_tracking_uri = lambda *_a, **_k: None
    sys.modules["mlflow"] = _mlflow_stub
if _MLFLOW_TRACKING not in sys.modules:
    _tracking_stub = types.ModuleType(_MLFLOW_TRACKING)

    class _MlflowClientStub:  # noqa: D401 - minimal stub
        def __init__(self, *a, **k):
            pass  # Minimal stub: no MLflow client session in tests

    _tracking_stub.MlflowClient = _MlflowClientStub
    sys.modules[_MLFLOW_TRACKING] = _tracking_stub

import pytest  # noqa: E402

from services.trace_import_service import (  # noqa: E402
    TRACES_COLLECTION,
    TraceImportService,
    _empty_trace_match_result,
    _jaccard_similarity,
    _tokenize_trace_input,
    default_match_trace_to_question_set,
)


# ----------------------------------------------------------------------
# Pure-function tests: default_match_trace_to_question_set
# ----------------------------------------------------------------------

def test_match_blank_trace_input_returns_empty():
    result = default_match_trace_to_question_set("", [{"question": "hi"}])
    assert result == _empty_trace_match_result()


def test_match_whitespace_only_trace_input_returns_empty():
    result = default_match_trace_to_question_set("   \t\n ", [{"question": "hi"}])
    assert result["matches"] == []
    assert result["top_match"] is None
    assert result["total_candidates"] == 0


def test_match_non_string_trace_input_returns_empty():
    result = default_match_trace_to_question_set(None, [{"question": "hi"}])  # type: ignore[arg-type]
    assert result["total_candidates"] == 0
    result2 = default_match_trace_to_question_set(42, [{"question": "hi"}])  # type: ignore[arg-type]
    assert result2["total_candidates"] == 0


def test_match_none_qa_pairs_returns_empty():
    result = default_match_trace_to_question_set("what is the weather", None)  # type: ignore[arg-type]
    assert result == _empty_trace_match_result()


def test_match_non_iterable_qa_pairs_returns_empty():
    result = default_match_trace_to_question_set("hello", 42)  # type: ignore[arg-type]
    assert result == _empty_trace_match_result()


def test_match_skips_non_dict_entries():
    qa = [
        "not a dict",
        {"question": _WHAT_IS_PYTHON},
        None,
        42,
    ]
    result = default_match_trace_to_question_set(_WHAT_IS_PYTHON, qa)
    # Only the one real dict counts
    assert result["total_candidates"] == 1
    assert result["top_match"]["question"] == _WHAT_IS_PYTHON


def test_match_skips_entries_without_question():
    qa = [
        {"groundtruth": "no question here"},
        {"question": ""},
        {"question": "   "},
        {"question": _VALID_Q},
    ]
    result = default_match_trace_to_question_set(_VALID_Q, qa)
    assert result["total_candidates"] == 1
    assert result["top_match"]["question"] == _VALID_Q


def test_match_identical_question_scores_1():
    qa = [{"question": _WHAT_IS_PYTHON_PROG}]
    result = default_match_trace_to_question_set(_WHAT_IS_PYTHON_PROG, qa)
    assert result["top_match"]["score"] == 1.0
    assert result["ranked_candidates"] == 1


def test_match_completely_different_scores_0():
    qa = [{"question": "what is rust"}]
    result = default_match_trace_to_question_set("quantum physics explained", qa)
    assert result["top_match"]["score"] == 0.0
    # Default min_score=0.0 so even 0-score matches appear
    assert result["ranked_candidates"] == 1


def test_match_min_score_filters_low_matches():
    qa = [
        {"question": "what is rust"},  # 0-token overlap
        {"question": _WHAT_IS_PYTHON_PROG},
    ]
    result = default_match_trace_to_question_set(
        _WHAT_IS_PYTHON_PROG,
        qa,
        min_score=0.5,
    )
    # Only the exact match survives min_score=0.5
    assert result["ranked_candidates"] == 1
    assert result["top_match"]["question"] == _WHAT_IS_PYTHON_PROG


def test_match_ranking_is_score_descending():
    qa = [
        {"question": "what is rust programming"},  # partial overlap
        {"question": "quantum physics explained"},  # no overlap
        {"question": _WHAT_IS_PYTHON_PROG},  # exact
    ]
    result = default_match_trace_to_question_set(_WHAT_IS_PYTHON_PROG, qa)
    assert result["matches"][0]["rank"] == 1
    assert result["matches"][0]["question"] == _WHAT_IS_PYTHON_PROG
    # Second rank should be the partial-overlap one, not the zero-overlap one
    assert result["matches"][1]["rank"] == 2
    assert "rust" in result["matches"][1]["question"]


def test_match_ties_broken_by_original_index():
    # Two candidates that produce identical Jaccard scores → earlier wins
    qa = [
        {"question": _ALPHA_BETA_GAMMA, "_id": "first"},
        {"question": _ALPHA_BETA_GAMMA, "_id": "second"},
    ]
    result = default_match_trace_to_question_set(_ALPHA_BETA_GAMMA, qa)
    assert result["matches"][0]["question_set_entry_id"] == "first"
    assert result["matches"][1]["question_set_entry_id"] == "second"


def test_match_top_k_limits_returned_matches():
    qa = [
        {"question": f"question number {i} with python context"}
        for i in range(10)
    ]
    result = default_match_trace_to_question_set(
        "question about python",
        qa,
        top_k=3,
    )
    assert len(result["matches"]) == 3
    assert [m["rank"] for m in result["matches"]] == [1, 2, 3]
    # But ranked_candidates reports all that passed min_score
    assert result["ranked_candidates"] == 10


def test_match_top_k_zero_returns_no_matches_but_counts():
    qa = [{"question": "alpha"}, {"question": "beta"}]
    result = default_match_trace_to_question_set("alpha", qa, top_k=0)
    assert result["matches"] == []
    assert result["top_match"] is None
    # Ranked count still reflects the ones that passed min_score
    assert result["ranked_candidates"] == 2
    assert result["total_candidates"] == 2


def test_match_top_k_negative_treated_as_zero():
    qa = [{"question": "alpha"}]
    result = default_match_trace_to_question_set("alpha", qa, top_k=-5)
    assert result["matches"] == []


def test_match_top_k_invalid_falls_back_to_zero():
    qa = [{"question": "alpha"}]
    bad_top_k: Any = "lots"
    result = default_match_trace_to_question_set("alpha", qa, top_k=bad_top_k)
    assert result["matches"] == []


def test_match_returns_groundtruth_from_groundtruth_or_response_field():
    qa = [
        {"question": "alpha", "groundtruth": "A1"},
        {"question": "beta", "response": "B1"},
    ]
    result_a = default_match_trace_to_question_set("alpha", qa)
    result_b = default_match_trace_to_question_set("beta", qa)
    assert result_a["top_match"]["groundtruth"] == "A1"
    assert result_b["top_match"]["groundtruth"] == "B1"


def test_match_injectable_similarity_fn():
    # Custom similarity function that prefers longer candidate questions
    def length_sim(trace_tokens, cand_tokens):
        return min(len(cand_tokens) / 10.0, 1.0)

    qa = [
        {"question": "short"},
        {"question": "this one has many more tokens to win"},
    ]
    result = default_match_trace_to_question_set(
        "any input",
        qa,
        similarity_fn=length_sim,
    )
    assert result["top_match"]["question"].startswith("this one")


def test_match_similarity_fn_raising_skips_candidate():
    call_count = {"n": 0}

    def flaky_sim(trace_tokens, cand_tokens):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("boom")
        return 0.5

    qa = [{"question": "alpha"}, {"question": "beta"}]
    result = default_match_trace_to_question_set("alpha beta", qa, similarity_fn=flaky_sim)
    # The first candidate is skipped; only the second is ranked
    assert result["ranked_candidates"] == 1
    assert result["top_match"]["question"] == "beta"


def test_match_similarity_fn_returning_non_numeric_skips_candidate():
    def bad_sim(trace_tokens, cand_tokens):
        return "not a number"

    qa = [{"question": "alpha"}]
    result = default_match_trace_to_question_set("alpha", qa, similarity_fn=bad_sim)
    assert result["ranked_candidates"] == 0


def test_match_does_not_mutate_inputs():
    qa = [
        {"question": "alpha", "_id": "x"},
        {"question": "beta", "_id": "y"},
    ]
    import copy
    snapshot = copy.deepcopy(qa)
    default_match_trace_to_question_set("alpha", qa)
    assert qa == snapshot


def test_match_entry_id_falls_back_to_id_field():
    qa = [{"question": "alpha", "id": "my-id"}]
    result = default_match_trace_to_question_set("alpha", qa)
    assert result["top_match"]["question_set_entry_id"] == "my-id"


def test_match_entry_id_handles_none():
    qa = [{"question": "alpha"}]
    result = default_match_trace_to_question_set("alpha", qa)
    assert result["top_match"]["question_set_entry_id"] is None


def test_match_tokenizer_case_insensitive():
    qa = [{"question": "WHAT IS PYTHON"}]
    result = default_match_trace_to_question_set(_WHAT_IS_PYTHON, qa)
    assert result["top_match"]["score"] == 1.0


def test_match_tokenizer_ignores_punctuation():
    qa = [{"question": "what-is-python?"}]
    result = default_match_trace_to_question_set("what is python!", qa)
    assert result["top_match"]["score"] == 1.0


# ----------------------------------------------------------------------
# Helper function tests
# ----------------------------------------------------------------------

def test_tokenize_blank_returns_empty():
    assert _tokenize_trace_input("") == set()
    assert _tokenize_trace_input("   ") == set()
    bad_input: Any = None
    assert _tokenize_trace_input(bad_input) == set()


def test_jaccard_both_empty_returns_1():
    assert _jaccard_similarity(set(), set()) == 1.0


def test_jaccard_one_empty_returns_0():
    assert _jaccard_similarity({"a"}, set()) == 0.0
    assert _jaccard_similarity(set(), {"a"}) == 0.0


# ----------------------------------------------------------------------
# Service method tests
# ----------------------------------------------------------------------

def _make_service(fake_db):
    svc = TraceImportService()
    svc.db = fake_db
    return svc


def test_service_rejects_blank_trace_id(fake_db):
    svc = _make_service(fake_db)
    with pytest.raises(ValueError, match="trace_id"):
        svc.match_trace_to_question_set(trace_id="", question_set_id="qs1")


def test_service_rejects_blank_question_set_id(fake_db):
    svc = _make_service(fake_db)
    with pytest.raises(ValueError, match="question_set_id"):
        svc.match_trace_to_question_set(trace_id="t1", question_set_id="")


def test_service_raises_when_trace_not_found(fake_db):
    svc = _make_service(fake_db)
    with pytest.raises(ValueError, match="Trace not found"):
        svc.match_trace_to_question_set(trace_id="missing", question_set_id="qs1")


def test_service_empty_question_set_returns_empty_matches(fake_db):
    fake_db.get_collection(TRACES_COLLECTION).insert_one({
        "trace_id": "t1",
        "extracted_input": _WHAT_IS_PYTHON,
    })
    # No rows in generated_qna for qs1
    svc = _make_service(fake_db)
    result = svc.match_trace_to_question_set(trace_id="t1", question_set_id="qs1")
    assert result["matches"] == []
    assert result["trace_id"] == "t1"
    assert result["question_set_id"] == "qs1"
    assert result["trace_input"] == _WHAT_IS_PYTHON


def test_service_ranks_matches_end_to_end(fake_db):
    fake_db.get_collection(TRACES_COLLECTION).insert_one({
        "trace_id": "t1",
        "extracted_input": _WHAT_IS_PYTHON_PROG,
    })
    qna_col = fake_db.get_collection("generated_qna")
    qna_col.insert_many([
        {"question_set_id": "qs1", "question": _WHAT_IS_PYTHON_PROG, "groundtruth": "correct"},
        {"question_set_id": "qs1", "question": "unrelated rust question", "groundtruth": "other"},
        {"question_set_id": "qs1", "question": "python tutorial overview", "groundtruth": "partial"},
        # Different question set — must not appear in results
        {"question_set_id": "qs2", "question": _WHAT_IS_PYTHON_PROG, "groundtruth": "wrong set"},
    ])

    svc = _make_service(fake_db)
    result = svc.match_trace_to_question_set(trace_id="t1", question_set_id="qs1", top_k=3)
    assert result["trace_id"] == "t1"
    assert result["question_set_id"] == "qs1"
    assert result["trace_input"] == _WHAT_IS_PYTHON_PROG
    assert result["total_candidates"] == 3
    assert result["top_match"]["question"] == _WHAT_IS_PYTHON_PROG
    assert result["top_match"]["groundtruth"] == "correct"
    assert len(result["matches"]) == 3


def test_service_falls_back_to_extract_user_input_when_extracted_input_missing(fake_db):
    fake_db.get_collection(TRACES_COLLECTION).insert_one({
        "trace_id": "t1",
        # No extracted_input; rely on request_preview path
        "request_preview": (
            '{"messages": [{"role": "user", "content": "'
            + _WHAT_IS_PYTHON
            + '"}]}'
        ),
    })
    fake_db.get_collection("generated_qna").insert_one({
        "question_set_id": "qs1",
        "question": _WHAT_IS_PYTHON,
        "groundtruth": "gt",
    })

    svc = _make_service(fake_db)
    result = svc.match_trace_to_question_set(trace_id="t1", question_set_id="qs1")
    assert result["trace_input"] == _WHAT_IS_PYTHON
    assert result["top_match"]["score"] == 1.0


def test_service_min_score_passes_through(fake_db):
    fake_db.get_collection(TRACES_COLLECTION).insert_one({
        "trace_id": "t1",
        "extracted_input": _PYTHON_PROGRAMMING,
    })
    qna_col = fake_db.get_collection("generated_qna")
    qna_col.insert_many([
        {"question_set_id": "qs1", "question": _PYTHON_PROGRAMMING},
        {"question_set_id": "qs1", "question": "quantum physics"},
    ])
    svc = _make_service(fake_db)
    result = svc.match_trace_to_question_set(
        trace_id="t1",
        question_set_id="qs1",
        min_score=0.5,
    )
    assert result["ranked_candidates"] == 1
    assert result["top_match"]["question"] == _PYTHON_PROGRAMMING
