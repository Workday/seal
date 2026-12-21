"""Tests for automated_regression_service (ADR-015 deferred phase, iter 78)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.simulation.automated_regression_service import (
    DEFAULT_WATCH_STATUS,
    WATCH_STATUSES,
    AutomatedRegressionService,
    default_select_watch,
    default_summarize_comparisons,
)
from services.simulation.regression_baseline_service import (
    RegressionBaselineService,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

def test_watch_statuses_are_curated():
    assert WATCH_STATUSES == ("active", "paused")


def test_default_watch_status():
    assert DEFAULT_WATCH_STATUS == "active"


# ---------------------------------------------------------------------------
# default_select_watch
# ---------------------------------------------------------------------------

def test_select_watch_no_watches_returns_no_match():
    out = default_select_watch([])
    assert out["match"] is None
    assert out["reason"] == "no_watches"


def test_select_watch_non_list_input():
    out = default_select_watch(None)
    assert out["match"] is None
    assert out["reason"] == "no_watches"


def test_select_watch_picks_generic_when_no_context():
    watches = [{"watch_id": "w1", "name": "generic", "status": "active"}]
    out = default_select_watch(watches)
    assert out["match"]["watch_id"] == "w1"
    assert out["reason"] == "ok"


def test_select_watch_suite_mismatch_is_filtered_out():
    watches = [
        {"watch_id": "w1", "name": "a", "status": "active", "suite_id": "suite-A"},
    ]
    out = default_select_watch(watches, suite_id="suite-B")
    assert out["match"] is None
    assert out["reason"] == "no_match"


def test_select_watch_suite_match_wins_over_generic():
    watches = [
        {"watch_id": "w-gen", "name": "generic", "status": "active"},
        {"watch_id": "w-suite", "name": "s", "status": "active", "suite_id": "S"},
    ]
    out = default_select_watch(watches, suite_id="S")
    assert out["match"]["watch_id"] == "w-suite"


def test_select_watch_tag_subset_required():
    watches = [
        {"watch_id": "w1", "status": "active", "tags": ["prod"]},
    ]
    # watch requires "prod", run has none → no match
    out = default_select_watch(watches, tags=[])
    assert out["match"] is None
    # run has "prod" → match
    out = default_select_watch(watches, tags=["prod"])
    assert out["match"]["watch_id"] == "w1"


def test_select_watch_tag_specificity_wins():
    watches = [
        {"watch_id": "w-gen", "status": "active"},
        {"watch_id": "w-prod", "status": "active", "tags": ["prod"]},
        {"watch_id": "w-prod-hi", "status": "active", "tags": ["prod", "high-prio"]},
    ]
    out = default_select_watch(watches, tags=["prod", "high-prio", "extra"])
    assert out["match"]["watch_id"] == "w-prod-hi"


def test_select_watch_ambiguous_on_tie():
    watches = [
        {"watch_id": "a", "status": "active", "tags": ["prod"]},
        {"watch_id": "b", "status": "active", "tags": ["prod"]},
    ]
    out = default_select_watch(watches, tags=["prod"])
    assert out["match"] is None
    assert out["reason"] == "ambiguous"
    assert len(out["candidates"]) == 2


def test_select_watch_paused_excluded_by_default():
    watches = [
        {"watch_id": "p", "status": "paused"},
    ]
    out = default_select_watch(watches)
    assert out["match"] is None
    assert out["reason"] == "no_match"


def test_select_watch_include_paused_widens():
    watches = [
        {"watch_id": "p", "status": "paused"},
    ]
    out = default_select_watch(watches, include_paused=True)
    assert out["match"]["watch_id"] == "p"


def test_select_watch_ignores_non_dict_entries():
    watches = [None, "string", {"watch_id": "w1", "status": "active"}]
    out = default_select_watch(watches)
    assert out["match"]["watch_id"] == "w1"


def test_select_watch_suite_beats_generic_tie_breaker():
    # both match; suite-specific has specificity 0*10+1=1 > generic 0*10+0=0
    watches = [
        {"watch_id": "gen", "status": "active"},
        {"watch_id": "s", "status": "active", "suite_id": "S"},
    ]
    out = default_select_watch(watches, suite_id="S")
    assert out["match"]["watch_id"] == "s"


# ---------------------------------------------------------------------------
# default_summarize_comparisons
# ---------------------------------------------------------------------------

def test_summarize_comparisons_empty():
    out = default_summarize_comparisons([])
    assert out["totals"]["comparisons"] == 0
    assert out["pass_rate"] is None
    assert out["by_watch"] == {}
    assert out["by_baseline"] == {}
    assert out["by_suite"] == {}


def test_summarize_comparisons_basic_counts():
    rows = [
        {"overall_pass": True, "watch_id": "w1", "baseline_id": "b1",
         "suite_id": "s1", "regressions_count": 0,
         "missing_count": 0, "improvements_count": 0},
        {"overall_pass": False, "watch_id": "w1", "baseline_id": "b1",
         "suite_id": "s1", "regressions_count": 2,
         "missing_count": 1, "improvements_count": 0},
        {"overall_pass": True, "watch_id": "w2", "baseline_id": "b2",
         "suite_id": "s2", "regressions_count": 0,
         "missing_count": 0, "improvements_count": 3},
    ]
    out = default_summarize_comparisons(rows)
    assert out["totals"]["comparisons"] == 3
    assert out["totals"]["passes"] == 2
    assert out["totals"]["failures"] == 1
    assert out["totals"]["regressions"] == 2
    assert out["totals"]["missing"] == 1
    assert out["totals"]["improvements"] == 3
    assert out["pass_rate"] == pytest.approx(2 / 3)
    assert out["by_watch"]["w1"] == {"total": 2, "pass": 1, "fail": 1}
    assert out["by_watch"]["w2"] == {"total": 1, "pass": 1, "fail": 0}
    assert out["by_baseline"]["b1"]["fail"] == 1


def test_summarize_comparisons_ignores_non_dict():
    out = default_summarize_comparisons([None, "str", 42, {"overall_pass": True}])
    assert out["totals"]["comparisons"] == 1


def test_summarize_comparisons_handles_missing_keys():
    out = default_summarize_comparisons([{}])
    assert out["totals"]["comparisons"] == 1
    assert out["totals"]["passes"] == 0
    assert out["totals"]["failures"] == 1  # truthy coercion of missing → False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def service(fake_db):
    """AutomatedRegressionService over an in-memory FakeMongoDB."""
    return AutomatedRegressionService(
        db=fake_db,
        baseline_service=RegressionBaselineService(db=fake_db),
    )


@pytest.fixture
def seeded_baseline(fake_db):
    """Create a persisted baseline and return its record.

    ``latency_ms`` is marked ``lower_is_better`` with a 5ms tolerance so
    the tests in this module can express "latency drop of a few ms" as
    a pass rather than fighting the default ``higher_is_better``.
    """
    svc = RegressionBaselineService(db=fake_db)
    res = svc.save_baseline(
        name="release-1.0",
        metric_baseline={"accuracy": 0.90, "latency_ms": 120.0},
        thresholds={
            "latency_ms": {"tolerance": 5.0, "direction": "lower_is_better"},
        },
        suite_id="core-suite",
        created_by="owner",
    )
    return res["baseline"]


# ---------------------------------------------------------------------------
# configure_watch
# ---------------------------------------------------------------------------

def test_configure_watch_creates_active_by_default(service, seeded_baseline):
    out = service.configure_watch(
        name="nightly-core",
        baseline_id=seeded_baseline["baseline_id"],
    )
    assert out["saved"] is True
    assert out["created"] is True
    w = out["watch"]
    assert w["name"] == "nightly-core"
    assert w["baseline_id"] == seeded_baseline["baseline_id"]
    assert w["baseline_name"] == seeded_baseline["name"]
    assert w["status"] == "active"
    assert w["tags"] == []
    assert w["threshold_overrides"] == {}
    assert w["created_at"] is not None


def test_configure_watch_requires_name(service, seeded_baseline):
    with pytest.raises(ValueError, match="name"):
        service.configure_watch(name=None, baseline_id=seeded_baseline["baseline_id"])


def test_configure_watch_requires_baseline_id(service):
    with pytest.raises(ValueError, match="baseline_id"):
        service.configure_watch(name="w", baseline_id=None)


def test_configure_watch_rejects_unknown_baseline(service):
    with pytest.raises(ValueError, match="baseline not found"):
        service.configure_watch(name="w", baseline_id="does-not-exist")


def test_configure_watch_rejects_negative_tolerance(service, seeded_baseline):
    with pytest.raises(ValueError, match="tolerance"):
        service.configure_watch(
            name="w",
            baseline_id=seeded_baseline["baseline_id"],
            default_tolerance=-0.01,
        )


def test_configure_watch_rejects_invalid_direction(service, seeded_baseline):
    with pytest.raises(ValueError, match="direction"):
        service.configure_watch(
            name="w",
            baseline_id=seeded_baseline["baseline_id"],
            default_direction="sideways",
        )


def test_configure_watch_normalises_tags(service, seeded_baseline):
    out = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        tags=["  prod ", "prod", "ci", ""],
    )
    assert out["watch"]["tags"] == ["prod", "ci"]


def test_configure_watch_stores_threshold_overrides(service, seeded_baseline):
    out = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        threshold_overrides={
            "latency_ms": {"tolerance": 5, "direction": "lower_is_better"},
        },
    )
    assert out["watch"]["threshold_overrides"]["latency_ms"]["tolerance"] == 5.0


def test_configure_watch_status_paused(service, seeded_baseline):
    out = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        status="paused",
    )
    assert out["watch"]["status"] == "paused"


def test_configure_watch_status_invalid_falls_back_to_active(service, seeded_baseline):
    out = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        status="bogus",
    )
    assert out["watch"]["status"] == "active"


def test_configure_watch_updates_existing(service, seeded_baseline):
    created = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        description="v1",
    )
    wid = created["watch_id"]
    updated = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        watch_id=wid,
        description="v2",
        status="paused",
    )
    assert updated["created"] is False
    assert updated["watch_id"] == wid
    assert updated["watch"]["description"] == "v2"
    assert updated["watch"]["status"] == "paused"


def test_configure_watch_update_rejects_unknown_id(service, seeded_baseline):
    with pytest.raises(ValueError, match="watch not found"):
        service.configure_watch(
            name="w",
            baseline_id=seeded_baseline["baseline_id"],
            watch_id="ghost",
        )


# ---------------------------------------------------------------------------
# list_watches / get_watch / delete_watch
# ---------------------------------------------------------------------------

def _seed_two_baselines(fake_db):
    bs = RegressionBaselineService(db=fake_db)
    a = bs.save_baseline(
        name="a", metric_baseline={"m": 1.0}, suite_id="s1"
    )["baseline"]
    b = bs.save_baseline(
        name="b", metric_baseline={"m": 2.0}, suite_id="s2"
    )["baseline"]
    return a, b


def test_list_watches_empty(service):
    assert service.list_watches() == []


def test_list_watches_filters_by_suite(service, fake_db):
    a, b = _seed_two_baselines(fake_db)
    service.configure_watch(name="w-a", baseline_id=a["baseline_id"], suite_id="s1")
    service.configure_watch(name="w-b", baseline_id=b["baseline_id"], suite_id="s2")
    rows = service.list_watches(suite_id="s1")
    assert [r["name"] for r in rows] == ["w-a"]


def test_list_watches_filters_by_status(service, fake_db):
    a, _ = _seed_two_baselines(fake_db)
    service.configure_watch(name="active", baseline_id=a["baseline_id"])
    service.configure_watch(
        name="paused", baseline_id=a["baseline_id"], status="paused"
    )
    active_rows = service.list_watches(status="active")
    assert [r["name"] for r in active_rows] == ["active"]
    paused_rows = service.list_watches(status="paused")
    assert [r["name"] for r in paused_rows] == ["paused"]


def test_list_watches_filters_by_baseline_id(service, fake_db):
    a, b = _seed_two_baselines(fake_db)
    service.configure_watch(name="w-a", baseline_id=a["baseline_id"])
    service.configure_watch(name="w-b", baseline_id=b["baseline_id"])
    rows = service.list_watches(baseline_id=b["baseline_id"])
    assert [r["name"] for r in rows] == ["w-b"]


def test_list_watches_filters_by_tag(service, fake_db):
    a, _ = _seed_two_baselines(fake_db)
    service.configure_watch(name="w1", baseline_id=a["baseline_id"], tags=["prod"])
    service.configure_watch(name="w2", baseline_id=a["baseline_id"], tags=["dev"])
    rows = service.list_watches(tag="prod")
    assert [r["name"] for r in rows] == ["w1"]


def test_list_watches_clamps_limit(service, fake_db):
    a, _ = _seed_two_baselines(fake_db)
    for i in range(3):
        service.configure_watch(name=f"w{i}", baseline_id=a["baseline_id"])
    assert len(service.list_watches(limit=0)) == 1  # clamped up to 1
    assert len(service.list_watches(limit=9999)) == 3


def test_list_watches_omits_internal_id(service, fake_db):
    a, _ = _seed_two_baselines(fake_db)
    service.configure_watch(name="w", baseline_id=a["baseline_id"])
    rows = service.list_watches()
    assert "_id" not in rows[0]


def test_get_watch_found(service, seeded_baseline):
    out = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    w = service.get_watch(watch_id=out["watch_id"])
    assert w["name"] == "w"


def test_get_watch_missing_returns_none(service):
    assert service.get_watch(watch_id="nope") is None


def test_get_watch_requires_id(service):
    with pytest.raises(ValueError, match="watch_id"):
        service.get_watch(watch_id="")


def test_delete_watch_success(service, seeded_baseline):
    out = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    res = service.delete_watch(watch_id=out["watch_id"])
    assert res["deleted"] is True
    assert service.get_watch(watch_id=out["watch_id"]) is None


def test_delete_watch_idempotent(service):
    res = service.delete_watch(watch_id="ghost")
    assert res["deleted"] is False
    assert res["skipped_reason"] == "not_found"


def test_delete_watch_requires_id(service):
    with pytest.raises(ValueError, match="watch_id"):
        service.delete_watch(watch_id=None)


# ---------------------------------------------------------------------------
# run_comparison
# ---------------------------------------------------------------------------

def test_run_comparison_explicit_watch_pass(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    comparison = res["comparison"]
    assert comparison["overall_pass"] is True
    assert comparison["regressions_count"] == 0
    assert comparison["missing_count"] == 0
    assert comparison["watch_id"] == w["watch_id"]
    assert comparison["selection_reason"] == "explicit"
    assert comparison["baseline_id"] == seeded_baseline["baseline_id"]


def test_run_comparison_detects_regression(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.50, "latency_ms": 120},
    )
    comparison = res["comparison"]
    assert comparison["overall_pass"] is False
    assert comparison["regressions_count"] >= 1


def test_run_comparison_flags_missing_metric(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.90},  # latency_ms dropped
    )
    comparison = res["comparison"]
    assert comparison["overall_pass"] is False
    assert comparison["missing_count"] == 1


def test_run_comparison_auto_select_by_suite(service, seeded_baseline):
    service.configure_watch(
        name="suite-w",
        baseline_id=seeded_baseline["baseline_id"],
        suite_id="core-suite",
    )
    res = service.run_comparison(
        suite_id="core-suite",
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    assert res["comparison"]["selection_reason"] == "auto"
    assert res["comparison"]["watch_name"] == "suite-w"


def test_run_comparison_auto_select_ambiguous_raises(service, seeded_baseline):
    service.configure_watch(
        name="w1", baseline_id=seeded_baseline["baseline_id"], tags=["prod"]
    )
    service.configure_watch(
        name="w2", baseline_id=seeded_baseline["baseline_id"], tags=["prod"]
    )
    with pytest.raises(ValueError, match="multiple watches"):
        service.run_comparison(
            tags=["prod"],
            current_metrics={"accuracy": 0.91, "latency_ms": 118},
        )


def test_run_comparison_auto_select_no_match_raises(service, seeded_baseline):
    service.configure_watch(
        name="w", baseline_id=seeded_baseline["baseline_id"], suite_id="X"
    )
    with pytest.raises(ValueError, match="no active watch"):
        service.run_comparison(
            suite_id="Y",
            current_metrics={"accuracy": 0.91, "latency_ms": 118},
        )


def test_run_comparison_explicit_unknown_watch(service):
    with pytest.raises(ValueError, match="watch not found"):
        service.run_comparison(
            watch_id="ghost", current_metrics={"accuracy": 0.9}
        )


def test_run_comparison_paused_watch_refused(service, seeded_baseline):
    w = service.configure_watch(
        name="w", baseline_id=seeded_baseline["baseline_id"], status="paused"
    )
    with pytest.raises(ValueError, match="not active"):
        service.run_comparison(
            watch_id=w["watch_id"],
            current_metrics={"accuracy": 0.9, "latency_ms": 120},
        )


def test_run_comparison_respects_watch_default_tolerance(service, fake_db):
    bs = RegressionBaselineService(db=fake_db)
    b = bs.save_baseline(name="b", metric_baseline={"accuracy": 0.90})["baseline"]
    w = service.configure_watch(
        name="w",
        baseline_id=b["baseline_id"],
        default_tolerance=0.20,  # very loose
    )
    # A current of 0.75 is 0.15 below — would normally regress (default 0.05)
    res = service.run_comparison(
        watch_id=w["watch_id"], current_metrics={"accuracy": 0.75}
    )
    assert res["comparison"]["overall_pass"] is True


def test_run_comparison_call_site_override_wins(service, fake_db):
    bs = RegressionBaselineService(db=fake_db)
    b = bs.save_baseline(
        name="b",
        metric_baseline={"latency_ms": 100.0},
        thresholds={
            "latency_ms": {"tolerance": 1.0, "direction": "lower_is_better"}
        },
    )["baseline"]
    w = service.configure_watch(name="w", baseline_id=b["baseline_id"])
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"latency_ms": 108},
        threshold_overrides={"latency_ms": {"tolerance": 20.0}},
    )
    assert res["comparison"]["overall_pass"] is True


def test_run_comparison_captures_metrics_and_thresholds(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
        run_label="run-42",
        created_by="ci-bot",
    )
    comparison = res["comparison"]
    assert isinstance(comparison["metrics"], list) and len(comparison["metrics"]) >= 2
    assert comparison["run_label"] == "run-42"
    assert comparison["created_by"] == "ci-bot"
    assert "accuracy" in {m["metric"] for m in comparison["metrics"]}


def test_run_comparison_persists_to_history(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.50, "latency_ms": 120},
    )
    rows = service.list_comparisons(watch_id=w["watch_id"])
    assert len(rows) == 2


def test_run_comparison_inherits_watch_suite_when_none_passed(service, seeded_baseline):
    w = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        suite_id="core-suite",
    )
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    assert res["comparison"]["suite_id"] == "core-suite"


def test_run_comparison_uses_run_tags_when_supplied(service, seeded_baseline):
    w = service.configure_watch(
        name="w",
        baseline_id=seeded_baseline["baseline_id"],
        tags=["watch-tag"],
    )
    res = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
        tags=["run-tag"],
    )
    # run_tags should reflect the run, not the watch
    assert res["comparison"]["tags"] == ["run-tag"]


# ---------------------------------------------------------------------------
# list_comparisons / get / delete
# ---------------------------------------------------------------------------

def test_list_comparisons_filters_and_sorts(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    # two runs
    a = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
        run_label="a",
        now=dt.datetime(2026, 5, 1, 10, 0, 0, tzinfo=dt.timezone.utc),
    )
    b = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.50, "latency_ms": 120},
        run_label="b",
        now=dt.datetime(2026, 5, 2, 10, 0, 0, tzinfo=dt.timezone.utc),
    )
    rows = service.list_comparisons(watch_id=w["watch_id"])
    # most recent first
    assert rows[0]["comparison_id"] == b["comparison_id"]
    assert rows[1]["comparison_id"] == a["comparison_id"]


def test_list_comparisons_overall_pass_filter(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.50, "latency_ms": 120},
    )
    passes = service.list_comparisons(overall_pass=True)
    fails = service.list_comparisons(overall_pass=False)
    assert len(passes) == 1 and passes[0]["overall_pass"] is True
    assert len(fails) == 1 and fails[0]["overall_pass"] is False


def test_list_comparisons_since_rejects_bogus(service):
    with pytest.raises(ValueError, match="since"):
        service.list_comparisons(since="not-a-date")


def test_list_comparisons_since_filters(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
        now=dt.datetime(2026, 4, 1, tzinfo=dt.timezone.utc),
    )
    service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
        now=dt.datetime(2026, 5, 2, tzinfo=dt.timezone.utc),
    )
    rows = service.list_comparisons(since="2026-05-01T00:00:00Z")
    assert len(rows) == 1


def test_list_comparisons_limit_clamped(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    for _ in range(3):
        service.run_comparison(
            watch_id=w["watch_id"],
            current_metrics={"accuracy": 0.91, "latency_ms": 118},
        )
    assert len(service.list_comparisons(limit=0)) == 1


def test_get_comparison(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    out = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    fetched = service.get_comparison(comparison_id=out["comparison_id"])
    assert fetched["comparison_id"] == out["comparison_id"]


def test_get_comparison_miss(service):
    assert service.get_comparison(comparison_id="ghost") is None


def test_get_comparison_requires_id(service):
    with pytest.raises(ValueError, match="comparison_id"):
        service.get_comparison(comparison_id="")


def test_delete_comparison_success(service, seeded_baseline):
    w = service.configure_watch(name="w", baseline_id=seeded_baseline["baseline_id"])
    out = service.run_comparison(
        watch_id=w["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    res = service.delete_comparison(comparison_id=out["comparison_id"])
    assert res["deleted"] is True
    assert service.get_comparison(comparison_id=out["comparison_id"]) is None


def test_delete_comparison_idempotent(service):
    res = service.delete_comparison(comparison_id="ghost")
    assert res["deleted"] is False
    assert res["skipped_reason"] == "not_found"


def test_delete_comparison_requires_id(service):
    with pytest.raises(ValueError, match="comparison_id"):
        service.delete_comparison(comparison_id=None)


# ---------------------------------------------------------------------------
# summarize_comparisons
# ---------------------------------------------------------------------------

def test_summarize_comparisons_empty(service):
    out = service.summarize_comparisons()
    assert out["totals"]["comparisons"] == 0
    assert out["pass_rate"] is None


def test_summarize_comparisons_counts_and_buckets(service, seeded_baseline):
    w1 = service.configure_watch(name="w1", baseline_id=seeded_baseline["baseline_id"])
    w2 = service.configure_watch(name="w2", baseline_id=seeded_baseline["baseline_id"])
    # two passes on w1, one fail on w2
    service.run_comparison(
        watch_id=w1["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    service.run_comparison(
        watch_id=w1["watch_id"],
        current_metrics={"accuracy": 0.90, "latency_ms": 120},
    )
    service.run_comparison(
        watch_id=w2["watch_id"],
        current_metrics={"accuracy": 0.50, "latency_ms": 120},
    )
    out = service.summarize_comparisons()
    assert out["totals"]["comparisons"] == 3
    assert out["totals"]["passes"] == 2
    assert out["totals"]["failures"] == 1
    assert out["by_watch"][w1["watch_id"]]["pass"] == 2
    assert out["by_watch"][w2["watch_id"]]["fail"] == 1


def test_summarize_comparisons_filter_propagates(service, seeded_baseline):
    w1 = service.configure_watch(name="w1", baseline_id=seeded_baseline["baseline_id"])
    w2 = service.configure_watch(name="w2", baseline_id=seeded_baseline["baseline_id"])
    service.run_comparison(
        watch_id=w1["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    service.run_comparison(
        watch_id=w2["watch_id"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    out = service.summarize_comparisons(watch_id=w1["watch_id"])
    assert out["totals"]["comparisons"] == 1
    assert out["filter"]["watch_id"] == w1["watch_id"]


# ---------------------------------------------------------------------------
# full lifecycle
# ---------------------------------------------------------------------------

def test_full_lifecycle(service, seeded_baseline):
    # 1. Configure two watches — one generic, one prod-tagged
    gen = service.configure_watch(
        name="generic", baseline_id=seeded_baseline["baseline_id"]
    )
    prod = service.configure_watch(
        name="prod",
        baseline_id=seeded_baseline["baseline_id"],
        tags=["prod"],
    )
    # 2. Run a tagged comparison → auto-select picks prod (more specific)
    res = service.run_comparison(
        tags=["prod"],
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    assert res["comparison"]["watch_id"] == prod["watch_id"]
    # 3. Run an untagged comparison → generic
    res2 = service.run_comparison(
        current_metrics={"accuracy": 0.91, "latency_ms": 118},
    )
    assert res2["comparison"]["watch_id"] == gen["watch_id"]
    # 4. Pause the generic watch and confirm it falls out of auto-select
    service.configure_watch(
        name="generic",
        baseline_id=seeded_baseline["baseline_id"],
        watch_id=gen["watch_id"],
        status="paused",
    )
    with pytest.raises(ValueError, match="no active watch"):
        service.run_comparison(
            current_metrics={"accuracy": 0.91, "latency_ms": 118},
        )
    # 5. Summary reflects the two successful runs
    summary = service.summarize_comparisons()
    assert summary["totals"]["comparisons"] == 2
    assert summary["totals"]["passes"] == 2
    # 6. Clean up
    service.delete_watch(watch_id=prod["watch_id"])
    service.delete_watch(watch_id=gen["watch_id"])
    assert service.list_watches() == []


def test_configure_watch_accepts_simulation_dialog_baseline(service, fake_db):
    from datetime import datetime
    from services.simulation.regression_service import (
        RegressionService,
        DIALOG_RUNS_COLLECTION,
    )

    fake_db.get_collection(DIALOG_RUNS_COLLECTION).insert_one({
        "run_id": "sim-1",
        "status": "completed",
        "agent_name": "account_strategy",
        "agent_definition_id": "agent-1",
        "completed_at": datetime.utcnow(),
        "summary": {"pass_rate": 0.8, "failure_rate": 0.2},
    })
    cap = RegressionService(db=fake_db).capture_baseline_from_dialog_run(
        "sim-1", description="preferred dialog"
    )
    bid = cap["baseline"]["_id"]
    out = service.configure_watch(name="dialog-watch", baseline_id=bid)
    assert out["saved"] is True
    assert out["watch"]["source_type"] == "dialog_run"
    assert out["watch"]["agent_name"] == "account_strategy"
    assert out["watch"]["baseline_name"] == "preferred dialog"


def test_list_comparisons_includes_simulation_drift_runs(service, fake_db):
    from services.simulation.regression_service import SIMULATION_RUNS_COLLECTION

    fake_db.get_collection(SIMULATION_RUNS_COLLECTION).insert_one({
        "baseline_id": "bl",
        "source_type": "dialog_run",
        "agent_name": "account_strategy",
        "overall_pass": True,
        "regressions_count": 0,
        "run_at": "2026-09-15T11:00:00Z",
        "comparison": [
            {"metric": "pass_rate", "delta": 0.2, "threshold": 0.05, "status": "pass"},
        ],
    })
    rows = service.list_comparisons()
    sim = next(r for r in rows if r.get("origin") == "simulation")
    assert sim["watch_name"] == "Simulation drift check"
    assert sim["overall_pass"] is False
    assert sim["regressions_count"] == 1
