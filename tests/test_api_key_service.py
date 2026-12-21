"""Tests for services/api_key_service.py (ADR-013 iter 73).

Covers:
  - Module constants + exports
  - Pure helpers: default_generate_api_key, default_hash_api_key,
    default_summarize_keys
  - ApiKeyService: create_key, list_keys, get_key, revoke_key,
    rotate_key, summarize
  - Error surfaces (ValueError for invalid inputs)
  - Hashed-only storage invariants
"""
import hashlib
from typing import Any

import pytest

_TS_2026_01_01 = "2026-01-01T00:00:00Z"
_TS_2026_02_01 = "2026-02-01T00:00:00Z"
_TS_2026_03_01 = "2026-03-01T00:00:00Z"
_CI_USE = "ci use"

from services.api_key_service import (
    ApiKeyService,
    DEFAULT_KEY_BYTES,
    DEFAULT_KEY_PREFIX,
    STATUS_ACTIVE,
    STATUS_REVOKED,
    default_generate_api_key,
    default_hash_api_key,
    default_summarize_keys,
)


# ---------------------------------------------------------------------------
# Constants & exports
# ---------------------------------------------------------------------------

def test_status_constants():
    assert STATUS_ACTIVE == "active"
    assert STATUS_REVOKED == "revoked"


def test_default_prefix_is_seal():
    assert DEFAULT_KEY_PREFIX == "seal"


def test_default_key_bytes_is_32():
    assert DEFAULT_KEY_BYTES == 32


# ---------------------------------------------------------------------------
# default_hash_api_key
# ---------------------------------------------------------------------------

def test_hash_is_sha256_hex():
    digest = default_hash_api_key("hello-world")
    expected = hashlib.sha256(b"hello-world").hexdigest()
    assert digest == expected
    assert len(digest) == 64


def test_hash_is_deterministic():
    assert default_hash_api_key("abc") == default_hash_api_key("abc")


def test_hash_differs_for_different_inputs():
    assert default_hash_api_key("abc") != default_hash_api_key("abd")


def test_hash_rejects_empty_string():
    with pytest.raises(ValueError):
        default_hash_api_key("")


def test_hash_rejects_non_string():
    with pytest.raises(ValueError):
        default_hash_api_key(None)
    with pytest.raises(ValueError):
        default_hash_api_key(123)


# ---------------------------------------------------------------------------
# default_generate_api_key
# ---------------------------------------------------------------------------

def test_generate_returns_plaintext_hash_prefix():
    result = default_generate_api_key()
    assert set(result.keys()) == {"plaintext", "hash", "prefix"}
    assert isinstance(result["plaintext"], str)
    assert isinstance(result["hash"], str)
    assert isinstance(result["prefix"], str)


def test_generate_default_prefix_is_applied():
    result = default_generate_api_key()
    assert result["plaintext"].startswith("seal_")
    assert result["prefix"].startswith("seal_")


def test_generate_hash_matches_plaintext():
    result = default_generate_api_key()
    assert result["hash"] == default_hash_api_key(result["plaintext"])


def test_generate_uniqueness_across_calls():
    seen = {default_generate_api_key()["plaintext"] for _ in range(20)}
    assert len(seen) == 20  # all distinct with overwhelming probability


def test_generate_custom_prefix():
    result = default_generate_api_key(prefix="ci")
    assert result["plaintext"].startswith("ci_")
    assert result["prefix"].startswith("ci_")


def test_generate_none_prefix_drops_prefix():
    result = default_generate_api_key(prefix=None)
    # no prefix means plaintext matches the raw token (token_urlsafe output,
    # which may itself contain '_' or '-' characters — that is fine, what
    # matters is that no "<prefix>_" was prepended)
    assert not result["plaintext"].startswith("seal_")
    assert result["prefix"] == result["plaintext"][:8]


def test_generate_blank_prefix_drops_prefix():
    result = default_generate_api_key(prefix="   ")
    assert result["plaintext"] == result["plaintext"].strip()
    assert not result["plaintext"].startswith("_")


def test_generate_rejects_invalid_prefix_chars():
    with pytest.raises(ValueError):
        default_generate_api_key(prefix="bad prefix!")
    with pytest.raises(ValueError):
        default_generate_api_key(prefix="bad-prefix")


def test_generate_allows_underscore_in_prefix():
    result = default_generate_api_key(prefix="ci_job")
    assert result["plaintext"].startswith("ci_job_")


def test_generate_rejects_nbytes_below_min():
    with pytest.raises(ValueError):
        default_generate_api_key(nbytes=8)


def test_generate_rejects_nbytes_above_max():
    with pytest.raises(ValueError):
        default_generate_api_key(nbytes=1024)


def test_generate_rejects_non_int_nbytes():
    bad_nbytes: Any = "abc"
    with pytest.raises(ValueError):
        default_generate_api_key(nbytes=bad_nbytes)


def test_generate_prefix_hint_truncates():
    result = default_generate_api_key(prefix="seal")
    hint = result["prefix"]
    # "seal_" + 8 chars = 13
    assert len(hint) == len("seal_") + 8


# ---------------------------------------------------------------------------
# default_summarize_keys
# ---------------------------------------------------------------------------

def test_summarize_empty():
    out = default_summarize_keys([])
    assert out["totals"] == {"keys": 0, "active": 0, "revoked": 0}
    assert out["by_tenant"] == {}


def test_summarize_none_input():
    out = default_summarize_keys(None)
    assert out["totals"]["keys"] == 0


def test_summarize_counts_by_status():
    records = [
        {"tenant_id": "t1", "status": "active"},
        {"tenant_id": "t1", "status": "active"},
        {"tenant_id": "t1", "status": "revoked"},
        {"tenant_id": "t2", "status": "active"},
    ]
    out = default_summarize_keys(records)
    assert out["totals"]["keys"] == 4
    assert out["totals"]["active"] == 3
    assert out["totals"]["revoked"] == 1


def test_summarize_per_tenant():
    records = [
        {"tenant_id": "alpha", "status": "active"},
        {"tenant_id": "alpha", "status": "revoked"},
        {"tenant_id": "beta", "status": "active"},
    ]
    out = default_summarize_keys(records)
    assert out["by_tenant"]["alpha"] == {"active": 1, "revoked": 1}
    assert out["by_tenant"]["beta"] == {"active": 1, "revoked": 0}


def test_summarize_skips_non_dict_rows():
    records = [{"tenant_id": "t1", "status": "active"}, None, "junk", 42]
    out = default_summarize_keys(records)
    assert out["totals"]["keys"] == 1


def test_summarize_tenants_sorted():
    records = [
        {"tenant_id": "zeta", "status": "active"},
        {"tenant_id": "alpha", "status": "active"},
        {"tenant_id": "mu", "status": "active"},
    ]
    out = default_summarize_keys(records)
    assert list(out["by_tenant"].keys()) == ["alpha", "mu", "zeta"]


# ---------------------------------------------------------------------------
# ApiKeyService.create_key
# ---------------------------------------------------------------------------

def test_create_key_success(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(
        tenant_id="acme",
        name="ci-runner",
        created_by="alice",
        note="for nightly eval gate",
    )
    assert result["created"] is True
    assert result["plaintext"].startswith("seal_")
    record = result["record"]
    assert record["tenant_id"] == "acme"
    assert record["name"] == "ci-runner"
    assert record["status"] == STATUS_ACTIVE
    assert record["created_by"] == "alice"
    assert record["note"] == "for nightly eval gate"
    assert record["created_at"].endswith("Z")
    assert record["last_used_at"] is None
    assert record["revoked_at"] is None


def test_create_key_stores_hash_not_plaintext(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="t1", name="k")
    col = fake_db.get_collection("tenant_api_keys")
    stored = col.find_one({"api_key_id": result["api_key_id"]})
    assert stored["hashed_key"] == default_hash_api_key(result["plaintext"])
    # plaintext never persisted
    assert result["plaintext"] not in str(stored)


def test_create_key_returns_plaintext_once(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="t1", name="k")
    # plaintext is in create() return but never in record
    assert "plaintext" not in result["record"]


def test_create_key_rejects_missing_tenant(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.create_key(tenant_id=None, name="k")
    with pytest.raises(ValueError):
        svc.create_key(tenant_id="  ", name="k")


def test_create_key_rejects_missing_name(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.create_key(tenant_id="t1", name=None)
    with pytest.raises(ValueError):
        svc.create_key(tenant_id="t1", name="   ")


def test_create_key_duplicate_active_name_rejected(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="k1")
    with pytest.raises(ValueError, match="already exists"):
        svc.create_key(tenant_id="t1", name="k1")


def test_create_key_same_name_different_tenant_ok(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="shared")
    r2 = svc.create_key(tenant_id="t2", name="shared")
    assert r2["created"] is True


def test_create_key_same_name_after_revoke_ok(fake_db):
    svc = ApiKeyService(db=fake_db)
    first = svc.create_key(tenant_id="t1", name="k1")
    svc.revoke_key(api_key_id=first["api_key_id"])
    second = svc.create_key(tenant_id="t1", name="k1")
    assert second["created"] is True
    assert second["api_key_id"] != first["api_key_id"]


def test_create_key_generates_unique_ids(fake_db):
    svc = ApiKeyService(db=fake_db)
    r1 = svc.create_key(tenant_id="t1", name="a")
    r2 = svc.create_key(tenant_id="t1", name="b")
    assert r1["api_key_id"] != r2["api_key_id"]


def test_create_key_custom_prefix(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="t1", name="k", prefix="ci")
    assert result["plaintext"].startswith("ci_")


def test_create_key_custom_nbytes(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="t1", name="k", nbytes=16)
    # just verify no exception and plaintext present
    assert result["plaintext"]


def test_create_key_trims_whitespace(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="  t1  ", name="  k  ")
    assert result["record"]["tenant_id"] == "t1"
    assert result["record"]["name"] == "k"


def test_create_key_nullifies_blank_note(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(tenant_id="t1", name="k", note="   ")
    assert result["record"]["note"] is None


def test_create_key_respects_now_override(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.create_key(
        tenant_id="t1", name="k", now="2026-03-15T09:30:00Z"
    )
    assert result["record"]["created_at"] == "2026-03-15T09:30:00Z"


# ---------------------------------------------------------------------------
# ApiKeyService.list_keys
# ---------------------------------------------------------------------------

def test_list_keys_empty(fake_db):
    svc = ApiKeyService(db=fake_db)
    assert svc.list_keys() == []


def test_list_keys_omits_hashed_key(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="k")
    keys = svc.list_keys()
    assert all("hashed_key" not in k for k in keys)


def test_list_keys_filter_by_tenant(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="a")
    svc.create_key(tenant_id="t2", name="b")
    assert len(svc.list_keys(tenant_id="t1")) == 1
    assert svc.list_keys(tenant_id="t1")[0]["name"] == "a"


def test_list_keys_filter_by_status(fake_db):
    svc = ApiKeyService(db=fake_db)
    r1 = svc.create_key(tenant_id="t1", name="a")
    svc.create_key(tenant_id="t1", name="b")
    svc.revoke_key(api_key_id=r1["api_key_id"])
    active = svc.list_keys(status="active")
    revoked = svc.list_keys(status="revoked")
    assert len(active) == 1 and active[0]["name"] == "b"
    assert len(revoked) == 1 and revoked[0]["name"] == "a"


def test_list_keys_rejects_invalid_status(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_keys(status="maybe")


def test_list_keys_sorted_desc_by_created_at(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="a", now=_TS_2026_01_01)
    svc.create_key(tenant_id="t1", name="b", now=_TS_2026_03_01)
    svc.create_key(tenant_id="t1", name="c", now=_TS_2026_02_01)
    names = [k["name"] for k in svc.list_keys()]
    assert names == ["b", "c", "a"]


def test_list_keys_since_filter(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="a", now=_TS_2026_01_01)
    svc.create_key(tenant_id="t1", name="b", now=_TS_2026_03_01)
    keys = svc.list_keys(since=_TS_2026_02_01)
    assert len(keys) == 1 and keys[0]["name"] == "b"


def test_list_keys_invalid_since(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.list_keys(since="not-a-date")


def test_list_keys_limit_clamped_to_max(fake_db):
    svc = ApiKeyService(db=fake_db)
    for i in range(3):
        svc.create_key(
            tenant_id="t1", name=f"k{i}", now=f"2026-01-0{i+1}T00:00:00Z"
        )
    keys = svc.list_keys(limit=99999)
    assert len(keys) == 3  # max ≥ 3, returns all


def test_list_keys_limit_clamped_below_one(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="k")
    assert len(svc.list_keys(limit=0)) == 1
    assert len(svc.list_keys(limit=-5)) == 1


def test_list_keys_limit_non_numeric_defaults(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="t1", name="k")
    assert len(svc.list_keys(limit="abc")) == 1


# ---------------------------------------------------------------------------
# ApiKeyService.get_key
# ---------------------------------------------------------------------------

def test_get_key_returns_record(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    got = svc.get_key(api_key_id=created["api_key_id"])
    assert got is not None
    assert got["api_key_id"] == created["api_key_id"]


def test_get_key_omits_hashed_key(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    got = svc.get_key(api_key_id=created["api_key_id"])
    assert "hashed_key" not in got


def test_get_key_missing_returns_none(fake_db):
    svc = ApiKeyService(db=fake_db)
    assert svc.get_key(api_key_id="nope") is None


def test_get_key_requires_id(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.get_key(api_key_id=None)
    with pytest.raises(ValueError):
        svc.get_key(api_key_id="   ")


# ---------------------------------------------------------------------------
# ApiKeyService.revoke_key
# ---------------------------------------------------------------------------

def test_revoke_key_success(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    result = svc.revoke_key(
        api_key_id=created["api_key_id"], revoked_by="admin"
    )
    assert result["revoked"] is True
    assert result["skipped_reason"] is None
    got = svc.get_key(api_key_id=created["api_key_id"])
    assert got["status"] == STATUS_REVOKED
    assert got["revoked_by"] == "admin"
    assert got["revoked_at"].endswith("Z")


def test_revoke_key_idempotent_already_revoked(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    svc.revoke_key(api_key_id=created["api_key_id"])
    second = svc.revoke_key(api_key_id=created["api_key_id"])
    assert second["revoked"] is False
    assert second["skipped_reason"] == "already_revoked"


def test_revoke_key_missing_returns_not_found(fake_db):
    svc = ApiKeyService(db=fake_db)
    result = svc.revoke_key(api_key_id="nope")
    assert result["revoked"] is False
    assert result["skipped_reason"] == "not_found"


def test_revoke_key_requires_id(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.revoke_key(api_key_id=None)


def test_revoke_key_respects_now_override(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    svc.revoke_key(
        api_key_id=created["api_key_id"], now="2026-05-10T12:00:00Z"
    )
    got = svc.get_key(api_key_id=created["api_key_id"])
    assert got["revoked_at"] == "2026-05-10T12:00:00Z"


# ---------------------------------------------------------------------------
# ApiKeyService.rotate_key
# ---------------------------------------------------------------------------

def test_rotate_key_success(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k")
    rotated = svc.rotate_key(
        api_key_id=original["api_key_id"], rotated_by="admin"
    )
    assert rotated["rotated"] is True
    assert rotated["old_api_key_id"] == original["api_key_id"]
    assert rotated["new_api_key_id"] != original["api_key_id"]
    assert rotated["plaintext"] != original["plaintext"]
    # old is revoked
    old = svc.get_key(api_key_id=original["api_key_id"])
    assert old["status"] == STATUS_REVOKED
    # new is active with same name
    new = svc.get_key(api_key_id=rotated["new_api_key_id"])
    assert new["status"] == STATUS_ACTIVE
    assert new["name"] == "k"


def test_rotate_key_carries_note(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k", note=_CI_USE)
    rotated = svc.rotate_key(api_key_id=original["api_key_id"])
    new = svc.get_key(api_key_id=rotated["new_api_key_id"])
    assert new["note"] == _CI_USE


def test_rotate_key_override_note(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k", note=_CI_USE)
    rotated = svc.rotate_key(
        api_key_id=original["api_key_id"], note="updated"
    )
    new = svc.get_key(api_key_id=rotated["new_api_key_id"])
    assert new["note"] == "updated"


def test_rotate_key_rejects_revoked(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k")
    svc.revoke_key(api_key_id=original["api_key_id"])
    with pytest.raises(ValueError, match="non-active"):
        svc.rotate_key(api_key_id=original["api_key_id"])


def test_rotate_key_rejects_missing(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError, match="not found"):
        svc.rotate_key(api_key_id="nope")


def test_rotate_key_requires_id(fake_db):
    svc = ApiKeyService(db=fake_db)
    with pytest.raises(ValueError):
        svc.rotate_key(api_key_id=None)


def test_rotate_key_preserves_prefix_segment(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k", prefix="ci")
    rotated = svc.rotate_key(api_key_id=original["api_key_id"])
    # prefix segment ("ci_...") should carry over
    assert rotated["plaintext"].startswith("ci_")


def test_rotate_key_override_prefix(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k", prefix="ci")
    rotated = svc.rotate_key(
        api_key_id=original["api_key_id"], prefix="prod"
    )
    assert rotated["plaintext"].startswith("prod_")


def test_rotate_key_creates_distinct_hash(fake_db):
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="k")
    rotated = svc.rotate_key(api_key_id=original["api_key_id"])
    col = fake_db.get_collection("tenant_api_keys")
    old_doc = col.find_one({"api_key_id": original["api_key_id"]})
    new_doc = col.find_one({"api_key_id": rotated["new_api_key_id"]})
    assert old_doc["hashed_key"] != new_doc["hashed_key"]


def test_rotate_key_duplicate_name_not_blocked(fake_db):
    """Rotation on the only active key with a given name must succeed —
    the pre-insert duplicate check fires against the about-to-be-revoked
    record, but revoke_key runs first, so the new record inherits the
    name cleanly."""
    svc = ApiKeyService(db=fake_db)
    original = svc.create_key(tenant_id="t1", name="production")
    rotated = svc.rotate_key(api_key_id=original["api_key_id"])
    assert rotated["rotated"] is True
    new = svc.get_key(api_key_id=rotated["new_api_key_id"])
    assert new["name"] == "production"


# ---------------------------------------------------------------------------
# ApiKeyService.summarize
# ---------------------------------------------------------------------------

def test_summarize_empty_store(fake_db):
    svc = ApiKeyService(db=fake_db)
    summary = svc.summarize()
    assert summary["totals"]["keys"] == 0


def test_summarize_counts_across_tenants(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="a", name="k1")
    svc.create_key(tenant_id="a", name="k2")
    svc.create_key(tenant_id="b", name="k3")
    summary = svc.summarize()
    assert summary["totals"]["keys"] == 3
    assert summary["totals"]["active"] == 3
    assert summary["by_tenant"]["a"]["active"] == 2
    assert summary["by_tenant"]["b"]["active"] == 1


def test_summarize_filters_by_tenant(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="a", name="k1")
    svc.create_key(tenant_id="b", name="k2")
    summary = svc.summarize(tenant_id="a")
    assert summary["totals"]["keys"] == 1
    assert summary["filter"]["tenant_id"] == "a"


def test_summarize_filter_since(fake_db):
    svc = ApiKeyService(db=fake_db)
    svc.create_key(tenant_id="a", name="k1", now=_TS_2026_01_01)
    svc.create_key(tenant_id="a", name="k2", now=_TS_2026_03_01)
    summary = svc.summarize(since=_TS_2026_02_01)
    assert summary["totals"]["keys"] == 1
    assert summary["filter"]["since"] == _TS_2026_02_01


def test_summarize_with_revoked_mix(fake_db):
    svc = ApiKeyService(db=fake_db)
    r1 = svc.create_key(tenant_id="a", name="k1")
    svc.create_key(tenant_id="a", name="k2")
    svc.revoke_key(api_key_id=r1["api_key_id"])
    summary = svc.summarize()
    assert summary["totals"]["active"] == 1
    assert summary["totals"]["revoked"] == 1


# ---------------------------------------------------------------------------
# Integration: end-to-end lifecycle
# ---------------------------------------------------------------------------

def test_full_lifecycle_create_rotate_revoke(fake_db):
    svc = ApiKeyService(db=fake_db)
    # create
    first = svc.create_key(tenant_id="acme", name="ci", created_by="alice")
    assert first["created"] is True
    # rotate
    rotated = svc.rotate_key(
        api_key_id=first["api_key_id"], rotated_by="bob"
    )
    # revoke the new one
    revoked = svc.revoke_key(
        api_key_id=rotated["new_api_key_id"], revoked_by="carol"
    )
    assert revoked["revoked"] is True
    # final state: 2 records, both revoked
    summary = svc.summarize(tenant_id="acme")
    assert summary["totals"]["keys"] == 2
    assert summary["totals"]["active"] == 0
    assert summary["totals"]["revoked"] == 2


def test_plaintext_never_recoverable_from_list(fake_db):
    svc = ApiKeyService(db=fake_db)
    created = svc.create_key(tenant_id="t1", name="k")
    plaintext = created["plaintext"]
    keys = svc.list_keys()
    for k in keys:
        assert plaintext not in str(k)
