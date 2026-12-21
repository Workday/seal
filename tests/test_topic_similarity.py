"""Tests for topic similarity / overlap detection (ADR-009 deferred phase)."""
from __future__ import annotations

import json
from typing import Any

import pytest

_MACHINE_LEARNING = "Machine Learning"

from services.topic_similarity_service import (
    TopicSimilarityService,
    default_topic_similarity,
)


def _t(name, count=1):
    return {"topic_name": name, "qa_count": count}


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_both_none_inputs_return_empty_with_reason():
    result = default_topic_similarity(None, None)
    assert result["exact_match_count"] == 0
    assert result["skipped_reason"] == "both_inputs_missing"


def test_empty_lists_return_full_similarity():
    result = default_topic_similarity([], [])
    # No topics on either side → union is empty → Jaccard defined as 1.0.
    assert result["similarity"]["name_jaccard"] == 1.0
    assert result["exact_match_count"] == 0
    assert result["skipped_reason"] is None


def test_non_list_inputs_are_coerced_to_empty():
    # Integers / random objects should not raise.
    result = default_topic_similarity(42, object())
    assert result["summary"]["a_topic_count"] == 0
    assert result["summary"]["b_topic_count"] == 0


def test_identical_topics_are_exact_matches():
    a = [_t("Geography", 5), _t("Literature", 3)]
    b = [_t("Geography", 4), _t("Literature", 6)]
    result = default_topic_similarity(a, b)
    assert result["exact_match_count"] == 2
    names = [m["topic_name"] for m in result["exact_matches"]]
    assert names == ["Geography", "Literature"]
    assert result["only_in_a"] == []
    assert result["only_in_b"] == []
    assert result["similarity"]["name_jaccard"] == 1.0


def test_fully_disjoint_topics():
    a = [_t("Geography"), _t("Literature")]
    b = [_t("Physics"), _t("Chemistry")]
    result = default_topic_similarity(a, b)
    assert result["exact_match_count"] == 0
    assert {t["topic_name"] for t in result["only_in_a"]} == {"Geography", "Literature"}
    assert {t["topic_name"] for t in result["only_in_b"]} == {"Physics", "Chemistry"}
    assert result["similarity"]["name_jaccard"] == 0.0


def test_string_list_input_accepted():
    # Bare strings default to qa_count=1.
    result = default_topic_similarity(["Geography", "Literature"], ["Geography"])
    assert result["exact_match_count"] == 1
    assert result["exact_matches"][0]["a_qa_count"] == 1


def test_tuple_list_input_accepted():
    result = default_topic_similarity([("Geography", 7)], [("Geography", 3)])
    assert result["exact_matches"][0]["a_qa_count"] == 7
    assert result["exact_matches"][0]["b_qa_count"] == 3


def test_dict_input_accepted():
    result = default_topic_similarity({"Geography": 5}, {"Geography": 2, "Physics": 4})
    assert result["exact_matches"][0]["a_qa_count"] == 5
    assert {t["topic_name"] for t in result["only_in_b"]} == {"Physics"}


def test_blank_and_malformed_entries_filtered_out():
    a = [_t(""), _t("  "), {"topic_name": "Real", "qa_count": 2}, "not-a-topic-dict-but-string"]
    b = [_t("Real")]
    result = default_topic_similarity(a, b)
    # "Real" (dict) + "not-a-topic-dict-but-string" (bare string) both valid.
    assert result["summary"]["a_topic_count"] == 2
    assert result["exact_match_count"] == 1


def test_duplicate_topics_are_aggregated():
    a = [_t("Geography", 3), _t("Geography", 2)]
    b = [_t("Geography", 1)]
    result = default_topic_similarity(a, b)
    assert result["summary"]["a_qa_count"] == 5
    assert result["exact_matches"][0]["a_qa_count"] == 5


def test_fuzzy_token_overlap_pair_detected():
    a = [_t(_MACHINE_LEARNING, 10)]
    b = [_t("machine_learning models", 8)]
    # token sets: {machine, learning} vs {machine, learning, models}
    # → 2/3 ≈ 0.6667 ≥ 0.5
    result = default_topic_similarity(a, b, token_overlap_threshold=0.5)
    assert result["similar_pair_count"] == 1
    pair = result["similar_pairs"][0]
    assert pair["a_topic_name"] == _MACHINE_LEARNING
    assert pair["b_topic_name"] == "machine_learning models"
    assert pair["token_overlap"] >= 0.5
    assert result["only_in_a"] == []  # consumed by similar_pair
    assert result["only_in_b"] == []


def test_high_threshold_excludes_weak_overlap():
    a = [_t("machine learning")]
    b = [_t("learning")]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.9)
    assert result["similar_pair_count"] == 0
    assert len(result["only_in_a"]) == 1
    assert len(result["only_in_b"]) == 1


def test_threshold_clamped_to_bounds():
    a = [_t("x")]
    b = [_t("y")]
    high = default_topic_similarity(a, b, token_overlap_threshold=5.0)
    assert high["token_overlap_threshold"] == 1.0
    low = default_topic_similarity(a, b, token_overlap_threshold=-2.0)
    assert low["token_overlap_threshold"] == 0.0


def test_invalid_threshold_falls_back_to_default():
    bad_threshold: Any = "nope"
    result = default_topic_similarity([_t("a")], [_t("a")], token_overlap_threshold=bad_threshold)
    assert result["token_overlap_threshold"] == 0.5


def test_case_insensitive_tokens_but_case_sensitive_exact():
    # "geography" != "Geography" for exact match, but token overlap is 1.0.
    a = [_t("Geography", 5)]
    b = [_t("geography", 3)]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.5)
    assert result["exact_match_count"] == 0
    assert result["similar_pair_count"] == 1
    assert result["similar_pairs"][0]["token_overlap"] == 1.0


def test_qa_weighted_overlap_calculation():
    # A has 5 Geography + 5 Literature = 10 QAs.
    # Geography is in both → 5/10 = 0.5 of A's QAs overlap.
    a = [_t("Geography", 5), _t("Literature", 5)]
    b = [_t("Geography", 20), _t("Physics", 10)]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.9)
    assert result["similarity"]["qa_weighted_overlap_a"] == 0.5
    # B: 20 Geography / 30 total = 0.6667
    assert result["similarity"]["qa_weighted_overlap_b"] == round(20 / 30, 4)


def test_sample_size_caps_bounded_lists():
    a = [_t(f"topic_{i}") for i in range(30)]
    b = [_t(f"other_{i}") for i in range(25)]
    result = default_topic_similarity(a, b, sample_size=5)
    assert len(result["only_in_a"]) == 5
    assert len(result["only_in_b"]) == 5
    assert result["only_in_a_count"] == 30
    assert result["only_in_b_count"] == 25


def test_sample_size_zero_drops_samples_but_keeps_counts():
    a = [_t("a"), _t("b")]
    b = [_t("c")]
    result = default_topic_similarity(a, b, sample_size=0)
    assert result["only_in_a"] == []
    assert result["only_in_b"] == []
    assert result["only_in_a_count"] == 2
    assert result["only_in_b_count"] == 1


def test_similar_pairs_sorted_by_overlap_descending():
    a = [_t("machine learning"), _t("data science advanced")]
    b = [_t("machine learning models"), _t("data science")]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.3)
    # "data science advanced" vs "data science" → 2/3 ≈ 0.6667
    # "machine learning" vs "machine learning models" → 2/3 ≈ 0.6667
    scores = [p["token_overlap"] for p in result["similar_pairs"]]
    assert scores == sorted(scores, reverse=True)


def test_each_a_name_pairs_with_best_b():
    a = [_t("python programming")]
    b = [_t("python basics"), _t("python programming language")]
    # Prefer "python programming language" because 2/3 > 1/2.
    result = default_topic_similarity(a, b, token_overlap_threshold=0.3)
    assert result["similar_pair_count"] == 1
    assert result["similar_pairs"][0]["b_topic_name"] == "python programming language"


def test_similar_pair_removes_entries_from_only_lists():
    a = [_t("ML basics", 3)]
    b = [_t("ml basics tutorial", 4)]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.5)
    assert result["similar_pair_count"] == 1
    assert result["only_in_a"] == []
    assert result["only_in_b"] == []


def test_summary_counts_match_input_totals():
    a = [_t("X", 3), _t("Y", 4)]
    b = [_t("X", 1), _t("Z", 2)]
    result = default_topic_similarity(a, b)
    assert result["summary"] == {
        "a_topic_count": 2,
        "b_topic_count": 2,
        "a_qa_count": 7,
        "b_qa_count": 3,
    }


def test_result_is_json_serialisable():
    a = [_t("Geography", 5), _t(_MACHINE_LEARNING, 3)]
    b = [_t("geography", 2), _t("machine learning models", 4)]
    result = default_topic_similarity(a, b, token_overlap_threshold=0.3)
    roundtrip = json.loads(json.dumps(result))
    assert "similarity" in roundtrip
    assert roundtrip["similar_pair_count"] >= 1


def test_empty_b_makes_only_in_a_full():
    a = [_t("X", 3), _t("Y", 4)]
    result = default_topic_similarity(a, [])
    assert result["only_in_a_count"] == 2
    assert result["only_in_b_count"] == 0
    assert result["similarity"]["qa_weighted_overlap_a"] == 0.0


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_payloads_delegates(fake_db):
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    result = svc.similarity_between_payloads([_t("X")], [_t("X")])
    assert result["exact_match_count"] == 1


def test_service_rejects_blank_question_set_ids(fake_db):
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    with pytest.raises(ValueError, match="question_set_id_a"):
        svc.similarity_between_sets(question_set_id_a="", question_set_id_b="qs-2")
    with pytest.raises(ValueError, match="question_set_id_b"):
        svc.similarity_between_sets(question_set_id_a="qs-1", question_set_id_b="  ")


def test_service_empty_db_returns_empty_with_echoed_ids(fake_db):
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    result = svc.similarity_between_sets(
        question_set_id_a="qs-1", question_set_id_b="qs-2",
    )
    assert result["summary"]["a_topic_count"] == 0
    assert result["summary"]["b_topic_count"] == 0
    assert result["question_set_id_a"] == "qs-1"
    assert result["question_set_id_b"] == "qs-2"


def test_service_aggregates_topic_counts_from_generated_qna(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Literature"},
        {"question_set_id": "qs-b", "topic_name": "Geography"},
        {"question_set_id": "qs-b", "topic_name": "Physics"},
    ])
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    result = svc.similarity_between_sets(
        question_set_id_a="qs-a", question_set_id_b="qs-b",
    )
    assert result["summary"]["a_qa_count"] == 3
    assert result["summary"]["b_qa_count"] == 2
    match_counts = {m["topic_name"]: m for m in result["exact_matches"]}
    assert match_counts["Geography"]["a_qa_count"] == 2
    assert match_counts["Geography"]["b_qa_count"] == 1


def test_service_filters_by_user_name(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "X", "user_name": "alice"},
        {"question_set_id": "qs-a", "topic_name": "Y", "user_name": "bob"},
        {"question_set_id": "qs-b", "topic_name": "X", "user_name": "alice"},
    ])
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    alice_result = svc.similarity_between_sets(
        question_set_id_a="qs-a", question_set_id_b="qs-b", user_name="alice",
    )
    assert alice_result["summary"]["a_topic_count"] == 1
    unfiltered = svc.similarity_between_sets(
        question_set_id_a="qs-a", question_set_id_b="qs-b",
    )
    assert unfiltered["summary"]["a_topic_count"] == 2


def test_service_skips_blank_topic_name_docs(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": ""},
        {"question_set_id": "qs-a", "topic_name": None},
        {"question_set_id": "qs-a", "topic_name": "Real"},
        {"question_set_id": "qs-b", "topic_name": "Real"},
    ])
    svc = TopicSimilarityService(db=fake_db, collection_name="generated_qna")
    result = svc.similarity_between_sets(
        question_set_id_a="qs-a", question_set_id_b="qs-b",
    )
    # Only "Real" counted on A side.
    assert result["summary"]["a_qa_count"] == 1
    assert result["exact_match_count"] == 1
