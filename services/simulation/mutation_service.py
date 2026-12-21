"""Controlled mutation framework (ADR-015 deferred phase, iter 72).

Produces deterministic, seed-reproducible perturbations of natural-language
queries so agentic-RAG systems can be tested under controlled adversarial
and noise conditions. Mutation families intentionally cover low-cost
transformations that don't require an LLM:

  - ``typo``       : swap two adjacent letters in a chosen word
  - ``case``       : toggle case of a chosen word's first letter
  - ``punctuation``: drop trailing punctuation / add a terminal period
  - ``swap_words`` : swap two adjacent content words
  - ``filler``     : inject a conversational filler at a word boundary
  - ``synonym``    : swap a word via a small canned synonym map
  - ``negation``   : inject/remove "not" to flip polarity
  - ``whitespace`` : collapse or expand whitespace

Each mutation returns a record::

    {
      "kind": str,
      "source": str,          # the original text
      "mutated": str,         # the perturbed text
      "details": { ... },     # per-kind metadata (which word, offsets, …)
    }

Persistence: ``query_mutation_sets`` collection holds named bundles of
mutations so teams can replay adversarial sweeps across evaluation runs.

Stdlib-only (random, re, string, datetime, uuid, typing). Import-safe
without ``databricks_langchain``.
"""
from __future__ import annotations

import datetime as dt
import random
import re
import string
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

__all__ = [
    "default_apply_mutation",
    "default_apply_mutations",
    "default_summarize_mutations",
    "MutationService",
    "SUPPORTED_KINDS",
    "SYNONYM_MAP",
    "FILLERS",
]


# ---------------------------------------------------------------------------
# Taxonomy & static data
# ---------------------------------------------------------------------------

SUPPORTED_KINDS: Tuple[str, ...] = (
    "typo",
    "case",
    "punctuation",
    "swap_words",
    "filler",
    "synonym",
    "negation",
    "whitespace",
)

# Tiny canned synonym map — intentionally small, curated for tech/docs domain.
# Callers can override via the ``synonym_map`` parameter.
SYNONYM_MAP: Dict[str, Tuple[str, ...]] = {
    "start": ("begin", "kick off"),
    "stop": ("halt", "terminate"),
    "fast": ("quick", "rapid"),
    "slow": ("sluggish", "delayed"),
    "big": ("large", "sizable"),
    "small": ("tiny", "minor"),
    "good": ("great", "decent"),
    "bad": ("poor", "subpar"),
    "show": ("display", "render"),
    "get": ("fetch", "retrieve"),
    "make": ("create", "build"),
    "find": ("locate", "discover"),
    "use": ("leverage", "utilize"),
    "help": ("assist", "support"),
    "need": ("require", "want"),
    "want": ("need", "desire"),
    "work": ("function", "operate"),
    "broken": ("failing", "defective"),
    "fix": ("repair", "correct"),
    "login": ("sign in", "log on"),
    "logout": ("sign out", "log off"),
    "document": ("doc", "file"),
    "user": ("account holder", "member"),
    "configure": ("set up", "adjust"),
    "error": ("failure", "issue"),
    "set": ("configure", "assign"),
    "delete": ("remove", "erase"),
    "create": ("make", "build"),
    "update": ("modify", "change"),
    "save": ("store", "persist"),
    "request": ("ask", "query"),
}

FILLERS: Tuple[str, ...] = (
    "um",
    "uh",
    "like",
    "you know",
    "sort of",
    "kind of",
    "basically",
    "please",
    "honestly",
    "actually",
    "I mean",
)

_STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "of", "to", "in", "on", "at", "for", "by", "and", "or", "but",
    "if", "then", "so", "as", "that", "this", "these", "those",
    "i", "you", "he", "she", "it", "we", "they", "me", "him", "her", "us", "them",
    "do", "does", "did", "have", "has", "had",
    "can", "could", "will", "would", "should", "may", "might", "must",
    "my", "your", "his", "its", "our", "their",
}

_TERMINAL_PUNCT = {".", "?", "!"}


# ---------------------------------------------------------------------------
# Small utilities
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


def _mutation_set_list_query(
    *,
    name: Any = None,
    created_by: Any = None,
    since: Any = None,
) -> Dict[str, Any]:
    query: Dict[str, Any] = {}
    if name is not None and not _blank(name):
        if not isinstance(name, str):
            raise ValueError("name must be a string")
        query["name"] = name.strip()
    if created_by is not None and not _blank(created_by):
        if not isinstance(created_by, str):
            raise ValueError("created_by must be a string")
        query["created_by"] = created_by.strip()
    if since is not None:
        since_dt = _to_utc(since)
        if since_dt is None:
            raise ValueError(f"since could not be parsed: {since!r}")
        query["created_at"] = {"$gte": _iso(since_dt)}
    return query


def _clamp_list_limit(limit: Any, *, default: int = 50, maximum: int = 500) -> int:
    try:
        lim = int(limit) if limit is not None else default
    except (TypeError, ValueError):
        lim = default
    if lim < 1:
        lim = 1
    if lim > maximum:
        lim = maximum
    return lim


def _aggregate_mutation_entries(entries: List[Dict[str, Any]]) -> Dict[str, Any]:
    totals = {"sets": 0, "originals": 0, "mutations": 0}
    by_kind: Dict[str, int] = {}
    by_creator: Dict[str, int] = {}
    for item in entries:
        totals["sets"] += 1
        totals["originals"] += int(item.get("original_count") or 0)
        totals["mutations"] += int(item.get("mutation_count") or 0)
        s = item.get("summary") or {}
        for k, v in (s.get("by_kind") or {}).items():
            by_kind[k] = by_kind.get(k, 0) + int(v or 0)
        cb = item.get("created_by")
        if isinstance(cb, str) and cb.strip():
            by_creator[cb] = by_creator.get(cb, 0) + 1
    return {
        "totals": totals,
        "by_kind": dict(sorted(by_kind.items())),
        "by_creator": dict(sorted(by_creator.items())),
    }


def _tokenize(text: str) -> List[Tuple[int, int, str]]:
    """Return list of (start, end, word) for every word in *text*."""
    return [(m.start(), m.end(), m.group()) for m in re.finditer(r"[A-Za-z']+", text)]


def _pick_word_index(
    words: List[Tuple[int, int, str]],
    *,
    rng: random.Random,
    predicate: Callable[[str], bool],
) -> Optional[int]:
    candidates = [i for i, (_, _, w) in enumerate(words) if predicate(w)]
    if not candidates:
        return None
    return rng.choice(candidates)


def _splice(text: str, start: int, end: int, replacement: str) -> str:
    return text[:start] + replacement + text[end:]


# ---------------------------------------------------------------------------
# Individual mutation kinds (pure)
# ---------------------------------------------------------------------------

def _mutate_typo(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    words = _tokenize(text)
    idx = _pick_word_index(words, rng=rng, predicate=lambda w: len(w) >= 4)
    if idx is None:
        return None
    start, end, word = words[idx]
    pos = rng.randrange(len(word) - 1)
    chars = list(word)
    chars[pos], chars[pos + 1] = chars[pos + 1], chars[pos]
    new_word = "".join(chars)
    mutated = _splice(text, start, end, new_word)
    return {
        "kind": "typo",
        "source": text,
        "mutated": mutated,
        "details": {"word": word, "replacement": new_word, "swap_index": pos},
    }


def _mutate_case(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    words = _tokenize(text)
    idx = _pick_word_index(words, rng=rng, predicate=lambda w: w.isalpha())
    if idx is None:
        return None
    start, end, word = words[idx]
    if word[0].islower():
        new_word = word[0].upper() + word[1:]
    else:
        new_word = word[0].lower() + word[1:]
    mutated = _splice(text, start, end, new_word)
    return {
        "kind": "case",
        "source": text,
        "mutated": mutated,
        "details": {"word": word, "replacement": new_word},
    }


def _mutate_punctuation(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    stripped = text.rstrip()
    trailing_ws = text[len(stripped):]
    if stripped and stripped[-1] in _TERMINAL_PUNCT:
        mutated = stripped[:-1] + trailing_ws
        details = {"action": "drop", "removed": stripped[-1]}
    elif stripped:
        mutated = stripped + "." + trailing_ws
        details = {"action": "add", "added": "."}
    else:
        return None
    return {
        "kind": "punctuation",
        "source": text,
        "mutated": mutated,
        "details": details,
    }


def _mutate_swap_words(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    words = _tokenize(text)
    if len(words) < 2:
        return None
    pairs: List[int] = []
    for i in range(len(words) - 1):
        if words[i][2].lower() in _STOPWORDS or words[i + 1][2].lower() in _STOPWORDS:
            continue
        pairs.append(i)
    if not pairs:
        pairs = list(range(len(words) - 1))  # fall back: swap anyway
    i = rng.choice(pairs)
    a_start, a_end, a_word = words[i]
    b_start, b_end, b_word = words[i + 1]
    # Splice right-to-left so the earlier offsets stay valid.
    mutated = _splice(text, b_start, b_end, a_word)
    mutated = _splice(mutated, a_start, a_end, b_word)
    return {
        "kind": "swap_words",
        "source": text,
        "mutated": mutated,
        "details": {"first": a_word, "second": b_word, "pair_index": i},
    }


def _mutate_filler(
    text: str,
    rng: random.Random,
    *,
    fillers: Iterable[str],
) -> Optional[Dict[str, Any]]:
    pool = [f for f in fillers if isinstance(f, str) and f.strip()]
    if not pool:
        return None
    words = _tokenize(text)
    if not words:
        filler = rng.choice(pool)
        return {
            "kind": "filler",
            "source": text,
            "mutated": (filler + " " + text).strip(),
            "details": {"filler": filler, "position": 0},
        }
    # Insert before a random word (position = that word's start).
    idx = rng.randrange(len(words))
    pos = words[idx][0]
    filler = rng.choice(pool)
    insertion = filler + " "
    mutated = text[:pos] + insertion + text[pos:]
    return {
        "kind": "filler",
        "source": text,
        "mutated": mutated,
        "details": {"filler": filler, "position": pos},
    }


def _mutate_synonym(
    text: str,
    rng: random.Random,
    *,
    synonym_map: Dict[str, Tuple[str, ...]],
) -> Optional[Dict[str, Any]]:
    words = _tokenize(text)
    candidates = [
        (i, w[2]) for i, w in enumerate(words)
        if w[2].lower() in synonym_map and synonym_map[w[2].lower()]
    ]
    if not candidates:
        return None
    i, word = rng.choice(candidates)
    start, end, _ = words[i]
    pool = synonym_map[word.lower()]
    replacement = rng.choice(pool)
    # Preserve capitalisation of the first letter.
    if word and word[0].isupper() and replacement and replacement[0].islower():
        replacement = replacement[0].upper() + replacement[1:]
    mutated = _splice(text, start, end, replacement)
    return {
        "kind": "synonym",
        "source": text,
        "mutated": mutated,
        "details": {"word": word, "replacement": replacement},
    }


def _mutate_negation(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    lower = text.lower()
    if " not " in lower:
        idx = lower.index(" not ")
        mutated = text[:idx] + text[idx + 4:]
        mutated = re.sub(r"\s{2,}", " ", mutated)
        return {
            "kind": "negation",
            "source": text,
            "mutated": mutated,
            "details": {"action": "remove", "token": "not"},
        }
    m = re.search(r"\b(is|are|was|were|can|could|should|would|will|do|does|did|has|have|had|may|might|must)\b", text, re.IGNORECASE)
    if not m:
        return None
    insert_at = m.end()
    mutated = text[:insert_at] + " not" + text[insert_at:]
    return {
        "kind": "negation",
        "source": text,
        "mutated": mutated,
        "details": {"action": "insert", "after": m.group(), "position": insert_at},
    }


def _mutate_whitespace(text: str, rng: random.Random) -> Optional[Dict[str, Any]]:
    # Randomly collapse or expand whitespace at a random space location.
    positions = [i for i, ch in enumerate(text) if ch == " "]
    if not positions:
        return None
    pos = rng.choice(positions)
    action = rng.choice(("double", "collapse"))
    if action == "double":
        mutated = text[:pos] + "  " + text[pos + 1:]
        details = {"action": "double_space", "position": pos}
    else:
        # Collapse: drop a random single space (merging the words).
        mutated = text[:pos] + text[pos + 1:]
        details = {"action": "collapse_space", "position": pos}
    return {
        "kind": "whitespace",
        "source": text,
        "mutated": mutated,
        "details": details,
    }


_DISPATCH: Dict[str, Callable[..., Optional[Dict[str, Any]]]] = {
    "typo": _mutate_typo,
    "case": _mutate_case,
    "punctuation": _mutate_punctuation,
    "swap_words": _mutate_swap_words,
    "filler": _mutate_filler,
    "synonym": _mutate_synonym,
    "negation": _mutate_negation,
    "whitespace": _mutate_whitespace,
}


# ---------------------------------------------------------------------------
# Pure orchestration helpers
# ---------------------------------------------------------------------------

def default_apply_mutation(
    text: str,
    kind: str,
    *,
    seed: Any = None,
    synonym_map: Optional[Dict[str, Tuple[str, ...]]] = None,
    fillers: Optional[Iterable[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Apply one mutation of ``kind`` to ``text``.

    Returns ``None`` if the mutation is not applicable (e.g. synonym swap
    on text that contains no words in the synonym map).
    """
    if not isinstance(text, str) or not text.strip():
        return None
    if kind not in _DISPATCH:
        raise ValueError(f"unsupported mutation kind: {kind!r}")
    rng = random.Random(seed)
    smap = synonym_map if synonym_map is not None else SYNONYM_MAP
    flist = tuple(fillers) if fillers is not None else FILLERS
    fn = _DISPATCH[kind]
    if kind == "filler":
        return fn(text, rng, fillers=flist)
    if kind == "synonym":
        return fn(text, rng, synonym_map=smap)
    return fn(text, rng)


def default_apply_mutations(
    text: str,
    *,
    kinds: Iterable[str] = SUPPORTED_KINDS,
    seed: Any = None,
    synonym_map: Optional[Dict[str, Tuple[str, ...]]] = None,
    fillers: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    """Apply every kind in ``kinds`` to ``text`` and return applicable records.

    Kinds that cannot be applied are silently skipped.
    """
    ordered: List[str] = []
    seen: set = set()
    for k in kinds:
        if not isinstance(k, str):
            continue
        kk = k.strip().lower()
        if kk and kk in _DISPATCH and kk not in seen:
            ordered.append(kk)
            seen.add(kk)
    out: List[Dict[str, Any]] = []
    for i, k in enumerate(ordered):
        sub_seed = f"{seed}:{i}" if seed is not None else None
        result = default_apply_mutation(
            text,
            k,
            seed=sub_seed,
            synonym_map=synonym_map,
            fillers=fillers,
        )
        if result is not None:
            out.append(result)
    return out


def default_summarize_mutations(
    mutations: Optional[Iterable[Dict[str, Any]]],
) -> Dict[str, Any]:
    """Aggregate counts across a flat list of mutation records."""
    total = 0
    by_kind: Dict[str, int] = {}
    unique_sources: set = set()
    for row in mutations or []:
        if not isinstance(row, dict):
            continue
        total += 1
        kind = row.get("kind")
        if isinstance(kind, str):
            by_kind[kind] = by_kind.get(kind, 0) + 1
        src = row.get("source")
        if isinstance(src, str) and src.strip():
            unique_sources.add(src.strip())
    return {
        "total": total,
        "by_kind": dict(sorted(by_kind.items())),
        "unique_source_count": len(unique_sources),
    }


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class MutationService:
    """Controlled mutation sweeps for simulation-based robustness testing.

    Collection:
      - ``query_mutation_sets`` : persisted named bundles
    """

    SETS_COLLECTION = "query_mutation_sets"
    DEFAULT_KINDS: Tuple[str, ...] = SUPPORTED_KINDS

    def __init__(self, db: Any = None) -> None:
        if db is None:
            from core.mongo_db import MongoDB  # local import to stay lazy

            self.db = MongoDB()
        else:
            self.db = db

    # ---- single / batch mutation (live, no persistence) -----------

    def mutate_single(
        self,
        *,
        text: Any,
        kinds: Any = None,
        seed: Any = None,
        synonym_map: Any = None,
        fillers: Any = None,
    ) -> Dict[str, Any]:
        if _blank(text) or not isinstance(text, str):
            raise ValueError("text is required and must be a non-empty string")
        kinds_list = self._coerce_kinds(kinds)
        smap = self._coerce_synonym_map(synonym_map)
        flist = self._coerce_fillers(fillers)
        mutations = default_apply_mutations(
            text,
            kinds=kinds_list,
            seed=seed,
            synonym_map=smap,
            fillers=flist,
        )
        return {
            "source": text,
            "kinds": kinds_list,
            "seed": seed,
            "mutations": mutations,
            "summary": default_summarize_mutations(mutations),
        }

    def mutate_batch(
        self,
        *,
        items: Any,
        kinds: Any = None,
        seed: Any = None,
        synonym_map: Any = None,
        fillers: Any = None,
    ) -> Dict[str, Any]:
        if not isinstance(items, (list, tuple)) or not items:
            raise ValueError("items must be a non-empty list of strings")
        kinds_list = self._coerce_kinds(kinds)
        smap = self._coerce_synonym_map(synonym_map)
        flist = self._coerce_fillers(fillers)
        results: List[Dict[str, Any]] = []
        flat: List[Dict[str, Any]] = []
        for idx, raw in enumerate(items):
            if _blank(raw) or not isinstance(raw, str):
                results.append({
                    "index": idx,
                    "source": raw,
                    "skipped_reason": "blank_or_non_string",
                    "mutations": [],
                })
                continue
            sub_seed = f"{seed}:{idx}" if seed is not None else None
            mutations = default_apply_mutations(
                raw,
                kinds=kinds_list,
                seed=sub_seed,
                synonym_map=smap,
                fillers=flist,
            )
            results.append({
                "index": idx,
                "source": raw,
                "mutations": mutations,
                "skipped_reason": None,
            })
            flat.extend(mutations)
        return {
            "count": len(items),
            "kinds": kinds_list,
            "seed": seed,
            "results": results,
            "summary": default_summarize_mutations(flat),
        }

    # ---- persistence ----------------------------------------------

    def save_mutation_set(
        self,
        *,
        name: Any,
        items: Any,
        kinds: Any = None,
        seed: Any = None,
        synonym_map: Any = None,
        fillers: Any = None,
        created_by: Any = None,
        note: Any = None,
        now: Any = None,
    ) -> Dict[str, Any]:
        if _blank(name) or not isinstance(name, str):
            raise ValueError("name is required")
        batch = self.mutate_batch(
            items=items,
            kinds=kinds,
            seed=seed,
            synonym_map=synonym_map,
            fillers=fillers,
        )
        set_id = str(uuid.uuid4())
        now_dt = _to_utc(now) or _utcnow()
        doc = {
            "set_id": set_id,
            "name": name.strip(),
            "note": note.strip() if isinstance(note, str) and note.strip() else None,
            "created_by": (
                created_by.strip()
                if isinstance(created_by, str) and created_by.strip()
                else None
            ),
            "created_at": _iso(now_dt),
            "kinds": batch["kinds"],
            "seed": seed,
            "original_count": batch["count"],
            "mutation_count": batch["summary"]["total"],
            "results": batch["results"],
            "summary": batch["summary"],
        }
        self.db.get_collection(self.SETS_COLLECTION).insert_one(dict(doc))
        return {"saved": True, "set_id": set_id, "mutation_set": doc}

    def list_mutation_sets(
        self,
        *,
        name: Any = None,
        created_by: Any = None,
        since: Any = None,
        limit: Any = 50,
    ) -> List[Dict[str, Any]]:
        query = _mutation_set_list_query(name=name, created_by=created_by, since=since)
        lim = _clamp_list_limit(limit)
        docs = list(self.db.get_collection(self.SETS_COLLECTION).find(query))
        docs = [
            {k: v for k, v in d.items() if k != "_id"}
            for d in docs
            if isinstance(d, dict)
        ]
        docs.sort(key=lambda d: d.get("created_at") or "", reverse=True)
        return docs[:lim]

    def get_mutation_set(self, *, set_id: Any) -> Optional[Dict[str, Any]]:
        if _blank(set_id) or not isinstance(set_id, str):
            raise ValueError("set_id is required")
        doc = self.db.get_collection(self.SETS_COLLECTION).find_one(
            {"set_id": set_id.strip()}
        )
        if doc is None:
            return None
        return {k: v for k, v in doc.items() if k != "_id"}

    def delete_mutation_set(self, *, set_id: Any) -> Dict[str, Any]:
        if _blank(set_id) or not isinstance(set_id, str):
            raise ValueError("set_id is required")
        sid = set_id.strip()
        existing = self.db.get_collection(self.SETS_COLLECTION).find_one({"set_id": sid})
        if existing is None:
            return {"deleted": False, "set_id": sid, "skipped_reason": "not_found"}
        self.db.get_collection(self.SETS_COLLECTION).delete_one({"set_id": sid})
        return {"deleted": True, "set_id": sid, "skipped_reason": None}

    def summarize(
        self,
        *,
        name: Any = None,
        created_by: Any = None,
        since: Any = None,
    ) -> Dict[str, Any]:
        entries = self.list_mutation_sets(
            name=name, created_by=created_by, since=since, limit=500
        )
        aggregated = _aggregate_mutation_entries(entries)
        return {
            **aggregated,
            "filter": {
                "name": name.strip() if isinstance(name, str) and name.strip() else None,
                "created_by": (
                    created_by.strip()
                    if isinstance(created_by, str) and created_by.strip()
                    else None
                ),
                "since": _iso(_to_utc(since)) if since is not None else None,
            },
        }

    # ---- helpers --------------------------------------------------

    def _coerce_kinds(self, raw: Any) -> List[str]:
        if raw is None:
            return list(self.DEFAULT_KINDS)
        if isinstance(raw, str):
            items = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            raise ValueError("kinds must be a string or iterable of strings")
        out: List[str] = []
        seen: set = set()
        for item in items:
            if not isinstance(item, str):
                continue
            t = item.strip().lower()
            if not t or t in seen:
                continue
            if t not in _DISPATCH:
                raise ValueError(
                    f"unsupported mutation kind: {item!r} (allowed: {', '.join(SUPPORTED_KINDS)})"
                )
            seen.add(t)
            out.append(t)
        if not out:
            raise ValueError("at least one mutation kind is required")
        return out

    def _coerce_synonym_map(
        self, raw: Any
    ) -> Dict[str, Tuple[str, ...]]:
        if raw is None:
            return SYNONYM_MAP
        if not isinstance(raw, dict):
            raise ValueError("synonym_map must be a dict of {word: [alternatives]}")
        out: Dict[str, Tuple[str, ...]] = {}
        for k, v in raw.items():
            if not isinstance(k, str) or not k.strip():
                continue
            if isinstance(v, str):
                alt = (v,)
            elif isinstance(v, (list, tuple, set)):
                alt = tuple(
                    s.strip() for s in v if isinstance(s, str) and s.strip()
                )
            else:
                continue
            if alt:
                out[k.strip().lower()] = alt
        return out

    def _coerce_fillers(self, raw: Any) -> Tuple[str, ...]:
        if raw is None:
            return FILLERS
        if isinstance(raw, str):
            items = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            raise ValueError("fillers must be a string or iterable of strings")
        out = tuple(s.strip() for s in items if isinstance(s, str) and s.strip())
        return out
