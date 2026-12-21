"""Statistical significance testing (ADR-015 deferred phase).

Pure-math inference over two numeric samples:

- **Welch's t-test** (default) — parametric, tolerates unequal
  variances, appropriate for metric scores (accuracy, relevancy, …)
  that are approximately continuous.
- **Mann-Whitney U test** — non-parametric, rank-based, more robust
  when distributions are skewed or scales are ordinal.
- **Two-proportion z-test** — for pass/fail, approved/rejected,
  binary counts. Requires sample_mode="proportion".
- **Bootstrap confidence interval** — percentile CI of the
  difference-of-means, useful alongside any of the above when sample
  size is small (but n>=2 per side).

Effect size is reported as Cohen's *d* for means, and as the
difference of proportions for the z-test. Interpretation uses the
small (<0.2) / medium (0.2–0.5) / large (>=0.8) bands from Cohen
(1988). Non-significant results include "observed difference" so the
UI can show "no statistical evidence of change (mean delta = +0.01,
95% CI includes 0)".

Stdlib only: `statistics`, `math`, `random`. No NumPy, no SciPy.
Matches iter 54-58 import-safety contract — the module is usable
without `databricks_langchain` being available at import time.
"""
from __future__ import annotations

import math
import random
import statistics
from typing import Any, Dict, List, Optional, Tuple


# ----------------------------------------------------------------------
# Input coercion
# ----------------------------------------------------------------------

def _coerce_samples(samples: Any) -> Optional[List[float]]:
    if not isinstance(samples, (list, tuple)):
        return None
    out: List[float] = []
    for v in samples:
        if isinstance(v, bool):
            out.append(1.0 if v else 0.0)
            continue
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if math.isfinite(v):
                out.append(float(v))
    return out


def _sanitise_float(
    value: Any,
    default: float,
    floor: Optional[float] = None,
    ceiling: Optional[float] = None,
) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    if floor is not None and v < floor:
        return floor
    if ceiling is not None and v > ceiling:
        return ceiling
    return v


def _sanitise_int(value: Any, default: int, floor: int = 0) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        return default
    return max(v, floor)


# ----------------------------------------------------------------------
# Normal / t distribution tails (Abramowitz & Stegun + series)
# ----------------------------------------------------------------------

def _normal_sf(z: float) -> float:
    """Two-sided survival function for standard normal."""
    # scipy-equivalent: 2 * norm.sf(abs(z))
    return math.erfc(abs(z) / math.sqrt(2.0))


def _t_sf_two_sided(t: float, df: float) -> float:
    """Two-sided p-value for Student's t."""
    # Use regularized incomplete beta: p = I(df/(df+t^2); df/2, 1/2)
    # Approximate via series — good enough for df >= 1 and |t| reasonable.
    if df <= 0 or not math.isfinite(t):
        return 1.0
    x = df / (df + t * t)
    return _regularized_incomplete_beta(x, df / 2.0, 0.5)


def _regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    """Numerical regularized incomplete beta I(x; a, b).

    Lentz's method for the continued fraction representation; accurate
    to ~1e-6 for the df ranges we see in practice.
    """
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    lbeta = math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)
    front = math.exp(
        math.log(x) * a + math.log(1.0 - x) * b - lbeta
    ) / a
    # Lentz's continued fraction
    fpmin = 1e-30
    max_iter = 200
    eps = 1e-10
    c = 1.0
    d = 1.0 - (a + b) * x / (a + 1.0)
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        # even step
        aa = (m * (b - m) * x) / ((a + m2 - 1.0) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        # odd step
        aa = -((a + m) * (a + b + m) * x) / ((a + m2) * (a + m2 + 1.0))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    return front * h


# ----------------------------------------------------------------------
# Effect size
# ----------------------------------------------------------------------

def _cohens_d(a: List[float], b: List[float]) -> Optional[float]:
    if len(a) < 2 or len(b) < 2:
        return None
    mean_a, mean_b = statistics.mean(a), statistics.mean(b)
    # Pooled standard deviation (Hedges-style with sample-variance weights).
    var_a, var_b = statistics.variance(a), statistics.variance(b)
    pooled = ((len(a) - 1) * var_a + (len(b) - 1) * var_b) / (len(a) + len(b) - 2)
    if pooled <= 0:
        return None
    return round((mean_a - mean_b) / math.sqrt(pooled), 4)


def _interpret_d(d: Optional[float]) -> str:
    if d is None:
        return "undefined"
    abs_d = abs(d)
    if abs_d < 0.2:
        return "negligible"
    if abs_d < 0.5:
        return "small"
    if abs_d < 0.8:
        return "medium"
    return "large"


# ----------------------------------------------------------------------
# Tests
# ----------------------------------------------------------------------

def _welch_t_test(
    a: List[float], b: List[float],
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (t_statistic, degrees_of_freedom, p_value) or Nones."""
    if len(a) < 2 or len(b) < 2:
        return None, None, None
    mean_a = statistics.mean(a)
    mean_b = statistics.mean(b)
    var_a = statistics.variance(a)
    var_b = statistics.variance(b)
    na, nb = len(a), len(b)
    if var_a == 0 and var_b == 0:
        # All values identical within each group; if means equal, no
        # signal; if not, infinite t — we cap the return instead.
        if mean_a == mean_b:
            return 0.0, float(na + nb - 2), 1.0
        return None, None, None
    se = math.sqrt(var_a / na + var_b / nb)
    if se == 0:
        return None, None, None
    t = (mean_a - mean_b) / se
    # Welch-Satterthwaite df
    num = (var_a / na + var_b / nb) ** 2
    denom = ((var_a / na) ** 2) / (na - 1) + ((var_b / nb) ** 2) / (nb - 1)
    df = num / denom if denom > 0 else float(na + nb - 2)
    p = _t_sf_two_sided(t, df)
    return round(t, 4), round(df, 4), round(p, 6)


def _rank_with_ties(values: List[Tuple[float, int]]) -> List[float]:
    """Return ranks (1-based, ties averaged)."""
    values_sorted = sorted(values, key=lambda x: x[0])
    n = len(values_sorted)
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and values_sorted[j + 1][0] == values_sorted[i][0]:
            j += 1
        avg_rank = (i + j + 2) / 2.0  # positions (i+1)..(j+1) averaged
        for k in range(i, j + 1):
            ranks[k] = avg_rank
        i = j + 1
    # Map back to original order
    out = [0.0] * n
    for rank_pos, (_, orig_idx) in enumerate(values_sorted):
        out[orig_idx] = ranks[rank_pos]
    return out


def _mann_whitney_u(
    a: List[float], b: List[float],
) -> Tuple[Optional[float], Optional[float]]:
    """Return (U_statistic, two-sided p_value) using normal approximation."""
    if not a or not b:
        return None, None
    na, nb = len(a), len(b)
    combined = [(v, i) for i, v in enumerate(a)] + [
        (v, na + i) for i, v in enumerate(b)
    ]
    ranks = _rank_with_ties(combined)
    r1 = sum(ranks[:na])
    u1 = r1 - na * (na + 1) / 2.0
    u2 = na * nb - u1
    u = min(u1, u2)

    n = na + nb
    # Tie correction
    tie_counter: Dict[float, int] = {}
    for v, _ in combined:
        tie_counter[v] = tie_counter.get(v, 0) + 1
    tie_sum = sum(t * (t * t - 1) for t in tie_counter.values())
    mean_u = na * nb / 2.0
    var_u = (na * nb / 12.0) * ((n + 1) - tie_sum / (n * (n - 1))) \
        if n > 1 else 0.0
    if var_u <= 0:
        return round(u, 4), 1.0
    # Continuity-corrected z
    if u > mean_u:
        continuity = 0.5
    elif u < mean_u:
        continuity = -0.5
    else:
        continuity = 0.0
    z = (u - mean_u + continuity) / math.sqrt(var_u)
    p = _normal_sf(z)
    return round(u, 4), round(p, 6)


def _two_proportion_z(
    successes_a: int, n_a: int,
    successes_b: int, n_b: int,
) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """Return (z_statistic, p_value, effect_size_pdiff)."""
    if n_a <= 0 or n_b <= 0:
        return None, None, None
    p_a = successes_a / n_a
    p_b = successes_b / n_b
    pooled = (successes_a + successes_b) / (n_a + n_b)
    if pooled <= 0 or pooled >= 1:
        # No variability — difference is either 0 or deterministic.
        if p_a == p_b:
            return 0.0, 1.0, 0.0
        return None, None, round(p_a - p_b, 4)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    if se == 0:
        return None, None, round(p_a - p_b, 4)
    z = (p_a - p_b) / se
    p = _normal_sf(z)
    return round(z, 4), round(p, 6), round(p_a - p_b, 4)


# ----------------------------------------------------------------------
# Bootstrap
# ----------------------------------------------------------------------

def _bootstrap_diff_ci(
    a: List[float], b: List[float],
    *,
    iterations: int,
    alpha: float,
    seed: int,
) -> Optional[Dict[str, float]]:
    if len(a) < 2 or len(b) < 2 or iterations < 100:
        return None
    rng = random.Random(seed)
    diffs: List[float] = []
    na, nb = len(a), len(b)
    for _ in range(iterations):
        sample_a = [a[rng.randrange(na)] for _ in range(na)]
        sample_b = [b[rng.randrange(nb)] for _ in range(nb)]
        diffs.append(statistics.mean(sample_a) - statistics.mean(sample_b))
    diffs.sort()
    lower_idx = int(math.floor((alpha / 2.0) * iterations))
    upper_idx = int(math.ceil((1 - alpha / 2.0) * iterations)) - 1
    lower_idx = max(0, min(lower_idx, iterations - 1))
    upper_idx = max(0, min(upper_idx, iterations - 1))
    return {
        "lower": round(diffs[lower_idx], 4),
        "upper": round(diffs[upper_idx], 4),
        "iterations": iterations,
        "alpha": round(alpha, 4),
    }


# ----------------------------------------------------------------------
# Pure function
# ----------------------------------------------------------------------

def _empty_result(
    test_type: str,
    alpha: float,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "test_type": test_type,
        "alpha": round(alpha, 4),
        "sample_a": {"n": 0, "mean": None, "stdev": None},
        "sample_b": {"n": 0, "mean": None, "stdev": None},
        "mean_difference": None,
        "test_statistic": None,
        "degrees_of_freedom": None,
        "p_value": None,
        "effect_size": None,
        "effect_size_interpretation": "undefined",
        "is_significant": False,
        "confidence_interval": None,
        "summary": "No result: insufficient input.",
        "skipped_reason": reason,
    }


def _apply_significance_test(
    effective_type: str,
    a: List[float],
    b: List[float],
) -> Dict[str, Any]:
    """Run the selected test and return statistic fields."""
    out: Dict[str, Any] = {
        "test_statistic": None,
        "degrees_of_freedom": None,
        "p_value": None,
        "effect_size": None,
        "effect_size_interpretation": "undefined",
    }
    if effective_type == "welch":
        t, df, p = _welch_t_test(a, b)
        out["test_statistic"] = t
        out["degrees_of_freedom"] = df
        out["p_value"] = p
        d = _cohens_d(a, b)
        out["effect_size"] = d
        out["effect_size_interpretation"] = _interpret_d(d)
    elif effective_type == "mann_whitney":
        u, p = _mann_whitney_u(a, b)
        out["test_statistic"] = u
        out["p_value"] = p
        d = _cohens_d(a, b)
        out["effect_size"] = d
        out["effect_size_interpretation"] = _interpret_d(d)
    else:
        successes_a = sum(1 for v in a if v != 0)
        successes_b = sum(1 for v in b if v != 0)
        z, p, pdiff = _two_proportion_z(successes_a, len(a), successes_b, len(b))
        out["test_statistic"] = z
        out["p_value"] = p
        out["effect_size"] = pdiff
        out["effect_size_interpretation"] = _interpret_d(
            pdiff * 2.0 if pdiff is not None else None
        )
    return out


def _maybe_apply_bootstrap_ci(
    result: Dict[str, Any],
    *,
    a: List[float],
    b: List[float],
    effective_type: str,
    bootstrap_iterations: int,
    bootstrap_seed: int,
    alpha_clean: float,
) -> None:
    if not bootstrap_iterations or effective_type not in {"welch", "mann_whitney"}:
        return
    iters = _sanitise_int(bootstrap_iterations, default=0, floor=0)
    if iters < 100:
        return
    result["confidence_interval"] = _bootstrap_diff_ci(
        a,
        b,
        iterations=iters,
        alpha=alpha_clean,
        seed=_sanitise_int(bootstrap_seed, default=42, floor=0),
    )


def default_significance_test(
    samples_a: Any,
    samples_b: Any,
    *,
    test_type: str = "auto",
    alpha: float = 0.05,
    sample_mode: str = "continuous",
    bootstrap_iterations: int = 0,
    bootstrap_seed: int = 42,
) -> Dict[str, Any]:
    """Run a two-sample significance test.

    Args:
        samples_a, samples_b: lists of numbers. For
            ``sample_mode="proportion"``, bool entries count as
            successes; ints/floats are treated as 0/1 via truthiness.
        test_type: ``"auto"`` (picks Welch's t), ``"welch"``,
            ``"mann_whitney"``, or ``"proportion"``. Unknown values
            fall back to ``"auto"``.
        alpha: significance threshold. Clamped to (0, 0.5).
        sample_mode: ``"continuous"`` (default) or ``"proportion"``.
            Forces ``test_type="proportion"`` when set.
        bootstrap_iterations: if >= 100, compute a bootstrap CI of the
            mean-difference. 0 disables.
        bootstrap_seed: RNG seed for reproducible bootstrap.

    Returns:
        JSON-serialisable dict with test statistic, p-value, effect
        size, interpretation, and (optional) bootstrap CI.
    """
    alpha_clean = _sanitise_float(alpha, default=0.05, floor=0.0001, ceiling=0.4999)
    test_type_clean = (
        test_type if test_type in {"auto", "welch", "mann_whitney", "proportion"}
        else "auto"
    )
    if sample_mode == "proportion":
        test_type_clean = "proportion"

    a = _coerce_samples(samples_a)
    b = _coerce_samples(samples_b)
    if a is None or b is None:
        return _empty_result(test_type_clean, alpha_clean, reason="input_missing")
    if len(a) == 0 and len(b) == 0:
        return _empty_result(test_type_clean, alpha_clean, reason="empty_samples")

    stats_a = _summary_stats(a)
    stats_b = _summary_stats(b)
    mean_diff = (
        round(stats_a["mean"] - stats_b["mean"], 4)
        if stats_a["mean"] is not None and stats_b["mean"] is not None
        else None
    )

    result: Dict[str, Any] = {
        "test_type": test_type_clean,
        "alpha": round(alpha_clean, 4),
        "sample_a": stats_a,
        "sample_b": stats_b,
        "mean_difference": mean_diff,
        "test_statistic": None,
        "degrees_of_freedom": None,
        "p_value": None,
        "effect_size": None,
        "effect_size_interpretation": "undefined",
        "is_significant": False,
        "confidence_interval": None,
        "summary": "",
        "skipped_reason": None,
    }

    if len(a) < 2 or len(b) < 2:
        result["skipped_reason"] = "insufficient_samples"
        result["summary"] = (
            f"Insufficient samples (n_a={len(a)}, n_b={len(b)}); "
            f"at least 2 per side required."
        )
        return result

    effective_type = "welch" if test_type_clean == "auto" else test_type_clean
    result.update(_apply_significance_test(effective_type, a, b))

    _maybe_apply_bootstrap_ci(
        result,
        a=a,
        b=b,
        effective_type=effective_type,
        bootstrap_iterations=bootstrap_iterations,
        bootstrap_seed=bootstrap_seed,
        alpha_clean=alpha_clean,
    )

    if result["p_value"] is not None:
        result["is_significant"] = result["p_value"] < alpha_clean

    result["summary"] = _summarise(result)
    return result


def _summary_stats(values: List[float]) -> Dict[str, Any]:
    if not values:
        return {"n": 0, "mean": None, "stdev": None}
    n = len(values)
    mean_v = round(statistics.mean(values), 4)
    if n < 2:
        return {"n": n, "mean": mean_v, "stdev": None}
    return {
        "n": n,
        "mean": mean_v,
        "stdev": round(statistics.stdev(values), 4),
    }


def _summarise(result: Dict[str, Any]) -> str:
    if result.get("skipped_reason"):
        return result["summary"] or f"Skipped: {result['skipped_reason']}."
    if result["p_value"] is None:
        return "Test undefined (likely zero variance in both samples)."
    sig = "significant" if result["is_significant"] else "not significant"
    delta = result["mean_difference"]
    ci = result["confidence_interval"]
    ci_fragment = (
        f" (95% CI [{ci['lower']}, {ci['upper']}])"
        if ci else ""
    )
    effect = result["effect_size_interpretation"]
    return (
        f"Mean difference = {delta}, p = {result['p_value']} "
        f"({sig} at α={result['alpha']}), effect = {effect}{ci_fragment}."
    )


# ----------------------------------------------------------------------
# Service wrapper
# ----------------------------------------------------------------------

class SignificanceTestService:
    """Run significance tests inline or against persisted evaluation runs."""

    def __init__(self, db=None, collection_name: Optional[str] = None):
        if db is None:
            from core.mongo_db import MongoDB
            self.db = MongoDB()
        else:
            self.db = db
        self.collection_name = collection_name or "evaluation_results"

    def run_test_payload(
        self,
        samples_a: Any,
        samples_b: Any,
        *,
        test_type: str = "auto",
        alpha: float = 0.05,
        sample_mode: str = "continuous",
        bootstrap_iterations: int = 0,
        bootstrap_seed: int = 42,
    ) -> Dict[str, Any]:
        return default_significance_test(
            samples_a, samples_b,
            test_type=test_type,
            alpha=alpha,
            sample_mode=sample_mode,
            bootstrap_iterations=bootstrap_iterations,
            bootstrap_seed=bootstrap_seed,
        )

    def compare_runs(
        self,
        *,
        run_id_a: str,
        run_id_b: str,
        metric: str,
        test_type: str = "auto",
        alpha: float = 0.05,
        sample_mode: str = "continuous",
        bootstrap_iterations: int = 0,
        bootstrap_seed: int = 42,
    ) -> Dict[str, Any]:
        if not isinstance(run_id_a, str) or not run_id_a.strip():
            raise ValueError("run_id_a must be a non-blank string")
        if not isinstance(run_id_b, str) or not run_id_b.strip():
            raise ValueError("run_id_b must be a non-blank string")
        if not isinstance(metric, str) or not metric.strip():
            raise ValueError("metric must be a non-blank string")
        col = self.db.get_collection(self.collection_name)
        samples_a = self._extract_metric(col, run_id_a, metric)
        samples_b = self._extract_metric(col, run_id_b, metric)
        result = default_significance_test(
            samples_a, samples_b,
            test_type=test_type,
            alpha=alpha,
            sample_mode=sample_mode,
            bootstrap_iterations=bootstrap_iterations,
            bootstrap_seed=bootstrap_seed,
        )
        result["run_id_a"] = run_id_a
        result["run_id_b"] = run_id_b
        result["metric"] = metric
        return result

    def _extract_metric(self, col, run_id: str, metric: str) -> List[float]:
        docs = list(col.find(
            {"run_id": run_id},
            {metric: 1},
        ))
        out: List[float] = []
        for doc in docs:
            v = doc.get(metric)
            if isinstance(v, bool):
                out.append(1.0 if v else 0.0)
            elif isinstance(v, (int, float)) and math.isfinite(v):
                out.append(float(v))
        return out
