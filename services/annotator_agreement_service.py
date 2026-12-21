"""Inter-annotator agreement metrics (ADR-011 deferred phase).

Computes agreement between SME reviewers over the same Q/A pairs:

- **Percent agreement** (simple match rate across annotator pairs).
- **Cohen's κ** — pairwise, chance-corrected, best for 2 annotators.
- **Fleiss's κ** — multi-rater, chance-corrected, best for ≥2 raters
  where not every rater labelled every item.
- **Observed / expected agreement** — raw inputs to κ, useful for
  debugging low-κ situations where the marginal distribution is
  skewed (the "κ paradox").
- **Per-label distribution** — count of each label across the dataset
  for interpreting marginal skew.

Pure data operation — no LLM, no NumPy, stdlib only. Operates on a
list of review records shaped like::

    {"item_id": "qa-1", "annotator": "alice", "label": "approved"}

The service layer also knows how to pull these records from a
``reviews`` collection (or whatever collection_name you pass) so the
existing SME review workflow doesn't need to duplicate the wire
format.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import combinations
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ----------------------------------------------------------------------
# Input coercion
# ----------------------------------------------------------------------

def _coerce_reviews(payload: Any) -> Optional[List[Dict[str, Any]]]:
    """Accept a list of dicts or return None for obviously-bad input."""
    if payload is None:
        return None
    if isinstance(payload, list):
        return [p for p in payload if isinstance(p, dict)]
    return None


def _extract_triples(
    reviews: List[Dict[str, Any]],
) -> List[Tuple[str, str, str]]:
    """Build (item_id, annotator, label) tuples from raw dicts.

    Entries missing any of the three fields are silently dropped —
    same best-effort contract as the graph services (ADR-008/016).
    """
    out: List[Tuple[str, str, str]] = []
    for entry in reviews:
        item_id = entry.get("item_id")
        annotator = entry.get("annotator")
        label = entry.get("label")
        if item_id is None or annotator is None or label is None:
            continue
        item_id_s = str(item_id).strip()
        annotator_s = str(annotator).strip()
        label_s = str(label).strip()
        if not item_id_s or not annotator_s or not label_s:
            continue
        out.append((item_id_s, annotator_s, label_s))
    return out


def _sanitise_int(value: Any, default: int, floor: int = 0) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(v, floor)


# ----------------------------------------------------------------------
# Agreement computations
# ----------------------------------------------------------------------

def _percent_agreement_pairs(
    per_item: Dict[str, Dict[str, str]],
) -> Tuple[float, int, int]:
    """Return (observed_agreement, matching_pairs, total_pairs)."""
    matching = 0
    total = 0
    for annot_map in per_item.values():
        labels = list(annot_map.values())
        if len(labels) < 2:
            continue
        for a, b in combinations(labels, 2):
            total += 1
            if a == b:
                matching += 1
    if total == 0:
        return 0.0, 0, 0
    return round(matching / total, 4), matching, total


def _cohens_kappa(
    labels_a: List[str],
    labels_b: List[str],
    all_labels: List[str],
) -> Tuple[Optional[float], float, float]:
    """Compute Cohen's κ between two aligned label lists.

    Returns (kappa, observed, expected). ``kappa`` is None when the
    result is undefined (fewer than 2 overlapping items, or expected
    agreement == 1.0 which would divide by zero).
    """
    if len(labels_a) != len(labels_b) or len(labels_a) == 0:
        return None, 0.0, 0.0
    n = len(labels_a)
    observed = sum(1 for a, b in zip(labels_a, labels_b) if a == b) / n
    counter_a = Counter(labels_a)
    counter_b = Counter(labels_b)
    expected = sum(
        (counter_a.get(lbl, 0) / n) * (counter_b.get(lbl, 0) / n)
        for lbl in all_labels
    )
    if expected >= 1.0:
        return None, round(observed, 4), round(expected, 4)
    kappa = (observed - expected) / (1 - expected)
    return round(kappa, 4), round(observed, 4), round(expected, 4)


def _pairwise_cohens_kappa(
    per_item: Dict[str, Dict[str, str]],
    all_labels: List[str],
) -> Tuple[List[Dict[str, Any]], Optional[float]]:
    """Compute Cohen's κ for every annotator pair with ≥2 shared items.

    Returns (per_pair list, mean_kappa or None).
    """
    annotator_to_items: Dict[str, Dict[str, str]] = defaultdict(dict)
    for item_id, annot_map in per_item.items():
        for annotator, label in annot_map.items():
            annotator_to_items[annotator][item_id] = label

    pairs: List[Dict[str, Any]] = []
    annotators = sorted(annotator_to_items.keys())
    for a, b in combinations(annotators, 2):
        items_a = annotator_to_items[a]
        items_b = annotator_to_items[b]
        shared_ids = sorted(set(items_a) & set(items_b))
        if len(shared_ids) < 2:
            continue
        labels_a = [items_a[i] for i in shared_ids]
        labels_b = [items_b[i] for i in shared_ids]
        kappa, observed, expected = _cohens_kappa(labels_a, labels_b, all_labels)
        pairs.append({
            "annotator_a": a,
            "annotator_b": b,
            "shared_items": len(shared_ids),
            "observed_agreement": observed,
            "expected_agreement": expected,
            "kappa": kappa,
        })
    defined = [p["kappa"] for p in pairs if p["kappa"] is not None]
    mean_kappa = round(sum(defined) / len(defined), 4) if defined else None
    return pairs, mean_kappa


def _fleiss_kappa(
    per_item: Dict[str, Dict[str, str]],
    all_labels: List[str],
) -> Tuple[Optional[float], float, float]:
    """Fleiss's κ using only items rated by ≥2 annotators.

    Requires a fixed number of raters per item for the textbook
    formula, but the standard workaround when ratings are unbalanced
    is to compute per-item agreement with the item's own rater count
    and average. We use that variant.
    """
    usable = {
        item_id: annot_map
        for item_id, annot_map in per_item.items()
        if len(annot_map) >= 2
    }
    if not usable:
        return None, 0.0, 0.0

    # Marginal label proportions across all ratings in usable items.
    total_ratings = sum(len(m) for m in usable.values())
    label_totals: Counter = Counter()
    for m in usable.values():
        for lbl in m.values():
            label_totals[lbl] += 1
    p_bar_e = sum(
        (label_totals.get(lbl, 0) / total_ratings) ** 2
        for lbl in all_labels
    )

    # Per-item observed proportion agreement (Fleiss's P_i).
    item_agreements: List[float] = []
    for annot_map in usable.values():
        n_i = len(annot_map)
        if n_i < 2:
            continue
        counts = Counter(annot_map.values())
        p_i = (sum(c * c for c in counts.values()) - n_i) / (n_i * (n_i - 1))
        item_agreements.append(p_i)
    if not item_agreements:
        return None, 0.0, round(p_bar_e, 4)
    p_bar = sum(item_agreements) / len(item_agreements)

    if p_bar_e >= 1.0:
        return None, round(p_bar, 4), round(p_bar_e, 4)
    kappa = (p_bar - p_bar_e) / (1 - p_bar_e)
    return round(kappa, 4), round(p_bar, 4), round(p_bar_e, 4)


def _interpret_kappa(kappa: Optional[float]) -> str:
    """Landis & Koch (1977) benchmark bands."""
    if kappa is None:
        return "undefined"
    if kappa < 0:
        return "poor"
    if kappa < 0.2:
        return "slight"
    if kappa < 0.4:
        return "fair"
    if kappa < 0.6:
        return "moderate"
    if kappa < 0.8:
        return "substantial"
    return "almost_perfect"


def _empty_result(
    sample_size: int,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "annotator_count": 0,
        "item_count": 0,
        "labelled_item_count": 0,
        "rating_count": 0,
        "label_distribution": {},
        "annotators": [],
        "items_by_annotator_count": {},
        "pairwise_percent_agreement": 0.0,
        "pairwise_matching": 0,
        "pairwise_total": 0,
        "cohens_kappa_pairs": [],
        "mean_cohens_kappa": None,
        "fleiss_kappa": None,
        "fleiss_observed_agreement": 0.0,
        "fleiss_expected_agreement": 0.0,
        "interpretation": "undefined",
        "disagreement_items": [],
        "disagreement_item_count": 0,
        "sample_size": sample_size,
        "skipped_reason": reason,
    }


# ----------------------------------------------------------------------
# Pure function
# ----------------------------------------------------------------------

def default_annotator_agreement_analysis(
    reviews: Any,
    *,
    sample_size: int = 20,
) -> Dict[str, Any]:
    """Analyse inter-annotator agreement from a list of review records.

    Args:
        reviews: iterable of ``{"item_id", "annotator", "label"}``
            dicts. ``None`` or non-list payloads return an empty
            result with ``skipped_reason`` set.
        sample_size: cap on entries in ``disagreement_items`` (counts
            remain accurate). 0 keeps the count but returns no
            samples. Negative values coerced to 0.

    Returns:
        JSON-serialisable dict with percent-agreement, pairwise
        Cohen's κ, Fleiss's κ, marginal label distribution, and a
        bounded sample of disagreement items.
    """
    sample_cap = _sanitise_int(sample_size, default=20, floor=0)
    coerced = _coerce_reviews(reviews)
    if coerced is None:
        return _empty_result(sample_cap, reason="input_missing")
    triples = _extract_triples(coerced)
    if not triples:
        return _empty_result(sample_cap, reason=None)

    # Build per-item → {annotator: label}. A second rating from the
    # same annotator on the same item overwrites — matches the
    # "latest review wins" contract the existing bulk-update API uses.
    per_item: Dict[str, Dict[str, str]] = defaultdict(dict)
    label_counter: Counter = Counter()
    for item_id, annotator, label in triples:
        per_item[item_id][annotator] = label
        label_counter[label] += 1

    annotators_set: set = set()
    for annot_map in per_item.values():
        annotators_set.update(annot_map.keys())

    all_labels = sorted(label_counter.keys())
    items_with_multi_ratings = [
        item_id for item_id, m in per_item.items() if len(m) >= 2
    ]

    # Items-per-annotator-count histogram (e.g. {"1": 5, "2": 12, "3": 3}).
    items_by_annotator_count: Dict[str, int] = {}
    for annot_map in per_item.values():
        key = str(len(annot_map))
        items_by_annotator_count[key] = items_by_annotator_count.get(key, 0) + 1

    observed_percent, matching, total_pairs = _percent_agreement_pairs(per_item)
    pairwise_kappas, mean_kappa = _pairwise_cohens_kappa(per_item, all_labels)
    fleiss_k, fleiss_obs, fleiss_exp = _fleiss_kappa(per_item, all_labels)

    # Disagreement items: those with ≥2 ratings and ≥2 distinct labels.
    disagreement_all: List[Dict[str, Any]] = []
    for item_id in sorted(items_with_multi_ratings):
        annot_map = per_item[item_id]
        distinct_labels = set(annot_map.values())
        if len(distinct_labels) < 2:
            continue
        disagreement_all.append({
            "item_id": item_id,
            "rating_count": len(annot_map),
            "distinct_labels": sorted(distinct_labels),
            "annotators": sorted(annot_map.keys()),
        })

    # Primary interpretation follows Fleiss if defined, else mean Cohen.
    primary_kappa = fleiss_k if fleiss_k is not None else mean_kappa

    return {
        "annotator_count": len(annotators_set),
        "item_count": len(per_item),
        "labelled_item_count": len(items_with_multi_ratings),
        "rating_count": sum(len(m) for m in per_item.values()),
        "label_distribution": dict(sorted(label_counter.items())),
        "annotators": sorted(annotators_set),
        "items_by_annotator_count": items_by_annotator_count,
        "pairwise_percent_agreement": observed_percent,
        "pairwise_matching": matching,
        "pairwise_total": total_pairs,
        "cohens_kappa_pairs": pairwise_kappas,
        "mean_cohens_kappa": mean_kappa,
        "fleiss_kappa": fleiss_k,
        "fleiss_observed_agreement": fleiss_obs,
        "fleiss_expected_agreement": fleiss_exp,
        "interpretation": _interpret_kappa(primary_kappa),
        "disagreement_items": disagreement_all[:sample_cap] if sample_cap > 0 else [],
        "disagreement_item_count": len(disagreement_all),
        "sample_size": sample_cap,
        "skipped_reason": None,
    }


# ----------------------------------------------------------------------
# Service wrapper
# ----------------------------------------------------------------------

class AnnotatorAgreementService:
    """Load review records from MongoDB and compute IAA metrics."""

    def __init__(self, db=None, collection_name: Optional[str] = None):
        if db is None:
            from core.mongo_db import MongoDB
            self.db = MongoDB()
        else:
            self.db = db
        self.collection_name = collection_name or "reviews"

    def analyze_reviews_payload(
        self,
        reviews: Any,
        *,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        return default_annotator_agreement_analysis(
            reviews, sample_size=sample_size,
        )

    def analyze_reviews_for_set(
        self,
        *,
        question_set_id: str,
        topic_name: Optional[str] = None,
        sample_size: int = 20,
    ) -> Dict[str, Any]:
        if not isinstance(question_set_id, str) or not question_set_id.strip():
            raise ValueError("question_set_id must be a non-blank string")
        col = self.db.get_collection(self.collection_name)
        query: Dict[str, Any] = {"question_set_id": question_set_id}
        if topic_name is not None:
            if not isinstance(topic_name, str) or not topic_name.strip():
                raise ValueError("topic_name must be a non-blank string when supplied")
            query["topic_name"] = topic_name
        docs = list(col.find(
            query,
            {"item_id": 1, "annotator": 1, "label": 1},
        ))
        result = default_annotator_agreement_analysis(
            docs, sample_size=sample_size,
        )
        result["question_set_id"] = question_set_id
        if topic_name is not None:
            result["topic_name"] = topic_name
        return result
