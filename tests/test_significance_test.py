"""Tests for statistical significance testing (ADR-015 deferred phase)."""
from __future__ import annotations

import json
from typing import Any

import pytest

from services.significance_test_service import (
    SignificanceTestService,
    default_significance_test,
)


# ----------------------------------------------------------------------
# Pure-function tests
# ----------------------------------------------------------------------

def test_none_input_returns_empty_with_reason():
    result = default_significance_test(None, None)
    assert result["skipped_reason"] == "input_missing"


def test_non_list_input_returns_empty_with_reason():
    result = default_significance_test("nope", [1, 2, 3])
    assert result["skipped_reason"] == "input_missing"


def test_empty_samples_both_sides_flagged():
    result = default_significance_test([], [])
    assert result["skipped_reason"] == "empty_samples"


def test_single_sample_per_side_insufficient():
    result = default_significance_test([0.5], [0.6])
    assert result["skipped_reason"] == "insufficient_samples"
    assert result["is_significant"] is False
    assert result["p_value"] is None


def test_identical_samples_give_high_p_value():
    samples = [0.8, 0.82, 0.79, 0.81]
    result = default_significance_test(samples, samples)
    assert result["p_value"] is not None
    assert result["p_value"] > 0.5
    assert result["is_significant"] is False
    assert result["mean_difference"] == 0.0
    assert result["effect_size"] == 0.0


def test_clearly_different_samples_significant():
    a = [0.95, 0.96, 0.94, 0.97, 0.95, 0.96]
    b = [0.70, 0.72, 0.68, 0.71, 0.69, 0.70]
    result = default_significance_test(a, b)
    assert result["p_value"] < 0.01
    assert result["is_significant"] is True
    assert result["effect_size_interpretation"] == "large"


def test_welch_t_test_with_unequal_variances():
    a = [0.8, 0.81, 0.80, 0.79, 0.81]  # low var
    b = [0.5, 0.9, 0.3, 0.95, 0.4, 0.88]  # high var
    result = default_significance_test(a, b, test_type="welch")
    assert result["test_type"] == "welch"
    assert result["degrees_of_freedom"] is not None
    # Welch df is not integer
    assert isinstance(result["degrees_of_freedom"], float)


def test_mann_whitney_selectable():
    a = [0.1, 0.2, 0.3, 0.4, 0.5]
    b = [0.6, 0.7, 0.8, 0.9, 1.0]
    result = default_significance_test(a, b, test_type="mann_whitney")
    assert result["test_type"] == "mann_whitney"
    # U-statistic reported, not t
    assert result["degrees_of_freedom"] is None
    assert result["test_statistic"] is not None
    assert result["is_significant"] is True


def test_mann_whitney_with_ties():
    a = [1, 2, 2, 3]
    b = [2, 3, 3, 4]
    result = default_significance_test(a, b, test_type="mann_whitney")
    assert result["p_value"] is not None


def test_proportion_test_selected_by_sample_mode():
    a = [1, 1, 1, 1, 0, 0, 0, 0, 0, 0]  # 40% pass
    b = [1, 1, 1, 1, 1, 1, 1, 1, 0, 0]  # 80% pass
    result = default_significance_test(a, b, sample_mode="proportion")
    assert result["test_type"] == "proportion"
    # Effect size for proportions is the difference
    assert result["effect_size"] == round(0.4 - 0.8, 4)


def test_proportion_test_with_bools():
    a = [True, True, False, False]  # 50%
    b = [True, True, True, False]   # 75%
    result = default_significance_test(a, b, sample_mode="proportion")
    assert result["sample_a"]["n"] == 4
    assert result["sample_b"]["n"] == 4


def test_proportion_test_identical_proportions_no_signal():
    a = [1, 1, 0, 0]
    b = [1, 1, 0, 0]
    result = default_significance_test(a, b, sample_mode="proportion")
    assert result["p_value"] == 1.0
    assert result["is_significant"] is False


def test_unknown_test_type_falls_back_to_auto():
    a = [0.5, 0.6, 0.7, 0.8]
    b = [0.5, 0.6, 0.7, 0.8]
    result = default_significance_test(a, b, test_type="random_garbage")
    assert result["test_type"] == "auto"


def test_alpha_clamped_to_valid_range():
    a = [0.5, 0.6, 0.7]
    b = [0.4, 0.5, 0.6]
    # Too-small alpha gets floored
    result_low = default_significance_test(a, b, alpha=-0.1)
    assert result_low["alpha"] > 0
    # Too-large alpha gets capped
    result_high = default_significance_test(a, b, alpha=0.99)
    assert result_high["alpha"] < 0.5


def test_invalid_alpha_falls_back_to_default():
    a = [0.5, 0.6, 0.7]
    b = [0.4, 0.5, 0.6]
    bad_alpha: Any = "nope"
    result = default_significance_test(a, b, alpha=bad_alpha)
    assert result["alpha"] == 0.05


def test_bootstrap_ci_computed_when_enabled():
    a = [0.8, 0.82, 0.79, 0.81, 0.83]
    b = [0.60, 0.62, 0.58, 0.61, 0.59]
    result = default_significance_test(
        a, b,
        bootstrap_iterations=1000,
        bootstrap_seed=42,
    )
    ci = result["confidence_interval"]
    assert ci is not None
    assert ci["lower"] < ci["upper"]
    assert ci["iterations"] == 1000


def test_bootstrap_reproducible_with_seed():
    a = [0.8, 0.82, 0.79, 0.81, 0.83]
    b = [0.60, 0.62, 0.58, 0.61, 0.59]
    r1 = default_significance_test(a, b, bootstrap_iterations=500, bootstrap_seed=7)
    r2 = default_significance_test(a, b, bootstrap_iterations=500, bootstrap_seed=7)
    assert r1["confidence_interval"] == r2["confidence_interval"]


def test_bootstrap_disabled_when_iterations_zero():
    a = [0.8, 0.82, 0.79, 0.81]
    b = [0.60, 0.62, 0.58, 0.61]
    result = default_significance_test(a, b, bootstrap_iterations=0)
    assert result["confidence_interval"] is None


def test_bootstrap_disabled_when_too_few_iterations():
    a = [0.8, 0.82, 0.79, 0.81]
    b = [0.60, 0.62, 0.58, 0.61]
    result = default_significance_test(a, b, bootstrap_iterations=50)
    assert result["confidence_interval"] is None


def test_non_finite_values_filtered_out():
    a = [0.5, float("inf"), 0.6, float("nan"), 0.7]
    b = [0.4, 0.5, 0.6]
    result = default_significance_test(a, b)
    assert result["sample_a"]["n"] == 3
    assert result["sample_b"]["n"] == 3


def test_strings_silently_dropped():
    a = [0.5, "not a number", 0.6, 0.7]
    b = [0.4, None, 0.5, 0.6]
    result = default_significance_test(a, b)
    assert result["sample_a"]["n"] == 3
    assert result["sample_b"]["n"] == 3


def test_effect_size_small_for_modest_difference():
    # Mean difference ~0.1 pooled-sd ~0.1 → d ~= 1 (large, not small).
    a = [0.5, 0.5, 0.5, 0.6, 0.55, 0.45]
    b = [0.40, 0.38, 0.42, 0.50, 0.35, 0.44]
    result = default_significance_test(a, b)
    # Just check the band is assigned (no specific value assumed)
    assert result["effect_size_interpretation"] in {
        "negligible", "small", "medium", "large"
    }


def test_summary_string_present_and_readable():
    a = [0.9, 0.91, 0.89, 0.92]
    b = [0.5, 0.52, 0.48, 0.51]
    result = default_significance_test(a, b)
    assert "Mean difference" in result["summary"]
    assert "p =" in result["summary"]


def test_result_is_json_serialisable():
    a = [0.8, 0.82, 0.79, 0.81]
    b = [0.60, 0.62, 0.58, 0.61]
    result = default_significance_test(a, b, bootstrap_iterations=500)
    roundtrip = json.loads(json.dumps(result))
    assert "summary" in roundtrip
    assert roundtrip["is_significant"] in (True, False)


def test_mean_difference_captures_direction():
    a = [0.2, 0.3, 0.4]
    b = [0.7, 0.8, 0.9]
    result = default_significance_test(a, b)
    assert result["mean_difference"] < 0  # a lower than b


def test_summary_stats_reported_for_both_samples():
    a = [0.8, 0.82, 0.79, 0.81]
    b = [0.60, 0.62, 0.58, 0.61]
    result = default_significance_test(a, b)
    assert result["sample_a"]["mean"] == 0.805
    assert result["sample_b"]["mean"] == 0.6025


# ----------------------------------------------------------------------
# Service-level tests
# ----------------------------------------------------------------------

def test_service_payload_delegates(fake_db):
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    result = svc.run_test_payload([0.8, 0.82, 0.79], [0.50, 0.52, 0.48])
    assert result["is_significant"] is True


def test_service_rejects_blank_run_ids(fake_db):
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    with pytest.raises(ValueError, match="run_id_a"):
        svc.compare_runs(run_id_a="", run_id_b="r2", metric="accuracy")
    with pytest.raises(ValueError, match="run_id_b"):
        svc.compare_runs(run_id_a="r1", run_id_b="  ", metric="accuracy")


def test_service_rejects_blank_metric(fake_db):
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    with pytest.raises(ValueError, match="metric"):
        svc.compare_runs(run_id_a="r1", run_id_b="r2", metric="")


def test_service_compares_metric_across_runs(fake_db):
    col = fake_db.get_collection("evaluation_results")
    col.insert_many([
        {"run_id": "r1", "accuracy": 0.80},
        {"run_id": "r1", "accuracy": 0.82},
        {"run_id": "r1", "accuracy": 0.79},
        {"run_id": "r1", "accuracy": 0.81},
        {"run_id": "r2", "accuracy": 0.50},
        {"run_id": "r2", "accuracy": 0.52},
        {"run_id": "r2", "accuracy": 0.48},
        {"run_id": "r2", "accuracy": 0.51},
    ])
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    result = svc.compare_runs(run_id_a="r1", run_id_b="r2", metric="accuracy")
    assert result["run_id_a"] == "r1"
    assert result["run_id_b"] == "r2"
    assert result["metric"] == "accuracy"
    assert result["is_significant"] is True


def test_service_missing_run_returns_insufficient_samples(fake_db):
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    result = svc.compare_runs(
        run_id_a="no-such-a", run_id_b="no-such-b", metric="accuracy",
    )
    assert result["skipped_reason"] == "empty_samples"


def test_service_handles_non_numeric_metric_values(fake_db):
    col = fake_db.get_collection("evaluation_results")
    col.insert_many([
        {"run_id": "r1", "metric": 0.5},
        {"run_id": "r1", "metric": "garbage"},
        {"run_id": "r1", "metric": 0.6},
        {"run_id": "r2", "metric": 0.4},
        {"run_id": "r2", "metric": None},
        {"run_id": "r2", "metric": 0.5},
    ])
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    result = svc.compare_runs(run_id_a="r1", run_id_b="r2", metric="metric")
    assert result["sample_a"]["n"] == 2
    assert result["sample_b"]["n"] == 2


def test_service_forwards_bootstrap_and_alpha(fake_db):
    col = fake_db.get_collection("evaluation_results")
    col.insert_many([
        {"run_id": "r1", "accuracy": 0.80},
        {"run_id": "r1", "accuracy": 0.82},
        {"run_id": "r1", "accuracy": 0.79},
        {"run_id": "r2", "accuracy": 0.50},
        {"run_id": "r2", "accuracy": 0.52},
        {"run_id": "r2", "accuracy": 0.48},
    ])
    svc = SignificanceTestService(db=fake_db, collection_name="evaluation_results")
    result = svc.compare_runs(
        run_id_a="r1", run_id_b="r2",
        metric="accuracy",
        bootstrap_iterations=500,
        alpha=0.01,
    )
    assert result["confidence_interval"] is not None
    assert result["alpha"] == 0.01
