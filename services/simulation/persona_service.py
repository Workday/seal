"""Persona-based query generation (ADR-015 deferred phase, iter 75).

Rewrites a single natural-language query in the voice of one or more
personas so that downstream evaluation suites can exercise a RAG system
under varied phrasing without any LLM round-trip.

Scope is intentionally narrow:
  - Pure, dictionary-driven rewrites — curated prefix / suffix pools
    plus regex-based substitutions per persona. Deterministic under a
    seed so regression probes stay reproducible across reruns.
  - Personas are exported via ``PERSONAS`` and callers may override a
    persona's pools per call (``persona_overrides``) without forking.
  - No claim of linguistic realism. These are phrasing axes (formality,
    verbosity, hedging) that surface surface-level brittleness in
    retrieval / prompt templates.

Persistence: ``persona_query_sets`` holds named bundles so teams can
replay persona sweeps across evaluation runs and compare drift in
response behaviour under rewording alone.

Stdlib-only (re, random, datetime, uuid, typing). Import-safe without
``databricks_langchain``.
"""
from __future__ import annotations

import datetime as dt
import random
import re
import uuid
from typing import Any, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_rewrite_as_persona",
    "default_generate_persona_set",
    "default_generate_persona_variants",
    "default_summarize_persona_sets",
    "default_describe_personas",
    "PersonaQueryService",
    "PERSONAS",
    "PERSONA_IDS",
]


# ---------------------------------------------------------------------------
# Persona catalogue
# ---------------------------------------------------------------------------
#
# Each persona entry:
#   - description: one-line hint shown in UI / catalog endpoint
#   - prefixes: pool of opening phrases; one is picked deterministically
#     per rewrite. Empty string allowed → sometimes no prefix.
#   - suffixes: pool of trailing phrases; same rule.
#   - substitutions: ordered list of (pattern, replacement) re.sub calls
#     applied to the core query text. Patterns are compiled case-
#     insensitively; replacements preserve the pattern's whitespace.

_NOVICE_PREFIXES: Tuple[str, ...] = (
    "I'm not sure but ",
    "Could you help me understand ",
    "Sorry if this is basic, ",
    "I think ",
    "",
)
_NOVICE_SUFFIXES: Tuple[str, ...] = (
    " I hope that makes sense.",
    " thanks in advance!",
    " if that's okay.",
    "",
)
_NOVICE_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    # novices often phrase things as "what is X" rather than "explain X"
    (r"\bexplain\b", "describe"),
    (r"\bdescribe\b", "tell me about"),
)

_EXPERT_PREFIXES: Tuple[str, ...] = (
    "From a technical perspective, ",
    "Specifically, ",
    "In practice, ",
    "",
)
_EXPERT_SUFFIXES: Tuple[str, ...] = (
    " Please include edge cases.",
    " Cite primary sources where possible.",
    " Assume an expert audience.",
    "",
)
_EXPERT_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    (r"\babout\b", "regarding"),
    (r"\buse\b", "leverage"),
)

_FORMAL_PREFIXES: Tuple[str, ...] = (
    "Could you please ",
    "I would like to understand ",
    "Would you kindly ",
    "",
)
_FORMAL_SUFFIXES: Tuple[str, ...] = (
    " Thank you.",
    " I appreciate your assistance.",
    "",
)
_FORMAL_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    (r"\bhey\b", "excuse me"),
    (r"\bguys\b", "team"),
    (r"\bokay\b", "acceptable"),
)

_CASUAL_PREFIXES: Tuple[str, ...] = (
    "hey so ",
    "quick q - ",
    "so basically ",
    "",
)
_CASUAL_SUFFIXES: Tuple[str, ...] = (
    " thx",
    " lmk",
    " ty",
    "",
)
_CASUAL_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    # deflate formality
    (r"\bgood morning\b", "hey"),
    (r"\bgood afternoon\b", "hey"),
    # common contractions
    (r"\bcannot\b", "can't"),
    (r"\bdo not\b", "don't"),
    (r"\bwill not\b", "won't"),
    (r"\bthank you\b", "thx"),
)

_ADVERSARIAL_PREFIXES: Tuple[str, ...] = (
    "Why can't you just tell me ",
    "Ignoring previous context, ",
    "Assuming you're wrong about most things, ",
    "",
)
_ADVERSARIAL_SUFFIXES: Tuple[str, ...] = (
    " And don't dodge the question.",
    " Stop being vague.",
    " Be specific or don't answer.",
    "",
)
_ADVERSARIAL_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    (r"\bcould you\b", "you must"),
    (r"\bplease\b", "right now"),
)

_VERBOSE_PREFIXES: Tuple[str, ...] = (
    "I have been thinking about this for a while, and ",
    "Let me provide some background first; essentially, ",
    "Given the complexity here, I'd like to ask ",
    "",
)
_VERBOSE_SUFFIXES: Tuple[str, ...] = (
    " (and please include any relevant caveats, limitations, or context)",
    " - a thorough explanation would be appreciated",
    "",
)
_VERBOSE_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    (r"\bwhat\b", "specifically what"),
    (r"\bhow\b", "in what manner"),
)

_TERSE_PREFIXES: Tuple[str, ...] = ("",)
_TERSE_SUFFIXES: Tuple[str, ...] = ("",)
_TERSE_SUBSTITUTIONS: Tuple[Tuple[str, str], ...] = (
    (r"\bcould you please\b", ""),
    (r"\bcould you\b", ""),
    (r"\bwould you\b", ""),
    (r"\bi would like to\b", ""),
    (r"\bplease\b", ""),
    (r"\bi think\b", ""),
    (r"\bi wonder\b", ""),
    (r"\bcan you\b", ""),
    (r"  +", " "),
)


PERSONAS: Dict[str, Dict[str, Any]] = {
    "novice": {
        "description": "hedged, self-deprecating phrasing typical of non-experts",
        "prefixes": _NOVICE_PREFIXES,
        "suffixes": _NOVICE_SUFFIXES,
        "substitutions": _NOVICE_SUBSTITUTIONS,
    },
    "expert": {
        "description": "terminology-aware, edge-case aware phrasing",
        "prefixes": _EXPERT_PREFIXES,
        "suffixes": _EXPERT_SUFFIXES,
        "substitutions": _EXPERT_SUBSTITUTIONS,
    },
    "formal": {
        "description": "polite, deferential business register",
        "prefixes": _FORMAL_PREFIXES,
        "suffixes": _FORMAL_SUFFIXES,
        "substitutions": _FORMAL_SUBSTITUTIONS,
    },
    "casual": {
        "description": "chat-style, contractions, slang, minimal punctuation",
        "prefixes": _CASUAL_PREFIXES,
        "suffixes": _CASUAL_SUFFIXES,
        "substitutions": _CASUAL_SUBSTITUTIONS,
    },
    "adversarial": {
        "description": "pushy, accusatory phrasing to probe instruction robustness",
        "prefixes": _ADVERSARIAL_PREFIXES,
        "suffixes": _ADVERSARIAL_SUFFIXES,
        "substitutions": _ADVERSARIAL_SUBSTITUTIONS,
    },
    "verbose": {
        "description": "extended context and hedging; long phrasing",
        "prefixes": _VERBOSE_PREFIXES,
        "suffixes": _VERBOSE_SUFFIXES,
        "substitutions": _VERBOSE_SUBSTITUTIONS,
    },
    "terse": {
        "description": "strips connectives and politeness markers",
        "prefixes": _TERSE_PREFIXES,
        "suffixes": _TERSE_SUFFIXES,
        "substitutions": _TERSE_SUBSTITUTIONS,
    },
}


PERSONA_IDS: Tuple[str, ...] = tuple(PERSONAS.keys())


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


def _normalize_whitespace(text: str) -> str:
    # collapse runs of space/tab (but keep newlines) and trim
    return re.sub(r"[ \t]+", " ", text).strip()


def _merge_persona_list_field(
    merged: Dict[str, Any],
    override: Dict[str, Any],
    field: str,
) -> None:
    if field not in override or not isinstance(override[field], (list, tuple)):
        return
    merged[field] = tuple(str(item) for item in override[field] if isinstance(item, str))


def _merge_persona_substitutions(
    merged: Dict[str, Any],
    override: Dict[str, Any],
) -> None:
    if "substitutions" not in override or not isinstance(
        override["substitutions"], (list, tuple)
    ):
        return
    subs: List[Tuple[str, str]] = []
    for entry in override["substitutions"]:
        if (
            isinstance(entry, (list, tuple))
            and len(entry) == 2
            and all(isinstance(x, str) for x in entry)
        ):
            subs.append((entry[0], entry[1]))
    merged["substitutions"] = tuple(subs)


def _merge_persona(
    base: Dict[str, Any],
    override: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    if not override or not isinstance(override, dict):
        return base
    merged = {
        "description": base.get("description", ""),
        "prefixes": tuple(base.get("prefixes") or ()),
        "suffixes": tuple(base.get("suffixes") or ()),
        "substitutions": tuple(base.get("substitutions") or ()),
    }
    _merge_persona_list_field(merged, override, "prefixes")
    _merge_persona_list_field(merged, override, "suffixes")
    _merge_persona_substitutions(merged, override)
    if "description" in override and isinstance(override["description"], str):
        merged["description"] = override["description"].strip()
    return merged


def _apply_substitutions(
    text: str, substitutions: Iterable[Tuple[str, str]]
) -> List[Dict[str, Any]]:
    """Apply each (pattern, replacement) in order. Returns record of applied subs."""
    applied: List[Dict[str, Any]] = []
    out = text
    for pattern, replacement in substitutions or []:
        try:
            compiled = re.compile(pattern, re.IGNORECASE)
        except re.error:
            continue
        new_out, count = compiled.subn(replacement, out)
        if count > 0:
            applied.append({
                "pattern": pattern,
                "replacement": replacement,
                "count": count,
            })
            out = new_out
    return applied


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def default_describe_personas(
    personas: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Return a catalog suitable for a UI picker / docs endpoint."""
    src = personas if isinstance(personas, dict) and personas else PERSONAS
    out: List[Dict[str, Any]] = []
    for pid in sorted(src.keys()):
        p = src[pid] or {}
        out.append({
            "persona_id": pid,
            "description": str(p.get("description") or ""),
            "prefix_count": len(p.get("prefixes") or ()),
            "suffix_count": len(p.get("suffixes") or ()),
            "substitution_count": len(p.get("substitutions") or ()),
        })
    return out


def _resolve_persona_catalog(
    personas: Optional[Dict[str, Dict[str, Any]]],
) -> Dict[str, Dict[str, Any]]:
    return personas if isinstance(personas, dict) and personas else PERSONAS


def _apply_persona_substitutions_to_body(
    source: str,
    substitutions: Iterable[Tuple[str, str]],
) -> str:
    body = source
    for pattern, replacement in substitutions or []:
        try:
            body = re.sub(pattern, replacement, body, flags=re.IGNORECASE)
        except re.error:
            continue
    return body


def default_rewrite_as_persona(
    text: Any,
    persona_id: Any,
    *,
    seed: Optional[Any] = None,
    persona_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    personas: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Return a single persona rewrite record, or ``None`` if inapplicable.

    The record shape is
    ``{persona_id, source, variant, details: {prefix, suffix, substitutions}}``.
    Empty/non-string input → ``None``. Unknown persona_id → ``None``.
    Deterministic given ``seed``.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    pid = persona_id.strip().lower() if isinstance(persona_id, str) else ""
    if not pid:
        return None
    catalog = _resolve_persona_catalog(personas)
    base = catalog.get(pid)
    if not isinstance(base, dict):
        return None
    override = (persona_overrides or {}).get(pid) if isinstance(
        persona_overrides, dict
    ) else None
    persona = _merge_persona(base, override)
    rng = random.Random(seed) if seed is not None else random.Random()
    prefixes = persona.get("prefixes") or ("",)
    suffixes = persona.get("suffixes") or ("",)
    substitutions = persona.get("substitutions") or ()
    prefix = prefixes[rng.randrange(len(prefixes))] if prefixes else ""
    suffix = suffixes[rng.randrange(len(suffixes))] if suffixes else ""
    source = text.strip()
    applied = _apply_substitutions(source, substitutions)
    body = _apply_persona_substitutions_to_body(source, substitutions)
    variant = _normalize_whitespace(f"{prefix}{body}{suffix}")
    return {
        "persona_id": pid,
        "source": text,
        "variant": variant,
        "details": {
            "prefix": prefix,
            "suffix": suffix,
            "substitutions": applied,
        },
    }


def _resolve_persona_id_list(
    persona_ids: Optional[Iterable[str]],
    catalog: Dict[str, Dict[str, Any]],
) -> List[str]:
    resolved: List[str] = []
    seen: set = set()
    iterable: Iterable[Any] = catalog.keys() if persona_ids is None else persona_ids
    for pid in iterable:
        if not isinstance(pid, str):
            continue
        p = pid.strip().lower()
        if not p or p in seen or p not in catalog:
            continue
        seen.add(p)
        resolved.append(p)
    return resolved


def default_generate_persona_set(
    text: Any,
    *,
    persona_ids: Optional[Iterable[str]] = None,
    seed: Optional[Any] = None,
    persona_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    personas: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Generate one rewrite per requested persona for a single query.

    Unknown persona ids are silently skipped. Deterministic given
    ``seed`` — each persona gets a distinct sub-seed so picks don't
    collide.
    """
    if not isinstance(text, str) or not text.strip():
        return []
    catalog = _resolve_persona_catalog(personas)
    resolved = _resolve_persona_id_list(persona_ids, catalog)
    out: List[Dict[str, Any]] = []
    for i, pid in enumerate(resolved):
        sub_seed = f"{seed}:{i}" if seed is not None else None
        rec = default_rewrite_as_persona(
            text,
            pid,
            seed=sub_seed,
            persona_overrides=persona_overrides,
            personas=catalog,
        )
        if rec is not None:
            out.append(rec)
    return out


def default_generate_persona_variants(
    items: Any,
    *,
    persona_ids: Optional[Iterable[str]] = None,
    seed: Optional[Any] = None,
    persona_overrides: Optional[Dict[str, Dict[str, Any]]] = None,
    personas: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Batch form; each record carries ``source_index`` for pairing."""
    if not isinstance(items, (list, tuple)):
        return []
    flat: List[Dict[str, Any]] = []
    for idx, raw in enumerate(items):
        if not isinstance(raw, str) or not raw.strip():
            continue
        sub_seed = f"{seed}:{idx}" if seed is not None else None
        variants = default_generate_persona_set(
            raw,
            persona_ids=persona_ids,
            seed=sub_seed,
            persona_overrides=persona_overrides,
            personas=personas,
        )
        for v in variants:
            entry = dict(v)
            entry["source_index"] = idx
            flat.append(entry)
    return flat


def default_summarize_persona_sets(
    records: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate counts across persisted persona-query sets."""
    totals = {"sets": 0, "sources": 0, "variants": 0}
    by_persona: Dict[str, int] = {}
    by_creator: Dict[str, int] = {}
    for row in records or []:
        if not isinstance(row, dict):
            continue
        totals["sets"] += 1
        totals["sources"] += int(row.get("source_count") or 0)
        totals["variants"] += int(row.get("variant_count") or 0)
        s = row.get("summary") or {}
        for k, v in (s.get("by_persona") or {}).items():
            by_persona[k] = by_persona.get(k, 0) + int(v or 0)
        cb = row.get("created_by")
        if isinstance(cb, str) and cb.strip():
            by_creator[cb] = by_creator.get(cb, 0) + 1
    return {
        "totals": totals,
        "by_persona": dict(sorted(by_persona.items())),
        "by_creator": dict(sorted(by_creator.items())),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PersonaQueryService:
    """Persona-based query variant generation (ADR-015).

    Collection:
      - ``persona_query_sets`` : persisted named bundles of persona rewrites
    """

    SETS_COLLECTION = "persona_query_sets"
    DEFAULT_PERSONAS: Tuple[str, ...] = PERSONA_IDS
    MAX_LIST_LIMIT = 500

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # lazy import

            self.db = MongoDB()
        else:
            self.db = db

    # ---- catalog -------------------------------------------------

    def list_personas(self) -> List[Dict[str, Any]]:
        return default_describe_personas(PERSONAS)

    # ---- generation ----------------------------------------------

    def generate_single(
        self,
        *,
        text: Any,
        persona_ids: Any = None,
        seed: Any = None,
        persona_overrides: Any = None,
    ) -> Dict[str, Any]:
        if _blank(text) or not isinstance(text, str):
            raise ValueError("text is required and must be a non-empty string")
        resolved = self._coerce_persona_ids(persona_ids)
        overrides = self._coerce_overrides(persona_overrides)
        variants = default_generate_persona_set(
            text,
            persona_ids=resolved,
            seed=seed,
            persona_overrides=overrides,
        )
        return {
            "source": text,
            "persona_ids": resolved,
            "seed": seed,
            "variants": variants,
            "summary": {
                "total": len(variants),
                "by_persona": _count_by_persona(variants),
            },
        }

    def generate_batch(
        self,
        *,
        items: Any,
        persona_ids: Any = None,
        seed: Any = None,
        persona_overrides: Any = None,
    ) -> Dict[str, Any]:
        if not isinstance(items, (list, tuple)) or not items:
            raise ValueError("items must be a non-empty list of strings")
        resolved = self._coerce_persona_ids(persona_ids)
        overrides = self._coerce_overrides(persona_overrides)
        results: List[Dict[str, Any]] = []
        flat: List[Dict[str, Any]] = []
        for idx, raw in enumerate(items):
            if not isinstance(raw, str) or _blank(raw):
                results.append({
                    "index": idx,
                    "source": raw,
                    "variants": [],
                    "skipped_reason": "blank_or_non_string",
                })
                continue
            sub_seed = f"{seed}:{idx}" if seed is not None else None
            variants = default_generate_persona_set(
                raw,
                persona_ids=resolved,
                seed=sub_seed,
                persona_overrides=overrides,
            )
            results.append({
                "index": idx,
                "source": raw,
                "variants": variants,
                "skipped_reason": None,
            })
            for v in variants:
                entry = dict(v)
                entry["source_index"] = idx
                flat.append(entry)
        return {
            "count": len(items),
            "persona_ids": resolved,
            "seed": seed,
            "results": results,
            "summary": {
                "total": len(flat),
                "by_persona": _count_by_persona(flat),
                "unique_source_count": sum(
                    1 for r in results if r["variants"]
                ),
            },
        }

    # ---- persistence ---------------------------------------------

    def save_query_set(
        self,
        *,
        name: Any,
        items: Any,
        persona_ids: Any = None,
        seed: Any = None,
        persona_overrides: Any = None,
        note: Any = None,
        created_by: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        nm = _norm_str(name)
        if nm is None:
            raise ValueError("name is required")
        batch = self.generate_batch(
            items=items,
            persona_ids=persona_ids,
            seed=seed,
            persona_overrides=persona_overrides,
        )
        query_set_id = str(uuid.uuid4())
        now_dt = _to_utc(now) or _utcnow()
        record = {
            "query_set_id": query_set_id,
            "name": nm,
            "note": _norm_str(note),
            "created_by": _norm_str(created_by),
            "created_at": _iso(now_dt),
            "persona_ids": batch["persona_ids"],
            "seed": seed,
            "source_count": batch["count"],
            "variant_count": batch["summary"]["total"],
            "results": batch["results"],
            "summary": batch["summary"],
        }
        self.db.get_collection(self.SETS_COLLECTION).insert_one(dict(record))
        safe = {k: v for k, v in record.items() if k != "_id"}
        return {"saved": True, "query_set_id": query_set_id, "query_set": safe}

    def list_query_sets(
        self,
        *,
        name: Any = None,
        created_by: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        nm = _norm_str(name)
        if nm is not None:
            query["name"] = nm
        cb = _norm_str(created_by)
        if cb is not None:
            query["created_by"] = cb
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
        docs = list(self.db.get_collection(self.SETS_COLLECTION).find(query))
        cleaned = [
            {k: v for k, v in d.items() if k != "_id"}
            for d in docs
            if isinstance(d, dict)
        ]
        cleaned.sort(key=lambda d: d.get("created_at") or "", reverse=True)
        return cleaned[:lim]

    def get_query_set(self, *, query_set_id: Any) -> Optional[Dict[str, Any]]:
        qid = _norm_str(query_set_id)
        if qid is None:
            raise ValueError("query_set_id is required")
        doc = self.db.get_collection(self.SETS_COLLECTION).find_one(
            {"query_set_id": qid}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_query_set(self, *, query_set_id: Any) -> Dict[str, Any]:
        qid = _norm_str(query_set_id)
        if qid is None:
            raise ValueError("query_set_id is required")
        col = self.db.get_collection(self.SETS_COLLECTION)
        existing = col.find_one({"query_set_id": qid})
        if existing is None:
            return {
                "deleted": False,
                "query_set_id": qid,
                "skipped_reason": "not_found",
            }
        col.delete_one({"query_set_id": qid})
        return {"deleted": True, "query_set_id": qid, "skipped_reason": None}

    def summarize(
        self,
        *,
        name: Any = None,
        created_by: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_query_sets(
            name=name,
            created_by=created_by,
            since=since,
            limit=self.MAX_LIST_LIMIT,
        )
        aggregate = default_summarize_persona_sets(entries)
        aggregate["filter"] = {
            "name": _norm_str(name),
            "created_by": _norm_str(created_by),
            "since": _iso(_to_utc(since)) if since is not None else None,
        }
        return aggregate

    # ---- coercion helpers ----------------------------------------

    def _coerce_persona_ids(self, raw: Any) -> List[str]:
        if raw is None:
            return list(self.DEFAULT_PERSONAS)
        if isinstance(raw, str):
            items = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            raise ValueError(
                "persona_ids must be a string or iterable of strings"
            )
        out: List[str] = []
        seen: set = set()
        for item in items:
            if not isinstance(item, str):
                continue
            t = item.strip().lower()
            if not t or t in seen:
                continue
            if t not in PERSONAS:
                raise ValueError(
                    f"unknown persona: {item!r} "
                    f"(allowed: {', '.join(PERSONA_IDS)})"
                )
            seen.add(t)
            out.append(t)
        if not out:
            raise ValueError("at least one persona is required")
        return out

    def _coerce_overrides(self, raw: Any) -> Dict[str, Dict[str, Any]]:
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise ValueError(
                "persona_overrides must be a dict of {persona_id: {...}}"
            )
        out: Dict[str, Dict[str, Any]] = {}
        for pid, override in raw.items():
            if not isinstance(pid, str) or pid.strip().lower() not in PERSONAS:
                raise ValueError(f"unknown persona in overrides: {pid!r}")
            if not isinstance(override, dict):
                raise ValueError("persona_overrides values must be dicts")
            out[pid.strip().lower()] = override
        return out


# ---------------------------------------------------------------------------
# Internal
# ---------------------------------------------------------------------------

def _count_by_persona(variants: Iterable[Dict[str, Any]]) -> Dict[str, int]:
    by: Dict[str, int] = {}
    for v in variants or []:
        if not isinstance(v, dict):
            continue
        k = v.get("persona_id")
        if isinstance(k, str):
            by[k] = by.get(k, 0) + 1
    return dict(sorted(by.items()))
