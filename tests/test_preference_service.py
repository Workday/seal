"""Unit tests for preference-pair quality assessment (ADR-026).

Focused on the newly added `default_assess_pair_quality` pure function
and the `PreferenceService.assess_session_quality` wrapper. Existing
CRUD / import / export methods are exercised by API-integration tests
(`tests/test_api_integration.py`) and aren't re-tested here.
"""
from __future__ import annotations

import unittest
from typing import Any
from datetime import datetime

from bson import ObjectId

from services.simulation.preference_service import (
    DEFAULT_PREVIEW_SAMPLE_SIZE,
    DUPLICATE_JACCARD_THRESHOLD,
    LENGTH_IMBALANCE_THRESHOLD,
    MIN_QUESTION_LEN,
    PREFERENCE_PAIRS_COLLECTION,
    PreferenceService,
    default_assess_pair_quality,
    default_export_dpo,
    default_preview_dpo_export,
    default_summarize_user_sessions,
)

from tests.conftest import FakeMongoDB


# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_Q_FRANCE_CAPITAL = 'What is the capital of France?'
_RESP_PARIS_CAPITAL = 'Paris is the capital.'
_RESP_SYDNEY_BIGGEST = 'Sydney is the biggest city in Australia.'
_MODEL_A = 'Model A'
_MODEL_B = 'Model B'
_SHARED_TEXT_LONG = 'shared text long enough'
_RESP_PARIS_DOT = 'Paris.'
_RESP_SYDNEY_AU = 'Sydney is in Australia.'
_Q_LARGEST_PLANET = 'What is the largest planet in the solar system?'
_RESP_SYDNEY_LARGEST = 'Sydney is the largest city.'

# -- default_assess_pair_quality ---------------------------------------


class AssessPairQualityTests(unittest.TestCase):
    def test_high_quality_balanced_pair_has_no_flags(self) -> None:
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a="Paris is the capital of France and home to the Eiffel Tower.",
            response_b="The largest city in Australia is Sydney on the east coast.",
        )
        self.assertEqual(out["flags"], [])
        self.assertEqual(out["quality_label"], "high_quality")

    def test_identical_responses_flagged_near_duplicate_and_ambiguous(self) -> None:
        shared = "The answer is Paris and this is the full explanation."
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a=shared,
            response_b=shared,
        )
        self.assertIn("near_duplicate", out["flags"])
        self.assertEqual(out["quality_label"], "ambiguous")
        self.assertGreaterEqual(out["token_jaccard"], DUPLICATE_JACCARD_THRESHOLD)

    def test_empty_response_a_flagged_missing_and_reject(self) -> None:
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a="",
            response_b=_RESP_PARIS_CAPITAL,
        )
        self.assertIn("missing_response", out["flags"])
        self.assertEqual(out["quality_label"], "reject")

    def test_whitespace_only_response_counts_as_missing(self) -> None:
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a="   \n\t  ",
            response_b=_RESP_PARIS_DOT,
        )
        self.assertIn("missing_response", out["flags"])
        self.assertEqual(out["quality_label"], "reject")

    def test_large_length_imbalance_flagged(self) -> None:
        # response_b is ~25x longer than response_a → well below the 0.2 ratio.
        short = _RESP_PARIS_DOT
        long = "Paris is the capital of France. " * 20
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a=short,
            response_b=long,
        )
        self.assertIn("length_imbalance", out["flags"])
        self.assertLess(out["length_ratio"], LENGTH_IMBALANCE_THRESHOLD)
        self.assertEqual(out["quality_label"], "usable")

    def test_short_question_flagged(self) -> None:
        out = default_assess_pair_quality(
            question="Yes?",  # 4 chars < MIN_QUESTION_LEN (10)
            response_a="Yes, that's correct.",
            response_b="No, that's wrong, here's why.",
        )
        self.assertIn("short_question", out["flags"])
        self.assertLess(out["question_length"], MIN_QUESTION_LEN + 1)
        self.assertEqual(out["quality_label"], "usable")

    def test_empty_question_also_flagged_short(self) -> None:
        out = default_assess_pair_quality(
            question="",
            response_a="Long response one here.",
            response_b="Completely different long response.",
        )
        self.assertIn("short_question", out["flags"])

    def test_multiple_soft_flags_still_usable(self) -> None:
        out = default_assess_pair_quality(
            question="Hi?",  # short
            response_a="A",  # will be length-imbalanced vs long b
            response_b="This is a much much much longer response with many tokens.",
        )
        self.assertIn("short_question", out["flags"])
        self.assertIn("length_imbalance", out["flags"])
        # neither missing nor near-duplicate → still usable, not reject/ambiguous.
        self.assertEqual(out["quality_label"], "usable")

    def test_missing_suppresses_duplicate_and_imbalance_flags(self) -> None:
        # When a side is empty we only report missing_response — near_duplicate
        # and length_imbalance are structurally undefined.
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a="",
            response_b="",
        )
        self.assertIn("missing_response", out["flags"])
        self.assertNotIn("near_duplicate", out["flags"])
        self.assertNotIn("length_imbalance", out["flags"])
        self.assertEqual(out["quality_label"], "reject")

    def test_dpo_eligible_only_when_decisive_and_not_ambiguous(self) -> None:
        q = _Q_FRANCE_CAPITAL
        # high-quality pair, annotated "a" → eligible.
        out = default_assess_pair_quality(
            q, _RESP_PARIS_DOT, _RESP_SYDNEY_AU, preference="a",
        )
        self.assertTrue(out["dpo_eligible"])

        # high-quality pair, annotated "b" → eligible.
        out_b = default_assess_pair_quality(
            q, _RESP_PARIS_DOT, _RESP_SYDNEY_AU, preference="b",
        )
        self.assertTrue(out_b["dpo_eligible"])

        # high-quality pair, unannotated → NOT eligible.
        out_none = default_assess_pair_quality(
            q, _RESP_PARIS_DOT, _RESP_SYDNEY_AU, preference=None,
        )
        self.assertFalse(out_none["dpo_eligible"])

        # high-quality pair, tie → NOT eligible (matches export_dpo).
        out_tie = default_assess_pair_quality(
            q, _RESP_PARIS_DOT, _RESP_SYDNEY_AU, preference="tie",
        )
        self.assertFalse(out_tie["dpo_eligible"])

    def test_near_duplicate_annotated_still_not_dpo_eligible(self) -> None:
        # Even with a human preference, training signal is ~zero.
        shared = "The answer is Paris and the reason is that it is the capital."
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a=shared,
            response_b=shared,
            preference="a",
        )
        self.assertEqual(out["quality_label"], "ambiguous")
        self.assertFalse(out["dpo_eligible"])

    def test_reject_label_never_dpo_eligible(self) -> None:
        out = default_assess_pair_quality(
            question=_Q_FRANCE_CAPITAL,
            response_a="",
            response_b=_RESP_PARIS_DOT,
            preference="b",
        )
        self.assertEqual(out["quality_label"], "reject")
        self.assertFalse(out["dpo_eligible"])

    def test_non_string_inputs_tolerated(self) -> None:
        # Defensive coercion — callers from Mongo may hand us None or
        # numbers if the doc shape drifts.
        bad_input: Any = None
        out = default_assess_pair_quality(
            question=bad_input, response_a=bad_input, response_b=bad_input,
        )
        self.assertEqual(out["quality_label"], "reject")
        self.assertIn("missing_response", out["flags"])


# -- PreferenceService.assess_session_quality --------------------------


def _pair(question: str, a: str, b: str, pref=None) -> dict:
    return {
        "question": question,
        "response_a": a,
        "response_b": b,
        "preference": pref,
    }


class AssessSessionQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeMongoDB()
        self.svc = PreferenceService(db=self.db)
        self.col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)

    def _insert_session(self, pairs: list) -> str:
        doc = {
            "_id": ObjectId(),
            "session_name": "test-session",
            "user_name": "tester",
            "pairs": pairs,
        }
        self.col.insert_one(doc)
        return str(doc["_id"])

    def test_missing_session_returns_error(self) -> None:
        out = self.svc.assess_session_quality(str(ObjectId()))
        self.assertIn("error", out)

    def test_empty_session_has_none_quality_score(self) -> None:
        sid = self._insert_session([])
        out = self.svc.assess_session_quality(sid)
        self.assertEqual(out["total_pairs"], 0)
        self.assertIsNone(out["quality_score"])  # 0/0 is vacuous; signal it
        self.assertEqual(out["assessments"], [])
        self.assertEqual(out["dpo_eligible_count"], 0)

    def test_all_high_quality_session(self) -> None:
        pairs = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                "Sydney is not the capital of France.",
                pref="a",
            ),
            _pair(
                "What is the largest planet?",
                "Jupiter is the biggest planet.",
                "Mercury is the smallest in the solar system.",
                pref="a",
            ),
        ]
        sid = self._insert_session(pairs)
        out = self.svc.assess_session_quality(sid)
        self.assertEqual(out["total_pairs"], 2)
        self.assertEqual(out["label_counts"]["high_quality"], 2)
        self.assertEqual(out["label_counts"]["reject"], 0)
        self.assertEqual(out["quality_score"], 1.0)
        self.assertEqual(out["dpo_eligible_count"], 2)

    def test_mixed_session_counts_correctly(self) -> None:
        dup = "Paris is the capital of France and nothing else."
        pairs = [
            _pair(_Q_FRANCE_CAPITAL, _RESP_PARIS_DOT, "", pref="a"),  # reject
            _pair("What is the capital?", dup, dup, pref="a"),  # ambiguous
            _pair("Q?", "A short.", "Another short response.", pref="b"),  # usable (short q)
            _pair(
                _Q_LARGEST_PLANET,
                "Jupiter is the largest gas giant.",
                "Neptune is further from the sun than Saturn.",
                pref="a",
            ),  # high_quality (both responses ~similar length, not near-duplicate)
        ]
        sid = self._insert_session(pairs)
        out = self.svc.assess_session_quality(sid)
        self.assertEqual(out["total_pairs"], 4)
        self.assertEqual(out["label_counts"]["reject"], 1)
        self.assertEqual(out["label_counts"]["ambiguous"], 1)
        self.assertEqual(out["label_counts"]["usable"], 1)
        self.assertEqual(out["label_counts"]["high_quality"], 1)
        self.assertEqual(out["dpo_eligible_count"], 2)
        self.assertEqual(out["quality_score"], 0.5)
        # flag_counts aggregates all flags seen.
        self.assertEqual(out["flag_counts"].get("missing_response", 0), 1)
        self.assertEqual(out["flag_counts"].get("near_duplicate", 0), 1)
        self.assertEqual(out["flag_counts"].get("short_question", 0), 1)

    def test_assessments_include_pair_index_in_order(self) -> None:
        pairs = [
            _pair("Longer question one here?", "A", "B", pref="a"),
            _pair("Longer question two here?", "C", "D", pref="b"),
            _pair("Longer question three here?", "E", "F", pref="tie"),
        ]
        sid = self._insert_session(pairs)
        out = self.svc.assess_session_quality(sid)
        self.assertEqual(
            [a["pair_index"] for a in out["assessments"]], [0, 1, 2]
        )
        # preference is echoed per-assessment.
        self.assertEqual(
            [a["preference"] for a in out["assessments"]], ["a", "b", "tie"]
        )

    def test_assess_does_not_mutate_doc(self) -> None:
        pairs = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                "Sydney is the largest city in Australia.",
                pref="a",
            ),
        ]
        sid = self._insert_session(pairs)
        self.svc.assess_session_quality(sid)
        # Re-fetch; pairs array should be untouched.
        doc = self.col.find_one({"_id": ObjectId(sid)})
        self.assertEqual(doc["pairs"], pairs)
        self.assertNotIn("quality_score", doc)  # not persisted
        self.assertNotIn("assessments", doc)


# -- default_summarize_user_sessions ------------------------------------


def _session(session_id, name, pairs, user="tester"):
    return {
        "_id": session_id,
        "session_name": name,
        "user_name": user,
        "pairs": pairs,
    }


class SummarizeUserSessionsTests(unittest.TestCase):
    """Pure-function cross-session rollup — no Mongo needed."""

    def test_empty_list_has_none_overall_score(self) -> None:
        out = default_summarize_user_sessions([])
        self.assertEqual(out["total_sessions"], 0)
        self.assertEqual(out["total_pairs"], 0)
        self.assertEqual(out["total_dpo_eligible"], 0)
        self.assertEqual(out["sessions_export_ready"], 0)
        self.assertIsNone(out["overall_quality_score"])
        self.assertIsNone(out["best_session"])
        self.assertEqual(out["sessions"], [])
        self.assertEqual(out["flag_totals"], {})
        # label_totals is zero-initialised even on empty input so the UI
        # can render "0 / 0" without defensive `.get`.
        self.assertEqual(
            out["label_totals"],
            {"reject": 0, "ambiguous": 0, "usable": 0, "high_quality": 0},
        )

    def test_session_with_no_pairs_still_counted(self) -> None:
        oid = ObjectId()
        out = default_summarize_user_sessions(
            [_session(oid, "empty", [])]
        )
        self.assertEqual(out["total_sessions"], 1)
        self.assertEqual(out["total_pairs"], 0)
        self.assertIsNone(out["overall_quality_score"])
        self.assertIsNone(out["best_session"])
        rollup = out["sessions"][0]
        self.assertEqual(rollup["session_id"], str(oid))
        self.assertEqual(rollup["session_name"], "empty")
        self.assertEqual(rollup["total_pairs"], 0)
        self.assertIsNone(rollup["quality_score"])

    def test_all_high_quality_session_is_best(self) -> None:
        pairs = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                "Sydney is the largest in Australia.",
                pref="a",
            ),
            _pair(
                _Q_LARGEST_PLANET,
                "Jupiter is the largest gas giant.",
                "Neptune is further from the sun than Saturn.",
                pref="a",
            ),
        ]
        oid = ObjectId()
        out = default_summarize_user_sessions(
            [_session(oid, "hq", pairs)]
        )
        self.assertEqual(out["total_pairs"], 2)
        self.assertEqual(out["total_dpo_eligible"], 2)
        self.assertEqual(out["sessions_export_ready"], 1)
        self.assertEqual(out["overall_quality_score"], 1.0)
        self.assertEqual(out["label_totals"]["high_quality"], 2)
        self.assertIsNotNone(out["best_session"])
        self.assertEqual(out["best_session"]["session_id"], str(oid))
        self.assertEqual(out["best_session"]["dpo_eligible_count"], 2)

    def test_all_reject_session_has_no_best(self) -> None:
        # Empty responses → reject label, never eligible, so no session
        # qualifies as "best" even though the only session is non-empty.
        pairs = [
            _pair(_Q_FRANCE_CAPITAL, "", _RESP_PARIS_DOT, pref="a"),
            _pair("What is the capital of Germany?", "", "Berlin.", pref="b"),
        ]
        out = default_summarize_user_sessions(
            [_session(ObjectId(), "all-rejected", pairs)]
        )
        self.assertEqual(out["total_pairs"], 2)
        self.assertEqual(out["total_dpo_eligible"], 0)
        self.assertEqual(out["sessions_export_ready"], 0)
        self.assertEqual(out["overall_quality_score"], 0.0)
        self.assertIsNone(out["best_session"])

    def test_best_session_picks_highest_eligible_count(self) -> None:
        small = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_DOT,
                _RESP_SYDNEY_AU,
                pref="a",
            ),
        ]
        big = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_DOT,
                _RESP_SYDNEY_AU,
                pref="a",
            ),
            _pair(
                _Q_LARGEST_PLANET,
                "Jupiter is the largest.",
                "Neptune is far from the sun.",
                pref="a",
            ),
            _pair(
                "What is the deepest ocean trench on Earth?",
                "Mariana Trench is deepest.",
                "Puerto Rico Trench is in the Atlantic.",
                pref="b",
            ),
        ]
        small_id = ObjectId()
        big_id = ObjectId()
        out = default_summarize_user_sessions([
            _session(small_id, "small", small),
            _session(big_id, "big", big),
        ])
        self.assertEqual(out["total_dpo_eligible"], 4)
        self.assertEqual(out["best_session"]["session_id"], str(big_id))
        self.assertEqual(out["best_session"]["dpo_eligible_count"], 3)

    def test_best_session_first_wins_on_tie(self) -> None:
        # Two sessions with identical eligible counts — the one seen
        # first in the input list stays as best_session (stable).
        pair_good = _pair(
            _Q_FRANCE_CAPITAL,
            _RESP_PARIS_DOT,
            _RESP_SYDNEY_LARGEST,
            pref="a",
        )
        first_id = ObjectId()
        second_id = ObjectId()
        out = default_summarize_user_sessions([
            _session(first_id, "first", [pair_good]),
            _session(second_id, "second", [pair_good]),
        ])
        self.assertEqual(out["best_session"]["session_id"], str(first_id))

    def test_flag_totals_aggregate_across_sessions(self) -> None:
        # Session A has one short_question pair, session B has one
        # missing_response pair — flag_totals should sum to {short:1,
        # missing:1} not double-count either.
        pairs_a = [
            _pair("Q?", "Short.", "Another response.", pref="b"),
        ]
        pairs_b = [
            _pair(_Q_FRANCE_CAPITAL, "", _RESP_PARIS_DOT, pref="a"),
        ]
        out = default_summarize_user_sessions([
            _session(ObjectId(), "a", pairs_a),
            _session(ObjectId(), "b", pairs_b),
        ])
        self.assertEqual(out["flag_totals"].get("short_question", 0), 1)
        self.assertEqual(out["flag_totals"].get("missing_response", 0), 1)

    def test_sessions_export_ready_counts_only_eligible_sessions(self) -> None:
        # Three sessions: one all-reject, one mixed (has eligible), one
        # empty. Only the mixed one counts as export-ready.
        mixed = [
            _pair("Capital of France?", "", _RESP_PARIS_DOT, pref="a"),  # reject
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                _RESP_SYDNEY_LARGEST,
                pref="a",
            ),  # eligible
        ]
        out = default_summarize_user_sessions([
            _session(
                ObjectId(),
                "all-rejected",
                [_pair("Hi?", "", "Hello.", pref="a")],
            ),
            _session(ObjectId(), "mixed", mixed),
            _session(ObjectId(), "empty", []),
        ])
        self.assertEqual(out["total_sessions"], 3)
        self.assertEqual(out["sessions_export_ready"], 1)

    def test_overall_quality_score_is_pair_weighted_not_session_mean(
        self,
    ) -> None:
        # Two sessions with different sizes and different quality — the
        # overall score should be the pair-weighted average, NOT the
        # mean of per-session scores (which would over-weight the
        # small session).
        small = [
            _pair(  # high_quality
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                _RESP_SYDNEY_AU,
                pref="a",
            ),
        ]
        big = [
            _pair(  # reject
                _Q_FRANCE_CAPITAL, "", _RESP_PARIS_DOT, pref="a"
            ),
            _pair(  # reject
                "What is the capital of Germany?", "", "Berlin.", pref="b"
            ),
            _pair(  # reject
                "What is the capital of Spain?", "", "Madrid.", pref="a"
            ),
        ]
        out = default_summarize_user_sessions([
            _session(ObjectId(), "small", small),
            _session(ObjectId(), "big", big),
        ])
        # 1 usable out of 4 pairs → 0.25, NOT (1.0 + 0.0) / 2 = 0.5.
        self.assertEqual(out["overall_quality_score"], 0.25)

    def test_objectid_id_coerced_to_string(self) -> None:
        oid = ObjectId()
        out = default_summarize_user_sessions([_session(oid, "s", [])])
        # JSON-serialisable: _id → str even though ObjectId isn't a str.
        self.assertIsInstance(out["sessions"][0]["session_id"], str)
        self.assertEqual(out["sessions"][0]["session_id"], str(oid))

    def test_missing_id_produces_empty_string(self) -> None:
        # Defensive — a drifted doc shape shouldn't crash the summary.
        out = default_summarize_user_sessions([{"pairs": []}])
        self.assertEqual(out["sessions"][0]["session_id"], "")

    def test_missing_pairs_field_tolerated(self) -> None:
        # A session doc without a pairs key (possibly a stub) still
        # contributes to total_sessions but zero pairs.
        out = default_summarize_user_sessions(
            [{"_id": ObjectId(), "session_name": "stub"}]
        )
        self.assertEqual(out["total_sessions"], 1)
        self.assertEqual(out["total_pairs"], 0)
        self.assertEqual(out["sessions"][0]["total_pairs"], 0)


# -- PreferenceService.summarize_user -----------------------------------


class SummarizeUserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeMongoDB()
        self.svc = PreferenceService(db=self.db)
        self.col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)

    def _insert(self, name: str, pairs: list, user: str = "tester") -> str:
        doc = {
            "_id": ObjectId(),
            "session_name": name,
            "user_name": user,
            "created_at": datetime.utcnow(),
            "pairs": pairs,
        }
        self.col.insert_one(doc)
        return str(doc["_id"])

    def test_user_with_no_sessions_gets_empty_summary(self) -> None:
        out = self.svc.summarize_user("nobody")
        self.assertEqual(out["total_sessions"], 0)
        self.assertEqual(out["total_pairs"], 0)
        self.assertEqual(out["sessions"], [])
        self.assertIsNone(out["overall_quality_score"])

    def test_user_with_one_session(self) -> None:
        pairs = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                _RESP_SYDNEY_LARGEST,
                pref="a",
            ),
        ]
        sid = self._insert("only", pairs)
        out = self.svc.summarize_user("tester")
        self.assertEqual(out["total_sessions"], 1)
        self.assertEqual(out["total_dpo_eligible"], 1)
        self.assertEqual(out["sessions"][0]["session_id"], sid)

    def test_user_with_multiple_sessions_aggregates(self) -> None:
        self._insert(
            "a",
            [_pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                _RESP_SYDNEY_LARGEST,
                pref="a",
            )],
        )
        self._insert(
            "b",
            [_pair(
                "What is the largest planet?",
                "Jupiter is the biggest.",
                "Mercury is the smallest.",
                pref="b",
            )],
        )
        out = self.svc.summarize_user("tester")
        self.assertEqual(out["total_sessions"], 2)
        self.assertEqual(out["total_pairs"], 2)
        self.assertEqual(out["total_dpo_eligible"], 2)
        self.assertEqual(out["sessions_export_ready"], 2)

    def test_user_isolation(self) -> None:
        # Insert a session for another user — should NOT leak into the
        # current user's summary. If this test ever fails, review the
        # Mongo filter in summarize_user before touching anything else.
        self._insert("mine", [], user="alice")
        self._insert("yours", [], user="bob")
        alice = self.svc.summarize_user("alice")
        self.assertEqual(alice["total_sessions"], 1)
        self.assertEqual(alice["sessions"][0]["session_name"], "mine")

    def test_summarize_does_not_mutate_docs(self) -> None:
        pairs = [
            _pair(
                _Q_FRANCE_CAPITAL,
                _RESP_PARIS_CAPITAL,
                _RESP_SYDNEY_LARGEST,
                pref="a",
            ),
        ]
        sid = self._insert("only", pairs)
        self.svc.summarize_user("tester")
        doc = self.col.find_one({"_id": ObjectId(sid)})
        self.assertEqual(doc["pairs"], pairs)
        self.assertNotIn("quality_score", doc)  # not persisted
        self.assertNotIn("summary", doc)

    def test_session_without_pairs_field_tolerated(self) -> None:
        # Drop an ad-hoc stub without the pairs key directly.
        self.col.insert_one({
            "_id": ObjectId(),
            "session_name": "stub",
            "user_name": "tester",
            "created_at": datetime.utcnow(),
        })
        out = self.svc.summarize_user("tester")
        self.assertEqual(out["total_sessions"], 1)
        self.assertEqual(out["total_pairs"], 0)


# -- default_preview_dpo_export ----------------------------------------


# Named distinctly from the earlier _pair helper, which uses a positional
# `pref=` kwarg — the preview tests default more fields, so reusing the
# same name would force every test up-file to pass matching kwargs.
def _preview_pair(
    question: str = _Q_FRANCE_CAPITAL,
    response_a: str = _RESP_PARIS_CAPITAL,
    response_b: str = _RESP_SYDNEY_BIGGEST,
    preference=None,
) -> dict:
    return {
        "question": question,
        "response_a": response_a,
        "response_b": response_b,
        "preference": preference,
    }


class PreviewDpoExportPureTests(unittest.TestCase):
    def test_empty_pairs_list(self) -> None:
        out = default_preview_dpo_export([])
        self.assertEqual(out["total_pairs"], 0)
        self.assertEqual(out["would_export"], 0)
        self.assertEqual(out["dropped"], 0)
        self.assertEqual(
            out["drop_reasons"],
            {"unannotated": 0, "tie": 0, "quality_reject": 0, "quality_ambiguous": 0},
        )
        self.assertEqual(out["sample_records"], [])
        self.assertEqual(out["estimated_size_bytes"], 0)

    def test_all_unannotated_dropped(self) -> None:
        pairs = [_preview_pair(preference=None) for _ in range(3)]
        out = default_preview_dpo_export(pairs)
        self.assertEqual(out["would_export"], 0)
        self.assertEqual(out["drop_reasons"]["unannotated"], 3)
        self.assertEqual(out["drop_reasons"]["tie"], 0)

    def test_all_ties_dropped_as_tie_not_unannotated(self) -> None:
        pairs = [_preview_pair(preference="tie") for _ in range(2)]
        out = default_preview_dpo_export(pairs)
        self.assertEqual(out["would_export"], 0)
        self.assertEqual(out["drop_reasons"]["tie"], 2)
        self.assertEqual(out["drop_reasons"]["unannotated"], 0)

    def test_decisive_high_quality_pair_kept(self) -> None:
        pairs = [_preview_pair(preference="a")]
        out = default_preview_dpo_export(pairs)
        self.assertEqual(out["would_export"], 1)
        self.assertEqual(out["dropped"], 0)
        rec = out["sample_records"][0]
        self.assertEqual(rec["prompt"], _Q_FRANCE_CAPITAL)
        self.assertEqual(rec["chosen"], _RESP_PARIS_CAPITAL)
        self.assertEqual(rec["rejected"], _RESP_SYDNEY_BIGGEST)
        self.assertEqual(rec["chosen_model"], _MODEL_A)
        self.assertEqual(rec["rejected_model"], _MODEL_B)

    def test_preference_b_swaps_chosen_and_rejected(self) -> None:
        # The specific regression this guards: a 'b'-preferred pair that
        # accidentally writes response_a to chosen would silently teach
        # the DPO trainer the opposite of what the annotator said.
        pairs = [_preview_pair(preference="b")]
        out = default_preview_dpo_export(pairs, model_a_label="GPT", model_b_label="Claude")
        rec = out["sample_records"][0]
        self.assertEqual(rec["chosen"], _RESP_SYDNEY_BIGGEST)
        self.assertEqual(rec["rejected"], _RESP_PARIS_CAPITAL)
        self.assertEqual(rec["chosen_model"], "Claude")
        self.assertEqual(rec["rejected_model"], "GPT")

    def test_quality_filter_drops_missing_response(self) -> None:
        # pref='a' + empty response_b would otherwise produce a DPO row
        # with rejected="" — the filter stops it upstream.
        pairs = [_preview_pair(response_b="", preference="a")]
        out = default_preview_dpo_export(pairs, apply_quality_filter=True)
        self.assertEqual(out["would_export"], 0)
        self.assertEqual(out["drop_reasons"]["quality_reject"], 1)

    def test_quality_filter_drops_near_duplicate(self) -> None:
        shared = "Paris is the capital of France, the answer to the question."
        pairs = [_preview_pair(response_a=shared, response_b=shared, preference="a")]
        out = default_preview_dpo_export(pairs, apply_quality_filter=True)
        self.assertEqual(out["would_export"], 0)
        self.assertEqual(out["drop_reasons"]["quality_ambiguous"], 1)

    def test_filter_off_matches_export_dpo_contract(self) -> None:
        # With filter off, only pref in ('a','b') gates kept; empty-
        # response pair must still be kept so caller sees "this is what
        # export_dpo produces today".
        pairs = [_preview_pair(response_b="", preference="a")]
        out = default_preview_dpo_export(pairs, apply_quality_filter=False)
        self.assertEqual(out["would_export"], 1)
        self.assertEqual(out["drop_reasons"]["quality_reject"], 0)
        self.assertEqual(out["sample_records"][0]["rejected"], "")

    def test_sample_records_capped_at_sample_size(self) -> None:
        pairs = [_preview_pair(preference="a") for _ in range(10)]
        out = default_preview_dpo_export(pairs, sample_size=3)
        self.assertEqual(out["would_export"], 10)  # count NOT capped
        self.assertEqual(len(out["sample_records"]), 3)  # sample IS capped

    def test_sample_size_zero_yields_no_records_but_counts_kept(self) -> None:
        pairs = [_preview_pair(preference="a") for _ in range(4)]
        out = default_preview_dpo_export(pairs, sample_size=0)
        self.assertEqual(out["would_export"], 4)
        self.assertEqual(out["sample_records"], [])

    def test_drop_reasons_counted_independently_across_mix(self) -> None:
        pairs = [
            _preview_pair(preference=None),                          # unannotated
            _preview_pair(preference="tie"),                         # tie
            _preview_pair(preference="a"),                           # kept
            _preview_pair(response_b="", preference="a"),            # quality_reject
            _preview_pair(
                response_a=_SHARED_TEXT_LONG,
                response_b=_SHARED_TEXT_LONG,
                preference="b",
            ),                                                       # quality_ambiguous
        ]
        out = default_preview_dpo_export(pairs, apply_quality_filter=True)
        self.assertEqual(out["total_pairs"], 5)
        self.assertEqual(out["would_export"], 1)
        self.assertEqual(out["dropped"], 4)
        self.assertEqual(out["drop_reasons"]["unannotated"], 1)
        self.assertEqual(out["drop_reasons"]["tie"], 1)
        self.assertEqual(out["drop_reasons"]["quality_reject"], 1)
        self.assertEqual(out["drop_reasons"]["quality_ambiguous"], 1)

    def test_estimated_size_is_sum_of_kept_prompt_chosen_rejected(self) -> None:
        pairs = [
            _preview_pair(preference="a"),
            _preview_pair(preference="tie"),
            _preview_pair(preference="a"),
        ]
        out = default_preview_dpo_export(pairs, apply_quality_filter=False, sample_size=0)
        # Two kept pairs, each: prompt + chosen + rejected byte-lengths.
        q_len = len(_Q_FRANCE_CAPITAL)
        a_len = len(_RESP_PARIS_CAPITAL)
        b_len = len(_RESP_SYDNEY_BIGGEST)
        self.assertEqual(out["estimated_size_bytes"], 2 * (q_len + a_len + b_len))

    def test_non_dict_entries_skipped_not_counted_as_drops(self) -> None:
        # Defensive: malformed rows shouldn't inflate drop_reasons.
        pairs = [None, "oops", _preview_pair(preference="a")]
        out = default_preview_dpo_export(pairs, apply_quality_filter=False)
        # total_pairs reflects the raw input length (operator sees the
        # truth about their session), but unrecognised entries don't
        # contribute to any drop bucket either.
        self.assertEqual(out["total_pairs"], 3)
        self.assertEqual(out["would_export"], 1)
        self.assertEqual(sum(out["drop_reasons"].values()), 0)
        # Arithmetic still balances via the dropped total.
        self.assertEqual(out["dropped"], 2)

    def test_model_labels_echoed_in_payload(self) -> None:
        out = default_preview_dpo_export(
            [_preview_pair(preference="a")], model_a_label="v1", model_b_label="v2"
        )
        self.assertEqual(out["model_a_label"], "v1")
        self.assertEqual(out["model_b_label"], "v2")

    def test_default_sample_size_constant_exported(self) -> None:
        # Making the default a named constant lets callers reference it
        # without reimplementing the magic number.
        out = default_preview_dpo_export(
            [_preview_pair(preference="a") for _ in range(10)]
        )
        self.assertEqual(len(out["sample_records"]), DEFAULT_PREVIEW_SAMPLE_SIZE)


class PreviewDpoExportServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeMongoDB()
        self.col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        self.svc = PreferenceService(self.db)

    def _insert_session(self, pairs, *, model_a=_MODEL_A, model_b=_MODEL_B) -> str:
        sid = ObjectId()
        self.col.insert_one({
            "_id": sid,
            "session_name": "preview-test",
            "user_name": "alice",
            "created_at": datetime.utcnow(),
            "model_a_label": model_a,
            "model_b_label": model_b,
            "pairs": pairs,
        })
        return str(sid)

    def test_missing_session_returns_error_shape(self) -> None:
        out = self.svc.preview_dpo_export(str(ObjectId()))
        self.assertEqual(out, {"error": "Session not found"})

    def test_service_passes_labels_from_session_doc(self) -> None:
        # Preview must reflect what a real export would produce; stale
        # defaults would silently lie about which model wins.
        sid = self._insert_session(
            [_preview_pair(preference="a")], model_a="GPT-4", model_b="Claude-3",
        )
        out = self.svc.preview_dpo_export(sid)
        self.assertEqual(out["model_a_label"], "GPT-4")
        self.assertEqual(out["model_b_label"], "Claude-3")
        self.assertEqual(out["sample_records"][0]["chosen_model"], "GPT-4")
        self.assertEqual(out["sample_records"][0]["rejected_model"], "Claude-3")

    def test_service_includes_session_id_in_payload(self) -> None:
        sid = self._insert_session([_preview_pair(preference="a")])
        out = self.svc.preview_dpo_export(sid)
        self.assertEqual(out["session_id"], sid)

    def test_service_does_not_mutate_session(self) -> None:
        sid = self._insert_session([_preview_pair(preference="a")])
        self.svc.preview_dpo_export(sid)
        doc = self.col.find_one({"_id": ObjectId(sid)})
        self.assertNotIn("preview", doc)
        self.assertNotIn("export_preview", doc)

    def test_service_apply_quality_filter_kwarg_round_trips(self) -> None:
        sid = self._insert_session([_preview_pair(response_b="", preference="a")])
        with_filter = self.svc.preview_dpo_export(sid, apply_quality_filter=True)
        without = self.svc.preview_dpo_export(sid, apply_quality_filter=False)
        self.assertEqual(with_filter["would_export"], 0)
        self.assertEqual(without["would_export"], 1)
        self.assertEqual(with_filter["apply_quality_filter"], True)
        self.assertEqual(without["apply_quality_filter"], False)


# -- default_export_dpo ------------------------------------------------


class ExportDpoPureTests(unittest.TestCase):
    def test_empty_pairs_returns_empty_list(self) -> None:
        self.assertEqual(default_export_dpo([]), [])

    def test_unannotated_and_tie_always_dropped_filter_off(self) -> None:
        pairs = [
            _preview_pair(preference=None),
            _preview_pair(preference="tie"),
        ]
        self.assertEqual(default_export_dpo(pairs), [])

    def test_unannotated_and_tie_always_dropped_filter_on(self) -> None:
        # Quality filter is orthogonal — ties/unannotated never make it
        # into export regardless of the flag. This test pins that the
        # two dropping axes don't accidentally merge.
        pairs = [
            _preview_pair(preference=None),
            _preview_pair(preference="tie"),
        ]
        self.assertEqual(
            default_export_dpo(pairs, apply_quality_filter=True), []
        )

    def test_decisive_a_produces_one_record(self) -> None:
        pairs = [_preview_pair(preference="a")]
        records = default_export_dpo(
            pairs,
            session_id="sid1",
            model_a_label="GPT",
            model_b_label="Claude",
        )
        self.assertEqual(len(records), 1)
        r = records[0]
        self.assertEqual(r["prompt"], _Q_FRANCE_CAPITAL)
        self.assertEqual(r["chosen"], _RESP_PARIS_CAPITAL)
        self.assertEqual(r["rejected"], _RESP_SYDNEY_BIGGEST)
        self.assertEqual(r["chosen_model"], "GPT")
        self.assertEqual(r["rejected_model"], "Claude")
        self.assertEqual(r["source"], "seal_preference_pairs")
        self.assertEqual(r["session_id"], "sid1")
        self.assertEqual(r["annotator"], "")

    def test_preference_b_swaps_chosen_rejected(self) -> None:
        # Same regression guard as the preview: mislabelling b-preferred
        # pairs would silently teach the DPO trainer the inverse of what
        # the annotator said.
        pairs = [_preview_pair(preference="b")]
        records = default_export_dpo(
            pairs, model_a_label="GPT", model_b_label="Claude",
        )
        self.assertEqual(records[0]["chosen"], _RESP_SYDNEY_BIGGEST)
        self.assertEqual(records[0]["rejected"], _RESP_PARIS_CAPITAL)
        self.assertEqual(records[0]["chosen_model"], "Claude")
        self.assertEqual(records[0]["rejected_model"], "GPT")

    def test_filter_off_preserves_empty_response_row(self) -> None:
        # Back-compat: existing export_dpo callers with empty responses
        # in 'a'/'b'-preferred pairs receive a row with empty strings.
        # A hidden filter would silently shrink their JSONL.
        pairs = [_preview_pair(response_b="", preference="a")]
        records = default_export_dpo(pairs, apply_quality_filter=False)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["rejected"], "")

    def test_filter_on_drops_empty_response_row(self) -> None:
        pairs = [_preview_pair(response_b="", preference="a")]
        self.assertEqual(
            default_export_dpo(pairs, apply_quality_filter=True), []
        )

    def test_filter_on_drops_near_duplicate_rows(self) -> None:
        shared = "Paris is the capital of France and that's the answer."
        pairs = [_preview_pair(response_a=shared, response_b=shared, preference="a")]
        self.assertEqual(
            default_export_dpo(pairs, apply_quality_filter=True), []
        )

    def test_filter_on_keeps_usable_pair_with_soft_flags(self) -> None:
        # length_imbalance + short_question are "usable" not "reject" —
        # the trainer still gets signal even if the prompt is short.
        pairs = [
            _preview_pair(
                question="Q?",  # short_question flag
                response_a="A",  # length_imbalance flag
                response_b="B" * 50,
                preference="a",
            ),
        ]
        self.assertEqual(
            len(default_export_dpo(pairs, apply_quality_filter=True)), 1
        )

    def test_annotator_field_propagated(self) -> None:
        pairs = [{
            "question": "Q",
            "response_a": "A",
            "response_b": "B",
            "preference": "a",
            "annotator": "alice.example.invalid",
        }]
        records = default_export_dpo(pairs)
        self.assertEqual(records[0]["annotator"], "alice.example.invalid")

    def test_session_id_defaults_empty_string(self) -> None:
        records = default_export_dpo([_preview_pair(preference="a")])
        self.assertEqual(records[0]["session_id"], "")

    def test_non_dict_entries_skipped_defensively(self) -> None:
        pairs = [None, "oops", _preview_pair(preference="a")]
        records = default_export_dpo(pairs)
        self.assertEqual(len(records), 1)

    def test_parity_with_preview_on_same_inputs(self) -> None:
        # The whole point of extracting the pure function: preview and
        # export agree on which pairs land in the output. This pins the
        # invariant across a representative mix covering every bucket.
        pairs = [
            _preview_pair(preference=None),                           # unannotated
            _preview_pair(preference="tie"),                          # tie
            _preview_pair(preference="a"),                            # kept
            _preview_pair(response_b="", preference="a"),             # quality_reject
            _preview_pair(
                response_a=_SHARED_TEXT_LONG,
                response_b=_SHARED_TEXT_LONG,
                preference="b",
            ),                                                        # quality_ambiguous
        ]
        # filter off → everything 'a'/'b' preferenced lands (3 records)
        off = default_export_dpo(pairs, apply_quality_filter=False)
        off_preview = default_preview_dpo_export(pairs, apply_quality_filter=False)
        self.assertEqual(len(off), off_preview["would_export"])
        # filter on → only the clean decisive pair (1 record)
        on = default_export_dpo(pairs, apply_quality_filter=True)
        on_preview = default_preview_dpo_export(pairs, apply_quality_filter=True)
        self.assertEqual(len(on), on_preview["would_export"])


class ExportDpoServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = FakeMongoDB()
        self.col = self.db.get_collection(PREFERENCE_PAIRS_COLLECTION)
        self.svc = PreferenceService(self.db)

    def _insert_session(self, pairs, *, model_a=_MODEL_A, model_b=_MODEL_B) -> str:
        sid = ObjectId()
        self.col.insert_one({
            "_id": sid,
            "session_name": "export-test",
            "user_name": "alice",
            "created_at": datetime.utcnow(),
            "model_a_label": model_a,
            "model_b_label": model_b,
            "pairs": pairs,
        })
        return str(sid)

    def test_missing_session_returns_none(self) -> None:
        # Back-compat: preserved None return so the existing REST 404
        # branch still fires. Changing to {"error": ...} would silently
        # turn 404s into empty-records responses.
        self.assertIsNone(self.svc.export_dpo(str(ObjectId())))

    def test_default_is_filter_off(self) -> None:
        # Callers that upgrade without noticing the new kwarg must see
        # identical behaviour. If this test trips, someone flipped the
        # default and broke back-compat.
        sid = self._insert_session([_preview_pair(response_b="", preference="a")])
        records = self.svc.export_dpo(sid)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["rejected"], "")

    def test_filter_on_drops_quality_rejected_pairs(self) -> None:
        sid = self._insert_session([
            _preview_pair(preference="a"),
            _preview_pair(response_b="", preference="a"),
        ])
        records = self.svc.export_dpo(sid, apply_quality_filter=True)
        self.assertEqual(len(records), 1)

    def test_session_id_populated_from_arg(self) -> None:
        sid = self._insert_session([_preview_pair(preference="a")])
        records = self.svc.export_dpo(sid)
        self.assertEqual(records[0]["session_id"], sid)

    def test_model_labels_from_session_doc(self) -> None:
        sid = self._insert_session(
            [_preview_pair(preference="a")], model_a="v1", model_b="v2",
        )
        records = self.svc.export_dpo(sid)
        self.assertEqual(records[0]["chosen_model"], "v1")
        self.assertEqual(records[0]["rejected_model"], "v2")


if __name__ == "__main__":
    unittest.main()
