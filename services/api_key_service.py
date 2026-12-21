"""API key management per tenant (ADR-013 deferred phase, iter 73).

Provides CRUD + rotate semantics for named, per-tenant API keys.

Scope is explicitly **management only** — ADR-013 states that runtime
authentication remains proxy-header-based (``x-forwarded-preferred-username``),
so there is no enforcement middleware here. Operators use this service
to mint keys that downstream tooling (CLI scripts, CI gates, external
integrators) can present for audit-trail purposes. The ADR can later
add a verify path without changing the storage shape.

Security design:
  - Keys are generated with ``secrets.token_urlsafe(32)`` (≥256 bits of
    entropy, URL-safe).
  - Plaintext is returned **once** on create/rotate and is never
    persisted. The record stores a SHA-256 hash and a short prefix
    (first 8 chars of the plaintext) so the UI can show "seal_••••abc"
    hints without compromising the key.
  - ``revoke_key`` is idempotent (``skipped_reason="not_found"`` or
    ``"already_revoked"``) so cleanup pipelines can be re-run safely.
  - ``rotate_key`` is a revoke-then-create atomic-ish pair keyed on the
    same ``name`` + ``tenant_id``, preserving caller-visible identity
    while invalidating the old secret.

Stdlib-only (secrets, hashlib, datetime, uuid, typing). Import-safe
without ``databricks_langchain`` at module scope.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import secrets
import uuid
from typing import Any, Dict, Iterable, List, Optional

__all__ = [
    "default_generate_api_key",
    "default_hash_api_key",
    "default_summarize_keys",
    "ApiKeyService",
    "STATUS_ACTIVE",
    "STATUS_REVOKED",
    "DEFAULT_KEY_PREFIX",
    "DEFAULT_KEY_BYTES",
]


# ---------------------------------------------------------------------------
# Taxonomy
# ---------------------------------------------------------------------------

STATUS_ACTIVE = "active"
STATUS_REVOKED = "revoked"
VALID_STATUSES = (STATUS_ACTIVE, STATUS_REVOKED)

DEFAULT_KEY_PREFIX = "seal"
DEFAULT_KEY_BYTES = 32  # → 43-char URL-safe token
MIN_KEY_BYTES = 16
MAX_KEY_BYTES = 64
PREFIX_HINT_LEN = 8  # # of plaintext chars stored as the prefix hint
ERR_API_KEY_ID_REQUIRED = "api_key_id is required"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _to_utc(value: Any) -> Optional[dt.datetime]:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc)
    if isinstance(value, (int, float)):
        try:
            return dt.datetime.fromtimestamp(float(value), tz=dt.timezone.utc)
        except (OSError, ValueError, OverflowError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    return None


def _iso(value: Optional[dt.datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _norm_str(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _rotation_key_prefix(existing_prefix: Any, prefix_override: Any) -> Any:
    if prefix_override is not None:
        return prefix_override
    if isinstance(existing_prefix, str) and "_" in existing_prefix:
        return existing_prefix.split("_", 1)[0]
    return DEFAULT_KEY_PREFIX


def _validate_rotate_existing(existing: Any, kid: str) -> tuple[str, str]:
    if existing is None:
        raise ValueError(f"api_key_id not found: {kid!r}")
    if existing.get("status") != STATUS_ACTIVE:
        raise ValueError(
            f"cannot rotate non-active key (status={existing.get('status')!r})"
        )
    tid = existing.get("tenant_id")
    nm = existing.get("name")
    if not isinstance(tid, str) or not tid:
        raise ValueError("existing key is missing tenant_id")
    if not isinstance(nm, str) or not nm:
        raise ValueError("existing key is missing name")
    return tid, nm


def _rotated_key_record(col: Any, created: Dict[str, Any]) -> Dict[str, Any]:
    refreshed = col.find_one({"api_key_id": created["api_key_id"]})
    if refreshed:
        return {k: v for k, v in refreshed.items() if k not in ("_id", "hashed_key")}
    return created["record"]


# ---------------------------------------------------------------------------
# Pure helpers (no DB)
# ---------------------------------------------------------------------------

def default_generate_api_key(
    *,
    prefix: Optional[str] = DEFAULT_KEY_PREFIX,
    nbytes: int = DEFAULT_KEY_BYTES,
) -> Dict[str, str]:
    """Mint a fresh API key.

    Returns ``{"plaintext": str, "hash": str, "prefix": str}``.

    The ``prefix`` field is ``"<prefix>_<first-8-of-token>"`` which is
    safe to store and surface in the UI as a hint. The ``plaintext``
    is the full ``<prefix>_<token>`` string that the caller MUST pass
    back to the user exactly once — it is not stored anywhere.
    """
    try:
        nb = int(nbytes)
    except (TypeError, ValueError):
        raise ValueError("nbytes must be an integer") from None
    if nb < MIN_KEY_BYTES or nb > MAX_KEY_BYTES:
        raise ValueError(
            f"nbytes must be between {MIN_KEY_BYTES} and {MAX_KEY_BYTES}"
        )
    raw = secrets.token_urlsafe(nb)
    if prefix is None or _blank(prefix):
        plain = raw
        prefix_hint = raw[:PREFIX_HINT_LEN]
    else:
        p = str(prefix).strip().lower()
        # restrict prefix to letters/digits/underscore for safety
        if not all(ch.isalnum() or ch == "_" for ch in p):
            raise ValueError(
                "prefix must contain only letters, digits, or underscore"
            )
        plain = f"{p}_{raw}"
        prefix_hint = f"{p}_{raw[:PREFIX_HINT_LEN]}"
    return {
        "plaintext": plain,
        "hash": default_hash_api_key(plain),
        "prefix": prefix_hint,
    }


def default_hash_api_key(plaintext: Any) -> str:
    """SHA-256 hex digest of the plaintext key."""
    if not isinstance(plaintext, str) or not plaintext:
        raise ValueError("plaintext must be a non-empty string")
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def default_summarize_keys(
    records: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate counts across a list of key records.

    Produces per-status and per-tenant tallies the dashboard uses
    without touching Mongo again.
    """
    totals = {"keys": 0, "active": 0, "revoked": 0}
    by_tenant: Dict[str, Dict[str, int]] = {}
    for row in records or []:
        if not isinstance(row, dict):
            continue
        totals["keys"] += 1
        status = row.get("status")
        if status == STATUS_ACTIVE:
            totals["active"] += 1
        elif status == STATUS_REVOKED:
            totals["revoked"] += 1
        tenant = row.get("tenant_id")
        if isinstance(tenant, str) and tenant.strip():
            bucket = by_tenant.setdefault(
                tenant.strip(), {"active": 0, "revoked": 0}
            )
            if status == STATUS_ACTIVE:
                bucket["active"] += 1
            elif status == STATUS_REVOKED:
                bucket["revoked"] += 1
    return {
        "totals": totals,
        "by_tenant": dict(sorted(by_tenant.items())),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class ApiKeyService:
    """Per-tenant API key management (ADR-013).

    Collection:
      - ``tenant_api_keys`` : named keys per tenant with hashed secret
    """

    KEYS_COLLECTION = "tenant_api_keys"
    DEFAULT_KEY_PREFIX = DEFAULT_KEY_PREFIX
    DEFAULT_KEY_BYTES = DEFAULT_KEY_BYTES
    MAX_LIST_LIMIT = 500

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # lazy import

            self.db = MongoDB()
        else:
            self.db = db

    # ---- create ---------------------------------------------------

    def create_key(
        self,
        *,
        tenant_id: Any,
        name: Any,
        created_by: Any = None,
        note: Any = None,
        prefix: Any = None,
        nbytes: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        tid = _norm_str(tenant_id)
        if tid is None:
            raise ValueError("tenant_id is required")
        nm = _norm_str(name)
        if nm is None:
            raise ValueError("name is required")
        # block duplicate active name within tenant
        col = self.db.get_collection(self.KEYS_COLLECTION)
        existing = col.find_one(
            {"tenant_id": tid, "name": nm, "status": STATUS_ACTIVE}
        )
        if existing is not None:
            raise ValueError(
                f"active key with name {nm!r} already exists for tenant {tid!r}"
            )
        p = DEFAULT_KEY_PREFIX if prefix is None else prefix
        nb = self.DEFAULT_KEY_BYTES if nbytes is None else nbytes
        generated = default_generate_api_key(prefix=p, nbytes=nb)
        now_dt = _to_utc(now) or _utcnow()
        key_id = str(uuid.uuid4())
        record = {
            "api_key_id": key_id,
            "tenant_id": tid,
            "name": nm,
            "hashed_key": generated["hash"],
            "prefix": generated["prefix"],
            "status": STATUS_ACTIVE,
            "created_at": _iso(now_dt),
            "created_by": _norm_str(created_by),
            "last_used_at": None,
            "revoked_at": None,
            "revoked_by": None,
            "note": _norm_str(note),
        }
        col.insert_one(dict(record))
        # strip _id before returning
        safe = {k: v for k, v in record.items() if k != "_id"}
        return {
            "created": True,
            "api_key_id": key_id,
            "record": safe,
            # plaintext surfaced ONCE — caller must hand it to the user here
            "plaintext": generated["plaintext"],
        }

    # ---- read -----------------------------------------------------

    def list_keys(
        self,
        *,
        tenant_id: Any = None,
        status: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        tid = _norm_str(tenant_id)
        if tid is not None:
            query["tenant_id"] = tid
        if status is not None and not _blank(status):
            s = _norm_str(status)
            if s is None or s.lower() not in VALID_STATUSES:
                raise ValueError(
                    f"status must be one of {', '.join(VALID_STATUSES)}"
                )
            query["status"] = s.lower()
        if since is not None:
            since_dt = _to_utc(since)
            if since_dt is None:
                raise ValueError(f"since could not be parsed: {since!r}")
            query["created_at"] = {"$gte": _iso(since_dt)}
        try:
            lim = int(limit) if limit is not None else 50
        except (TypeError, ValueError):
            lim = 50
        if lim < 1:
            lim = 1
        if lim > self.MAX_LIST_LIMIT:
            lim = self.MAX_LIST_LIMIT
        docs = list(self.db.get_collection(self.KEYS_COLLECTION).find(query))
        cleaned = [
            {k: v for k, v in d.items() if k != "_id" and k != "hashed_key"}
            for d in docs
            if isinstance(d, dict)
        ]
        cleaned.sort(key=lambda d: d.get("created_at") or "", reverse=True)
        return cleaned[:lim]

    def get_key(self, *, api_key_id: Any) -> Optional[Dict[str, Any]]:
        kid = _norm_str(api_key_id)
        if kid is None:
            raise ValueError(ERR_API_KEY_ID_REQUIRED)
        doc = self.db.get_collection(self.KEYS_COLLECTION).find_one(
            {"api_key_id": kid}
        )
        if doc is None:
            return None
        return {
            k: v for k, v in doc.items() if k != "_id" and k != "hashed_key"
        }

    # ---- revoke ---------------------------------------------------

    def revoke_key(
        self,
        *,
        api_key_id: Any,
        revoked_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        kid = _norm_str(api_key_id)
        if kid is None:
            raise ValueError(ERR_API_KEY_ID_REQUIRED)
        col = self.db.get_collection(self.KEYS_COLLECTION)
        existing = col.find_one({"api_key_id": kid})
        if existing is None:
            return {
                "revoked": False,
                "api_key_id": kid,
                "skipped_reason": "not_found",
            }
        if existing.get("status") == STATUS_REVOKED:
            return {
                "revoked": False,
                "api_key_id": kid,
                "skipped_reason": "already_revoked",
            }
        now_dt = _to_utc(now) or _utcnow()
        col.update_one(
            {"api_key_id": kid},
            {
                "$set": {
                    "status": STATUS_REVOKED,
                    "revoked_at": _iso(now_dt),
                    "revoked_by": _norm_str(revoked_by),
                }
            },
        )
        return {
            "revoked": True,
            "api_key_id": kid,
            "skipped_reason": None,
        }

    # ---- rotate ---------------------------------------------------

    def rotate_key(
        self,
        *,
        api_key_id: Any,
        rotated_by: Any = None,
        note: Any = None,
        prefix: Any = None,
        nbytes: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        """Revoke an existing key and mint a fresh one under the same name.

        The returned payload includes ``old_api_key_id`` (now revoked),
        ``new_api_key_id``, and ``plaintext`` (shown once). Raises
        ``ValueError`` if the key is unknown or already revoked — rotate
        is only meaningful for active keys.
        """
        kid = _norm_str(api_key_id)
        if kid is None:
            raise ValueError(ERR_API_KEY_ID_REQUIRED)
        col = self.db.get_collection(self.KEYS_COLLECTION)
        existing = col.find_one({"api_key_id": kid})
        tid, nm = _validate_rotate_existing(existing, kid)
        revoker = _norm_str(rotated_by)
        now_dt = _to_utc(now) or _utcnow()
        # revoke the old key in-place
        col.update_one(
            {"api_key_id": kid},
            {
                "$set": {
                    "status": STATUS_REVOKED,
                    "revoked_at": _iso(now_dt),
                    "revoked_by": revoker,
                }
            },
        )
        # mint replacement; note defaults carry over unless caller overrides
        carried_note = _norm_str(note)
        if carried_note is None:
            carried_note = _norm_str(existing.get("note"))
        p = existing.get("prefix")
        chosen_prefix = _rotation_key_prefix(p, prefix)
        created = self.create_key(
            tenant_id=tid,
            name=nm + f"::rotated-{_iso(now_dt)}",  # avoid duplicate-name clash
            created_by=revoker,
            note=carried_note,
            prefix=chosen_prefix,
            nbytes=nbytes,
            now=now_dt,
        )
        # restore the original name on the new record (create_key already
        # checked for active duplicates before we revoked; that check
        # passed because the old record was still active, but we just
        # revoked it above, so the post-write rename is safe)
        col.update_one(
            {"api_key_id": created["api_key_id"]},
            {"$set": {"name": nm, "note": carried_note}},
        )
        record = _rotated_key_record(col, created)
        return {
            "rotated": True,
            "old_api_key_id": kid,
            "new_api_key_id": created["api_key_id"],
            "record": record,
            "plaintext": created["plaintext"],
        }

    # ---- summary --------------------------------------------------

    def summarize(
        self,
        *,
        tenant_id: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_keys(
            tenant_id=tenant_id,
            since=since,
            limit=self.MAX_LIST_LIMIT,
        )
        aggregate = default_summarize_keys(entries)
        aggregate["filter"] = {
            "tenant_id": _norm_str(tenant_id),
            "since": _iso(_to_utc(since)) if since is not None else None,
        }
        return aggregate
