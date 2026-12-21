"""Topic coverage gap analysis (ADR-009 deferred phase).

Analyses a topic distribution to surface:

- **Sparse topics** — topics below a caller-chosen QA threshold (with
  ``deficit = threshold - qa_count`` so the UI can rank "fix first").
- **Dominant topics** — top-N by qa_count with share-of-total.
- **Missing / unexpected topics** — if the caller supplies an
  ``expected_topics`` list, diff against the observed topic set.
- **Distribution shape** — Gini coefficient, Shannon entropy
  (+ normalised entropy in ``[0, 1]``), max-share, coverage ratio.

Pure data operation. No LLM, no embeddings, no BERTopic — safe against
the `databricks_langchain` import chain, mirrors the
``topic_similarity_service`` / ``graph_diff_service`` contract so
``FakeCollection`` tests run without a pipeline engine.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any, Dict, Iterable, List, Optional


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

    Mirrors ``topic_similarity_service._normalise_topics`` — accepts
    list of dicts, list of strings (qa_count=1), list of
    ``(name, count)`` tuples, or a bare ``{name: count}`` dict. Unknown
    shapes yield an empty list rather than raising so one bad entry
    in a large list doesn't refuse the whole analysis.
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
    out = []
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


def _sanitise_threshold(value: Any, default: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(v, 0)


def _sanitise_top_n(value: Any, default: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(v, 0)


def _sanitise_sample_size(value: Any) -> int:
    try:
        size = int(value)
    except (TypeError, ValueError):
        return 20
    return max(size, 0)


def _bounded(values: List[Any], sample_size: int) -> List[Any]:
    if sample_size <= 0:
        return []
    return values[:sample_size]


def _normalise_expected(expected: Any) -> Optional[List[str]]:
    if expected is None:
        return None
    if not isinstance(expected, (list, tuple, set)):
        return None
    out: List[str] = []
    seen: set = set()
    for entry in expected:
        if isinstance(entry, str) and entry.strip():
            name = entry.strip()
            if name not in seen:
                seen.add(name)
                out.append(name)
    return out


def _median(values: List[int]) -> float:
    if not values:
        return 0.0
    sv = sorted(values)
    n = len(sv)
    mid = n // 2
    if n % 2 == 1:
        return float(sv[mid])
    return round((sv[mid - 1] + sv[mid]) / 2, 4)


def _gini(counts: List[int]) -> float:
    """Gini coefficient over non-negative integer counts.

    Returns 0.0 for a perfectly even distribution (including empty /
    single topic) and approaches 1.0 when mass concentrates on one
    topic. Standard sorted-cumulative formula — avoids calling numpy
    so the service stays dep-free.
    """
    n = len(counts)
    if n == 0:
        return 0.0
    total = sum(counts)
    if total == 0 or n == 1:
        return 0.0
    sv = sorted(counts)
    cumulative = 0.0
    for i, v in enumerate(sv, start=1):
        cumulative += i * v
    gini = (2 * cumulative) / (n * total) - (n + 1) / n
    # Clamp because float imprecision can push just past [0, 1].
    if gini < 0.0:
        return 0.0
    if gini > 1.0:
        return 1.0
    return round(gini, 4)


def _shannon_entropy(counts: List[int]) -> float:
    total = sum(counts)
    if total <= 0:
        return 0.0
    h = 0.0
    for v in counts:
        if v <= 0:
            continue
        p = v / total
        h -= p * math.log(p)
    return round(h, 4)


def _sparse_topic_entries(
    counts_by_name: Dict[str, int],
    threshold: int,
) -> List[Dict[str, Any]]:
    if threshold <= 0:
        return []
    return sorted(
        [
            {"topic_name": name, "qa_count": cnt, "deficit": threshold - cnt}
            for name, cnt in counts_by_name.items()
            if cnt < threshold
        ],
        key=lambda d: (-d["deficit"], d["topic_name"]),
    )


def _dominant_topic_entries(
    counts_by_name: Dict[str, int],
    top_n: int,
    total_qas: int,
) -> List[Dict[str, Any]]:
    if top_n <= 0:
        return []
    dominant_all = sorted(
        counts_by_name.items(),
        key=lambda kv: (-kv[1], kv[0]),
    )[:top_n]
    return [
        {
            "topic_name": name,
            "qa_count": cnt,
            "share": round(cnt / total_qas, 4) if total_qas else 0.0,
        }
        for name, cnt in dominant_all
    ]


def _expected_topic_diff(
    expected_list: Optional[List[str]],
    counts_by_name: Dict[str, int],
) -> tuple[List[str], List[str]]:
    if expected_list is None:
        return [], []
    observed = set(counts_by_name.keys())
    expected_set = set(expected_list)
    return sorted(expected_set - observed), sorted(observed - expected_set)


def _topic_distribution_metrics(
    counts_list: List[int],
    total_topics: int,
    total_qas: int,
    threshold: int,
) -> Dict[str, Any]:
    gini = _gini(counts_list)
    entropy = _shannon_entropy(counts_list)
    max_entropy = math.log(total_topics) if total_topics > 1 else 0.0
    normalized_entropy = round(entropy / max_entropy, 4) if max_entropy > 0 else 0.0
    if total_topics and threshold > 0:
        coverage_ratio = round(
            sum(1 for cnt in counts_list if cnt >= threshold) / total_topics, 4,
        )
    elif total_topics and threshold == 0:
        coverage_ratio = 1.0
    else:
        coverage_ratio = 0.0
    max_share = round(max(counts_list) / total_qas, 4) if total_qas else 0.0
    return {
        "gini": gini,
        "entropy": entropy,
        "normalized_entropy": normalized_entropy,
        "coverage_ratio": coverage_ratio,
        "max_share": max_share,
    }


def _empty_result(
    min_qa_threshold: int,
    dominant_top_n: int,
    sample_size: int,
    has_expected: bool,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "total_topics": 0,
        "total_qas": 0,
        "mean_qas_per_topic": 0.0,
        "median_qas_per_topic": 0.0,
        "sparse_topics": [],
        "sparse_topic_count": 0,
        "dominant_topics": [],
        "dominant_topic_count": 0,
        "missing_expected": [],
        "missing_expected_count": 0,
        "unexpected_topics": [],
        "unexpected_topic_count": 0,
        "distribution": {
            "gini": 0.0,
            "entropy": 0.0,
            "normalized_entropy": 0.0,
            "coverage_ratio": 0.0,
            "max_share": 0.0,
        },
        "summary": {
            "min_qa_threshold": min_qa_threshold,
            "dominant_top_n": dominant_top_n,
            "has_expected_list": has_expected,
        },
        "sample_size": sample_size,
        "skipped_reason": reason,
    }


def default_topic_coverage_gap_analysis(
    topics: Any,
    *,
    min_qa_threshold: int = 5,
    dominant_top_n: int = 5,
    expected_topics: Any = None,
    sample_size: int = 20,
) -> Dict[str, Any]:
    """Analyse a topic distribution for coverage gaps.

    Args:
        topics: topic list — accepts dicts
            (``{topic_name, qa_count}``), plain strings, ``(name, count)``
            tuples, or a ``{name: count}`` dict. Unknown shapes degrade
            to an empty analysis with ``skipped_reason`` set.
        min_qa_threshold: a topic with ``qa_count < threshold`` is
            flagged as **sparse** with ``deficit = threshold - qa_count``.
            0 disables sparse detection. Negative values coerced to 0.
        dominant_top_n: number of top-by-qa_count topics to surface as
            **dominant** with share-of-total. 0 disables. Capped at the
            actual topic count in the response.
        expected_topics: optional list of topic names operators expect
            to see. When provided, ``missing_expected`` lists names in
            the expectation but not in ``topics``; ``unexpected_topics``
            lists names in ``topics`` but not in the expectation.
            Case-sensitive (matches ``topic_similarity_service`` exact-match
            convention). Blank / non-string entries filtered out.
        sample_size: cap on entries kept in each bounded list. 0 keeps
            counts accurate but returns no samples.

    Returns:
        JSON-serialisable dict with sparse/dominant/missing/unexpected
        buckets, distribution shape metrics, summary totals, and
        ``skipped_reason`` for degenerate inputs.
    """
    sample_cap = _sanitise_sample_size(sample_size)
    threshold = _sanitise_threshold(min_qa_threshold, default=5)
    top_n = _sanitise_top_n(dominant_top_n, default=5)
    expected_list = _normalise_expected(expected_topics)
    has_expected = expected_list is not None

    if topics is None:
        return _empty_result(threshold, top_n, sample_cap, has_expected, reason="input_missing")

    raw_list = _normalise_topics(topics)
    counts_by_name = _collapse_by_name(raw_list)

    if not counts_by_name:
        result = _empty_result(threshold, top_n, sample_cap, has_expected, reason=None)
        if expected_list:
            result["missing_expected"] = _bounded(expected_list, sample_cap)
            result["missing_expected_count"] = len(expected_list)
        return result

    total_topics = len(counts_by_name)
    total_qas = sum(counts_by_name.values())
    counts_list = list(counts_by_name.values())
    mean_qas = round(total_qas / total_topics, 4) if total_topics else 0.0
    median_qas = _median(counts_list)

    sparse_all = _sparse_topic_entries(counts_by_name, threshold)
    dominant_entries = _dominant_topic_entries(counts_by_name, top_n, total_qas)
    missing, unexpected = _expected_topic_diff(expected_list, counts_by_name)
    distribution = _topic_distribution_metrics(
        counts_list, total_topics, total_qas, threshold,
    )

    return {
        "total_topics": total_topics,
        "total_qas": total_qas,
        "mean_qas_per_topic": mean_qas,
        "median_qas_per_topic": median_qas,
        "sparse_topics": _bounded(sparse_all, sample_cap),
        "sparse_topic_count": len(sparse_all),
        "dominant_topics": _bounded(dominant_entries, sample_cap),
        "dominant_topic_count": len(dominant_entries),
        "missing_expected": _bounded(missing, sample_cap),
        "missing_expected_count": len(missing),
        "unexpected_topics": _bounded(unexpected, sample_cap),
        "unexpected_topic_count": len(unexpected),
        "distribution": distribution,
        "summary": {
            "min_qa_threshold": threshold,
            "dominant_top_n": top_n,
            "has_expected_list": has_expected,
        },
        "sample_size": sample_cap,
        "skipped_reason": None,
    }


class TopicCoverageService:
    """Load topic distributions from MongoDB and run coverage analysis."""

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

    def analyze_coverage_payload(
        self,
        topics: Any,
        *,
        min_qa_threshold: int = 5,
        dominant_top_n: int = 5,
        expected_topics: Any = None,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        return default_topic_coverage_gap_analysis(
            topics,
            min_qa_threshold=min_qa_threshold,
            dominant_top_n=dominant_top_n,
            expected_topics=expected_topics,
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
        counts: Counter = Counter()
        for doc in col.find(query, {"topic_name": 1}):
            name = doc.get("topic_name")
            if isinstance(name, str) and name.strip():
                counts[name.strip()] += 1
        return [{"topic_name": name, "qa_count": cnt} for name, cnt in counts.items()]

    def analyze_coverage_for_set(
        self,
        *,
        question_set_id: str,
        user_name: Optional[str] = None,
        min_qa_threshold: int = 5,
        dominant_top_n: int = 5,
        expected_topics: Any = None,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        if not isinstance(question_set_id, str) or not question_set_id.strip():
            raise ValueError("question_set_id must be a non-blank string")
        topics = self._load_topic_counts(question_set_id, user_name)
        result = default_topic_coverage_gap_analysis(
            topics,
            min_qa_threshold=min_qa_threshold,
            dominant_top_n=dominant_top_n,
            expected_topics=expected_topics,
            sample_size=sample_size,
        )
        result["question_set_id"] = question_set_id
        return result
