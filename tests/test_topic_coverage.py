"""Tests for topic coverage gap analysis (ADR-009 deferred phase)."""
from __future__ import annotations

import json
import math
from typing import Any

import pytest

from services.topic_coverage_service import (
    TopicCoverageService,
    default_topic_coverage_gap_analysis,
)


def _t(name, count=1):
    return {"topic_name": name, "qa_count": count}


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_none_input_returns_empty_with_reason():
    result = default_topic_coverage_gap_analysis(None)
    assert result["total_topics"] == 0
    assert result["skipped_reason"] == "input_missing"


def test_empty_list_returns_empty_without_reason():
    result = default_topic_coverage_gap_analysis([])
    assert result["total_topics"] == 0
    assert result["skipped_reason"] is None


def test_non_list_input_coerced_to_empty():
    result = default_topic_coverage_gap_analysis(42)
    assert result["total_topics"] == 0
    assert result["skipped_reason"] is None


def test_single_topic_above_threshold_is_neither_sparse_nor_deficit():
    result = default_topic_coverage_gap_analysis(
        [_t("Geography", 10)], min_qa_threshold=5,
    )
    assert result["total_topics"] == 1
    assert result["total_qas"] == 10
    assert result["sparse_topic_count"] == 0
    assert result["dominant_topic_count"] == 1
    assert result["dominant_topics"][0]["share"] == 1.0


def test_all_topics_sparse_when_below_threshold():
    topics = [_t("A", 1), _t("B", 2), _t("C", 3)]
    result = default_topic_coverage_gap_analysis(topics, min_qa_threshold=10)
    assert result["sparse_topic_count"] == 3
    # Sorted by largest deficit first.
    deficits = [s["deficit"] for s in result["sparse_topics"]]
    assert deficits == sorted(deficits, reverse=True)
    assert result["sparse_topics"][0]["topic_name"] == "A"


def test_dominant_topics_sorted_by_qa_count_descending():
    topics = [_t("small", 2), _t("big", 20), _t("mid", 10)]
    result = default_topic_coverage_gap_analysis(topics, dominant_top_n=3)
    names = [d["topic_name"] for d in result["dominant_topics"]]
    assert names == ["big", "mid", "small"]
    assert result["dominant_topics"][0]["share"] == round(20 / 32, 4)


def test_dominant_top_n_caps_list():
    topics = [_t(f"t{i}", 10 - i) for i in range(7)]
    result = default_topic_coverage_gap_analysis(topics, dominant_top_n=3)
    assert len(result["dominant_topics"]) == 3
    assert result["dominant_topic_count"] == 3


def test_dominant_top_n_zero_empties_list():
    topics = [_t("A", 10), _t("B", 5)]
    result = default_topic_coverage_gap_analysis(topics, dominant_top_n=0)
    assert result["dominant_topics"] == []
    assert result["dominant_topic_count"] == 0


def test_threshold_zero_suppresses_sparse_bucket():
    topics = [_t("A", 1), _t("B", 1)]
    result = default_topic_coverage_gap_analysis(topics, min_qa_threshold=0)
    assert result["sparse_topics"] == []
    assert result["sparse_topic_count"] == 0
    # coverage_ratio special-cases threshold=0 → all topics "covered".
    assert result["distribution"]["coverage_ratio"] == 1.0


def test_gini_zero_for_perfectly_even_distribution():
    topics = [_t("A", 5), _t("B", 5), _t("C", 5), _t("D", 5)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["distribution"]["gini"] == 0.0


def test_gini_high_when_one_topic_dominates():
    topics = [_t("big", 100)] + [_t(f"t{i}", 1) for i in range(10)]
    result = default_topic_coverage_gap_analysis(topics)
    # Heavy concentration on one topic → gini closer to 1 than 0.
    assert result["distribution"]["gini"] > 0.5


def test_entropy_zero_for_single_topic():
    result = default_topic_coverage_gap_analysis([_t("only", 10)])
    assert result["distribution"]["entropy"] == 0.0
    assert result["distribution"]["normalized_entropy"] == 0.0


def test_entropy_maxes_for_uniform():
    topics = [_t(f"t{i}", 4) for i in range(4)]
    result = default_topic_coverage_gap_analysis(topics)
    # Normalized entropy of uniform distribution == 1.0.
    assert result["distribution"]["normalized_entropy"] == 1.0
    assert math.isclose(result["distribution"]["entropy"], math.log(4), abs_tol=1e-3)


def test_coverage_ratio_reflects_above_threshold_fraction():
    topics = [_t("A", 1), _t("B", 5), _t("C", 10), _t("D", 2)]
    result = default_topic_coverage_gap_analysis(topics, min_qa_threshold=5)
    # B and C are at/above threshold → 2/4 = 0.5.
    assert result["distribution"]["coverage_ratio"] == 0.5


def test_max_share_reflects_biggest_topic():
    topics = [_t("big", 80), _t("small", 20)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["distribution"]["max_share"] == 0.8


def test_expected_topics_finds_missing_and_unexpected():
    topics = [_t("Geography", 5), _t("Physics", 3)]
    result = default_topic_coverage_gap_analysis(
        topics, expected_topics=["Geography", "Literature", "History"],
    )
    assert result["missing_expected_count"] == 2
    assert result["missing_expected"] == ["History", "Literature"]
    assert result["unexpected_topic_count"] == 1
    assert result["unexpected_topics"] == ["Physics"]
    assert result["summary"]["has_expected_list"] is True


def test_expected_topics_none_skips_bucket():
    topics = [_t("X", 5)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["missing_expected"] == []
    assert result["unexpected_topics"] == []
    assert result["summary"]["has_expected_list"] is False


def test_expected_topics_empty_list_means_all_unexpected():
    topics = [_t("X", 5), _t("Y", 3)]
    result = default_topic_coverage_gap_analysis(topics, expected_topics=[])
    assert result["missing_expected_count"] == 0
    assert result["unexpected_topics"] == ["X", "Y"]
    assert result["summary"]["has_expected_list"] is True


def test_expected_topics_populates_missing_even_when_observed_empty():
    result = default_topic_coverage_gap_analysis(
        [], expected_topics=["Geography", "Physics"],
    )
    assert result["missing_expected"] == ["Geography", "Physics"]
    assert result["missing_expected_count"] == 2


def test_duplicate_topics_are_aggregated():
    topics = [_t("dup", 3), _t("dup", 2), _t("other", 5)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["total_topics"] == 2
    assert result["total_qas"] == 10
    dup = next(d for d in result["dominant_topics"] if d["topic_name"] == "dup")
    assert dup["qa_count"] == 5


def test_blank_topic_names_filtered_out():
    topics = [_t("", 5), _t("  ", 3), _t("Real", 2)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["total_topics"] == 1
    assert result["total_qas"] == 2


def test_sample_size_caps_bounded_lists():
    topics = [_t(f"t{i}", 1) for i in range(30)]
    result = default_topic_coverage_gap_analysis(
        topics, min_qa_threshold=10, sample_size=5,
    )
    assert len(result["sparse_topics"]) == 5
    assert result["sparse_topic_count"] == 30


def test_sample_size_zero_empties_samples_but_keeps_counts():
    topics = [_t("A", 1), _t("B", 1), _t("C", 1)]
    result = default_topic_coverage_gap_analysis(
        topics, min_qa_threshold=5, sample_size=0,
    )
    assert result["sparse_topics"] == []
    assert result["sparse_topic_count"] == 3


def test_invalid_threshold_falls_back_to_default():
    topics = [_t("A", 1)]
    bad_threshold: Any = "nope"
    result = default_topic_coverage_gap_analysis(topics, min_qa_threshold=bad_threshold)
    assert result["summary"]["min_qa_threshold"] == 5


def test_negative_threshold_coerced_to_zero():
    topics = [_t("A", 1)]
    result = default_topic_coverage_gap_analysis(topics, min_qa_threshold=-5)
    assert result["summary"]["min_qa_threshold"] == 0


def test_string_input_counts_as_single_qa():
    result = default_topic_coverage_gap_analysis(["A", "B", "A"])
    assert result["total_topics"] == 2
    assert result["total_qas"] == 3


def test_dict_input_accepted():
    result = default_topic_coverage_gap_analysis({"X": 5, "Y": 3})
    assert result["total_topics"] == 2
    assert result["total_qas"] == 8


def test_tuple_list_input_accepted():
    result = default_topic_coverage_gap_analysis([("X", 5), ("Y", 3)])
    assert result["total_topics"] == 2
    assert result["total_qas"] == 8


def test_result_is_json_serialisable():
    topics = [_t("A", 5), _t("B", 10)]
    result = default_topic_coverage_gap_analysis(
        topics, expected_topics=["A", "Z"],
    )
    roundtrip = json.loads(json.dumps(result))
    assert roundtrip["total_topics"] == 2
    assert "distribution" in roundtrip


def test_mean_and_median_computed():
    topics = [_t("A", 2), _t("B", 4), _t("C", 6)]
    result = default_topic_coverage_gap_analysis(topics)
    assert result["mean_qas_per_topic"] == 4.0
    assert result["median_qas_per_topic"] == 4.0


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_payload_delegates(fake_db):
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_payload([_t("X", 5)])
    assert result["total_topics"] == 1


def test_service_rejects_blank_question_set_id(fake_db):
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    with pytest.raises(ValueError, match="question_set_id"):
        svc.analyze_coverage_for_set(question_set_id="")
    with pytest.raises(ValueError, match="question_set_id"):
        svc.analyze_coverage_for_set(question_set_id="   ")


def test_service_empty_db_returns_empty_with_echoed_id(fake_db):
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_set(question_set_id="qs-1")
    assert result["total_topics"] == 0
    assert result["question_set_id"] == "qs-1"


def test_service_aggregates_from_generated_qna(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Literature"},
        {"question_set_id": "qs-b", "topic_name": "Physics"},  # different set
    ])
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_set(question_set_id="qs-a")
    assert result["total_topics"] == 2
    assert result["total_qas"] == 3
    assert result["question_set_id"] == "qs-a"


def test_service_filters_by_user_name(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "X", "user_name": "alice"},
        {"question_set_id": "qs-a", "topic_name": "Y", "user_name": "bob"},
        {"question_set_id": "qs-a", "topic_name": "X", "user_name": "alice"},
    ])
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    alice = svc.analyze_coverage_for_set(
        question_set_id="qs-a", user_name="alice",
    )
    assert alice["total_topics"] == 1
    assert alice["total_qas"] == 2
    unfiltered = svc.analyze_coverage_for_set(question_set_id="qs-a")
    assert unfiltered["total_topics"] == 2


def test_service_skips_blank_topic_name_docs(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": ""},
        {"question_set_id": "qs-a", "topic_name": None},
        {"question_set_id": "qs-a", "topic_name": "Real"},
    ])
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_set(question_set_id="qs-a")
    assert result["total_topics"] == 1
    assert result["total_qas"] == 1


def test_service_passes_threshold_and_expected(fake_db):
    col = fake_db.get_collection("generated_qna")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Geography"},
        {"question_set_id": "qs-a", "topic_name": "Literature"},
    ])
    svc = TopicCoverageService(db=fake_db, collection_name="generated_qna")
    result = svc.analyze_coverage_for_set(
        question_set_id="qs-a",
        min_qa_threshold=2,
        expected_topics=["Geography", "Physics"],
    )
    # Literature has 1 QA → sparse. Geography has 2 → not sparse.
    sparse_names = [s["topic_name"] for s in result["sparse_topics"]]
    assert "Literature" in sparse_names
    assert "Physics" in result["missing_expected"]
