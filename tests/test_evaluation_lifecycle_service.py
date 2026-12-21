"""Tests for ``services.evaluation_lifecycle_service`` (iter 81 / ADR-028 §4)."""
from __future__ import annotations

import pytest

from services.evaluation_lifecycle_service import (
    DEFAULT_LIFECYCLE_PHASE,
    LIFECYCLE_PHASES,
    EvaluationLifecycleService,
    default_filter_evaluations_by_phase,
    default_normalize_phase,
)


# ---------------------------------------------------------------------------
# Pure helpers — default_normalize_phase
# ---------------------------------------------------------------------------

class TestDefaultNormalizePhase:
    def test_accepts_development(self):
        assert default_normalize_phase("development") == "development"

    def test_accepts_production(self):
        assert default_normalize_phase("production") == "production"

    def test_is_case_insensitive(self):
        assert default_normalize_phase("DEVELOPMENT") == "development"
        assert default_normalize_phase("Production") == "production"

    def test_trims_whitespace(self):
        assert default_normalize_phase("  development  ") == "development"

    def test_rejects_empty_string(self):
        assert default_normalize_phase("") is None
        assert default_normalize_phase("   ") is None

    def test_rejects_unknown_phase(self):
        assert default_normalize_phase("staging") is None
        assert default_normalize_phase("prod") is None
        assert default_normalize_phase("dev") is None

    def test_rejects_non_strings(self):
        assert default_normalize_phase(None) is None
        assert default_normalize_phase(123) is None
        assert default_normalize_phase(["production"]) is None
        assert default_normalize_phase({"phase": "production"}) is None


# ---------------------------------------------------------------------------
# Pure helpers — default_filter_evaluations_by_phase
# ---------------------------------------------------------------------------

class TestDefaultFilterEvaluationsByPhase:
    @pytest.fixture
    def sample_records(self):
        return [
            {"eval_name": "e1", "lifecycle_phase": "development"},
            {"eval_name": "e2", "lifecycle_phase": "production"},
            {"eval_name": "e3"},  # legacy: missing field
            {"eval_name": "e4", "lifecycle_phase": "unknown"},  # invalid value
        ]

    def test_none_returns_all(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, None)
        assert [r["eval_name"] for r in result] == ["e1", "e2", "e3", "e4"]

    def test_empty_string_returns_all(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, "")
        assert len(result) == 4

    def test_all_keyword_returns_all(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, "all")
        assert len(result) == 4

    def test_production_filters_correctly(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, "production")
        assert [r["eval_name"] for r in result] == ["e2"]

    def test_development_includes_legacy_and_invalid(self, sample_records):
        # Legacy (e3) and invalid-value (e4) rows are treated as development
        result = default_filter_evaluations_by_phase(sample_records, "development")
        assert [r["eval_name"] for r in result] == ["e1", "e3", "e4"]

    def test_unknown_phase_returns_empty(self, sample_records):
        assert default_filter_evaluations_by_phase(sample_records, "staging") == []

    def test_non_string_phase_returns_empty(self, sample_records):
        assert default_filter_evaluations_by_phase(sample_records, 42) == []
        assert default_filter_evaluations_by_phase(sample_records, ["production"]) == []

    def test_skips_non_dict_records(self):
        records = [{"lifecycle_phase": "production"}, "bad", 123, None]
        result = default_filter_evaluations_by_phase(records, "production")
        assert len(result) == 1

    def test_returns_copies_not_references(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, "production")
        result[0]["mutated"] = True
        assert "mutated" not in sample_records[1]

    def test_is_case_insensitive(self, sample_records):
        result = default_filter_evaluations_by_phase(sample_records, "PRODUCTION")
        assert len(result) == 1


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class TestEvaluationLifecycleService:
    @pytest.fixture
    def service(self, fake_db):
        coll = fake_db.get_collection("eval_collection")
        return EvaluationLifecycleService(coll), coll

    def test_rejects_none_collection(self):
        with pytest.raises(ValueError):
            EvaluationLifecycleService(None)

    # -- ensure_phase_on_payload --------------------------------------

    def test_ensure_phase_defaults_when_missing(self, service):
        svc, _ = service
        result = svc.ensure_phase_on_payload({"eval_name": "e1"})
        assert result["lifecycle_phase"] == DEFAULT_LIFECYCLE_PHASE
        assert result["eval_name"] == "e1"

    def test_ensure_phase_preserves_valid_phase(self, service):
        svc, _ = service
        result = svc.ensure_phase_on_payload(
            {"eval_name": "e1", "lifecycle_phase": "production"}
        )
        assert result["lifecycle_phase"] == "production"

    def test_ensure_phase_overrides_invalid_phase(self, service):
        svc, _ = service
        result = svc.ensure_phase_on_payload(
            {"eval_name": "e1", "lifecycle_phase": "staging"}
        )
        assert result["lifecycle_phase"] == DEFAULT_LIFECYCLE_PHASE

    def test_ensure_phase_handles_non_dict(self, service):
        svc, _ = service
        result = svc.ensure_phase_on_payload(None)
        assert result == {"lifecycle_phase": DEFAULT_LIFECYCLE_PHASE}

    def test_ensure_phase_does_not_mutate_input(self, service):
        svc, _ = service
        payload = {"eval_name": "e1"}
        svc.ensure_phase_on_payload(payload)
        assert "lifecycle_phase" not in payload

    # -- set_phase ------------------------------------------------------

    def test_set_phase_updates_matching_record(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "myeval", "user_name": "alice"})
        result = svc.set_phase("myeval", "production")
        assert result["phase"] == "production"
        assert result["modified"] == 1
        stored = coll.find_one({"eval_name": "myeval"})
        assert stored["lifecycle_phase"] == "production"

    def test_set_phase_scoped_by_user(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "shared", "user_name": "alice"})
        coll.insert_one({"eval_name": "shared", "user_name": "bob"})
        result = svc.set_phase("shared", "production", user_name="alice")
        assert result["modified"] == 1
        alice = coll.find_one({"user_name": "alice"})
        bob = coll.find_one({"user_name": "bob"})
        assert alice["lifecycle_phase"] == "production"
        assert "lifecycle_phase" not in bob

    def test_set_phase_rejects_unknown_phase(self, service):
        svc, _ = service
        with pytest.raises(ValueError):
            svc.set_phase("e1", "staging")

    def test_set_phase_rejects_empty_name(self, service):
        svc, _ = service
        with pytest.raises(ValueError):
            svc.set_phase("", "production")
        with pytest.raises(ValueError):
            svc.set_phase("   ", "production")
        with pytest.raises(ValueError):
            svc.set_phase(None, "production")

    def test_set_phase_is_case_insensitive(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1"})
        result = svc.set_phase("e1", "PRODUCTION")
        assert result["phase"] == "production"

    def test_set_phase_returns_zero_when_no_match(self, service):
        svc, _ = service
        result = svc.set_phase("nonexistent", "production")
        assert result["modified"] == 0

    # -- backfill_default_phases ---------------------------------------

    def test_backfill_fills_missing_field(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1"})
        coll.insert_one({"eval_name": "e2"})
        result = svc.backfill_default_phases()
        assert result["modified"] == 2
        assert result["default"] == DEFAULT_LIFECYCLE_PHASE
        for r in coll.find({}):
            assert r["lifecycle_phase"] == "development"

    def test_backfill_skips_records_with_existing_phase(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "production"})
        coll.insert_one({"eval_name": "e2"})
        result = svc.backfill_default_phases()
        assert result["modified"] == 1
        e1 = coll.find_one({"eval_name": "e1"})
        assert e1["lifecycle_phase"] == "production"

    def test_backfill_is_idempotent(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1"})
        first = svc.backfill_default_phases()
        second = svc.backfill_default_phases()
        assert first["modified"] == 1
        assert second["modified"] == 0

    def test_backfill_rejects_unknown_default(self, service):
        svc, _ = service
        with pytest.raises(ValueError):
            svc.backfill_default_phases(default_phase="staging")

    def test_backfill_can_target_production_default(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1"})
        svc.backfill_default_phases(default_phase="production")
        e1 = coll.find_one({"eval_name": "e1"})
        assert e1["lifecycle_phase"] == "production"

    # -- list_with_phase ------------------------------------------------

    def test_list_with_phase_returns_all_when_phase_none(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "development"})
        coll.insert_one({"eval_name": "e2", "lifecycle_phase": "production"})
        result = svc.list_with_phase()
        assert len(result) == 2

    def test_list_with_phase_filters_production(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "development"})
        coll.insert_one({"eval_name": "e2", "lifecycle_phase": "production"})
        coll.insert_one({"eval_name": "e3"})
        result = svc.list_with_phase(phase="production")
        assert [r["eval_name"] for r in result] == ["e2"]

    def test_list_with_phase_development_includes_legacy(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "development"})
        coll.insert_one({"eval_name": "e2", "lifecycle_phase": "production"})
        coll.insert_one({"eval_name": "e3"})  # legacy
        result = svc.list_with_phase(phase="development")
        assert sorted(r["eval_name"] for r in result) == ["e1", "e3"]

    def test_list_with_phase_scopes_by_user(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "user_name": "alice",
                         "lifecycle_phase": "production"})
        coll.insert_one({"eval_name": "e2", "user_name": "bob",
                         "lifecycle_phase": "production"})
        result = svc.list_with_phase(user_name="alice", phase="production")
        assert [r["eval_name"] for r in result] == ["e1"]

    def test_list_with_phase_unknown_phase_returns_empty(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "development"})
        result = svc.list_with_phase(phase="staging")
        assert result == []

    def test_list_with_phase_all_keyword(self, service):
        svc, coll = service
        coll.insert_one({"eval_name": "e1", "lifecycle_phase": "development"})
        coll.insert_one({"eval_name": "e2", "lifecycle_phase": "production"})
        result = svc.list_with_phase(phase="all")
        assert len(result) == 2


class TestLifecyclePhaseConstants:
    def test_default_is_development(self):
        assert DEFAULT_LIFECYCLE_PHASE == "development"

    def test_phases_are_exactly_two(self):
        assert LIFECYCLE_PHASES == ("development", "production")

    def test_default_is_valid_phase(self):
        assert DEFAULT_LIFECYCLE_PHASE in LIFECYCLE_PHASES
