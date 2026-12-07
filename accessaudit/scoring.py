"""Scores. Simple on purpose: every number must be explainable in one sentence.

page score   = 100 x product over FAILED conformance rules of exp(-w(impact)/K)
               (see config.SCORE_K for what one failure costs)
site score   = median page score (median: robust to one broken page)
also reported, never hidden behind the score:
  - violations by impact (element counts)
  - % pages with at least one critical violation
  - keyboard journeys completed / attempted
"""
from __future__ import annotations

import math
import statistics

from . import config
from .models import Finding, JourneyResult, PageResult


def rule_penalty(impact: str) -> float:
    w = config.IMPACT_WEIGHTS.get(impact or config.DEFAULT_IMPACT, config.IMPACT_WEIGHTS[config.DEFAULT_IMPACT])
    return math.exp(-w / config.SCORE_K)


def page_score(failed_rules: dict[str, str]) -> float:
    s = 100.0
    for impact in failed_rules.values():
        s *= rule_penalty(impact)
    return round(s, 1)


def failed_rules_for_scoring(page: PageResult) -> dict[str, str]:
    """axe conformance failures + our India/document *violations* (one entry per rule, worst impact)."""
    order = ["minor", "moderate", "serious", "critical"]
    rules = dict(page.rules_failed)
    for f in page.findings:
        if f.outcome == "violation" and f.source in ("india", "document"):
            cur = rules.get(f.rule_id)
            if cur is None or order.index(f.impact) > order.index(cur):
                rules[f.rule_id] = f.impact
    return rules


def unique_journey_findings(journeys: list[JourneyResult]) -> list[Finding]:
    """Journey findings of one site, each counted once: the same rule on the same element (selector) found by several
    journeys is one barrier. Without a selector the message tells findings apart (e.g. two unreachable goals).
    The journeys keep every raw finding as evidence; this list is for counting and reports."""
    seen, out = set(), []
    for j in journeys:
        for f in j.findings:
            key = (f.rule_id, f.selector or f.message)
            if key not in seen:
                seen.add(key)
                out.append(f)
    return out


def site_summary(pages: list[PageResult], journeys: list[JourneyResult]) -> dict:
    ok = [p for p in pages if p.status == "ok"]
    scores = [p.score for p in ok if p.score is not None]
    by_impact = {k: 0 for k in config.IMPACT_WEIGHTS}
    by_outcome = {"violation": 0, "needs_review": 0, "advisory": 0}
    rule_counts: dict[str, int] = {}
    pages_with_critical = 0
    for f in unique_journey_findings(journeys):  # journey violations are real barriers: count them too, once each
        by_outcome[f.outcome] = by_outcome.get(f.outcome, 0) + 1
        if f.outcome == "violation":
            by_impact[f.impact] = by_impact.get(f.impact, 0) + 1
            rule_counts[f.rule_id] = rule_counts.get(f.rule_id, 0) + 1
    for p in ok:
        crit = False
        for f in p.findings:
            by_outcome[f.outcome] = by_outcome.get(f.outcome, 0) + 1
            if f.outcome == "violation":
                by_impact[f.impact] = by_impact.get(f.impact, 0) + 1
                rule_counts[f.rule_id] = rule_counts.get(f.rule_id, 0) + 1
                crit = crit or f.impact == "critical"
        pages_with_critical += crit
    j_done = sum(1 for j in journeys if j.status == "completed")
    j_tried = sum(1 for j in journeys if j.status in ("completed", "blocked"))
    return {
        "pages_audited": len(ok),
        "pages_failed_to_load": sum(1 for p in pages if p.status == "error"),
        "pages_skipped_robots": sum(1 for p in pages if p.status == "skipped_robots"),
        "pages_blocked_by_protection": sum(1 for p in pages if p.status == "blocked_by_protection"),
        "site_score": round(statistics.median(scores), 1) if scores else None,
        "min_page_score": min(scores) if scores else None,
        "violations_by_impact": by_impact,
        "findings_by_outcome": by_outcome,
        "pct_pages_with_critical": round(100 * pages_with_critical / len(ok), 1) if ok else None,
        "top_rules": sorted(rule_counts.items(), key=lambda kv: -kv[1])[:10],
        "journeys_completed": j_done,
        "journeys_attempted": j_tried,
        "journeys_blocked": [j.goal for j in journeys if j.status == "blocked"],
    }
