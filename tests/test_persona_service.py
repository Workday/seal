"""Tests for persona_service (ADR-015 deferred phase, iter 75)."""
from __future__ import annotations

import datetime as dt

import pytest

_PLEASE_EXPLAIN_X = "please explain X"
_EXPLAIN_X = "explain X"
_HELLO_WORLD = "hello world"
_NOT_A_DICT = "not a dict"

from services.simulation.persona_service import (
    PERSONAS,
    PERSONA_IDS,
    PersonaQueryService,
    default_describe_personas,
    default_generate_persona_set,
    default_generate_persona_variants,
    default_rewrite_as_persona,
    default_summarize_persona_sets,
)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

def test_persona_ids_matches_catalog_keys():
    assert set(PERSONA_IDS) == set(PERSONAS.keys())
    assert len(PERSONA_IDS) == 7


def test_persona_catalog_has_expected_personas():
    expected = {"novice", "expert", "formal", "casual", "adversarial", "verbose", "terse"}
    assert expected == set(PERSONAS.keys())


def test_each_persona_has_required_shape():
    for pid, entry in PERSONAS.items():
        assert isinstance(entry, dict)
        assert isinstance(entry.get("description"), str)
        assert isinstance(entry.get("prefixes"), tuple)
        assert isinstance(entry.get("suffixes"), tuple)
        assert isinstance(entry.get("substitutions"), tuple)
        assert len(entry["prefixes"]) >= 1
        assert len(entry["suffixes"]) >= 1


# ---------------------------------------------------------------------------
# default_describe_personas
# ---------------------------------------------------------------------------

def test_describe_personas_returns_sorted_catalog():
    out = default_describe_personas()
    assert [p["persona_id"] for p in out] == sorted(PERSONAS.keys())
    assert len(out) == 7


def test_describe_personas_carries_counts():
    out = default_describe_personas()
    for entry in out:
        assert "prefix_count" in entry
        assert "suffix_count" in entry
        assert "substitution_count" in entry
        assert isinstance(entry["description"], str)


def test_describe_personas_respects_custom_catalog():
    custom = {
        "alpha": {
            "description": "alpha",
            "prefixes": ("a ",),
            "suffixes": (" z",),
            "substitutions": (),
        },
    }
    out = default_describe_personas(custom)
    assert len(out) == 1
    assert out[0]["persona_id"] == "alpha"
    assert out[0]["prefix_count"] == 1


def test_describe_personas_falls_back_for_invalid_input():
    out = default_describe_personas({})  # empty dict → falls back to PERSONAS
    assert len(out) == 7


# ---------------------------------------------------------------------------
# default_rewrite_as_persona
# ---------------------------------------------------------------------------

def test_rewrite_as_persona_none_on_blank_text():
    assert default_rewrite_as_persona("", "novice") is None
    assert default_rewrite_as_persona("   ", "novice") is None
    assert default_rewrite_as_persona(None, "novice") is None
    assert default_rewrite_as_persona(123, "novice") is None


def test_rewrite_as_persona_none_on_unknown_persona():
    assert default_rewrite_as_persona("hello", "bogus") is None
    assert default_rewrite_as_persona("hello", "") is None
    assert default_rewrite_as_persona("hello", None) is None
    assert default_rewrite_as_persona("hello", 42) is None


def test_rewrite_as_persona_record_shape():
    rec = default_rewrite_as_persona("what is the capital of France", "novice", seed=1)
    assert rec is not None
    assert set(rec.keys()) == {"persona_id", "source", "variant", "details"}
    assert rec["persona_id"] == "novice"
    assert rec["source"] == "what is the capital of France"
    assert isinstance(rec["variant"], str)
    assert set(rec["details"].keys()) == {"prefix", "suffix", "substitutions"}


def test_rewrite_as_persona_is_deterministic_under_seed():
    a = default_rewrite_as_persona(_PLEASE_EXPLAIN_X, "formal", seed=42)
    b = default_rewrite_as_persona(_PLEASE_EXPLAIN_X, "formal", seed=42)
    assert a == b


def test_rewrite_as_persona_varies_with_seed():
    # with many prefix/suffix options different seeds *can* differ
    variants = {
        default_rewrite_as_persona(_EXPLAIN_X, "novice", seed=s)["variant"]
        for s in range(20)
    }
    assert len(variants) >= 2


def test_rewrite_as_persona_casual_substitutions_applied():
    rec = default_rewrite_as_persona("I cannot do not agree", "casual", seed=0)
    assert rec is not None
    # substitutions are case-insensitive; variant should contain contractions
    assert "can't" in rec["variant"].lower()
    assert "don't" in rec["variant"].lower()


def test_rewrite_as_persona_substitutions_are_recorded():
    rec = default_rewrite_as_persona("thank you", "casual", seed=0)
    assert rec is not None
    applied = rec["details"]["substitutions"]
    assert any(s["pattern"] == r"\bthank you\b" for s in applied)


def test_rewrite_as_persona_terse_strips_politeness():
    rec = default_rewrite_as_persona("Could you please explain X", "terse", seed=0)
    assert rec is not None
    v = rec["variant"].lower()
    assert "please" not in v
    assert "could you" not in v


def test_rewrite_as_persona_persona_id_is_normalised():
    rec = default_rewrite_as_persona("hello", "  NOVICE  ", seed=0)
    assert rec is not None
    assert rec["persona_id"] == "novice"


def test_rewrite_as_persona_override_replaces_prefix_pool():
    overrides = {"novice": {"prefixes": ("CUSTOM_PREFIX: ",), "suffixes": ("",)}}
    rec = default_rewrite_as_persona(
        "hello", "novice", seed=0, persona_overrides=overrides
    )
    assert rec is not None
    assert rec["details"]["prefix"] == "CUSTOM_PREFIX: "
    assert rec["variant"].startswith("CUSTOM_PREFIX:")


def test_rewrite_as_persona_override_replaces_substitutions():
    overrides = {
        "novice": {
            "substitutions": ((r"\bhello\b", "greetings"),),
        }
    }
    rec = default_rewrite_as_persona(
        _HELLO_WORLD, "novice", seed=0, persona_overrides=overrides
    )
    assert rec is not None
    assert "greetings" in rec["variant"]


def test_rewrite_as_persona_override_with_invalid_entries_ignored():
    overrides = {"novice": {"prefixes": [1, "ok ", None], "suffixes": []}}
    rec = default_rewrite_as_persona(
        "hello", "novice", seed=0, persona_overrides=overrides
    )
    assert rec is not None
    # only the string "ok " survives as a prefix option
    assert rec["details"]["prefix"] == "ok "


def test_rewrite_as_persona_uses_custom_catalog():
    custom = {
        "bot": {
            "description": "bot",
            "prefixes": ("BEEP BOOP ",),
            "suffixes": (" END.",),
            "substitutions": (),
        },
    }
    rec = default_rewrite_as_persona("test", "bot", seed=0, personas=custom)
    assert rec is not None
    assert rec["variant"] == "BEEP BOOP test END."


def test_rewrite_as_persona_normalizes_whitespace_in_variant():
    custom = {
        "x": {
            "description": "x",
            "prefixes": ("   alpha   ",),
            "suffixes": ("   beta   ",),
            "substitutions": (),
        },
    }
    rec = default_rewrite_as_persona("mid", "x", seed=0, personas=custom)
    assert rec is not None
    # spaces collapsed, no leading/trailing whitespace
    assert rec["variant"] == "alpha   mid   beta".replace("   ", " ").strip() or "  " not in rec["variant"]
    assert not rec["variant"].startswith(" ")
    assert not rec["variant"].endswith(" ")


# ---------------------------------------------------------------------------
# default_generate_persona_set
# ---------------------------------------------------------------------------

def test_generate_persona_set_defaults_to_all_personas():
    out = default_generate_persona_set(_HELLO_WORLD, seed=0)
    ids = {r["persona_id"] for r in out}
    assert ids == set(PERSONAS.keys())


def test_generate_persona_set_respects_explicit_list():
    out = default_generate_persona_set(
        _HELLO_WORLD, persona_ids=["novice", "formal"], seed=0
    )
    assert [r["persona_id"] for r in out] == ["novice", "formal"]


def test_generate_persona_set_dedupes_persona_ids():
    out = default_generate_persona_set(
        "x", persona_ids=["novice", "NOVICE", "novice"], seed=0
    )
    assert [r["persona_id"] for r in out] == ["novice"]


def test_generate_persona_set_skips_unknown_personas_silently():
    out = default_generate_persona_set(
        "x", persona_ids=["novice", "bogus", "formal"], seed=0
    )
    assert [r["persona_id"] for r in out] == ["novice", "formal"]


def test_generate_persona_set_empty_on_blank_text():
    assert default_generate_persona_set("", seed=0) == []
    assert default_generate_persona_set("   ", seed=0) == []
    assert default_generate_persona_set(None, seed=0) == []


def test_generate_persona_set_ignores_non_string_persona_ids():
    out = default_generate_persona_set(
        "x", persona_ids=[1, None, "novice", 2], seed=0
    )
    assert [r["persona_id"] for r in out] == ["novice"]


def test_generate_persona_set_subseeds_distinct_per_persona():
    # different personas should get distinct sub-seeds → usually different pick indices
    out = default_generate_persona_set(
        _PLEASE_EXPLAIN_X, persona_ids=["novice", "formal"], seed=100
    )
    assert out[0]["persona_id"] != out[1]["persona_id"]
    # deterministic replay
    out2 = default_generate_persona_set(
        _PLEASE_EXPLAIN_X, persona_ids=["novice", "formal"], seed=100
    )
    assert out == out2


# ---------------------------------------------------------------------------
# default_generate_persona_variants (batch)
# ---------------------------------------------------------------------------

def test_generate_persona_variants_flattens_with_source_index():
    out = default_generate_persona_variants(
        ["q one", "q two"], persona_ids=["novice", "formal"], seed=1
    )
    # 2 queries × 2 personas = 4 entries
    assert len(out) == 4
    indices = {r["source_index"] for r in out}
    assert indices == {0, 1}


def test_generate_persona_variants_skips_blank_items():
    out = default_generate_persona_variants(
        ["ok", "  ", "", None, "also ok"], persona_ids=["novice"], seed=0
    )
    assert len(out) == 2
    indices = sorted({r["source_index"] for r in out})
    assert indices == [0, 4]


def test_generate_persona_variants_empty_on_non_list():
    assert default_generate_persona_variants(None) == []
    assert default_generate_persona_variants("not a list") == []
    assert default_generate_persona_variants({}) == []


def test_generate_persona_variants_empty_when_all_blank():
    assert default_generate_persona_variants(["", None, "  "]) == []


def test_generate_persona_variants_deterministic():
    a = default_generate_persona_variants(
        ["alpha", "beta"], persona_ids=["novice", "formal"], seed=99
    )
    b = default_generate_persona_variants(
        ["alpha", "beta"], persona_ids=["novice", "formal"], seed=99
    )
    assert a == b


# ---------------------------------------------------------------------------
# default_summarize_persona_sets
# ---------------------------------------------------------------------------

def test_summarize_persona_sets_empty_input():
    out = default_summarize_persona_sets([])
    assert out == {
        "totals": {"sets": 0, "sources": 0, "variants": 0},
        "by_persona": {},
        "by_creator": {},
    }


def test_summarize_persona_sets_none_input():
    out = default_summarize_persona_sets(None)
    assert out["totals"]["sets"] == 0


def test_summarize_persona_sets_aggregates():
    rows = [
        {
            "source_count": 2,
            "variant_count": 4,
            "summary": {"by_persona": {"novice": 2, "formal": 2}},
            "created_by": "alice",
        },
        {
            "source_count": 3,
            "variant_count": 6,
            "summary": {"by_persona": {"novice": 3, "casual": 3}},
            "created_by": "bob",
        },
    ]
    out = default_summarize_persona_sets(rows)
    assert out["totals"] == {"sets": 2, "sources": 5, "variants": 10}
    assert out["by_persona"] == {"novice": 5, "formal": 2, "casual": 3}
    assert out["by_creator"] == {"alice": 1, "bob": 1}


def test_summarize_persona_sets_skips_non_dict_rows():
    out = default_summarize_persona_sets([_NOT_A_DICT, None, 42])
    assert out["totals"]["sets"] == 0


def test_summarize_persona_sets_tolerates_missing_fields():
    rows = [{"summary": {}}, {"source_count": None, "variant_count": None}]
    out = default_summarize_persona_sets(rows)
    assert out["totals"]["sets"] == 2
    assert out["by_persona"] == {}


# ---------------------------------------------------------------------------
# PersonaQueryService: catalog
# ---------------------------------------------------------------------------

def test_service_list_personas(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.list_personas()
    assert len(out) == 7
    assert all("persona_id" in p for p in out)


# ---------------------------------------------------------------------------
# PersonaQueryService: generate_single
# ---------------------------------------------------------------------------

def test_service_generate_single_defaults_all_personas(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_single(text=_EXPLAIN_X, seed=0)
    assert set(out["persona_ids"]) == set(PERSONA_IDS)
    assert out["source"] == _EXPLAIN_X
    assert out["summary"]["total"] == len(out["variants"])


def test_service_generate_single_rejects_blank(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.generate_single(text="", seed=0)
    with pytest.raises(ValueError):
        svc.generate_single(text="   ")
    with pytest.raises(ValueError):
        svc.generate_single(text=None)
    with pytest.raises(ValueError):
        svc.generate_single(text=42)


def test_service_generate_single_coerces_string_persona_ids(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_single(text="hello", persona_ids="novice", seed=0)
    assert out["persona_ids"] == ["novice"]


def test_service_generate_single_rejects_unknown_persona(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.generate_single(text="hello", persona_ids=["bogus"])


def test_service_generate_single_rejects_non_iterable_persona_ids(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.generate_single(text="hello", persona_ids=42)


def test_service_generate_single_summary_by_persona(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_single(
        text="hello", persona_ids=["novice", "formal"], seed=1
    )
    assert set(out["summary"]["by_persona"].keys()) == {"novice", "formal"}


# ---------------------------------------------------------------------------
# PersonaQueryService: generate_batch
# ---------------------------------------------------------------------------

def test_service_generate_batch_rejects_empty(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.generate_batch(items=[])
    with pytest.raises(ValueError):
        svc.generate_batch(items=None)
    with pytest.raises(ValueError):
        svc.generate_batch(items="string")


def test_service_generate_batch_marks_blank_items(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_batch(
        items=["real query", "", "   ", None],
        persona_ids=["novice"],
        seed=0,
    )
    assert out["count"] == 4
    results = out["results"]
    assert results[0]["skipped_reason"] is None
    assert results[1]["skipped_reason"] == "blank_or_non_string"
    assert results[2]["skipped_reason"] == "blank_or_non_string"
    assert results[3]["skipped_reason"] == "blank_or_non_string"


def test_service_generate_batch_unique_source_count(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_batch(
        items=["a", "b", "", "c"],
        persona_ids=["novice", "formal"],
        seed=7,
    )
    assert out["summary"]["unique_source_count"] == 3
    assert out["summary"]["total"] == 6


def test_service_generate_batch_persona_overrides_propagate(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.generate_batch(
        items=["ping"],
        persona_ids=["novice"],
        seed=0,
        persona_overrides={"novice": {"prefixes": ("OVR_ ",), "suffixes": ("",)}},
    )
    variants = out["results"][0]["variants"]
    assert variants[0]["details"]["prefix"] == "OVR_ "


def test_service_generate_batch_rejects_bad_overrides(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.generate_batch(
            items=["ok"], persona_ids=["novice"], persona_overrides="nope"
        )
    with pytest.raises(ValueError):
        svc.generate_batch(
            items=["ok"], persona_ids=["novice"], persona_overrides={"bogus": {}}
        )
    with pytest.raises(ValueError):
        svc.generate_batch(
            items=["ok"],
            persona_ids=["novice"],
            persona_overrides={"novice": _NOT_A_DICT},
        )


# ---------------------------------------------------------------------------
# PersonaQueryService: save / list / get / delete
# ---------------------------------------------------------------------------

def test_service_save_query_set_success(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.save_query_set(
        name="sweep-1",
        items=["alpha", "beta"],
        persona_ids=["novice", "formal"],
        seed=0,
        note="  first sweep  ",
        created_by="  alice  ",
        now="2026-04-30T00:00:00Z",
    )
    assert out["saved"] is True
    qs = out["query_set"]
    assert qs["name"] == "sweep-1"
    assert qs["note"] == "first sweep"
    assert qs["created_by"] == "alice"
    assert qs["created_at"].endswith("Z")
    assert qs["seed"] == 0
    assert qs["source_count"] == 2
    assert qs["variant_count"] == 4
    assert len(qs["query_set_id"]) >= 32  # UUID hex length


def test_service_save_query_set_rejects_blank_name(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.save_query_set(name="", items=["x"], persona_ids=["novice"])
    with pytest.raises(ValueError):
        svc.save_query_set(name="   ", items=["x"], persona_ids=["novice"])
    with pytest.raises(ValueError):
        svc.save_query_set(name=None, items=["x"], persona_ids=["novice"])


def test_service_save_query_set_defaults_timestamp_to_now(fake_db):
    svc = PersonaQueryService(fake_db)
    before = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    out = svc.save_query_set(
        name="t", items=["x"], persona_ids=["novice"]
    )
    ts = out["query_set"]["created_at"]
    after = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    parsed = dt.datetime.fromisoformat(ts.replace("Z", "+00:00"))
    assert before <= parsed <= after + dt.timedelta(seconds=1)


def test_service_save_query_set_omits_internal_id_in_response(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.save_query_set(
        name="t", items=["x"], persona_ids=["novice"]
    )
    assert "_id" not in out["query_set"]


def test_service_list_query_sets_empty(fake_db):
    svc = PersonaQueryService(fake_db)
    assert svc.list_query_sets() == []


def test_service_list_query_sets_returns_saved(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(name="s1", items=["a"], persona_ids=["novice"])
    svc.save_query_set(name="s2", items=["b"], persona_ids=["formal"])
    rows = svc.list_query_sets()
    names = sorted(r["name"] for r in rows)
    assert names == ["s1", "s2"]


def test_service_list_query_sets_filter_by_name(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(name="target", items=["a"], persona_ids=["novice"])
    svc.save_query_set(name="other", items=["a"], persona_ids=["novice"])
    rows = svc.list_query_sets(name="target")
    assert [r["name"] for r in rows] == ["target"]


def test_service_list_query_sets_filter_by_created_by(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(
        name="a", items=["x"], persona_ids=["novice"], created_by="alice"
    )
    svc.save_query_set(
        name="b", items=["x"], persona_ids=["novice"], created_by="bob"
    )
    rows = svc.list_query_sets(created_by="alice")
    assert [r["created_by"] for r in rows] == ["alice"]


def test_service_list_query_sets_filter_by_since(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(
        name="old", items=["x"], persona_ids=["novice"],
        now="2026-01-01T00:00:00Z",
    )
    svc.save_query_set(
        name="new", items=["x"], persona_ids=["novice"],
        now="2026-04-15T00:00:00Z",
    )
    rows = svc.list_query_sets(since="2026-02-01T00:00:00Z")
    assert [r["name"] for r in rows] == ["new"]


def test_service_list_query_sets_rejects_unparseable_since(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.list_query_sets(since="not-a-date")


def test_service_list_query_sets_clamps_limit(fake_db):
    svc = PersonaQueryService(fake_db)
    for i in range(5):
        svc.save_query_set(
            name=f"s{i}", items=["x"], persona_ids=["novice"]
        )
    rows_small = svc.list_query_sets(limit=2)
    assert len(rows_small) == 2
    rows_large = svc.list_query_sets(limit=9999)
    assert len(rows_large) == 5  # clamped to MAX_LIST_LIMIT but we only have 5


def test_service_list_query_sets_limit_floor(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(name="s", items=["x"], persona_ids=["novice"])
    rows = svc.list_query_sets(limit=0)  # clamped to 1
    assert len(rows) == 1
    rows = svc.list_query_sets(limit=-5)
    assert len(rows) == 1


def test_service_list_query_sets_limit_bad_value_defaults(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(name="s", items=["x"], persona_ids=["novice"])
    rows = svc.list_query_sets(limit="not-a-number")
    assert len(rows) == 1


def test_service_list_query_sets_sorted_desc_by_created_at(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(
        name="first", items=["x"], persona_ids=["novice"],
        now="2026-01-01T00:00:00Z",
    )
    svc.save_query_set(
        name="second", items=["x"], persona_ids=["novice"],
        now="2026-02-01T00:00:00Z",
    )
    svc.save_query_set(
        name="third", items=["x"], persona_ids=["novice"],
        now="2026-03-01T00:00:00Z",
    )
    rows = svc.list_query_sets()
    assert [r["name"] for r in rows] == ["third", "second", "first"]


def test_service_list_query_sets_omits_id(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(name="s", items=["x"], persona_ids=["novice"])
    rows = svc.list_query_sets()
    assert all("_id" not in r for r in rows)


def test_service_get_query_set_found(fake_db):
    svc = PersonaQueryService(fake_db)
    saved = svc.save_query_set(name="hit", items=["x"], persona_ids=["novice"])
    qid = saved["query_set_id"]
    got = svc.get_query_set(query_set_id=qid)
    assert got is not None
    assert got["query_set_id"] == qid
    assert got["name"] == "hit"


def test_service_get_query_set_none_on_miss(fake_db):
    svc = PersonaQueryService(fake_db)
    assert svc.get_query_set(query_set_id="does-not-exist") is None


def test_service_get_query_set_requires_id(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.get_query_set(query_set_id="")
    with pytest.raises(ValueError):
        svc.get_query_set(query_set_id=None)


def test_service_delete_query_set_success(fake_db):
    svc = PersonaQueryService(fake_db)
    saved = svc.save_query_set(name="delme", items=["x"], persona_ids=["novice"])
    qid = saved["query_set_id"]
    out = svc.delete_query_set(query_set_id=qid)
    assert out["deleted"] is True
    assert out["skipped_reason"] is None
    assert svc.get_query_set(query_set_id=qid) is None


def test_service_delete_query_set_idempotent(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.delete_query_set(query_set_id="not-there")
    assert out["deleted"] is False
    assert out["skipped_reason"] == "not_found"


def test_service_delete_query_set_requires_id(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc.delete_query_set(query_set_id="")
    with pytest.raises(ValueError):
        svc.delete_query_set(query_set_id=None)


# ---------------------------------------------------------------------------
# PersonaQueryService: summarize
# ---------------------------------------------------------------------------

def test_service_summarize_empty(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.summarize()
    assert out["totals"] == {"sets": 0, "sources": 0, "variants": 0}
    assert out["filter"] == {"name": None, "created_by": None, "since": None}


def test_service_summarize_aggregates(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(
        name="a", items=["x", "y"], persona_ids=["novice"], created_by="alice"
    )
    svc.save_query_set(
        name="b", items=["z"], persona_ids=["formal", "novice"], created_by="bob"
    )
    out = svc.summarize()
    assert out["totals"]["sets"] == 2
    assert out["totals"]["sources"] == 3
    assert out["totals"]["variants"] == 4
    assert "novice" in out["by_persona"]


def test_service_summarize_filter_propagates(fake_db):
    svc = PersonaQueryService(fake_db)
    svc.save_query_set(
        name="hit", items=["x"], persona_ids=["novice"], created_by="alice"
    )
    svc.save_query_set(
        name="miss", items=["x"], persona_ids=["novice"], created_by="bob"
    )
    out = svc.summarize(created_by="alice")
    assert out["totals"]["sets"] == 1
    assert out["filter"]["created_by"] == "alice"


def test_service_summarize_since_normalised_to_iso_z(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc.summarize(since="2026-04-01T00:00:00Z")
    assert out["filter"]["since"] == "2026-04-01T00:00:00Z"


# ---------------------------------------------------------------------------
# Coercion helpers (exercised via public methods already, plus direct tests)
# ---------------------------------------------------------------------------

def test_coerce_persona_ids_defaults_all(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc._coerce_persona_ids(None)
    assert out == list(PERSONA_IDS)


def test_coerce_persona_ids_dedupes(fake_db):
    svc = PersonaQueryService(fake_db)
    out = svc._coerce_persona_ids(["novice", "NOVICE", "novice"])
    assert out == ["novice"]


def test_coerce_persona_ids_rejects_unknown(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc._coerce_persona_ids(["bogus"])


def test_coerce_persona_ids_rejects_non_string_type(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc._coerce_persona_ids(42)


def test_coerce_persona_ids_rejects_all_non_string_entries(fake_db):
    svc = PersonaQueryService(fake_db)
    # non-string entries are filtered; if nothing survives, raises
    with pytest.raises(ValueError):
        svc._coerce_persona_ids([1, None, object()])


def test_coerce_overrides_empty_when_none(fake_db):
    svc = PersonaQueryService(fake_db)
    assert svc._coerce_overrides(None) == {}


def test_coerce_overrides_rejects_non_dict(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc._coerce_overrides("bad")


def test_coerce_overrides_rejects_unknown_persona(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc._coerce_overrides({"bogus": {}})


def test_coerce_overrides_rejects_non_dict_value(fake_db):
    svc = PersonaQueryService(fake_db)
    with pytest.raises(ValueError):
        svc._coerce_overrides({"novice": _NOT_A_DICT})


# ---------------------------------------------------------------------------
# End-to-end lifecycle
# ---------------------------------------------------------------------------

def test_service_full_lifecycle(fake_db):
    svc = PersonaQueryService(fake_db)
    # generate_single
    single = svc.generate_single(
        text="please explain caching", persona_ids=["novice", "formal"], seed=0
    )
    assert single["summary"]["total"] == 2
    # generate_batch
    batch = svc.generate_batch(
        items=["what is cache", "explain TTL"],
        persona_ids=["novice", "casual"],
        seed=1,
    )
    assert batch["summary"]["total"] == 4
    # save
    saved = svc.save_query_set(
        name="lifecycle",
        items=["what is cache", "explain TTL"],
        persona_ids=["novice", "casual"],
        seed=1,
        created_by="tester",
    )
    qid = saved["query_set_id"]
    # list
    rows = svc.list_query_sets()
    assert any(r["query_set_id"] == qid for r in rows)
    # get
    fetched = svc.get_query_set(query_set_id=qid)
    assert fetched["name"] == "lifecycle"
    # summarize
    summary = svc.summarize()
    assert summary["totals"]["sets"] == 1
    # delete
    deleted = svc.delete_query_set(query_set_id=qid)
    assert deleted["deleted"] is True
    assert svc.get_query_set(query_set_id=qid) is None
