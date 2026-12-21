"""Unit tests for services.evaluation_comparison_service (ADR-006 iter 71)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.evaluation_comparison_service import (
    EvaluationComparisonService,
    IMPROVEMENT,
    MISSING,
    REGRESSION,
    STABLE,
    default_diff_metrics,
    default_diff_results,
    default_summarize_comparison,
)


NOW = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)


def _iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _qa(qid: str, *, question="q", groundtruth="g", response="r", metrics=None) -> dict:
    return {
        "qa_id": qid,
        "question": question,
        "groundtruth": groundtruth,
        "response": response,
        "metrics": dict(metrics) if metrics else {},
    }


def _eval(evid: str, *, label=None, metrics=None, results=None) -> dict:
    return {
        "evaluation_id": evid,
        "label": label,
        "metrics": dict(metrics) if metrics else {},
        "results": list(results) if results else [],
    }


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_status_literals(self):
        assert REGRESSION == "regression"
        assert IMPROVEMENT == "improvement"
        assert STABLE == "stable"
        assert MISSING == "missing"

    def test_default_threshold(self):
        assert EvaluationComparisonService.DEFAULT_THRESHOLD == 0.05

    def test_collection_name(self):
        assert EvaluationComparisonService.COMPARISONS_COLLECTION == "evaluation_comparisons"


# ---------------------------------------------------------------------------
# default_diff_metrics
# ---------------------------------------------------------------------------

class TestDiffMetrics:
    def test_empty_inputs(self):
        assert default_diff_metrics({}, {}) == []
        assert default_diff_metrics(None, None) == []

    def test_identical_metrics_stable(self):
        out = default_diff_metrics({"accuracy": 0.8}, {"accuracy": 0.8})
        assert len(out) == 1
        assert out[0]["metric"] == "accuracy"
        assert out[0]["status"] == STABLE
        assert out[0]["delta"] == 0.0

    def test_regression_detected(self):
        out = default_diff_metrics({"accuracy": 0.9}, {"accuracy": 0.7}, threshold=0.05)
        assert out[0]["status"] == REGRESSION
        assert out[0]["delta"] == pytest.approx(-0.2)

    def test_improvement_detected(self):
        out = default_diff_metrics({"accuracy": 0.7}, {"accuracy": 0.9}, threshold=0.05)
        assert out[0]["status"] == IMPROVEMENT
        assert out[0]["delta"] == pytest.approx(0.2)

    def test_within_threshold_stable(self):
        out = default_diff_metrics({"accuracy": 0.80}, {"accuracy": 0.83}, threshold=0.05)
        assert out[0]["status"] == STABLE

    def test_missing_in_candidate(self):
        out = default_diff_metrics({"accuracy": 0.8}, {})
        assert out[0]["status"] == MISSING
        assert out[0]["delta"] is None
        assert out[0]["baseline"] == 0.8
        assert out[0]["candidate"] is None

    def test_missing_in_baseline(self):
        out = default_diff_metrics({}, {"new_metric": 0.5})
        assert out[0]["status"] == MISSING
        assert out[0]["delta"] is None
        assert out[0]["baseline"] is None
        assert out[0]["candidate"] == 0.5

    def test_lower_is_better_inversion(self):
        out = default_diff_metrics(
            {"toxicity": 0.8},
            {"toxicity": 0.3},
            threshold=0.05,
            lower_is_better=["toxicity"],
        )
        assert out[0]["status"] == IMPROVEMENT  # lower toxicity is better
        assert out[0]["higher_is_better"] is False

    def test_lower_is_better_regression(self):
        out = default_diff_metrics(
            {"bias": 0.3},
            {"bias": 0.7},
            threshold=0.05,
            lower_is_better=["bias"],
        )
        assert out[0]["status"] == REGRESSION

    def test_sorted_output(self):
        out = default_diff_metrics(
            {"zeta": 0.1, "alpha": 0.2, "mu": 0.3},
            {"zeta": 0.1, "alpha": 0.2, "mu": 0.3},
        )
        assert [r["metric"] for r in out] == ["alpha", "mu", "zeta"]

    def test_string_numbers_parsed(self):
        out = default_diff_metrics({"accuracy": "0.9"}, {"accuracy": "0.7"}, threshold=0.05)
        assert out[0]["status"] == REGRESSION

    def test_non_numeric_treated_as_missing(self):
        out = default_diff_metrics({"accuracy": "not a number"}, {"accuracy": 0.8})
        assert out[0]["baseline"] is None
        assert out[0]["status"] == MISSING

    def test_lib_case_insensitive(self):
        out = default_diff_metrics(
            {"Toxicity": 0.8},
            {"Toxicity": 0.3},
            threshold=0.05,
            lower_is_better=["TOXICITY"],
        )
        assert out[0]["higher_is_better"] is False


# ---------------------------------------------------------------------------
# default_diff_results
# ---------------------------------------------------------------------------

class TestDiffResults:
    def test_empty_inputs(self):
        assert default_diff_results(None, None) == []
        assert default_diff_results([], []) == []

    def test_both_present(self):
        base = [_qa("q1", metrics={"accuracy": 0.9})]
        cand = [_qa("q1", metrics={"accuracy": 0.6})]
        out = default_diff_results(base, cand, threshold=0.05)
        assert len(out) == 1
        assert out[0]["presence"] == "both"
        assert out[0]["worst_status"] == REGRESSION

    def test_base_only(self):
        out = default_diff_results([_qa("q1")], [], threshold=0.05)
        assert out[0]["presence"] == "base_only"
        assert out[0]["worst_status"] == MISSING

    def test_candidate_only(self):
        out = default_diff_results([], [_qa("q2")], threshold=0.05)
        assert out[0]["presence"] == "candidate_only"
        assert out[0]["worst_status"] == MISSING

    def test_worst_status_escalation(self):
        base = [_qa("q1", metrics={"acc": 0.9, "rel": 0.8})]
        cand = [_qa("q1", metrics={"acc": 0.6, "rel": 0.85})]  # acc regresses, rel stable
        out = default_diff_results(base, cand, threshold=0.05)
        assert out[0]["worst_status"] == REGRESSION

    def test_stable_all_metrics(self):
        base = [_qa("q1", metrics={"acc": 0.8, "rel": 0.8})]
        cand = [_qa("q1", metrics={"acc": 0.8, "rel": 0.8})]
        out = default_diff_results(base, cand, threshold=0.05)
        assert out[0]["worst_status"] == STABLE

    def test_sort_by_key(self):
        base = [_qa("z1"), _qa("a1"), _qa("m1")]
        cand = [_qa("z1"), _qa("a1"), _qa("m1")]
        out = default_diff_results(base, cand, threshold=0.05)
        assert [r["qa_id"] for r in out] == ["a1", "m1", "z1"]

    def test_question_fallback_to_base(self):
        base = [_qa("q1", question="Base Q", metrics={"acc": 0.9})]
        cand = [{"qa_id": "q1", "metrics": {"acc": 0.8}}]  # no question on candidate
        out = default_diff_results(base, cand, threshold=0.05)
        assert out[0]["question"] == "Base Q"

    def test_candidate_question_preferred(self):
        base = [_qa("q1", question="Old Q")]
        cand = [_qa("q1", question="New Q")]
        out = default_diff_results(base, cand, threshold=0.05)
        assert out[0]["question"] == "New Q"

    def test_responses_separate(self):
        base = [_qa("q1", response="Base A")]
        cand = [_qa("q1", response="Cand A")]
        out = default_diff_results(base, cand, threshold=0.05)
        assert out[0]["base_response"] == "Base A"
        assert out[0]["candidate_response"] == "Cand A"

    def test_lower_is_better_item_level(self):
        base = [_qa("q1", metrics={"toxicity": 0.9})]
        cand = [_qa("q1", metrics={"toxicity": 0.1})]
        out = default_diff_results(
            base, cand, threshold=0.05, lower_is_better=["toxicity"]
        )
        assert out[0]["worst_status"] == IMPROVEMENT

    def test_custom_match_key(self):
        base = [{"record_id": "r1", "metrics": {"acc": 0.9}}]
        cand = [{"record_id": "r1", "metrics": {"acc": 0.85}}]
        out = default_diff_results(base, cand, match_key="record_id", threshold=0.05)
        assert out[0]["record_id"] == "r1"
        assert out[0]["presence"] == "both"

    def test_missing_key_skipped(self):
        base = [{"no_qa_id": "oops"}, _qa("valid1")]
        cand = [_qa("valid1")]
        out = default_diff_results(base, cand, threshold=0.05)
        assert len(out) == 1
        assert out[0]["qa_id"] == "valid1"

    def test_non_dict_items_skipped(self):
        base = ["not a dict", None, _qa("q1")]
        cand = [_qa("q1")]
        out = default_diff_results(base, cand, threshold=0.05)
        assert len(out) == 1

    def test_metric_missing_on_one_side(self):
        base = [_qa("q1", metrics={"acc": 0.9})]
        cand = [_qa("q1", metrics={"rel": 0.8})]
        out = default_diff_results(base, cand, threshold=0.05)
        # both metrics exist per-item side-by-side; each missing one side → missing
        statuses = {m["status"] for m in out[0]["per_metric"]}
        assert MISSING in statuses
        assert out[0]["worst_status"] in (MISSING, REGRESSION)


# ---------------------------------------------------------------------------
# default_summarize_comparison
# ---------------------------------------------------------------------------

class TestSummarizeComparison:
    def test_empty(self):
        out = default_summarize_comparison([], [])
        assert out["overall_pass"] is True
        assert out["metric_stats"] == {REGRESSION: 0, IMPROVEMENT: 0, STABLE: 0, MISSING: 0}
        assert out["result_stats"]["total"] == 0

    def test_counts_metric_statuses(self):
        m_diff = [
            {"metric": "a", "status": REGRESSION},
            {"metric": "b", "status": IMPROVEMENT},
            {"metric": "c", "status": STABLE},
            {"metric": "d", "status": MISSING},
        ]
        out = default_summarize_comparison(m_diff, [])
        assert out["metric_stats"][REGRESSION] == 1
        assert out["metric_stats"][IMPROVEMENT] == 1
        assert out["metric_stats"][STABLE] == 1
        assert out["metric_stats"][MISSING] == 1

    def test_regressed_metrics_listed(self):
        m_diff = [
            {"metric": "accuracy", "status": REGRESSION},
            {"metric": "relevancy", "status": REGRESSION},
            {"metric": "faithfulness", "status": STABLE},
        ]
        out = default_summarize_comparison(m_diff, [])
        assert out["regressed_metrics"] == ["accuracy", "relevancy"]

    def test_improved_metrics_listed(self):
        m_diff = [
            {"metric": "accuracy", "status": IMPROVEMENT},
            {"metric": "bias", "status": IMPROVEMENT},
        ]
        out = default_summarize_comparison(m_diff, [])
        assert out["improved_metrics"] == ["accuracy", "bias"]

    def test_overall_fails_when_regression(self):
        m_diff = [{"metric": "acc", "status": REGRESSION}]
        out = default_summarize_comparison(m_diff, [])
        assert out["overall_pass"] is False

    def test_overall_fails_when_result_regression(self):
        r_diff = [{"presence": "both", "worst_status": REGRESSION}]
        out = default_summarize_comparison([], r_diff)
        assert out["overall_pass"] is False

    def test_counts_result_presence(self):
        r_diff = [
            {"presence": "both", "worst_status": STABLE},
            {"presence": "both", "worst_status": STABLE},
            {"presence": "base_only", "worst_status": MISSING},
            {"presence": "candidate_only", "worst_status": MISSING},
        ]
        out = default_summarize_comparison([], r_diff)
        assert out["result_stats"]["total"] == 4
        assert out["result_stats"]["both"] == 2
        assert out["result_stats"]["base_only"] == 1
        assert out["result_stats"]["candidate_only"] == 1

    def test_ignores_malformed_rows(self):
        out = default_summarize_comparison([None, "str", 5], [{"garbage": True}])
        assert out["metric_stats"][REGRESSION] == 0
        assert out["result_stats"]["total"] == 1


# ---------------------------------------------------------------------------
# EvaluationComparisonService.compare (live, no persistence)
# ---------------------------------------------------------------------------

class TestCompare:
    def test_happy_path(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        base = _eval("eval-base", label="Baseline", metrics={"acc": 0.9})
        cand = _eval("eval-cand", label="Candidate", metrics={"acc": 0.7})
        out = svc.compare(baseline=base, candidate=cand, threshold=0.05)
        assert out["baseline"]["evaluation_id"] == "eval-base"
        assert out["candidate"]["evaluation_id"] == "eval-cand"
        assert out["threshold"] == 0.05
        assert out["match_key"] == "qa_id"
        assert out["summary"]["overall_pass"] is False
        assert len(out["metric_diff"]) == 1
        assert out["metric_diff"][0]["status"] == REGRESSION

    def test_rejects_non_dict_baseline(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="baseline"):
            svc.compare(baseline="not a dict", candidate=_eval("x"))

    def test_rejects_missing_evaluation_id(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="evaluation_id"):
            svc.compare(baseline={"metrics": {}}, candidate=_eval("x"))

    def test_rejects_negative_threshold(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="threshold"):
            svc.compare(
                baseline=_eval("a"), candidate=_eval("b"), threshold=-0.1
            )

    def test_rejects_empty_match_key(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="match_key"):
            svc.compare(
                baseline=_eval("a"), candidate=_eval("b"), match_key="  "
            )

    def test_default_threshold_applied(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare(baseline=_eval("a"), candidate=_eval("b"))
        assert out["threshold"] == 0.05

    def test_lib_normalised_and_echoed(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare(
            baseline=_eval("a"),
            candidate=_eval("b"),
            lower_is_better=["Toxicity", "TOXICITY", "bias", ""],
        )
        assert out["lower_is_better"] == ["bias", "toxicity"]

    def test_lib_accepts_string(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare(
            baseline=_eval("a"), candidate=_eval("b"), lower_is_better="Toxicity"
        )
        assert out["lower_is_better"] == ["toxicity"]

    def test_full_diff_with_results(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        base = _eval(
            "base",
            metrics={"acc": 0.9},
            results=[_qa("q1", metrics={"acc": 0.9})],
        )
        cand = _eval(
            "cand",
            metrics={"acc": 0.7},
            results=[_qa("q1", metrics={"acc": 0.7})],
        )
        out = svc.compare(baseline=base, candidate=cand, threshold=0.05)
        assert out["summary"]["overall_pass"] is False
        assert out["summary"]["result_stats"]["regression_items"] == 1


# ---------------------------------------------------------------------------
# EvaluationComparisonService.compare_and_save
# ---------------------------------------------------------------------------

class TestCompareAndSave:
    def test_persists_document(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare_and_save(
            baseline=_eval("a", metrics={"acc": 0.9}),
            candidate=_eval("b", metrics={"acc": 0.7}),
            now=NOW,
        )
        assert out["saved"] is True
        assert len(out["comparison_id"]) == 36
        stored = list(fake_db.get_collection("evaluation_comparisons").find({}))
        assert len(stored) == 1
        assert stored[0]["comparison_id"] == out["comparison_id"]
        assert stored[0]["baseline_evaluation_id"] == "a"
        assert stored[0]["candidate_evaluation_id"] == "b"
        assert stored[0]["created_at"] == _iso(NOW)

    def test_stores_note_and_creator(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare_and_save(
            baseline=_eval("a"),
            candidate=_eval("b"),
            note="  hotfix regression  ",
            created_by="  alice  ",
            now=NOW,
        )
        doc = out["comparison"]
        assert doc["note"] == "hotfix regression"
        assert doc["created_by"] == "alice"

    def test_blank_note_stored_as_none(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare_and_save(
            baseline=_eval("a"), candidate=_eval("b"), note="   ", now=NOW
        )
        assert out["comparison"]["note"] is None

    def test_fallback_now_when_none(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare_and_save(
            baseline=_eval("a"), candidate=_eval("b")
        )
        assert out["comparison"]["created_at"].endswith("Z")

    def test_accepts_iso_now(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.compare_and_save(
            baseline=_eval("a"),
            candidate=_eval("b"),
            now="2026-04-30T09:00:00Z",
        )
        assert out["comparison"]["created_at"] == "2026-04-30T09:00:00Z"


# ---------------------------------------------------------------------------
# EvaluationComparisonService.list_comparisons
# ---------------------------------------------------------------------------

class TestListComparisons:
    def _seed(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        svc.compare_and_save(
            baseline=_eval("base1"), candidate=_eval("cand1"),
            created_by="alice", now=NOW - dt.timedelta(hours=2),
        )
        svc.compare_and_save(
            baseline=_eval("base1"), candidate=_eval("cand2"),
            created_by="bob", now=NOW - dt.timedelta(hours=1),
        )
        svc.compare_and_save(
            baseline=_eval("base2"), candidate=_eval("cand1"),
            created_by="alice", now=NOW,
        )
        return svc

    def test_returns_all_when_no_filter(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons()
        assert len(out) == 3

    def test_sorted_desc_by_created_at(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons()
        assert out[0]["created_at"] > out[1]["created_at"] > out[2]["created_at"]

    def test_filter_by_baseline(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(baseline_evaluation_id="base1")
        assert len(out) == 2
        assert all(r["baseline_evaluation_id"] == "base1" for r in out)

    def test_filter_by_candidate(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(candidate_evaluation_id="cand1")
        assert len(out) == 2
        assert all(r["candidate_evaluation_id"] == "cand1" for r in out)

    def test_filter_by_created_by(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(created_by="alice")
        assert len(out) == 2

    def test_filter_by_since(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(since=NOW - dt.timedelta(hours=1, minutes=30))
        assert len(out) == 2

    def test_limit_clamped_high(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(limit=9999)
        assert len(out) == 3

    def test_limit_clamped_low(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(limit=0)
        assert len(out) == 1

    def test_limit_invalid_defaults(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons(limit="not-a-number")
        assert len(out) == 3

    def test_invalid_since_raises(self, fake_db):
        svc = self._seed(fake_db)
        with pytest.raises(ValueError, match="since"):
            svc.list_comparisons(since="not-a-date")

    def test_excludes_mongo_id(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_comparisons()
        for r in out:
            assert "_id" not in r


# ---------------------------------------------------------------------------
# EvaluationComparisonService.get_comparison
# ---------------------------------------------------------------------------

class TestGetComparison:
    def test_returns_existing(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        saved = svc.compare_and_save(
            baseline=_eval("a"), candidate=_eval("b"), now=NOW
        )
        got = svc.get_comparison(comparison_id=saved["comparison_id"])
        assert got is not None
        assert got["comparison_id"] == saved["comparison_id"]

    def test_returns_none_when_missing(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        assert svc.get_comparison(comparison_id="nonexistent-id") is None

    def test_requires_id(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="comparison_id"):
            svc.get_comparison(comparison_id="")
        with pytest.raises(ValueError, match="comparison_id"):
            svc.get_comparison(comparison_id=None)


# ---------------------------------------------------------------------------
# EvaluationComparisonService.delete_comparison
# ---------------------------------------------------------------------------

class TestDeleteComparison:
    def test_deletes_existing(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        saved = svc.compare_and_save(
            baseline=_eval("a"), candidate=_eval("b"), now=NOW
        )
        out = svc.delete_comparison(comparison_id=saved["comparison_id"])
        assert out["deleted"] is True
        assert out["skipped_reason"] is None
        assert svc.get_comparison(comparison_id=saved["comparison_id"]) is None

    def test_missing_returns_skipped(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.delete_comparison(comparison_id="no-such-id")
        assert out["deleted"] is False
        assert out["skipped_reason"] == "not_found"

    def test_requires_id(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        with pytest.raises(ValueError, match="comparison_id"):
            svc.delete_comparison(comparison_id="   ")


# ---------------------------------------------------------------------------
# EvaluationComparisonService.summarize
# ---------------------------------------------------------------------------

class TestSummarize:
    def _seed_mixed(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        svc.compare_and_save(
            baseline=_eval("base1", metrics={"acc": 0.9}),
            candidate=_eval("cand1", metrics={"acc": 0.7}),
            now=NOW - dt.timedelta(hours=2),
        )
        svc.compare_and_save(
            baseline=_eval("base1", metrics={"acc": 0.9}),
            candidate=_eval("cand2", metrics={"acc": 0.9}),
            now=NOW - dt.timedelta(hours=1),
        )
        svc.compare_and_save(
            baseline=_eval("base2", metrics={"rel": 0.8, "acc": 0.9}),
            candidate=_eval("cand3", metrics={"rel": 0.6, "acc": 0.4}),
            now=NOW,
        )
        return svc

    def test_empty_store(self, fake_db):
        svc = EvaluationComparisonService(db=fake_db)
        out = svc.summarize()
        assert out["total"] == 0
        assert out["pass_rate"] is None

    def test_counts_totals(self, fake_db):
        svc = self._seed_mixed(fake_db)
        out = svc.summarize()
        assert out["total"] == 3
        assert out["passing_count"] == 1
        assert out["regressed_count"] == 2
        assert out["pass_rate"] == pytest.approx(1 / 3)

    def test_regressed_metric_counts(self, fake_db):
        svc = self._seed_mixed(fake_db)
        out = svc.summarize()
        assert out["regressed_metric_counts"].get("acc", 0) == 2
        assert out["regressed_metric_counts"].get("rel", 0) == 1

    def test_filter_echoes(self, fake_db):
        svc = self._seed_mixed(fake_db)
        out = svc.summarize(baseline_evaluation_id="base1")
        assert out["filter"]["baseline_evaluation_id"] == "base1"
        assert out["total"] == 2
