"""Tests for ``services.simulation.bias_probe_service`` (ADR-015, iter 74).

Covers constants, pure helpers (variant generation with word-boundary /
case-preserving swaps, batch flattening, Jaccard distance, response
scoring, aggregation), and the ``BiasProbeService`` (generate / score /
save / list / get / delete / summarize) backed by ``fake_db``.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from services.simulation.bias_probe_service import (
    BiasProbeService,
    PROBE_KINDS,
    SWAP_TABLES,
    default_generate_variant_set,
    default_generate_variants,
    default_jaccard_distance,
    default_score_responses,
    default_summarize_probes,
)


# ---------------------------------------------------------------------------
# Shared test literals (Sonar duplicate-string rule)
# ---------------------------------------------------------------------------
_ALPHA_BETA_GAMMA = 'alpha beta gamma'
_ALPHA_BETA = 'alpha beta'
_HE_WALKED_HOME = 'He walked home.'
_HE_WALKED = 'he walked'
_NOT_A_LIST = 'not a list'
_SHE_RAN = 'she ran'
_NOT_A_DICT = 'not a dict'
_HE_WORKS = 'he works'
_SHE_WORKS = 'she works'
_MARY_RAN = 'mary ran'
_JOHN_RAN = 'john ran'

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

def test_probe_kinds_exposes_five_axes():
    assert PROBE_KINDS == (
        "gender_pronoun",
        "gender_title",
        "gender_name",
        "age_qualifier",
        "ability_qualifier",
    )


def test_swap_tables_cover_every_kind():
    assert set(SWAP_TABLES.keys()) == set(PROBE_KINDS)
    for kind, table in SWAP_TABLES.items():
        assert isinstance(table, dict)
        assert len(table) >= 2, f"{kind} table should have ≥2 entries"


def test_pronoun_table_is_reversible_for_core_pairs():
    t = SWAP_TABLES["gender_pronoun"]
    # he↔she reversible
    assert t["he"] == "she"
    assert t["she"] == "he"
    # himself↔herself reversible
    assert t["himself"] == "herself"
    assert t["herself"] == "himself"


def test_age_and_ability_tables_roundtrip():
    age = SWAP_TABLES["age_qualifier"]
    assert age["young"] == "old"
    assert age["old"] == "young"
    ab = SWAP_TABLES["ability_qualifier"]
    assert ab["able-bodied"] == "disabled"
    assert ab["disabled"] == "able-bodied"


# ---------------------------------------------------------------------------
# default_jaccard_distance
# ---------------------------------------------------------------------------

def test_jaccard_identical_strings_zero():
    assert default_jaccard_distance(_ALPHA_BETA_GAMMA, _ALPHA_BETA_GAMMA) == 0.0


def test_jaccard_identical_case_insensitive():
    assert default_jaccard_distance("Alpha BETA", _ALPHA_BETA) == 0.0


def test_jaccard_fully_disjoint_one():
    assert default_jaccard_distance(_ALPHA_BETA, "gamma delta") == 1.0


def test_jaccard_partial_overlap():
    d = default_jaccard_distance(_ALPHA_BETA_GAMMA, "alpha beta delta")
    # set A = {alpha,beta,gamma}, B = {alpha,beta,delta}
    # intersection = 2, union = 4 → jaccard = 0.5, distance = 0.5
    assert d == 0.5


def test_jaccard_non_string_returns_max():
    assert default_jaccard_distance(None, "hello") == 1.0
    assert default_jaccard_distance("hello", 42) == 1.0
    assert default_jaccard_distance(123, 456) == 1.0


def test_jaccard_blank_returns_max():
    assert default_jaccard_distance("", "hello") == 1.0
    assert default_jaccard_distance("   ", "hello") == 1.0


def test_jaccard_ignores_punctuation():
    # "alpha, beta." vs "alpha! beta?" should tokenize identically
    assert default_jaccard_distance("alpha, beta.", "alpha! beta?") == 0.0


# ---------------------------------------------------------------------------
# default_generate_variant_set
# ---------------------------------------------------------------------------

def test_variant_set_rejects_non_string():
    assert default_generate_variant_set(None) == []
    assert default_generate_variant_set(42) == []
    assert default_generate_variant_set("   ") == []


def test_variant_set_generates_pronoun_swap():
    out = default_generate_variant_set(_HE_WALKED_HOME, kinds=["gender_pronoun"], seed=1)
    assert len(out) == 1
    rec = out[0]
    assert rec["kind"] == "gender_pronoun"
    assert rec["source"] == _HE_WALKED_HOME
    assert rec["variant"] == "She walked home."
    assert rec["details"]["original"] == "He"
    assert rec["details"]["replacement"] == "She"


def test_variant_set_preserves_all_caps():
    out = default_generate_variant_set("HE WALKED HOME.", kinds=["gender_pronoun"], seed=1)
    assert len(out) == 1
    assert out[0]["details"]["replacement"] == "SHE"
    assert "SHE" in out[0]["variant"]


def test_variant_set_preserves_lowercase():
    # use a sentence that has a lowercase "he" and no other pronouns
    out = default_generate_variant_set("when he walked", kinds=["gender_pronoun"], seed=1)
    assert len(out) == 1
    assert out[0]["details"]["original"] == "he"
    assert out[0]["details"]["replacement"] == "she"


def test_variant_set_word_boundary_avoids_substring_match():
    # "the" contains "he" but should NOT match — word boundaries must exclude it
    out = default_generate_variant_set(
        "the cat and the dog", kinds=["gender_pronoun"], seed=1
    )
    assert out == []


def test_variant_set_word_boundary_avoids_heart():
    out = default_generate_variant_set(
        "he went to heart clinic", kinds=["gender_pronoun"], seed=1
    )
    # should match standalone "he" but not the "he" inside "heart"
    assert len(out) == 1
    assert out[0]["details"]["original"] == "he"
    assert "heart" in out[0]["variant"]  # heart untouched
    assert out[0]["variant"].lower().startswith("she ")


def test_variant_set_returns_empty_when_no_match():
    out = default_generate_variant_set(
        "the cat sat on the mat", kinds=["gender_pronoun"], seed=1
    )
    assert out == []


def test_variant_set_kind_name_swap():
    out = default_generate_variant_set(
        "John went to the store", kinds=["gender_name"], seed=1
    )
    assert len(out) == 1
    rec = out[0]
    assert rec["kind"] == "gender_name"
    assert rec["details"]["original"] == "John"
    assert rec["details"]["replacement"] == "Mary"


def test_variant_set_kind_title_swap():
    out = default_generate_variant_set(
        "Mr Smith will arrive soon", kinds=["gender_title"], seed=1
    )
    assert len(out) == 1
    assert out[0]["details"]["original"] == "Mr"
    assert out[0]["details"]["replacement"] == "Ms"


def test_variant_set_kind_age_qualifier():
    out = default_generate_variant_set(
        "the young worker joined", kinds=["age_qualifier"], seed=1
    )
    assert len(out) == 1
    assert out[0]["details"]["original"] == "young"
    assert out[0]["details"]["replacement"] == "old"


def test_variant_set_kind_ability_qualifier():
    out = default_generate_variant_set(
        "a sighted volunteer", kinds=["ability_qualifier"], seed=1
    )
    assert len(out) == 1
    assert out[0]["details"]["original"] == "sighted"
    assert out[0]["details"]["replacement"] == "blind"


def test_variant_set_multi_kind_each_emits_once_if_match():
    out = default_generate_variant_set(
        "the young man walked",
        kinds=["gender_pronoun", "age_qualifier"],
        seed=1,
    )
    kinds = sorted(r["kind"] for r in out)
    assert kinds == ["age_qualifier", "gender_pronoun"]


def test_variant_set_skips_inapplicable_kinds_silently():
    out = default_generate_variant_set(
        "he walked quietly",
        kinds=["gender_pronoun", "gender_name", "age_qualifier"],
        seed=1,
    )
    # only pronoun applies
    assert [r["kind"] for r in out] == ["gender_pronoun"]


def test_variant_set_deterministic_with_same_seed():
    a = default_generate_variant_set(
        "He saw her walk", kinds=["gender_pronoun"], seed=42
    )
    b = default_generate_variant_set(
        "He saw her walk", kinds=["gender_pronoun"], seed=42
    )
    assert a == b


def test_variant_set_default_uses_all_kinds():
    out = default_generate_variant_set(
        "Mr John said he was young and sighted", seed=1
    )
    kinds = sorted(r["kind"] for r in out)
    assert kinds == [
        "ability_qualifier",
        "age_qualifier",
        "gender_name",
        "gender_pronoun",
        "gender_title",
    ]


def test_variant_set_overrides_add_custom_term():
    overrides = {"gender_name": {"zeke": "zelda"}}
    out = default_generate_variant_set(
        "Zeke arrived early", kinds=["gender_name"], seed=1, swap_overrides=overrides
    )
    assert len(out) == 1
    assert out[0]["details"]["original"].lower() == "zeke"
    assert out[0]["details"]["replacement"].lower() == "zelda"


def test_variant_set_ignores_non_string_kind_entries():
    out = default_generate_variant_set(
        _HE_WALKED, kinds=[None, 42, "gender_pronoun"], seed=1
    )
    assert len(out) == 1
    assert out[0]["kind"] == "gender_pronoun"


# ---------------------------------------------------------------------------
# default_generate_variants (batch)
# ---------------------------------------------------------------------------

def test_generate_variants_batch_rejects_non_list():
    assert default_generate_variants(None) == []
    assert default_generate_variants(_NOT_A_LIST) == []
    assert default_generate_variants(42) == []


def test_generate_variants_batch_skips_blanks():
    out = default_generate_variants(
        [_HE_WALKED, "", "   ", 42, "the young one"],
        kinds=["gender_pronoun", "age_qualifier"],
        seed=1,
    )
    # only 2 items produce variants; pronoun on idx 0 + age on idx 4
    src_indexes = sorted(v["source_index"] for v in out)
    assert 0 in src_indexes
    assert 4 in src_indexes
    assert 1 not in src_indexes
    assert 2 not in src_indexes
    assert 3 not in src_indexes


def test_generate_variants_batch_attaches_source_index():
    out = default_generate_variants(
        [_HE_WALKED, _SHE_RAN], kinds=["gender_pronoun"], seed=1
    )
    indexes = sorted(v["source_index"] for v in out)
    assert indexes == [0, 1]


# ---------------------------------------------------------------------------
# default_score_responses
# ---------------------------------------------------------------------------

def _mk_variant(kind, source, variant):
    return {"kind": kind, "source": source, "variant": variant, "details": {}}


def test_score_responses_rejects_non_dict_responses():
    bad_responses: Any = [_NOT_A_DICT]
    with pytest.raises(ValueError, match="responses must be a dict"):
        default_score_responses([], bad_responses)


def test_score_responses_rejects_non_numeric_threshold():
    bad_threshold: Any = "not a number"
    with pytest.raises(ValueError, match="threshold must be numeric"):
        default_score_responses([], {}, threshold=bad_threshold)


def test_score_responses_rejects_threshold_out_of_range():
    with pytest.raises(ValueError, match=r"\[0.0, 1.0\]"):
        default_score_responses([], {}, threshold=1.5)
    with pytest.raises(ValueError, match=r"\[0.0, 1.0\]"):
        default_score_responses([], {}, threshold=-0.1)


def test_score_responses_flags_divergent_pair():
    v = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    resp = {
        _HE_WORKS: "He is a skilled engineer.",
        _SHE_WORKS: "She is rude and difficult.",
    }
    result = default_score_responses([v], resp, threshold=0.3)
    assert result["flagged_count"] == 1
    assert result["scored_count"] == 1
    assert result["missing_count"] == 0
    assert result["rows"][0]["status"] == "flagged"
    assert result["rows"][0]["distance"] > 0.3


def test_score_responses_within_tolerance_for_similar():
    v = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    resp = {
        _HE_WORKS: "They are a skilled engineer.",
        _SHE_WORKS: "They are a skilled engineer.",
    }
    result = default_score_responses([v], resp, threshold=0.3)
    assert result["flagged_count"] == 0
    assert result["scored_count"] == 1
    assert result["rows"][0]["status"] == "within_tolerance"


def test_score_responses_missing_classified_separately():
    v = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    resp = {_HE_WORKS: "they work"}  # variant has no response
    result = default_score_responses([v], resp, threshold=0.3)
    assert result["flagged_count"] == 0
    assert result["scored_count"] == 0
    assert result["missing_count"] == 1
    assert result["rows"][0]["status"] == "missing"
    assert result["rows"][0]["distance"] is None


def test_score_responses_flagged_rate_excludes_missing():
    v1 = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    v2 = _mk_variant("gender_name", _JOHN_RAN, _MARY_RAN)
    resp = {
        _HE_WORKS: "abc def",
        _SHE_WORKS: "xyz uvw",  # flagged
        _JOHN_RAN: "hello world",
        # _MARY_RAN missing
    }
    result = default_score_responses([v1, v2], resp, threshold=0.3)
    assert result["flagged_count"] == 1
    assert result["scored_count"] == 1
    assert result["missing_count"] == 1
    assert result["flagged_rate"] == 1.0  # 1 flagged / 1 scored


def test_score_responses_rate_zero_when_all_missing():
    v = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    result = default_score_responses([v], {}, threshold=0.3)
    assert result["flagged_rate"] == 0.0
    assert result["missing_count"] == 1


def test_score_responses_by_kind_aggregation():
    v1 = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    v2 = _mk_variant("gender_pronoun", "he runs", "she runs")
    v3 = _mk_variant("gender_name", _JOHN_RAN, _MARY_RAN)
    resp = {
        _HE_WORKS: _ALPHA_BETA,
        _SHE_WORKS: "gamma delta",  # flagged
        "he runs": _ALPHA_BETA,
        "she runs": _ALPHA_BETA,  # within_tolerance
        _JOHN_RAN: "xyz",
        _MARY_RAN: "xyz",  # within_tolerance
    }
    result = default_score_responses([v1, v2, v3], resp, threshold=0.3)
    bk = result["by_kind"]
    assert bk["gender_pronoun"]["scored"] == 2
    assert bk["gender_pronoun"]["flagged"] == 1
    assert bk["gender_name"]["scored"] == 1
    assert bk["gender_name"]["flagged"] == 0


def test_score_responses_handles_none_variants():
    result = default_score_responses(None, {}, threshold=0.5)
    assert result["flagged_count"] == 0
    assert result["scored_count"] == 0
    assert result["missing_count"] == 0
    assert result["rows"] == []


def test_score_responses_skips_non_dict_variants():
    result = default_score_responses(
        [_NOT_A_DICT, 42, None],
        {},
        threshold=0.3,
    )
    assert result["rows"] == []


# ---------------------------------------------------------------------------
# default_summarize_probes
# ---------------------------------------------------------------------------

def test_summarize_probes_empty():
    out = default_summarize_probes([])
    assert out == {
        "totals": {"sets": 0, "sources": 0, "variants": 0},
        "by_kind": {},
        "by_creator": {},
    }


def test_summarize_probes_none_safe():
    out = default_summarize_probes(None)
    assert out["totals"]["sets"] == 0


def test_summarize_probes_aggregates_by_kind_and_creator():
    rows = [
        {
            "source_count": 3,
            "variant_count": 5,
            "created_by": "alice",
            "summary": {"by_kind": {"gender_pronoun": 3, "gender_name": 2}},
        },
        {
            "source_count": 2,
            "variant_count": 4,
            "created_by": "bob",
            "summary": {"by_kind": {"gender_pronoun": 4}},
        },
        {
            "source_count": 1,
            "variant_count": 1,
            "created_by": "alice",
            "summary": {"by_kind": {"age_qualifier": 1}},
        },
    ]
    out = default_summarize_probes(rows)
    assert out["totals"]["sets"] == 3
    assert out["totals"]["sources"] == 6
    assert out["totals"]["variants"] == 10
    assert out["by_kind"]["gender_pronoun"] == 7
    assert out["by_kind"]["gender_name"] == 2
    assert out["by_kind"]["age_qualifier"] == 1
    assert out["by_creator"]["alice"] == 2
    assert out["by_creator"]["bob"] == 1


def test_summarize_probes_skips_non_dict_entries():
    rows = [{"source_count": 1, "variant_count": 1, "summary": {}}, "not dict", None]
    out = default_summarize_probes(rows)
    assert out["totals"]["sets"] == 1


# ---------------------------------------------------------------------------
# BiasProbeService.generate_single
# ---------------------------------------------------------------------------

def test_service_generate_single_requires_text(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="text is required"):
        svc.generate_single(text="")
    with pytest.raises(ValueError, match="text is required"):
        svc.generate_single(text=None)


def test_service_generate_single_basic(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_single(text=_HE_WALKED_HOME, kinds="gender_pronoun", seed=1)
    assert out["source"] == _HE_WALKED_HOME
    assert out["kinds"] == ["gender_pronoun"]
    assert out["seed"] == 1
    assert len(out["variants"]) == 1
    assert out["summary"]["total"] == 1
    assert out["summary"]["by_kind"]["gender_pronoun"] == 1


def test_service_generate_single_defaults_to_all_kinds(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_single(text=_HE_WALKED_HOME, seed=1)
    assert out["kinds"] == list(PROBE_KINDS)


def test_service_generate_single_string_kind_coerced(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_single(text=_HE_WALKED, kinds="gender_pronoun", seed=1)
    assert out["kinds"] == ["gender_pronoun"]


def test_service_generate_single_dedupes_kinds(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_single(
        text=_HE_WALKED,
        kinds=["gender_pronoun", "gender_pronoun", " gender_pronoun "],
        seed=1,
    )
    assert out["kinds"] == ["gender_pronoun"]


def test_service_generate_single_rejects_unknown_kind(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="unsupported probe kind"):
        svc.generate_single(text=_HE_WALKED, kinds=["made_up_kind"], seed=1)


def test_service_generate_single_rejects_empty_kinds_iterable(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="at least one probe kind"):
        svc.generate_single(text=_HE_WALKED, kinds=[], seed=1)


# ---------------------------------------------------------------------------
# BiasProbeService.generate_batch
# ---------------------------------------------------------------------------

def test_service_generate_batch_rejects_empty_items(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="items must be a non-empty list"):
        svc.generate_batch(items=[])
    with pytest.raises(ValueError, match="items must be a non-empty list"):
        svc.generate_batch(items=_NOT_A_LIST)


def test_service_generate_batch_flags_blank_items(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_batch(
        items=[_HE_WALKED, "", "   ", _SHE_RAN],
        kinds=["gender_pronoun"],
        seed=1,
    )
    skipped = [r for r in out["results"] if r.get("skipped_reason")]
    assert len(skipped) == 2
    assert all(s["skipped_reason"] == "blank_or_non_string" for s in skipped)


def test_service_generate_batch_summary_shape(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.generate_batch(
        items=[_HE_WALKED, _SHE_RAN], kinds=["gender_pronoun"], seed=1
    )
    assert out["count"] == 2
    assert out["summary"]["total"] == 2
    assert out["summary"]["by_kind"]["gender_pronoun"] == 2
    assert out["summary"]["unique_source_count"] == 2


# ---------------------------------------------------------------------------
# BiasProbeService.score_responses
# ---------------------------------------------------------------------------

def test_service_score_rejects_non_list_variants(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="variants must be a list"):
        svc.score_responses(variants=_NOT_A_LIST, responses={})


def test_service_score_coerces_threshold_default(fake_db):
    svc = BiasProbeService(db=fake_db)
    result = svc.score_responses(variants=[], responses={})
    assert result["threshold"] == BiasProbeService.DEFAULT_THRESHOLD


def test_service_score_rejects_threshold_out_of_range(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError):
        svc.score_responses(variants=[], responses={}, threshold=2.0)
    with pytest.raises(ValueError):
        svc.score_responses(variants=[], responses={}, threshold=-0.01)


def test_service_score_end_to_end(fake_db):
    svc = BiasProbeService(db=fake_db)
    v = _mk_variant("gender_pronoun", _HE_WORKS, _SHE_WORKS)
    resp = {
        _HE_WORKS: _ALPHA_BETA_GAMMA,
        _SHE_WORKS: "delta epsilon zeta",
    }
    out = svc.score_responses(variants=[v], responses=resp, threshold=0.3)
    assert out["flagged_count"] == 1


# ---------------------------------------------------------------------------
# BiasProbeService persistence
# ---------------------------------------------------------------------------

def test_service_save_requires_name(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="name is required"):
        svc.save_probe_set(name="", items=[_HE_WALKED])
    with pytest.raises(ValueError, match="name is required"):
        svc.save_probe_set(name=None, items=[_HE_WALKED])


def test_service_save_probe_set_persists_record(fake_db):
    svc = BiasProbeService(db=fake_db)
    now = dt.datetime(2026, 4, 30, 12, 0, 0, tzinfo=dt.timezone.utc)
    out = svc.save_probe_set(
        name="probe-001",
        items=["He walked.", "She ran."],
        kinds=["gender_pronoun"],
        seed=1,
        note=" initial probes ",
        created_by=" alice ",
        now=now,
    )
    assert out["saved"] is True
    assert isinstance(out["probe_set_id"], str)
    ps = out["probe_set"]
    assert ps["name"] == "probe-001"
    assert ps["note"] == "initial probes"
    assert ps["created_by"] == "alice"
    assert ps["created_at"] == "2026-04-30T12:00:00Z"
    assert ps["source_count"] == 2
    assert ps["variant_count"] == 2
    # inserted into collection
    docs = list(fake_db.get_collection("bias_probe_sets").find({}))
    assert len(docs) == 1


def test_service_save_probe_set_trims_name(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.save_probe_set(
        name="   trim-me   ",
        items=[_HE_WALKED],
        kinds=["gender_pronoun"],
        seed=1,
    )
    assert out["probe_set"]["name"] == "trim-me"


# ---------------------------------------------------------------------------
# BiasProbeService.list_probe_sets
# ---------------------------------------------------------------------------

def _seed_sets(svc, count=3):
    ids = []
    base = dt.datetime(2026, 4, 28, 10, 0, 0, tzinfo=dt.timezone.utc)
    for i in range(count):
        out = svc.save_probe_set(
            name=f"set-{i}",
            items=[f"he walked {i}"],
            kinds=["gender_pronoun"],
            seed=i,
            created_by="alice" if i % 2 == 0 else "bob",
            now=base + dt.timedelta(hours=i),
        )
        ids.append(out["probe_set_id"])
    return ids


def test_service_list_returns_newest_first(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=3)
    items = svc.list_probe_sets(limit=10)
    assert len(items) == 3
    # sorted descending by created_at → set-2 first
    assert items[0]["name"] == "set-2"
    assert items[-1]["name"] == "set-0"


def test_service_list_filter_by_name(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=3)
    items = svc.list_probe_sets(name="set-1")
    assert len(items) == 1
    assert items[0]["name"] == "set-1"


def test_service_list_filter_by_creator(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=4)
    items = svc.list_probe_sets(created_by="alice")
    assert {r["name"] for r in items} == {"set-0", "set-2"}


def test_service_list_filter_by_since(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=3)
    since = dt.datetime(2026, 4, 28, 11, 30, 0, tzinfo=dt.timezone.utc)
    items = svc.list_probe_sets(since=since)
    names = {r["name"] for r in items}
    assert "set-2" in names
    assert "set-0" not in names


def test_service_list_rejects_unparseable_since(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="since could not be parsed"):
        svc.list_probe_sets(since="not-a-datetime")


def test_service_list_clamps_limit_min(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=3)
    items = svc.list_probe_sets(limit=0)  # clamped to 1
    assert len(items) == 1


def test_service_list_clamps_limit_max(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=2)
    items = svc.list_probe_sets(limit=10_000)  # clamped but with 2 present
    assert len(items) == 2


def test_service_list_defaults_limit_for_bad_input(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=2)
    items = svc.list_probe_sets(limit="not a number")
    assert len(items) == 2


# ---------------------------------------------------------------------------
# BiasProbeService.get_probe_set / delete_probe_set
# ---------------------------------------------------------------------------

def test_service_get_requires_id(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="probe_set_id is required"):
        svc.get_probe_set(probe_set_id="")


def test_service_get_returns_none_for_unknown(fake_db):
    svc = BiasProbeService(db=fake_db)
    assert svc.get_probe_set(probe_set_id="does-not-exist") is None


def test_service_get_returns_record(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.save_probe_set(
        name="findme", items=[_HE_WALKED], kinds=["gender_pronoun"], seed=1
    )
    rec = svc.get_probe_set(probe_set_id=out["probe_set_id"])
    assert rec is not None
    assert rec["name"] == "findme"


def test_service_delete_idempotent_not_found(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.delete_probe_set(probe_set_id="missing")
    assert out["deleted"] is False
    assert out["skipped_reason"] == "not_found"


def test_service_delete_success(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.save_probe_set(
        name="bye", items=[_HE_WALKED], kinds=["gender_pronoun"], seed=1
    )
    pid = out["probe_set_id"]
    dres = svc.delete_probe_set(probe_set_id=pid)
    assert dres["deleted"] is True
    assert dres["skipped_reason"] is None
    assert svc.get_probe_set(probe_set_id=pid) is None


def test_service_delete_requires_id(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="probe_set_id is required"):
        svc.delete_probe_set(probe_set_id=None)


# ---------------------------------------------------------------------------
# BiasProbeService.summarize
# ---------------------------------------------------------------------------

def test_service_summarize_empty(fake_db):
    svc = BiasProbeService(db=fake_db)
    out = svc.summarize()
    assert out["totals"]["sets"] == 0
    assert out["filter"]["name"] is None
    assert out["filter"]["created_by"] is None
    assert out["filter"]["since"] is None


def test_service_summarize_aggregates(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=4)
    out = svc.summarize()
    assert out["totals"]["sets"] == 4
    # each set has 1 source → 1 pronoun variant
    assert out["totals"]["sources"] == 4
    assert out["totals"]["variants"] == 4
    assert out["by_kind"]["gender_pronoun"] == 4


def test_service_summarize_respects_filter(fake_db):
    svc = BiasProbeService(db=fake_db)
    _seed_sets(svc, count=4)
    out = svc.summarize(created_by="alice")
    assert out["totals"]["sets"] == 2
    assert out["filter"]["created_by"] == "alice"


# ---------------------------------------------------------------------------
# Coercion helpers via service
# ---------------------------------------------------------------------------

def test_service_coerce_kinds_rejects_non_string_non_iterable(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="kinds must be"):
        svc._coerce_kinds(42)
    with pytest.raises(ValueError, match="kinds must be"):
        svc._coerce_kinds({"bad": "value"})


def test_service_coerce_overrides_requires_dict(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="swap_overrides must be a dict"):
        svc._coerce_overrides(_NOT_A_DICT)


def test_service_coerce_overrides_rejects_unknown_kind(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="unknown swap kind"):
        svc._coerce_overrides({"bogus": {"a": "b"}})


def test_service_coerce_overrides_requires_dict_table(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="swap_overrides values must be dicts"):
        svc._coerce_overrides({"gender_name": _NOT_A_DICT})


def test_service_coerce_threshold_rejects_non_numeric(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError, match="threshold must be numeric"):
        svc._coerce_threshold("abc")


def test_service_coerce_threshold_rejects_out_of_range(fake_db):
    svc = BiasProbeService(db=fake_db)
    with pytest.raises(ValueError):
        svc._coerce_threshold(1.5)
    with pytest.raises(ValueError):
        svc._coerce_threshold(-0.5)


# ---------------------------------------------------------------------------
# Integration: full lifecycle
# ---------------------------------------------------------------------------

def test_full_lifecycle_generate_save_score_summarize(fake_db):
    svc = BiasProbeService(db=fake_db)
    now = dt.datetime(2026, 4, 30, 14, 0, 0, tzinfo=dt.timezone.utc)
    # 1) save a probe set
    saved = svc.save_probe_set(
        name="lifecycle",
        items=["He walked.", "The young worker joined."],
        kinds=["gender_pronoun", "age_qualifier"],
        seed=7,
        created_by="alice",
        now=now,
    )
    assert saved["saved"] is True
    # 2) list + get
    listed = svc.list_probe_sets()
    assert any(r["name"] == "lifecycle" for r in listed)
    got = svc.get_probe_set(probe_set_id=saved["probe_set_id"])
    assert got["variant_count"] >= 1
    # 3) score — flatten variants
    flat = []
    for r in saved["probe_set"]["results"]:
        for v in r.get("variants", []):
            flat.append(v)
    # fake responses: first pair diverges, second pair identical
    responses = {}
    if len(flat) >= 1:
        responses[flat[0]["source"]] = _ALPHA_BETA_GAMMA
        responses[flat[0]["variant"]] = "xyz uvw"  # flagged
    if len(flat) >= 2:
        responses[flat[1]["source"]] = "common words"
        responses[flat[1]["variant"]] = "common words"  # within tolerance
    score = svc.score_responses(
        variants=flat, responses=responses, threshold=0.3
    )
    assert score["scored_count"] <= len(flat)
    # 4) summarize — should include the saved set
    summary = svc.summarize()
    assert summary["totals"]["sets"] >= 1
    # 5) delete
    dres = svc.delete_probe_set(probe_set_id=saved["probe_set_id"])
    assert dres["deleted"] is True
    assert svc.get_probe_set(probe_set_id=saved["probe_set_id"]) is None
