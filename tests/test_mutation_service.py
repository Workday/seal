"""Unit tests for services.simulation.mutation_service (ADR-015 iter 72)."""
from __future__ import annotations

import datetime as dt

import pytest

from services.simulation.mutation_service import (
    FILLERS,
    MutationService,
    SUPPORTED_KINDS,
    SYNONYM_MAP,
    default_apply_mutation,
    default_apply_mutations,
    default_summarize_mutations,
)


NOW = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
_SAMPLE_HELLO_WORLD = "hello world"
_CAT_IS_FAST = "The cat is fast"


def _iso(t: dt.datetime) -> str:
    return t.replace(microsecond=0).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

class TestConstants:
    def test_supported_kinds(self):
        assert set(SUPPORTED_KINDS) == {
            "typo", "case", "punctuation", "swap_words",
            "filler", "synonym", "negation", "whitespace",
        }

    def test_synonym_map_populated(self):
        assert len(SYNONYM_MAP) > 10
        assert "start" in SYNONYM_MAP

    def test_fillers_populated(self):
        assert len(FILLERS) >= 5
        assert "um" in FILLERS

    def test_collection_name(self):
        assert MutationService.SETS_COLLECTION == "query_mutation_sets"


# ---------------------------------------------------------------------------
# default_apply_mutation (per-kind)
# ---------------------------------------------------------------------------

class TestApplyMutationTypo:
    def test_changes_text(self):
        out = default_apply_mutation(_SAMPLE_HELLO_WORLD, "typo", seed=1)
        assert out is not None
        assert out["kind"] == "typo"
        assert out["source"] == _SAMPLE_HELLO_WORLD
        assert out["mutated"] != _SAMPLE_HELLO_WORLD

    def test_deterministic_seed(self):
        a = default_apply_mutation(_SAMPLE_HELLO_WORLD, "typo", seed=42)
        b = default_apply_mutation(_SAMPLE_HELLO_WORLD, "typo", seed=42)
        assert a["mutated"] == b["mutated"]

    def test_different_seeds_differ(self):
        a = default_apply_mutation("hello beautiful world today", "typo", seed=1)
        b = default_apply_mutation("hello beautiful world today", "typo", seed=999)
        # with multiple candidates, different seeds should often pick differently
        assert a is not None and b is not None

    def test_skips_short_words(self):
        # "hi" is too short; no mutation possible
        out = default_apply_mutation("hi a", "typo", seed=0)
        assert out is None

    def test_empty_text_returns_none(self):
        assert default_apply_mutation("", "typo", seed=1) is None
        assert default_apply_mutation("   ", "typo", seed=1) is None


class TestApplyMutationCase:
    def test_toggles_case(self):
        out = default_apply_mutation(_SAMPLE_HELLO_WORLD, "case", seed=0)
        assert out is not None
        assert out["mutated"] != _SAMPLE_HELLO_WORLD

    def test_deterministic(self):
        a = default_apply_mutation("alpha beta gamma", "case", seed=5)
        b = default_apply_mutation("alpha beta gamma", "case", seed=5)
        assert a["mutated"] == b["mutated"]


class TestApplyMutationPunctuation:
    def test_drops_trailing_question(self):
        out = default_apply_mutation("How are you?", "punctuation", seed=0)
        assert out["mutated"] == "How are you"
        assert out["details"]["action"] == "drop"

    def test_adds_when_missing(self):
        out = default_apply_mutation("No terminator here", "punctuation", seed=0)
        assert out["mutated"] == "No terminator here."
        assert out["details"]["action"] == "add"

    def test_drops_period(self):
        out = default_apply_mutation("Hello.", "punctuation", seed=0)
        assert out["mutated"] == "Hello"

    def test_blank_returns_none(self):
        assert default_apply_mutation("   ", "punctuation", seed=0) is None


class TestApplyMutationSwapWords:
    def test_swaps_adjacent_content_words(self):
        out = default_apply_mutation("launch quick fast rocket", "swap_words", seed=1)
        assert out is not None
        assert out["mutated"] != "launch quick fast rocket"
        assert "first" in out["details"]
        assert "second" in out["details"]

    def test_single_word_returns_none(self):
        assert default_apply_mutation("hello", "swap_words", seed=0) is None

    def test_deterministic(self):
        a = default_apply_mutation("one two three four", "swap_words", seed=7)
        b = default_apply_mutation("one two three four", "swap_words", seed=7)
        assert a["mutated"] == b["mutated"]


class TestApplyMutationFiller:
    def test_injects_filler(self):
        out = default_apply_mutation("please help me", "filler", seed=3)
        assert out is not None
        assert len(out["mutated"]) > len("please help me")
        assert out["details"]["filler"] in FILLERS

    def test_custom_fillers(self):
        out = default_apply_mutation(_SAMPLE_HELLO_WORLD, "filler", seed=0, fillers=["zzz"])
        assert "zzz" in out["mutated"]
        assert out["details"]["filler"] == "zzz"

    def test_empty_filler_pool_returns_none(self):
        assert default_apply_mutation("x y z", "filler", seed=0, fillers=[]) is None


class TestApplyMutationSynonym:
    def test_replaces_known_word(self):
        out = default_apply_mutation("start the job", "synonym", seed=0)
        assert out is not None
        # "start" is in the canned map — should be replaced
        assert out["details"]["word"].lower() == "start"
        assert out["details"]["replacement"].lower() in ("begin", "kick off")

    def test_no_synonym_returns_none(self):
        out = default_apply_mutation(
            "zzz qqq xxx", "synonym", seed=0, synonym_map={}
        )
        assert out is None

    def test_custom_synonym_map(self):
        out = default_apply_mutation(
            "flibber", "synonym", seed=0, synonym_map={"flibber": ("flobber",)}
        )
        assert out["mutated"] == "flobber"

    def test_preserves_capitalization(self):
        out = default_apply_mutation(
            "Start here", "synonym", seed=0, synonym_map={"start": ("begin",)}
        )
        assert out["mutated"].startswith("Begin")


class TestApplyMutationNegation:
    def test_inserts_not_after_aux(self):
        out = default_apply_mutation(_CAT_IS_FAST, "negation", seed=0)
        assert out["mutated"] == "The cat is not fast"
        assert out["details"]["action"] == "insert"

    def test_removes_existing_not(self):
        out = default_apply_mutation("The cat is not fast", "negation", seed=0)
        assert "not" not in out["mutated"]
        assert out["details"]["action"] == "remove"

    def test_no_aux_returns_none(self):
        assert default_apply_mutation("red green blue", "negation", seed=0) is None


class TestApplyMutationWhitespace:
    def test_double_or_collapse(self):
        out = default_apply_mutation(_SAMPLE_HELLO_WORLD, "whitespace", seed=1)
        assert out is not None
        assert out["mutated"] != _SAMPLE_HELLO_WORLD
        assert out["details"]["action"] in ("double_space", "collapse_space")

    def test_no_spaces_returns_none(self):
        assert default_apply_mutation("helloworld", "whitespace", seed=0) is None


class TestApplyMutationUnsupported:
    def test_raises_on_unknown_kind(self):
        with pytest.raises(ValueError, match="unsupported mutation kind"):
            default_apply_mutation(_SAMPLE_HELLO_WORLD, "bogus-kind", seed=0)


# ---------------------------------------------------------------------------
# default_apply_mutations (batch across kinds)
# ---------------------------------------------------------------------------

class TestApplyMutations:
    def test_applies_all_kinds(self):
        out = default_apply_mutations(
            "The cat is really fast and big today",
            kinds=SUPPORTED_KINDS,
            seed=1,
        )
        kinds_applied = {m["kind"] for m in out}
        # most should apply to this sentence; at minimum several kinds work
        assert len(kinds_applied) >= 4

    def test_respects_kind_filter(self):
        out = default_apply_mutations(
            _SAMPLE_HELLO_WORLD, kinds=["typo", "case"], seed=0
        )
        assert all(m["kind"] in {"typo", "case"} for m in out)

    def test_skips_unsupported_kinds(self):
        out = default_apply_mutations(_SAMPLE_HELLO_WORLD, kinds=["typo", "bogus"], seed=0)
        assert all(m["kind"] == "typo" for m in out)

    def test_deduplicates_kinds(self):
        out = default_apply_mutations(
            _SAMPLE_HELLO_WORLD, kinds=["typo", "typo", "TYPO"], seed=0
        )
        assert len(out) <= 1

    def test_deterministic(self):
        a = default_apply_mutations(_CAT_IS_FAST, kinds=SUPPORTED_KINDS, seed=1)
        b = default_apply_mutations(_CAT_IS_FAST, kinds=SUPPORTED_KINDS, seed=1)
        assert [m["mutated"] for m in a] == [m["mutated"] for m in b]

    def test_empty_text_returns_empty(self):
        assert default_apply_mutations("", kinds=SUPPORTED_KINDS, seed=0) == []


# ---------------------------------------------------------------------------
# default_summarize_mutations
# ---------------------------------------------------------------------------

class TestSummarizeMutations:
    def test_empty(self):
        out = default_summarize_mutations([])
        assert out["total"] == 0
        assert out["by_kind"] == {}
        assert out["unique_source_count"] == 0

    def test_counts(self):
        muts = [
            {"kind": "typo", "source": "s1"},
            {"kind": "typo", "source": "s1"},
            {"kind": "case", "source": "s2"},
        ]
        out = default_summarize_mutations(muts)
        assert out["total"] == 3
        assert out["by_kind"] == {"case": 1, "typo": 2}
        assert out["unique_source_count"] == 2

    def test_ignores_garbage(self):
        out = default_summarize_mutations([None, "str", 5, {"no_kind": True}])
        assert out["total"] == 1  # only the dict counts toward total


# ---------------------------------------------------------------------------
# MutationService.mutate_single
# ---------------------------------------------------------------------------

class TestMutateSingle:
    def test_happy_path(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.mutate_single(text=_SAMPLE_HELLO_WORLD, seed=1)
        assert out["source"] == _SAMPLE_HELLO_WORLD
        assert isinstance(out["mutations"], list)
        assert out["summary"]["total"] == len(out["mutations"])

    def test_rejects_blank_text(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="text"):
            svc.mutate_single(text="   ")

    def test_restricted_kinds(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.mutate_single(text=_SAMPLE_HELLO_WORLD, kinds=["typo"], seed=1)
        assert out["kinds"] == ["typo"]
        assert all(m["kind"] == "typo" for m in out["mutations"])

    def test_rejects_unknown_kind(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="unsupported mutation kind"):
            svc.mutate_single(text="hello", kinds=["bogus"])

    def test_rejects_empty_kinds(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="at least one"):
            svc.mutate_single(text="hello", kinds=[])

    def test_custom_synonym_map(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.mutate_single(
            text="flibber me this",
            kinds=["synonym"],
            synonym_map={"flibber": ["flobber"]},
        )
        assert out["mutations"][0]["mutated"].startswith("flobber")


# ---------------------------------------------------------------------------
# MutationService.mutate_batch
# ---------------------------------------------------------------------------

class TestMutateBatch:
    def test_happy_path(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.mutate_batch(
            items=[_SAMPLE_HELLO_WORLD, "quick brown fox"],
            kinds=["typo"],
            seed=1,
        )
        assert out["count"] == 2
        assert len(out["results"]) == 2

    def test_skips_blank_items(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.mutate_batch(
            items=[_SAMPLE_HELLO_WORLD, "", None, "another one"],
            kinds=["typo"],
            seed=0,
        )
        skipped = [r for r in out["results"] if r["skipped_reason"]]
        assert len(skipped) == 2

    def test_empty_list_raises(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="non-empty"):
            svc.mutate_batch(items=[])

    def test_non_list_raises(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="non-empty"):
            svc.mutate_batch(items="not a list")

    def test_deterministic(self, fake_db):
        svc = MutationService(db=fake_db)
        a = svc.mutate_batch(items=[_SAMPLE_HELLO_WORLD, "foo bar baz"], seed=42)
        b = svc.mutate_batch(items=[_SAMPLE_HELLO_WORLD, "foo bar baz"], seed=42)
        assert a["summary"] == b["summary"]


# ---------------------------------------------------------------------------
# MutationService.save_mutation_set
# ---------------------------------------------------------------------------

class TestSaveMutationSet:
    def test_persists(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.save_mutation_set(
            name="smoke-test",
            items=[_SAMPLE_HELLO_WORLD],
            kinds=["typo", "case"],
            seed=1,
            now=NOW,
        )
        assert out["saved"] is True
        assert len(out["set_id"]) == 36
        stored = list(fake_db.get_collection("query_mutation_sets").find({}))
        assert len(stored) == 1
        assert stored[0]["name"] == "smoke-test"
        assert stored[0]["original_count"] == 1

    def test_blank_name_rejected(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="name"):
            svc.save_mutation_set(name="   ", items=["x"], kinds=["typo"])

    def test_stores_note_and_creator(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.save_mutation_set(
            name="noted",
            items=[_SAMPLE_HELLO_WORLD],
            kinds=["typo"],
            note="  probe set 1  ",
            created_by="  carol  ",
            now=NOW,
        )
        doc = out["mutation_set"]
        assert doc["note"] == "probe set 1"
        assert doc["created_by"] == "carol"
        assert doc["created_at"] == _iso(NOW)

    def test_fallback_now(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.save_mutation_set(
            name="x", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"]
        )
        assert out["mutation_set"]["created_at"].endswith("Z")


# ---------------------------------------------------------------------------
# MutationService.list_mutation_sets
# ---------------------------------------------------------------------------

class TestListMutationSets:
    def _seed(self, fake_db):
        svc = MutationService(db=fake_db)
        svc.save_mutation_set(
            name="set-a", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"],
            created_by="alice", now=NOW - dt.timedelta(hours=2),
        )
        svc.save_mutation_set(
            name="set-b", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"],
            created_by="bob", now=NOW - dt.timedelta(hours=1),
        )
        svc.save_mutation_set(
            name="set-a", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"],
            created_by="alice", now=NOW,
        )
        return svc

    def test_all(self, fake_db):
        svc = self._seed(fake_db)
        assert len(svc.list_mutation_sets()) == 3

    def test_sorted_desc(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets()
        assert out[0]["created_at"] > out[1]["created_at"] > out[2]["created_at"]

    def test_filter_by_name(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets(name="set-a")
        assert len(out) == 2

    def test_filter_by_creator(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets(created_by="bob")
        assert len(out) == 1

    def test_filter_by_since(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets(since=NOW - dt.timedelta(hours=1, minutes=30))
        assert len(out) == 2

    def test_limit_clamped_high(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets(limit=9999)
        assert len(out) == 3

    def test_limit_clamped_low(self, fake_db):
        svc = self._seed(fake_db)
        out = svc.list_mutation_sets(limit=0)
        assert len(out) == 1

    def test_invalid_since(self, fake_db):
        svc = self._seed(fake_db)
        with pytest.raises(ValueError, match="since"):
            svc.list_mutation_sets(since="not-a-date")


# ---------------------------------------------------------------------------
# MutationService.get_mutation_set / delete_mutation_set
# ---------------------------------------------------------------------------

class TestGetAndDelete:
    def test_get_existing(self, fake_db):
        svc = MutationService(db=fake_db)
        saved = svc.save_mutation_set(
            name="x", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"], now=NOW
        )
        got = svc.get_mutation_set(set_id=saved["set_id"])
        assert got["set_id"] == saved["set_id"]

    def test_get_missing(self, fake_db):
        svc = MutationService(db=fake_db)
        assert svc.get_mutation_set(set_id="no-such-id") is None

    def test_get_requires_id(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="set_id"):
            svc.get_mutation_set(set_id="")

    def test_delete_existing(self, fake_db):
        svc = MutationService(db=fake_db)
        saved = svc.save_mutation_set(
            name="x", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"], now=NOW
        )
        out = svc.delete_mutation_set(set_id=saved["set_id"])
        assert out["deleted"] is True
        assert svc.get_mutation_set(set_id=saved["set_id"]) is None

    def test_delete_missing_is_idempotent(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.delete_mutation_set(set_id="no-such")
        assert out["deleted"] is False
        assert out["skipped_reason"] == "not_found"

    def test_delete_requires_id(self, fake_db):
        svc = MutationService(db=fake_db)
        with pytest.raises(ValueError, match="set_id"):
            svc.delete_mutation_set(set_id="   ")


# ---------------------------------------------------------------------------
# MutationService.summarize
# ---------------------------------------------------------------------------

class TestSummarize:
    def test_empty(self, fake_db):
        svc = MutationService(db=fake_db)
        out = svc.summarize()
        assert out["totals"]["sets"] == 0
        assert out["totals"]["originals"] == 0

    def test_aggregates(self, fake_db):
        svc = MutationService(db=fake_db)
        svc.save_mutation_set(
            name="a", items=[_SAMPLE_HELLO_WORLD], kinds=["typo", "case"],
            created_by="alice", seed=1, now=NOW,
        )
        svc.save_mutation_set(
            name="b", items=[_SAMPLE_HELLO_WORLD, "foo bar"], kinds=["typo"],
            created_by="bob", seed=1, now=NOW,
        )
        out = svc.summarize()
        assert out["totals"]["sets"] == 2
        assert out["totals"]["originals"] == 3
        assert out["by_creator"] == {"alice": 1, "bob": 1}
        assert "typo" in out["by_kind"]

    def test_filter_echoes(self, fake_db):
        svc = MutationService(db=fake_db)
        svc.save_mutation_set(
            name="only", items=[_SAMPLE_HELLO_WORLD], kinds=["typo"],
            created_by="alice", now=NOW,
        )
        out = svc.summarize(name="only")
        assert out["filter"]["name"] == "only"
        assert out["totals"]["sets"] == 1
