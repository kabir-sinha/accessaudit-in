"""AccessAudit-IN vs plain axe-core on the same pages (B5; evidence for RQ3 and RQ4).

Both runs live in one database: the AccessAudit-IN run (runs.tool = 'accessaudit') and the baseline ('axe-plain', written by
scripts/baseline_axe.py). Pages are matched by site and URL path (+ query), so a local demo server on a
different port still matches. Descriptive only - the formal statistics are in the analysis script (B6).
"""
from __future__ import annotations

import sqlite3
from urllib.parse import urlparse

from . import store

OUR_SOURCES = {"india": "India-specific rules", "journey": "Keyboard journeys", "document": "PDF document checks"}


def page_key(url: str) -> str:
    u = urlparse(url)
    return (u.path or "/") + (f"?{u.query}" if u.query else "")


def latest_run(con: sqlite3.Connection, tool: str) -> str | None:
    """The newest run of a tool, never one marked aborted (store.latest_run)."""
    return store.latest_run(con, tool)


def pages_with_findings(con, run):
    """(site_id, page key) -> {url, status, score, findings: [...]} for one run."""
    out = {}
    for site, url, final, status, score in con.execute(
            "SELECT site_id, url, final_url, status, score FROM pages WHERE run_id = ? ORDER BY rowid", (run,)):
        out[(site, page_key(url))] = {"url": url, "final": final, "status": status, "score": score, "findings": []}
    final_to_key = {(key[0], v["final"]): key for key, v in out.items() if v["final"]}   # findings use final URL
    for site, page_url, rule, source, outcome, impact, selector in con.execute(
            "SELECT site_id, page_url, rule_id, source, outcome, impact, selector FROM findings WHERE run_id = ?", (run,)):
        if not page_url:   # a finding without a page URL cannot be placed; never guess it is the home page "/"
            continue
        key = final_to_key.get((site, page_url)) or (site, page_key(page_url))
        if key in out:
            out[key]["findings"].append({"rule_id": rule, "source": source, "outcome": outcome, "impact": impact,
                                         "selector": selector})
    return out


def _shared(findings):
    return sorted((f["rule_id"], f["outcome"], f["impact"], f["selector"]) for f in findings
                  if f["source"] == "axe" and f["outcome"] in ("violation", "needs_review"))


def compare_runs(con: sqlite3.Connection, ours: str, base: str, exclude: set | None = None,
                 exclude_sites: set | None = None) -> dict:
    """exclude: (site_id, page) keys left out of the comparison (analysis --baseline-pages matching).
    exclude_sites: sites left out entirely, journeys included (analysis: sites not covered by both runs)."""
    a, b = pages_with_findings(con, ours), pages_with_findings(con, base)
    gone = exclude_sites or set()
    exclude = (exclude or set()) | {k for k in set(a) | set(b) if k[0] in gone}
    common = [k for k in a if k in b and a[k]["status"] == "ok" and b[k]["status"] == "ok"
              and k not in exclude]
    only_ours: dict[str, dict[str, int]] = {}
    plain_perfect, crit_only_ours, mismatches = [], [], []
    for key in common:
        fa, fb = a[key]["findings"], b[key]["findings"]
        for f in fa:
            if f["source"] in ("india", "document") and f["outcome"] in ("violation", "needs_review"):
                only_ours.setdefault(f["source"], {}).setdefault(f["rule_id"], 0)
                only_ours[f["source"]][f["rule_id"]] += 1
        # journey rules are marked so a page score of 100 next to a journey violation is not misread
        ours_viol = sorted({f["rule_id"] + (" [journey]" if f["source"] == "journey" else "")
                            for f in fa if f["outcome"] == "violation"})
        page = {"site_id": key[0], "page": key[1], "score_ours": a[key]["score"], "score_plain_axe": b[key]["score"],
                "violations_ours": ours_viol}
        if b[key]["score"] == 100.0 and ours_viol:
            plain_perfect.append(page)
        crit_a = any(f["outcome"] == "violation" and f["impact"] == "critical" for f in fa)
        crit_b = any(f["outcome"] == "violation" and f["impact"] == "critical" for f in fb)
        if crit_a and not crit_b:
            crit_only_ours.append(page)
        if _shared(fa) != _shared(fb):
            mismatches.append({"site_id": key[0], "page": key[1], "ours": _shared(fa), "plain_axe": _shared(fb)})
    # Journey findings exist only in AccessAudit-IN, wherever the journey starts (also on pages outside the page list).
    for site, rule, n in con.execute("SELECT site_id, rule_id, COUNT(*) FROM findings WHERE run_id = ? AND "
                                     "source = 'journey' AND outcome IN ('violation', 'needs_review') "
                                     "GROUP BY site_id, rule_id", (ours,)):
        if site not in gone:
            only_ours.setdefault("journey", {}).setdefault(rule, 0)
            only_ours["journey"][rule] += n
    # Keyboard journeys blocked on pages that plain axe passes completely (RQ4).
    blocked_on_clean = []
    for site, goal, url, reason in con.execute(
            "SELECT site_id, goal, url, reason FROM journeys WHERE run_id = ? AND status = 'blocked'", (ours,)):
        key = (site, page_key(url))
        if key in b and b[key]["status"] == "ok" and b[key]["score"] == 100.0 and key not in exclude:
            blocked_on_clean.append({"site_id": site, "page": key[1], "goal": goal, "reason": reason})
    return {
        "ours": ours, "baseline": base, "pages_compared": len(common),
        "pages_only_in_one_run": sorted({f"{s}{p}" for s, p in set(a) ^ set(b)}),
        "only_ours": {OUR_SOURCES[s]: dict(sorted(r.items())) for s, r in sorted(only_ours.items())},
        "plain_axe_100_but_ours_finds_violations": plain_perfect,
        "critical_only_in_ours": crit_only_ours,
        "journeys_blocked_where_plain_axe_scores_100": blocked_on_clean,
        "shared_axe_rules_identical": not mismatches,
        "shared_axe_rule_mismatches": mismatches,
    }
