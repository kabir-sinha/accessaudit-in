"""Group comparison for the research question:

  "Do platforms under an accessibility mandate (SEBI/RBI-regulated finance)
   have fewer barriers than comparable platforms without one?"

Unit of analysis = one site. Small samples, skewed scores -> non-parametric:
  - Mann-Whitney U (two-sided) for the difference in distributions
  - Cliff's delta as effect size (-1..1; |d|<0.147 negligible, <0.33 small,
    <0.474 medium, else large - Romano et al., 2006)
  - bootstrap 95% CI for the difference in medians
This is an observational comparison, not proof of cause: report it as
"associated with", never "caused by".

B6 helpers (plain Python, no scipy):
  - holm(): Holm's step-down correction for several tests (Holm 1979, Scand. J. Statist. 6(2):65-70)
  - bootstrap_ci(): percentile bootstrap that resamples whole units (sites), so pages, journeys or
    findings of one site always stay together (cluster bootstrap: Field & Welsh 2007, JRSS B 69(3):369-390)
"""
from __future__ import annotations

import math
import random
import statistics

from . import config


def cliffs_delta(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return float("nan")
    gt = sum(1 for x in a for y in b if x > y)
    lt = sum(1 for x in a for y in b if x < y)
    return (gt - lt) / (len(a) * len(b))


def magnitude(d: float) -> str:
    ad = abs(d)
    return "negligible" if ad < 0.147 else "small" if ad < 0.33 else "medium" if ad < 0.474 else "large"


def bootstrap_median_diff(a: list[float], b: list[float], n: int = config.BOOTSTRAP_N,
                          seed: int = 7) -> tuple[float, float, float]:
    rng = random.Random(seed)
    diffs = []
    for _ in range(n):
        ra = [rng.choice(a) for _ in a]
        rb = [rng.choice(b) for _ in b]
        diffs.append(statistics.median(ra) - statistics.median(rb))
    diffs.sort()
    return statistics.median(a) - statistics.median(b), diffs[int(0.025 * n)], diffs[int(0.975 * n) - 1]


def bootstrap_ci(units: list, stat, n: int = config.BOOTSTRAP_N,
                 seed: int = config.ANALYSIS_SEED) -> tuple[float | None, float | None, float | None]:
    """(estimate, low, high): stat(units) and its 95% percentile bootstrap interval.

    `units` are the independent units (one entry per site, holding whatever that site contributes); each
    resample draws len(units) of them with replacement and applies `stat` to the list. A resample where `stat`
    returns None (e.g. no journeys at all, so no rate) is skipped. Fewer than config.ANALYSIS_MIN_N_FOR_CI units
    give the estimate without an interval. Same limits as bootstrap_median_diff: sorted[2.5%], sorted[97.5%] - 1."""
    est = stat(units) if units else None
    if est is None or len(units) < config.ANALYSIS_MIN_N_FOR_CI:
        return est, None, None
    rng = random.Random(seed)
    vals = []
    for _ in range(n):
        v = stat([rng.choice(units) for _ in units])
        if v is not None:
            vals.append(v)
    if not vals:
        return est, None, None
    vals.sort()
    m = len(vals)
    return est, vals[int(0.025 * m)], vals[max(int(0.975 * m) - 1, 0)]


def holm(pvalues: list[float | None]) -> list[float | None]:
    """Holm step-down adjusted p-values, in the input order.

    Sort the m valid p-values ascending; the i-th smallest (i = 0..m-1) becomes (m - i) * p, then each adjusted
    value is raised to the largest one before it (so the order never reverses) and capped at 1.
    None / NaN (a test that could not be run) stays None and does not count towards m."""
    valid = [(p, i) for i, p in enumerate(pvalues) if p is not None and not math.isnan(p)]
    out: list[float | None] = [None] * len(pvalues)
    m, running = len(valid), 0.0
    for rank, (p, i) in enumerate(sorted(valid)):
        running = max(running, min(1.0, (m - rank) * p))
        out[i] = running
    return out


def mann_whitney(a: list[float], b: list[float]) -> tuple[float, float]:
    try:
        from scipy.stats import mannwhitneyu
        r = mannwhitneyu(a, b, alternative="two-sided")
        return float(r.statistic), float(r.pvalue)
    except ImportError:  # scipy is optional ("study" extra)
        return float("nan"), float("nan")


def compare(groups: dict[str, list[float]], a_name: str, b_name: str, metric: str = "site_score") -> dict:
    a, b = groups.get(a_name, []), groups.get(b_name, [])
    out = {"metric": metric, "group_a": a_name, "group_b": b_name, "n_a": len(a), "n_b": len(b)}
    if len(a) < 2 or len(b) < 2:
        out["note"] = (f"Needs at least 2 sites per group; the study protocol targets at least "
                       f"{config.STUDY_TARGET_GROUP_SIZE} per group.")
        return out
    u, p = mann_whitney(a, b)
    d = cliffs_delta(a, b)
    md, lo, hi = bootstrap_median_diff(a, b)
    out.update({"median_a": statistics.median(a), "median_b": statistics.median(b), "U": u, "p_value": p,
                "cliffs_delta": round(d, 3), "effect": magnitude(d),
                "median_diff": round(md, 2), "ci95": [round(lo, 2), round(hi, 2)]})
    return out


def groups_from_db(con, run_id: str, metric: str = "site_score") -> dict[str, list[float]]:
    import json
    g: dict[str, list[float]] = {}
    for sector, sj in con.execute("SELECT sector, summary_json FROM sites WHERE run_id=?", (run_id,)):
        v = json.loads(sj).get(metric)
        if v is not None:
            g.setdefault(sector, []).append(float(v))
    return g
