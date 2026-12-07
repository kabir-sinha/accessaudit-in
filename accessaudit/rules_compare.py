"""Rules 1.0 vs 1.1 on the same page loads (R1 paired runs): a validity check, then a per-rule comparison.

A paired run (`--rules paired`) stores two runs made from one crawl: the same pages, journeys and DOM states,
evaluated with two rules versions. So:
  1. Validity check: everything that does not depend on the changed rules must be identical in both runs - every
     page (status, title, language, axe pass/fail counts), every journey (status, reason, steps) and every finding of
     an unchanged rule (axe-core and AccessAudit-IN rules whose version is the same). Any difference is a bug, not a result.
  2. Comparison: for each changed rule, the findings of each version by outcome, the pages and sites with one, and the
     findings only one version reports (matched by page and element).
Counts only: no site, page or element is named unless asked for (named=True, private use).
"""
from __future__ import annotations

import sqlite3
from collections import Counter

from . import ruleset, store

OUTCOMES = ("violation", "needs_review", "advisory")
COLUMNS = ["rule_id", "version_old", "version_new", "findings_old", "findings_new", "violation_old", "violation_new",
           "needs_review_old", "needs_review_new", "advisory_old", "advisory_new", "pages_old", "pages_new",
           "sites_old", "sites_new", "only_old", "only_new"]


class PairError(ValueError):
    """The runs are not a pair made from one crawl."""


def pair_of(con: sqlite3.Connection, run: str | None = None) -> tuple[str, str]:
    """(older-rules run, newer-rules run) of a paired run: the given run and its pair, or the latest pair."""
    if run is None:
        for r in con.execute("SELECT run_id FROM runs ORDER BY started_at DESC, rowid DESC"):
            if store.run_pair(con, r[0]):
                run = r[0]
                break
        else:
            raise PairError("No paired run in this database (audit with --rules paired).")
    other = store.run_pair(con, run)
    if not other or store.run_pair(con, other) != run:
        raise PairError(f"Run {run} has no pair made from the same crawl.")
    a, b = sorted((run, other), key=lambda r: ruleset._key(ruleset.of_env(store.run_env(con, r))))
    if ruleset.of_env(store.run_env(con, a)) == ruleset.of_env(store.run_env(con, b)):
        raise PairError(f"Runs {a} and {b} use the same rules version.")
    return a, b


def _pages(con, run):
    return {(r[0], r[1]): r[2:] for r in con.execute(
        "SELECT site_id, url, final_url, status, error, title, lang, n_rules_passed, n_rules_failed, role "
        "FROM pages WHERE run_id = ?", (run,))}


def _journeys(con, run):
    return Counter(con.execute("SELECT site_id, goal, url, status, reason, tabs_used, steps_json FROM journeys "
                               "WHERE run_id = ?", (run,)).fetchall())


def _findings(con, run):
    return con.execute("SELECT site_id, page_url, rule_id, source, outcome, impact, wcag, selector, snippet, message, "
                       "fix_json FROM findings WHERE run_id = ?", (run,)).fetchall()


def compare(con: sqlite3.Connection, old: str, new: str, named: bool = False) -> dict:
    """{"valid", "problems", "rows", ...} for a pair of runs (pair_of). problems: what differs outside the changed
    rules (counts per kind; with named=True also where)."""
    v_old, v_new = (ruleset.of_env(store.run_env(con, r)) for r in (old, new))
    changed = set(ruleset.changed_rules(v_old, v_new))
    problems: Counter = Counter()
    where: list[str] = []

    def bad(kind: str, detail: str):
        problems[kind] += 1
        if named:
            where.append(f"{kind}: {detail}")

    pa, pb = _pages(con, old), _pages(con, new)
    for key in sorted(set(pa) | set(pb)):
        if pa.get(key) != pb.get(key):
            bad("page differs", f"{key[0]} {key[1]}")
    ja, jb = _journeys(con, old), _journeys(con, new)
    for row in sorted((ja - jb) + (jb - ja)):
        bad("journey differs", f"{row[0]} {row[2]} {row[1]}")
    fa, fb = _findings(con, old), _findings(con, new)
    ua = Counter(r for r in fa if r[2] not in changed)
    ub = Counter(r for r in fb if r[2] not in changed)
    for row in sorted((ua - ub) + (ub - ua)):
        bad("unchanged rule differs", f"{row[2]} {row[0]} {row[1]} {row[7]}")

    rows = []
    for rule in sorted(changed):
        a = [r for r in fa if r[2] == rule]
        b = [r for r in fb if r[2] == rule]
        ka, kb = Counter((r[0], r[1], r[7]) for r in a), Counter((r[0], r[1], r[7]) for r in b)
        row = {"rule_id": rule, "version_old": ruleset.rule_version(rule, v_old),
               "version_new": ruleset.rule_version(rule, v_new), "findings_old": len(a), "findings_new": len(b)}
        for o in OUTCOMES:
            row[f"{o}_old"] = sum(1 for r in a if r[4] == o)
            row[f"{o}_new"] = sum(1 for r in b if r[4] == o)
        row |= {"pages_old": len({(r[0], r[1]) for r in a}), "pages_new": len({(r[0], r[1]) for r in b}),
                "sites_old": len({r[0] for r in a}), "sites_new": len({r[0] for r in b}),
                "only_old": sum((ka - kb).values()), "only_new": sum((kb - ka).values())}
        rows.append(row)
    return {"rules_old": v_old, "rules_new": v_new, "changed_rules": sorted(changed),
            "pages": len(pa), "journeys": sum(ja.values()), "valid": not problems,
            "problems": dict(sorted(problems.items())), **({"problem_details": where} if named else {}),
            "rows": rows, "runs": {"old": old, "new": new} if named else None}
