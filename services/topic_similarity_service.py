"""Topic similarity / overlap detection (ADR-009 deferred phase).

Compares the topic distributions of two question sets (or two arbitrary
topic-count lists) and returns exact matches, token-overlap-based fuzzy
matches, and Jaccard/weighted similarity scores. Pure data operation —
no LLM, no embeddings, safe against the `databricks_langchain` import
chain.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional, Tuple


_TOKEN_RE = re.compile(r"[" + "A-Za-z0-9" + "]+")


def _tokenise(name: str) -> List[str]:
    """Lowercase token split — drops punctuation so "ML_models" ≈ "ml models"."""
    if not isinstance(name, str):
        return []
    return [t.lower() for t in _TOKEN_RE.findall(name)]


def _token_overlap(a_tokens: List[str], b_tokens: List[str]) -> float:
    if not a_tokens and not b_tokens:
        return 1.0
    if not a_tokens or not b_tokens:
        return 0.0
    set_a, set_b = set(a_tokens), set(b_tokens)
    return round(len(set_a & set_b) / len(set_a | set_b), 4)


def _jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    set_a, set_b = set(a), set(b)
    union = set_a | set_b
    if not union:
        return 1.0
    return round(len(set_a & set_b) / len(union), 4)


def _parse_topic_count(count: Any) -> int:
    try:
        count_int = int(count) if count is not None else 0
    except (TypeError, ValueError):
        count_int = 0
    return max(count_int, 0)


def _normalise_topic_dict_entry(name: Any, count: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(name, str) or not name.strip():
        return None
    return {"topic_name": name.strip(), "qa_count": _parse_topic_count(count)}


def _normalise_topic_list_entry(entry: Any) -> Optional[Dict[str, Any]]:
    if isinstance(entry, dict):
        name = entry.get("topic_name") or entry.get("name")
        count = entry.get("qa_count", entry.get("count", 0))
        if not isinstance(name, str) or not name.strip():
            return None
        return {"topic_name": name.strip(), "qa_count": _parse_topic_count(count)}
    if isinstance(entry, str) and entry.strip():
        return {"topic_name": entry.strip(), "qa_count": 1}
    if isinstance(entry, (list, tuple)) and len(entry) >= 2 and isinstance(entry[0], str):
        return {"topic_name": entry[0].strip(), "qa_count": _parse_topic_count(entry[1])}
    return None


def _normalise_topics(payload: Any) -> List[Dict[str, Any]]:
    """Collapse input to a list of ``{topic_name, qa_count}`` dicts.

    Accepts: list of dicts, list of strings (qa_count=1), list of
    ``(name, count)`` tuples, a ``Counter``/dict keyed by name. Anything
    else yields an empty list.
    """
    if payload is None:
        return []
    if isinstance(payload, dict) and not isinstance(payload, list):
        out: List[Dict[str, Any]] = []
        for name, count in payload.items():
            entry = _normalise_topic_dict_entry(name, count)
            if entry:
                out.append(entry)
        return out
    if not isinstance(payload, (list, tuple)):
        return []
    out: List[Dict[str, Any]] = []
    for entry in payload:
        normalised = _normalise_topic_list_entry(entry)
        if normalised:
            out.append(normalised)
    return out


def _collapse_by_name(topics: List[Dict[str, Any]]) -> Dict[str, int]:
    agg: Counter = Counter()
    for entry in topics:
        agg[entry["topic_name"]] += entry["qa_count"]
    return dict(agg)


def _empty_result(
    sample_size: int,
    token_overlap_threshold: float,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "exact_matches": [],
        "exact_match_count": 0,
        "similar_pairs": [],
        "similar_pair_count": 0,
        "only_in_a": [],
        "only_in_a_count": 0,
        "only_in_b": [],
        "only_in_b_count": 0,
        "similarity": {
            "name_jaccard": 0.0,
            "qa_weighted_overlap_a": 0.0,
            "qa_weighted_overlap_b": 0.0,
            "combined": 0.0,
        },
        "summary": {
            "a_topic_count": 0,
            "b_topic_count": 0,
            "a_qa_count": 0,
            "b_qa_count": 0,
        },
        "sample_size": sample_size,
        "token_overlap_threshold": token_overlap_threshold,
        "skipped_reason": reason,
    }


def _sanitise_sample_size(value: Any) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return 20
    return max(size, 0)


def _sanitise_threshold(value: Any) -> float:
    try:
        threshold = float(value)
    except (TypeError, ValueError):
        return 0.5
    if threshold < 0.0:
        return 0.0
    if threshold > 1.0:
        return 1.0
    return threshold


def _bounded(values: List[Any], sample_size: int) -> List[Any]:
    if sample_size <= 0:
        return []
    return values[:sample_size]


def default_topic_similarity(
    topics_a: Any,
    topics_b: Any,
    *,
    token_overlap_threshold: float = 0.5,
    sample_size: int = 20,
) -> Dict[str, Any]:
    """Compare two topic distributions.

    Args:
        topics_a: baseline topic list — accepts dicts
            (``{topic_name, qa_count}``), plain strings, ``(name, count)``
            tuples, or a ``{name: count}`` dict.
        topics_b: candidate topic list with the same shape accepted above.
        token_overlap_threshold: a non-exact name pair is flagged as a
            ``similar_pair`` when its token-set Jaccard is ``>=`` this
            value. Clamped to ``[0.0, 1.0]``.
        sample_size: cap on entries kept in each bounded list
            (``exact_matches``, ``similar_pairs``, ``only_in_a``,
            ``only_in_b``). Counts remain accurate.

    Returns:
        A JSON-serialisable dict with exact and fuzzy overlap, qa-count
        weighted overlap, ``name_jaccard``, and summary counts. ``None``
        or non-listish input produces an empty result with
        ``skipped_reason`` set.
    """
    sample_cap = _sanitise_sample_size(sample_size)
    threshold = _sanitise_threshold(token_overlap_threshold)

    if topics_a is None and topics_b is None:
        return _empty_result(sample_cap, threshold, reason="both_inputs_missing")

    a_list = _normalise_topics(topics_a)
    b_list = _normalise_topics(topics_b)

    a_counts = _collapse_by_name(a_list)
    b_counts = _collapse_by_name(b_list)

    a_names = set(a_counts)
    b_names = set(b_counts)
    a_total_qas = sum(a_counts.values())
    b_total_qas = sum(b_counts.values())

    # Exact matches by topic name (case-sensitive by design — MongoDB
    # topic_name strings are stored verbatim and operators expect
    # "Geography" vs "geography" to surface as a similar pair, not a match).
    exact_name_set = a_names & b_names
    exact_matches = sorted([
        {
            "topic_name": name,
            "a_qa_count": a_counts[name],
            "b_qa_count": b_counts[name],
        }
        for name in exact_name_set
    ], key=lambda x: x["topic_name"])

    only_a_names = sorted(a_names - b_names)
    only_b_names = sorted(b_names - a_names)

    # Fuzzy pairs: non-exact names with token overlap above threshold.
    a_tokens = {name: _tokenise(name) for name in only_a_names}
    b_tokens = {name: _tokenise(name) for name in only_b_names}

    similar_pairs: List[Dict[str, Any]] = []
    for a_name in only_a_names:
        best_pair = None
        best_score = -1.0
        for b_name in only_b_names:
            score = _token_overlap(a_tokens[a_name], b_tokens[b_name])
            if score >= threshold and score > best_score:
                best_score = score
                best_pair = (b_name, score)
        if best_pair is not None:
            b_name, score = best_pair
            similar_pairs.append({
                "a_topic_name": a_name,
                "b_topic_name": b_name,
                "a_qa_count": a_counts[a_name],
                "b_qa_count": b_counts[b_name],
                "token_overlap": score,
            })

    similar_pairs.sort(key=lambda p: (-p["token_overlap"], p["a_topic_name"]))

    similar_a = {p["a_topic_name"] for p in similar_pairs}
    similar_b = {p["b_topic_name"] for p in similar_pairs}
    filtered_only_a = [n for n in only_a_names if n not in similar_a]
    filtered_only_b = [n for n in only_b_names if n not in similar_b]

    only_in_a = [{"topic_name": n, "qa_count": a_counts[n]} for n in filtered_only_a]
    only_in_b = [{"topic_name": n, "qa_count": b_counts[n]} for n in filtered_only_b]

    name_jaccard = _jaccard(a_names, b_names)

    overlapping_qa_a = sum(a_counts[n] for n in exact_name_set) + sum(
        p["a_qa_count"] for p in similar_pairs
    )
    overlapping_qa_b = sum(b_counts[n] for n in exact_name_set) + sum(
        p["b_qa_count"] for p in similar_pairs
    )
    weighted_overlap_a = round(overlapping_qa_a / a_total_qas, 4) if a_total_qas else 0.0
    weighted_overlap_b = round(overlapping_qa_b / b_total_qas, 4) if b_total_qas else 0.0
    combined = round((name_jaccard + (weighted_overlap_a + weighted_overlap_b) / 2) / 2, 4)

    return {
        "exact_matches": _bounded(exact_matches, sample_cap),
        "exact_match_count": len(exact_matches),
        "similar_pairs": _bounded(similar_pairs, sample_cap),
        "similar_pair_count": len(similar_pairs),
        "only_in_a": _bounded(only_in_a, sample_cap),
        "only_in_a_count": len(only_in_a),
        "only_in_b": _bounded(only_in_b, sample_cap),
        "only_in_b_count": len(only_in_b),
        "similarity": {
            "name_jaccard": name_jaccard,
            "qa_weighted_overlap_a": weighted_overlap_a,
            "qa_weighted_overlap_b": weighted_overlap_b,
            "combined": combined,
        },
        "summary": {
            "a_topic_count": len(a_counts),
            "b_topic_count": len(b_counts),
            "a_qa_count": a_total_qas,
            "b_qa_count": b_total_qas,
        },
        "sample_size": sample_cap,
        "token_overlap_threshold": threshold,
        "skipped_reason": None,
    }


class TopicSimilarityService:
    """Load topic distributions from MongoDB and diff them."""

    def __init__(self, db=None, collection_name: Optional[str] = None):
        if db is None:
            from core.mongo_db import MongoDB
            self.db = MongoDB()
        else:
            self.db = db
        if collection_name:
            self.collection_name = collection_name
        else:
            try:
                from core import config as _cfg  # type: ignore
                self.collection_name = getattr(_cfg, "collection_name", "generated_qna")
            except Exception:
                self.collection_name = "generated_qna"

    def similarity_between_payloads(
        self,
        topics_a: Any,
        topics_b: Any,
        *,
        token_overlap_threshold: float = 0.5,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        return default_topic_similarity(
            topics_a,
            topics_b,
            token_overlap_threshold=token_overlap_threshold,
            sample_size=sample_size,
        )

    def _load_topic_counts(
        self,
        question_set_id: str,
        user_name: Optional[str],
    ) -> List[Dict[str, Any]]:
        col = self.db.get_collection(self.collection_name)
        query: Dict[str, Any] = {"question_set_id": question_set_id}
        if user_name:
            query["user_name"] = user_name
        # In-memory aggregation keeps FakeCollection-compatible; the
        # production collection usually has <10K docs per question_set.
        counts: Counter = Counter()
        for doc in col.find(query, {"topic_name": 1}):
            name = doc.get("topic_name")
            if isinstance(name, str) and name.strip():
                counts[name.strip()] += 1
        return [{"topic_name": name, "qa_count": cnt} for name, cnt in counts.items()]

    def similarity_between_sets(
        self,
        *,
        question_set_id_a: str,
        question_set_id_b: str,
        user_name: Optional[str] = None,
        token_overlap_threshold: float = 0.5,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        if not isinstance(question_set_id_a, str) or not question_set_id_a.strip():
            raise ValueError("question_set_id_a must be a non-blank string")
        if not isinstance(question_set_id_b, str) or not question_set_id_b.strip():
            raise ValueError("question_set_id_b must be a non-blank string")
        topics_a = self._load_topic_counts(question_set_id_a, user_name)
        topics_b = self._load_topic_counts(question_set_id_b, user_name)
        result = default_topic_similarity(
            topics_a,
            topics_b,
            token_overlap_threshold=token_overlap_threshold,
            sample_size=sample_size,
        )
        result["question_set_id_a"] = question_set_id_a
        result["question_set_id_b"] = question_set_id_b
        return result
