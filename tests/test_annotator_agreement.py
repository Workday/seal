"""Tests for inter-annotator agreement metrics (ADR-011 deferred phase)."""
from __future__ import annotations

import json

import pytest

from services.annotator_agreement_service import (
    AnnotatorAgreementService,
    default_annotator_agreement_analysis,
)


def _r(item_id, annotator, label):
    return {"item_id": item_id, "annotator": annotator, "label": label}


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_none_input_returns_empty_with_reason():
    result = default_annotator_agreement_analysis(None)
    assert result["annotator_count"] == 0
    assert result["skipped_reason"] == "input_missing"


def test_non_list_input_returns_empty_with_reason():
    result = default_annotator_agreement_analysis("not a list")
    assert result["skipped_reason"] == "input_missing"


def test_empty_list_returns_empty_without_reason():
    result = default_annotator_agreement_analysis([])
    assert result["annotator_count"] == 0
    assert result["skipped_reason"] is None


def test_malformed_records_silently_dropped():
    reviews = [
        _r("q1", "alice", "approved"),
        {"item_id": "q2", "annotator": "bob"},  # missing label
        {"annotator": "bob", "label": "approved"},  # missing item_id
        {"item_id": "q3", "label": "approved"},  # missing annotator
        {"item_id": "", "annotator": "bob", "label": "approved"},  # blank id
        "not a dict",
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["rating_count"] == 1
    assert result["annotator_count"] == 1


def test_single_annotator_no_kappa_defined():
    reviews = [_r("q1", "alice", "approved"), _r("q2", "alice", "rejected")]
    result = default_annotator_agreement_analysis(reviews)
    assert result["annotator_count"] == 1
    assert result["labelled_item_count"] == 0  # no multi-rated items
    assert result["fleiss_kappa"] is None
    assert result["mean_cohens_kappa"] is None
    assert result["pairwise_total"] == 0
    assert result["interpretation"] == "undefined"


def test_perfect_agreement_two_annotators():
    reviews = [
        _r("q1", "alice", "approved"), _r("q1", "bob", "approved"),
        _r("q2", "alice", "rejected"), _r("q2", "bob", "rejected"),
        _r("q3", "alice", "approved"), _r("q3", "bob", "approved"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["pairwise_percent_agreement"] == 1.0
    assert result["mean_cohens_kappa"] == 1.0
    assert result["fleiss_kappa"] == 1.0
    assert result["interpretation"] == "almost_perfect"
    assert result["disagreement_item_count"] == 0


def test_total_disagreement_negative_kappa():
    # 2 annotators, 4 items, they disagree on everything with balanced
    # marginals → observed=0, expected=0.5, κ = (0 - 0.5) / (1 - 0.5) = -1
    reviews = [
        _r("q1", "alice", "approved"), _r("q1", "bob", "rejected"),
        _r("q2", "alice", "rejected"), _r("q2", "bob", "approved"),
        _r("q3", "alice", "approved"), _r("q3", "bob", "rejected"),
        _r("q4", "alice", "rejected"), _r("q4", "bob", "approved"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["pairwise_percent_agreement"] == 0.0
    assert result["mean_cohens_kappa"] == -1.0
    assert result["interpretation"] == "poor"


def test_chance_level_kappa_near_zero():
    # Balanced disagreement that doesn't look random — κ should be
    # negative (below-chance) with balanced marginals.
    reviews = [
        _r("q1", "a", "x"), _r("q1", "b", "y"),
        _r("q2", "a", "x"), _r("q2", "b", "x"),
        _r("q3", "a", "y"), _r("q3", "b", "x"),
        _r("q4", "a", "y"), _r("q4", "b", "y"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    # observed=0.5 with balanced marginals, expected=0.5 → κ=0
    assert result["mean_cohens_kappa"] == 0.0


def test_partial_agreement():
    # 4 items, alice/bob agree on 3 of 4 → 75% raw agreement
    reviews = [
        _r("q1", "alice", "approved"), _r("q1", "bob", "approved"),
        _r("q2", "alice", "rejected"), _r("q2", "bob", "rejected"),
        _r("q3", "alice", "approved"), _r("q3", "bob", "approved"),
        _r("q4", "alice", "approved"), _r("q4", "bob", "rejected"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["pairwise_percent_agreement"] == 0.75
    assert result["mean_cohens_kappa"] is not None
    assert 0.0 < result["mean_cohens_kappa"] < 1.0
    assert result["disagreement_item_count"] == 1
    assert result["disagreement_items"][0]["item_id"] == "q4"


def test_three_annotators_multiple_pairs():
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "y"), _r("q1", "c", "y"),
        _r("q2", "a", "n"), _r("q2", "b", "n"), _r("q2", "c", "n"),
        _r("q3", "a", "y"), _r("q3", "b", "y"), _r("q3", "c", "n"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    # 3 annotator pairs: (a,b), (a,c), (b,c)
    assert len(result["cohens_kappa_pairs"]) == 3
    pair_names = [(p["annotator_a"], p["annotator_b"]) for p in result["cohens_kappa_pairs"]]
    assert ("a", "b") in pair_names
    assert ("a", "c") in pair_names
    assert ("b", "c") in pair_names
    # All 3 raters present per item → fleiss defined
    assert result["fleiss_kappa"] is not None


def test_fleiss_kappa_with_variable_raters_per_item():
    # q1 has 3 raters, q2 has 2 raters — Fleiss should still compute
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "y"), _r("q1", "c", "n"),
        _r("q2", "a", "n"), _r("q2", "b", "n"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["labelled_item_count"] == 2
    assert result["fleiss_kappa"] is not None


def test_pair_with_single_shared_item_excluded_from_cohens():
    # alice/bob only overlap on q1 → only 1 shared item → pair excluded
    reviews = [
        _r("q1", "alice", "y"), _r("q1", "bob", "y"),
        _r("q2", "alice", "n"),
        _r("q3", "bob", "y"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["cohens_kappa_pairs"] == []
    assert result["mean_cohens_kappa"] is None


def test_duplicate_rating_overwrites_earlier():
    # alice rates q1 twice — second rating wins (latest overrides)
    reviews = [
        _r("q1", "alice", "approved"),
        _r("q1", "alice", "rejected"),
        _r("q1", "bob", "rejected"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    # Only 2 ratings end up on q1 (alice's 2nd + bob's)
    assert result["rating_count"] == 2
    assert result["pairwise_matching"] == 1
    assert result["pairwise_total"] == 1


def test_label_distribution_across_all_ratings():
    reviews = [
        _r("q1", "a", "approved"), _r("q1", "b", "approved"),
        _r("q2", "a", "rejected"), _r("q2", "b", "needs_revision"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["label_distribution"] == {
        "approved": 2, "needs_revision": 1, "rejected": 1,
    }


def test_annotators_list_sorted():
    reviews = [
        _r("q1", "zed", "y"), _r("q1", "alice", "y"), _r("q1", "bob", "y"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["annotators"] == ["alice", "bob", "zed"]


def test_items_by_annotator_count_histogram():
    reviews = [
        _r("q1", "a", "y"),                       # 1 rater
        _r("q2", "a", "y"), _r("q2", "b", "y"),   # 2 raters
        _r("q3", "a", "y"), _r("q3", "b", "y"), _r("q3", "c", "y"),  # 3
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["items_by_annotator_count"] == {"1": 1, "2": 1, "3": 1}


def test_disagreement_items_sorted_and_capped():
    reviews = []
    for i in range(10):
        reviews.append(_r(f"q{i:02d}", "a", "y"))
        reviews.append(_r(f"q{i:02d}", "b", "n"))
    result = default_annotator_agreement_analysis(reviews, sample_size=3)
    assert result["disagreement_item_count"] == 10
    assert len(result["disagreement_items"]) == 3
    # Items are sorted alphabetically
    ids = [d["item_id"] for d in result["disagreement_items"]]
    assert ids == sorted(ids)


def test_sample_size_zero_drops_samples():
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "n"),
        _r("q2", "a", "y"), _r("q2", "b", "n"),
    ]
    result = default_annotator_agreement_analysis(reviews, sample_size=0)
    assert result["disagreement_items"] == []
    assert result["disagreement_item_count"] == 2


def test_negative_sample_size_coerced_to_zero():
    reviews = [_r("q1", "a", "y"), _r("q1", "b", "n")]
    result = default_annotator_agreement_analysis(reviews, sample_size=-3)
    assert result["sample_size"] == 0


def test_interpretation_bands_cover_full_range():
    # κ == 1 → almost_perfect
    perfect = [
        _r("q1", "a", "y"), _r("q1", "b", "y"),
        _r("q2", "a", "n"), _r("q2", "b", "n"),
    ]
    assert default_annotator_agreement_analysis(perfect)["interpretation"] == "almost_perfect"
    # κ < 0 → poor
    poor = [
        _r("q1", "a", "y"), _r("q1", "b", "n"),
        _r("q2", "a", "n"), _r("q2", "b", "y"),
    ]
    assert default_annotator_agreement_analysis(poor)["interpretation"] == "poor"


def test_items_with_all_agreement_not_in_disagreement_list():
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "y"),
        _r("q2", "a", "n"), _r("q2", "b", "y"),  # disagree
    ]
    result = default_annotator_agreement_analysis(reviews)
    ids = [d["item_id"] for d in result["disagreement_items"]]
    assert ids == ["q2"]


def test_undefined_kappa_for_constant_labels():
    # Everyone labels everything the same → expected agreement = 1.0
    # → κ undefined (0/0). Observed = 1.0 is the useful signal.
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "y"),
        _r("q2", "a", "y"), _r("q2", "b", "y"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    # Both labels are "y" → cohen expected = 1.0 → kappa None
    pair = result["cohens_kappa_pairs"][0]
    assert pair["observed_agreement"] == 1.0
    assert pair["expected_agreement"] == 1.0
    assert pair["kappa"] is None
    assert result["fleiss_kappa"] is None


def test_result_is_json_serialisable():
    reviews = [
        _r("q1", "a", "y"), _r("q1", "b", "y"),
        _r("q2", "a", "y"), _r("q2", "b", "n"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    roundtrip = json.loads(json.dumps(result))
    assert "label_distribution" in roundtrip
    assert roundtrip["pairwise_total"] == 2


def test_non_string_ids_coerced():
    reviews = [
        {"item_id": 123, "annotator": 456, "label": "y"},
        {"item_id": 123, "annotator": 789, "label": "y"},
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["item_count"] == 1
    assert result["annotator_count"] == 2


def test_whitespace_only_fields_dropped():
    reviews = [
        {"item_id": "  ", "annotator": "a", "label": "y"},
        {"item_id": "q1", "annotator": "  ", "label": "y"},
        {"item_id": "q1", "annotator": "a", "label": "  "},
        _r("q1", "a", "y"),
    ]
    result = default_annotator_agreement_analysis(reviews)
    assert result["rating_count"] == 1


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_payload_delegates(fake_db):
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    result = svc.analyze_reviews_payload([
        _r("q1", "a", "y"), _r("q1", "b", "y"),
    ])
    assert result["item_count"] == 1


def test_service_rejects_blank_question_set_id(fake_db):
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    with pytest.raises(ValueError, match="question_set_id"):
        svc.analyze_reviews_for_set(question_set_id="")
    with pytest.raises(ValueError, match="question_set_id"):
        svc.analyze_reviews_for_set(question_set_id="  ")


def test_service_rejects_blank_topic_name_when_supplied(fake_db):
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    with pytest.raises(ValueError, match="topic_name"):
        svc.analyze_reviews_for_set(question_set_id="qs-1", topic_name="  ")


def test_service_empty_db_returns_empty_with_echoed_id(fake_db):
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    result = svc.analyze_reviews_for_set(question_set_id="qs-1")
    assert result["item_count"] == 0
    assert result["question_set_id"] == "qs-1"


def test_service_aggregates_from_reviews_collection(fake_db):
    col = fake_db.get_collection("reviews")
    col.insert_many([
        {"question_set_id": "qs-a", "item_id": "q1", "annotator": "alice", "label": "approved"},
        {"question_set_id": "qs-a", "item_id": "q1", "annotator": "bob", "label": "approved"},
        {"question_set_id": "qs-a", "item_id": "q2", "annotator": "alice", "label": "rejected"},
        {"question_set_id": "qs-a", "item_id": "q2", "annotator": "bob", "label": "approved"},
        {"question_set_id": "qs-b", "item_id": "x1", "annotator": "alice", "label": "approved"},
    ])
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    result = svc.analyze_reviews_for_set(question_set_id="qs-a")
    assert result["item_count"] == 2
    assert result["annotator_count"] == 2
    assert result["question_set_id"] == "qs-a"


def test_service_filters_by_topic_name(fake_db):
    col = fake_db.get_collection("reviews")
    col.insert_many([
        {"question_set_id": "qs-a", "topic_name": "geo", "item_id": "q1", "annotator": "a", "label": "y"},
        {"question_set_id": "qs-a", "topic_name": "geo", "item_id": "q1", "annotator": "b", "label": "y"},
        {"question_set_id": "qs-a", "topic_name": "phys", "item_id": "q2", "annotator": "a", "label": "y"},
        {"question_set_id": "qs-a", "topic_name": "phys", "item_id": "q2", "annotator": "b", "label": "n"},
    ])
    svc = AnnotatorAgreementService(db=fake_db, collection_name="reviews")
    geo = svc.analyze_reviews_for_set(question_set_id="qs-a", topic_name="geo")
    assert geo["item_count"] == 1
    assert geo["pairwise_percent_agreement"] == 1.0
    assert geo["topic_name"] == "geo"
    phys = svc.analyze_reviews_for_set(question_set_id="qs-a", topic_name="phys")
    assert phys["pairwise_percent_agreement"] == 0.0
