"""Tests for regression_baseline_service (ADR-015 deferred phase, iter 76)."""
from __future__ import annotations

import datetime as dt

import pytest

_NOT_A_DICT = "not a dict"

from services.simulation.regression_baseline_service import (
    DEFAULT_DIRECTION,
    DEFAULT_TOLERANCE,
    DIRECTIONS,
    VERDICTS,
    RegressionBaselineService,
    default_compare_metrics,
    default_merge_thresholds,
    default_normalize_metrics,
    default_summarize_baselines,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

def test_directions_are_curated():
    assert DIRECTIONS == ("higher_is_better", "lower_is_better")


def test_verdicts_shape():
    assert set(VERDICTS) == {
        "within_tolerance",
        "regression",
        "improvement",
        "missing",
        "new_metric",
    }


def test_defaults():
    assert DEFAULT_DIRECTION == "higher_is_better"
    assert 0 < DEFAULT_TOLERANCE < 1


# ---------------------------------------------------------------------------
# default_normalize_metrics
# ---------------------------------------------------------------------------

def test_normalize_metrics_basic():
    out = default_normalize_metrics({"accuracy": 0.9, "latency_ms": 120})
    assert out == {"accuracy": 0.9, "latency_ms": 120.0}


def test_normalize_metrics_strips_nonfinite():
    out = default_normalize_metrics(
        {"a": float("nan"), "b": float("inf"), "c": 0.5}
    )
    assert out == {"c": 0.5}


def test_normalize_metrics_drops_non_numeric():
    out = default_normalize_metrics(
        {"a": "hello", "b": None, "c": 0.5, "": 0.1, "  ": 0.2}
    )
    assert out == {"c": 0.5}


def test_normalize_metrics_coerces_string_numbers():
    out = default_normalize_metrics({"a": "0.75", "b": "  42  "})
    assert out == {"a": 0.75, "b": 42.0}


def test_normalize_metrics_rejects_booleans():
    # booleans are ints in python; we explicitly reject to avoid silent True=1.0
    out = default_normalize_metrics({"a": True, "b": False, "c": 0.5})
    assert out == {"c": 0.5}


def test_normalize_metrics_non_dict_returns_empty():
    assert default_normalize_metrics(None) == {}
    assert default_normalize_metrics([1, 2, 3]) == {}
    assert default_normalize_metrics(_NOT_A_DICT) == {}


def test_normalize_metrics_trims_keys():
    out = default_normalize_metrics({"  acc  ": 0.9})
    assert out == {"acc": 0.9}


# ---------------------------------------------------------------------------
# default_merge_thresholds
# ---------------------------------------------------------------------------

def test_merge_thresholds_basic():
    base = {"accuracy": {"tolerance": 0.05, "direction": "higher_is_better"}}
    out = default_merge_thresholds(base)
    assert out == {
        "accuracy": {"tolerance": 0.05, "direction": "higher_is_better"}
    }


def test_merge_thresholds_override_wins():
    base = {"accuracy": {"tolerance": 0.05, "direction": "higher_is_better"}}
    override = {"accuracy": {"tolerance": 0.01}}
    out = default_merge_thresholds(base, override)
    assert out["accuracy"]["tolerance"] == 0.01
    assert out["accuracy"]["direction"] == "higher_is_better"


def test_merge_thresholds_drops_unknown_direction():
    out = default_merge_thresholds({"m": {"direction": "sideways"}})
    assert out == {}


def test_merge_thresholds_drops_negative_tolerance():
    out = default_merge_thresholds({"m": {"tolerance": -1}})
    assert out == {}


def test_merge_thresholds_non_dict_inputs_ignored():
    assert default_merge_thresholds(_NOT_A_DICT) == {}
    assert default_merge_thresholds(None) == {}


def test_merge_thresholds_skips_non_dict_values():
    out = default_merge_thresholds({"m": _NOT_A_DICT})
    assert out == {}


def test_merge_thresholds_partial_override():
    base = {
        "acc": {"tolerance": 0.05, "direction": "higher_is_better"},
        "latency": {"tolerance": 10.0, "direction": "lower_is_better"},
    }
    override = {"acc": {"tolerance": 0.01}}
    out = default_merge_thresholds(base, override)
    assert out["acc"] == {"tolerance": 0.01, "direction": "higher_is_better"}
    assert out["latency"] == {"tolerance": 10.0, "direction": "lower_is_better"}


# ---------------------------------------------------------------------------
# default_compare_metrics
# ---------------------------------------------------------------------------

def test_compare_metrics_all_within_tolerance():
    out = default_compare_metrics(
        {"a": 0.9, "b": 0.8},
        {"a": 0.92, "b": 0.78},
    )
    assert out["summary"]["overall_pass"] is True
    assert out["summary"]["regressions_count"] == 0
    assert all(m["verdict"] == "within_tolerance" for m in out["metrics"])


def test_compare_metrics_regression_higher_is_better():
    out = default_compare_metrics(
        {"accuracy": 0.9},
        {"accuracy": 0.5},
        default_tolerance=0.05,
        default_direction="higher_is_better",
    )
    assert out["summary"]["overall_pass"] is False
    assert out["summary"]["regressions_count"] == 1
    m = out["metrics"][0]
    assert m["verdict"] == "regression"
    assert m["delta"] == pytest.approx(-0.4)


def test_compare_metrics_improvement_higher_is_better():
    out = default_compare_metrics(
        {"accuracy": 0.5},
        {"accuracy": 0.9},
        default_tolerance=0.05,
        default_direction="higher_is_better",
    )
    assert out["summary"]["overall_pass"] is True
    assert out["summary"]["improvements_count"] == 1
    assert out["metrics"][0]["verdict"] == "improvement"


def test_compare_metrics_regression_lower_is_better():
    out = default_compare_metrics(
        {"latency_ms": 100},
        {"latency_ms": 200},
        default_tolerance=10,
        default_direction="lower_is_better",
    )
    assert out["summary"]["overall_pass"] is False
    assert out["metrics"][0]["verdict"] == "regression"


def test_compare_metrics_improvement_lower_is_better():
    out = default_compare_metrics(
        {"latency_ms": 200},
        {"latency_ms": 50},
        default_tolerance=5,
        default_direction="lower_is_better",
    )
    assert out["summary"]["overall_pass"] is True
    assert out["metrics"][0]["verdict"] == "improvement"


def test_compare_metrics_per_metric_threshold_override():
    out = default_compare_metrics(
        {"accuracy": 0.9, "latency": 100},
        {"accuracy": 0.88, "latency": 200},
        thresholds={
            "accuracy": {"tolerance": 0.05, "direction": "higher_is_better"},
            "latency": {"tolerance": 10, "direction": "lower_is_better"},
        },
    )
    verdicts = {m["metric"]: m["verdict"] for m in out["metrics"]}
    assert verdicts["accuracy"] == "within_tolerance"
    assert verdicts["latency"] == "regression"
    assert out["summary"]["overall_pass"] is False


def test_compare_metrics_missing_metric_fails():
    out = default_compare_metrics(
        {"accuracy": 0.9, "recall": 0.8},
        {"accuracy": 0.9},
    )
    assert out["summary"]["overall_pass"] is False
    assert out["summary"]["missing_count"] == 1
    recall = next(m for m in out["metrics"] if m["metric"] == "recall")
    assert recall["verdict"] == "missing"
    assert recall["delta"] is None


def test_compare_metrics_new_metric_is_informational():
    out = default_compare_metrics(
        {"accuracy": 0.9},
        {"accuracy": 0.9, "newbie": 0.5},
    )
    # new_metric doesn't block pass
    assert out["summary"]["overall_pass"] is True
    assert out["summary"]["new_metrics_count"] == 1
    newbie = next(m for m in out["metrics"] if m["metric"] == "newbie")
    assert newbie["verdict"] == "new_metric"
    assert newbie["baseline"] is None


def test_compare_metrics_output_sorted_by_metric():
    out = default_compare_metrics(
        {"z_metric": 1.0, "a_metric": 1.0},
        {"z_metric": 1.0, "a_metric": 1.0},
    )
    keys = [m["metric"] for m in out["metrics"]]
    assert keys == sorted(keys)


def test_compare_metrics_counts_shape():
    out = default_compare_metrics({"a": 0.9}, {"a": 0.9})
    for v in VERDICTS:
        assert v in out["summary"]["counts"]


def test_compare_metrics_bad_default_tolerance_falls_back():
    out = default_compare_metrics(
        {"a": 0.9}, {"a": 0.85}, default_tolerance=-1
    )
    # negative tolerance falls back to DEFAULT_TOLERANCE (0.05) → within tolerance
    assert out["metrics"][0]["verdict"] == "within_tolerance"


def test_compare_metrics_bad_default_direction_falls_back():
    out = default_compare_metrics(
        {"a": 0.9}, {"a": 0.5}, default_direction="nonsense"
    )
    # drop of 0.4 with higher_is_better default → regression
    assert out["metrics"][0]["verdict"] == "regression"


def test_compare_metrics_empty_inputs():
    out = default_compare_metrics({}, {})
    assert out["metrics"] == []
    assert out["summary"]["overall_pass"] is True


def test_compare_metrics_exact_tolerance_boundary_passes():
    # abs(delta) == tolerance should be within_tolerance (inclusive)
    out = default_compare_metrics({"a": 1.0}, {"a": 0.95}, default_tolerance=0.05)
    assert out["metrics"][0]["verdict"] == "within_tolerance"


# ---------------------------------------------------------------------------
# default_summarize_baselines
# ---------------------------------------------------------------------------

def test_summarize_baselines_empty():
    out = default_summarize_baselines([])
    assert out == {
        "totals": {"baselines": 0, "metrics": 0},
        "by_suite": {},
        "by_creator": {},
        "by_tag": {},
    }


def test_summarize_baselines_none_input():
    out = default_summarize_baselines(None)
    assert out["totals"]["baselines"] == 0


def test_summarize_baselines_aggregates():
    rows = [
        {
            "metric_baseline": {"a": 1, "b": 2},
            "suite_id": "suite-1",
            "created_by": "alice",
            "tags": ["canonical", "v2"],
        },
        {
            "metric_baseline": {"c": 3},
            "suite_id": "suite-1",
            "created_by": "bob",
            "tags": ["v2"],
        },
    ]
    out = default_summarize_baselines(rows)
    assert out["totals"] == {"baselines": 2, "metrics": 3}
    assert out["by_suite"] == {"suite-1": 2}
    assert out["by_creator"] == {"alice": 1, "bob": 1}
    assert out["by_tag"] == {"canonical": 1, "v2": 2}


def test_summarize_baselines_skips_non_dict_rows():
    out = default_summarize_baselines([None, _NOT_A_DICT, 42])
    assert out["totals"]["baselines"] == 0


def test_summarize_baselines_tolerates_missing_fields():
    rows = [{}, {"metric_baseline": None}, {"tags": "not a list"}]
    out = default_summarize_baselines(rows)
    assert out["totals"]["baselines"] == 3
    assert out["by_tag"] == {}


# ---------------------------------------------------------------------------
# RegressionBaselineService: save
# ---------------------------------------------------------------------------

def test_service_save_baseline_success(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.save_baseline(
        name="v2-release",
        metric_baseline={"accuracy": 0.9, "recall": 0.85},
        thresholds={
            "accuracy": {"tolerance": 0.02, "direction": "higher_is_better"},
        },
        description=" golden bar ",
        source_evaluation_id=" eval-123 ",
        suite_id="suite-A",
        tags=["canonical", "v2"],
        created_by=" alice ",
        now="2026-04-30T00:00:00Z",
    )
    assert out["saved"] is True
    b = out["baseline"]
    assert b["name"] == "v2-release"
    assert b["description"] == "golden bar"
    assert b["source_evaluation_id"] == "eval-123"
    assert b["suite_id"] == "suite-A"
    assert b["created_by"] == "alice"
    assert b["tags"] == ["canonical", "v2"]
    assert b["metric_count"] == 2
    assert b["created_at"] == "2026-04-30T00:00:00Z"
    assert "baseline_id" in out


def test_service_save_baseline_rejects_blank_name(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.save_baseline(name="", metric_baseline={"a": 1})
    with pytest.raises(ValueError):
        svc.save_baseline(name=None, metric_baseline={"a": 1})
    with pytest.raises(ValueError):
        svc.save_baseline(name="   ", metric_baseline={"a": 1})


def test_service_save_baseline_rejects_empty_metrics(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.save_baseline(name="x", metric_baseline={})
    with pytest.raises(ValueError):
        svc.save_baseline(name="x", metric_baseline=None)
    with pytest.raises(ValueError):
        svc.save_baseline(name="x", metric_baseline={"bad": "text"})


def test_service_save_baseline_defaults_timestamp(fake_db):
    svc = RegressionBaselineService(fake_db)
    before = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    out = svc.save_baseline(name="x", metric_baseline={"a": 1})
    after = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    parsed = dt.datetime.fromisoformat(
        out["baseline"]["created_at"].replace("Z", "+00:00")
    )
    assert before <= parsed <= after + dt.timedelta(seconds=1)


def test_service_save_baseline_dedupes_tags(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.save_baseline(
        name="x", metric_baseline={"a": 1}, tags=["v2", "v2", "canonical"]
    )
    assert out["baseline"]["tags"] == ["v2", "canonical"]


def test_service_save_baseline_accepts_string_tag(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.save_baseline(
        name="x", metric_baseline={"a": 1}, tags="single"
    )
    assert out["baseline"]["tags"] == ["single"]


def test_service_save_baseline_omits_internal_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.save_baseline(name="x", metric_baseline={"a": 1})
    assert "_id" not in out["baseline"]


# ---------------------------------------------------------------------------
# RegressionBaselineService: list
# ---------------------------------------------------------------------------

def test_service_list_baselines_empty(fake_db):
    svc = RegressionBaselineService(fake_db)
    assert svc.list_baselines() == []


def test_service_list_baselines_returns_saved(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="a", metric_baseline={"x": 1})
    svc.save_baseline(name="b", metric_baseline={"x": 2})
    rows = svc.list_baselines()
    assert sorted(r["name"] for r in rows) == ["a", "b"]


def test_service_list_baselines_filter_by_name(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="target", metric_baseline={"x": 1})
    svc.save_baseline(name="other", metric_baseline={"x": 1})
    rows = svc.list_baselines(name="target")
    assert [r["name"] for r in rows] == ["target"]


def test_service_list_baselines_filter_by_suite_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="a", metric_baseline={"x": 1}, suite_id="S1")
    svc.save_baseline(name="b", metric_baseline={"x": 1}, suite_id="S2")
    rows = svc.list_baselines(suite_id="S1")
    assert [r["suite_id"] for r in rows] == ["S1"]


def test_service_list_baselines_filter_by_source_evaluation_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="a", metric_baseline={"x": 1}, source_evaluation_id="e1"
    )
    svc.save_baseline(
        name="b", metric_baseline={"x": 1}, source_evaluation_id="e2"
    )
    rows = svc.list_baselines(source_evaluation_id="e1")
    assert [r["source_evaluation_id"] for r in rows] == ["e1"]


def test_service_list_baselines_filter_by_created_by(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="a", metric_baseline={"x": 1}, created_by="alice")
    svc.save_baseline(name="b", metric_baseline={"x": 1}, created_by="bob")
    rows = svc.list_baselines(created_by="alice")
    assert [r["created_by"] for r in rows] == ["alice"]


def test_service_list_baselines_filter_by_tag(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="a", metric_baseline={"x": 1}, tags=["canonical", "v2"]
    )
    svc.save_baseline(
        name="b", metric_baseline={"x": 1}, tags=["experimental"]
    )
    rows = svc.list_baselines(tag="canonical")
    assert [r["name"] for r in rows] == ["a"]


def test_service_list_baselines_filter_by_since(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="old", metric_baseline={"x": 1}, now="2026-01-01T00:00:00Z"
    )
    svc.save_baseline(
        name="new", metric_baseline={"x": 1}, now="2026-04-15T00:00:00Z"
    )
    rows = svc.list_baselines(since="2026-02-01T00:00:00Z")
    assert [r["name"] for r in rows] == ["new"]


def test_service_list_baselines_rejects_unparseable_since(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.list_baselines(since="not-a-date")


def test_service_list_baselines_sorted_desc(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="first", metric_baseline={"x": 1}, now="2026-01-01T00:00:00Z"
    )
    svc.save_baseline(
        name="second", metric_baseline={"x": 1}, now="2026-02-01T00:00:00Z"
    )
    svc.save_baseline(
        name="third", metric_baseline={"x": 1}, now="2026-03-01T00:00:00Z"
    )
    rows = svc.list_baselines()
    assert [r["name"] for r in rows] == ["third", "second", "first"]


def test_service_list_baselines_clamps_limit(fake_db):
    svc = RegressionBaselineService(fake_db)
    for i in range(5):
        svc.save_baseline(name=f"b{i}", metric_baseline={"x": 1})
    assert len(svc.list_baselines(limit=2)) == 2
    assert len(svc.list_baselines(limit=9999)) == 5
    assert len(svc.list_baselines(limit=0)) == 1
    assert len(svc.list_baselines(limit=-5)) == 1
    assert len(svc.list_baselines(limit="bad")) == 5  # defaults to 50


def test_service_list_baselines_omits_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="x", metric_baseline={"a": 1})
    rows = svc.list_baselines()
    assert all("_id" not in r for r in rows)


# ---------------------------------------------------------------------------
# RegressionBaselineService: get / delete / list_baseline_names
# ---------------------------------------------------------------------------

def test_service_get_baseline_found(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(name="hit", metric_baseline={"a": 1})
    got = svc.get_baseline(baseline_id=saved["baseline_id"])
    assert got is not None
    assert got["name"] == "hit"


def test_service_get_baseline_none_on_miss(fake_db):
    svc = RegressionBaselineService(fake_db)
    assert svc.get_baseline(baseline_id="no-such") is None


def test_service_get_baseline_requires_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.get_baseline(baseline_id="")
    with pytest.raises(ValueError):
        svc.get_baseline(baseline_id=None)


def test_service_delete_baseline_success(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(name="delme", metric_baseline={"a": 1})
    out = svc.delete_baseline(baseline_id=saved["baseline_id"])
    assert out["deleted"] is True
    assert svc.get_baseline(baseline_id=saved["baseline_id"]) is None


def test_service_delete_baseline_idempotent(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.delete_baseline(baseline_id="ghost")
    assert out["deleted"] is False
    assert out["skipped_reason"] == "not_found"


def test_service_delete_baseline_requires_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.delete_baseline(baseline_id="")
    with pytest.raises(ValueError):
        svc.delete_baseline(baseline_id=None)


def test_service_list_baseline_names(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="z", metric_baseline={"a": 1})
    svc.save_baseline(name="a", metric_baseline={"a": 1})
    svc.save_baseline(name="a", metric_baseline={"a": 2})  # duplicate name ok
    assert svc.list_baseline_names() == ["a", "z"]


def test_service_list_baseline_names_filtered(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(name="a", metric_baseline={"x": 1}, suite_id="S1")
    svc.save_baseline(name="b", metric_baseline={"x": 1}, suite_id="S2")
    assert svc.list_baseline_names(suite_id="S1") == ["a"]


# ---------------------------------------------------------------------------
# RegressionBaselineService: compare_to_baseline
# ---------------------------------------------------------------------------

def test_service_compare_to_baseline_pass(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(
        name="ref", metric_baseline={"accuracy": 0.9, "recall": 0.85}
    )
    out = svc.compare_to_baseline(
        baseline_id=saved["baseline_id"],
        current_metrics={"accuracy": 0.91, "recall": 0.84},
    )
    assert out["summary"]["overall_pass"] is True
    assert out["baseline_id"] == saved["baseline_id"]
    assert out["baseline_name"] == "ref"


def test_service_compare_to_baseline_regression(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(
        name="ref",
        metric_baseline={"accuracy": 0.9},
        thresholds={
            "accuracy": {"tolerance": 0.01, "direction": "higher_is_better"}
        },
    )
    out = svc.compare_to_baseline(
        baseline_id=saved["baseline_id"],
        current_metrics={"accuracy": 0.5},
    )
    assert out["summary"]["overall_pass"] is False
    assert out["summary"]["regressions_count"] == 1


def test_service_compare_to_baseline_uses_stored_thresholds(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(
        name="ref",
        metric_baseline={"latency_ms": 100},
        thresholds={
            "latency_ms": {"tolerance": 5, "direction": "lower_is_better"}
        },
    )
    out = svc.compare_to_baseline(
        baseline_id=saved["baseline_id"],
        current_metrics={"latency_ms": 200},
    )
    assert out["metrics"][0]["verdict"] == "regression"


def test_service_compare_to_baseline_overrides_win(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(
        name="ref",
        metric_baseline={"accuracy": 0.9},
        thresholds={
            "accuracy": {"tolerance": 0.01, "direction": "higher_is_better"}
        },
    )
    # override widens tolerance → now within tolerance
    out = svc.compare_to_baseline(
        baseline_id=saved["baseline_id"],
        current_metrics={"accuracy": 0.85},
        threshold_overrides={"accuracy": {"tolerance": 0.1}},
    )
    assert out["metrics"][0]["verdict"] == "within_tolerance"


def test_service_compare_to_baseline_missing_metric_fails(fake_db):
    svc = RegressionBaselineService(fake_db)
    saved = svc.save_baseline(
        name="ref", metric_baseline={"accuracy": 0.9, "recall": 0.85}
    )
    out = svc.compare_to_baseline(
        baseline_id=saved["baseline_id"],
        current_metrics={"accuracy": 0.9},  # recall missing
    )
    assert out["summary"]["overall_pass"] is False
    assert out["summary"]["missing_count"] == 1


def test_service_compare_to_baseline_raises_on_unknown_id(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.compare_to_baseline(
            baseline_id="not-there", current_metrics={"a": 1}
        )


# ---------------------------------------------------------------------------
# RegressionBaselineService: compare_metrics (ad-hoc)
# ---------------------------------------------------------------------------

def test_service_compare_metrics_adhoc(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.compare_metrics(
        baseline_metrics={"a": 0.9},
        current_metrics={"a": 0.89},
        default_tolerance=0.05,
    )
    assert out["summary"]["overall_pass"] is True


def test_service_compare_metrics_rejects_empty_baseline(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.compare_metrics(
            baseline_metrics={}, current_metrics={"a": 1}
        )
    with pytest.raises(ValueError):
        svc.compare_metrics(
            baseline_metrics={"bad": "text"}, current_metrics={"a": 1}
        )


def test_service_compare_metrics_rejects_empty_current(fake_db):
    svc = RegressionBaselineService(fake_db)
    with pytest.raises(ValueError):
        svc.compare_metrics(
            baseline_metrics={"a": 1}, current_metrics={}
        )


# ---------------------------------------------------------------------------
# RegressionBaselineService: summarize
# ---------------------------------------------------------------------------

def test_service_summarize_empty(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.summarize()
    assert out["totals"] == {"baselines": 0, "metrics": 0}
    assert out["filter"] == {
        "name": None, "suite_id": None, "created_by": None, "since": None
    }


def test_service_summarize_aggregates(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="a", metric_baseline={"x": 1, "y": 2},
        suite_id="S1", created_by="alice", tags=["canonical"],
    )
    svc.save_baseline(
        name="b", metric_baseline={"x": 1},
        suite_id="S1", created_by="bob",
    )
    out = svc.summarize()
    assert out["totals"]["baselines"] == 2
    assert out["totals"]["metrics"] == 3
    assert out["by_suite"] == {"S1": 2}


def test_service_summarize_filter_propagates(fake_db):
    svc = RegressionBaselineService(fake_db)
    svc.save_baseline(
        name="hit", metric_baseline={"x": 1}, created_by="alice"
    )
    svc.save_baseline(
        name="miss", metric_baseline={"x": 1}, created_by="bob"
    )
    out = svc.summarize(created_by="alice")
    assert out["totals"]["baselines"] == 1
    assert out["filter"]["created_by"] == "alice"


def test_service_summarize_since_normalised(fake_db):
    svc = RegressionBaselineService(fake_db)
    out = svc.summarize(since="2026-04-01T00:00:00Z")
    assert out["filter"]["since"] == "2026-04-01T00:00:00Z"


# ---------------------------------------------------------------------------
# End-to-end lifecycle
# ---------------------------------------------------------------------------

def test_service_full_lifecycle(fake_db):
    svc = RegressionBaselineService(fake_db)
    # save
    saved = svc.save_baseline(
        name="canonical-v2",
        metric_baseline={"accuracy": 0.9, "latency_ms": 120},
        thresholds={
            "accuracy": {"tolerance": 0.02, "direction": "higher_is_better"},
            "latency_ms": {"tolerance": 20, "direction": "lower_is_better"},
        },
        suite_id="prod-suite",
        created_by="eng",
        tags=["canonical"],
    )
    bid = saved["baseline_id"]
    # compare — passing run
    pass_out = svc.compare_to_baseline(
        baseline_id=bid,
        current_metrics={"accuracy": 0.91, "latency_ms": 125},
    )
    assert pass_out["summary"]["overall_pass"] is True
    # compare — failing run
    fail_out = svc.compare_to_baseline(
        baseline_id=bid,
        current_metrics={"accuracy": 0.5, "latency_ms": 300},
    )
    assert fail_out["summary"]["overall_pass"] is False
    assert fail_out["summary"]["regressions_count"] == 2
    # list + names
    assert [r["name"] for r in svc.list_baselines()] == ["canonical-v2"]
    assert svc.list_baseline_names() == ["canonical-v2"]
    # summarize
    summary = svc.summarize()
    assert summary["totals"]["baselines"] == 1
    # delete
    deleted = svc.delete_baseline(baseline_id=bid)
    assert deleted["deleted"] is True
    assert svc.get_baseline(baseline_id=bid) is None
