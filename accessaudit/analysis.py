"""RQ1-RQ5 analysis of one results database, exactly as docs/STUDY_PROTOCOL.md specifies.

Every number becomes one row with its n and 95% CI (decision D1):
  - a proportion of sites (independent units) -> Wilson score interval (validation.wilson_interval)
  - anything built from pages, journeys or findings (clustered within sites) -> percentile bootstrap that
    resamples whole sites (study.bootstrap_ci), so one big site cannot make an interval look too narrow
No new required dependency: scipy is optional, exactly as in study.py.
"""
from __future__ import annotations

import math
import re
import sqlite3
import statistics

from . import config, store
from .compare import compare_runs, latest_run, page_key, pages_with_findings
from .diff import diff_runs
from .labels import num, plain
from .models import SiteResult
from .study import bootstrap_ci, compare, holm
from .validation import wilson_interval


class AnalysisError(ValueError):
    """The analysis cannot run as asked (wrong run, unpaired baseline, missing pseudonym key, ...)."""


ROW_COLUMNS = ["metric", "estimate", "ci_low", "ci_high", "n", "n_unit", "ci_method", "note"]
NO_CI = f"CI not computed (n < {config.ANALYSIS_MIN_N_FOR_CI})"
ZERO_WIDTH = "all sites had the same value; interval has zero width"
# The Interval column says only which method; each table's caption (and manifest.json) says what it means.
INTERVAL_METHODS = {
    "bootstrap": f"95% percentile bootstrap that resamples whole sites ({config.BOOTSTRAP_N} resamples, "
                 f"seed {config.ANALYSIS_SEED})",
    "Wilson": "95% Wilson score interval for a proportion of sites",
    "count": "a plain count, no interval",
}


def interval_caption(rows: list[dict]) -> str:
    """One sentence naming each interval method a table uses, in a fixed order; "" if it uses none."""
    used = [m for m in INTERVAL_METHODS if any(r.get("ci_method") == m for r in rows)]
    return ("Interval: " + "; ".join(f"{m} = {INTERVAL_METHODS[m]}" for m in used) + ".") if used else ""


# Every unit phrase the tables print, plural -> singular ("1 site", "1 PDF", "1 journey"); a test checks the list is
# complete, so a new unit cannot slip through as "1 sites".
SINGULAR = {"sites": "site", "pages": "page", "journeys": "journey", "PDFs": "PDF", "blocked journeys": "blocked journey",
            "blocked journeys with an audited start page": "blocked journey with an audited start page",
            "fixes suggested": "fix suggested", "page violations": "page violation",
            "findings matched": "finding matched", "journeys in both waves": "journey in both waves",
            "pages compared": "page compared"}


def plural(n, unit: str) -> str:
    """The unit phrase for n items: singular only for exactly 1."""
    return SINGULAR.get(unit, unit) if n == 1 else unit


def _r(x: float | None, digits: int = 2) -> float | None:
    return None if x is None else round(x, digits)


def small_n_note(n: int, unit: str = "sites") -> str:
    """Caution for groups below the protocol's target size (the estimate is still shown)."""
    if n < config.STUDY_TARGET_GROUP_SIZE:
        return f"n = {n} {plural(n, unit)}, below the protocol's target of {config.STUDY_TARGET_GROUP_SIZE}"
    return ""


def wilson_row(metric: str, k: int, n: int, unit: str = "sites") -> dict:
    """k of n units, as a percentage with its Wilson 95% interval."""
    note = small_n_note(n, unit) if unit == "sites" else ""
    if n <= 0:
        return {"metric": metric, "estimate": None, "ci_low": None, "ci_high": None, "n": 0, "n_unit": unit,
                "ci_method": "Wilson", "note": f"no {unit} to count"}
    ci = wilson_interval(k, n) if n >= config.ANALYSIS_MIN_N_FOR_CI else None
    return {"metric": metric, "estimate": _r(100 * k / n), "ci_low": _r(100 * ci[0]) if ci else None,
            "ci_high": _r(100 * ci[1]) if ci else None, "n": n, "n_unit": plural(n, unit), "ci_method": "Wilson",
            "note": "; ".join(x for x in (note, "" if ci else NO_CI) if x)}


def bootstrap_row(metric: str, units: list, stat, unit: str = "sites", n_items: int | None = None,
                  item_unit: str = "") -> dict:
    """stat over the site units, with a bootstrap interval that resamples sites.
    n is the number of sites; n_items (pages, journeys, findings) is added to the unit text when given."""
    est, lo, hi = bootstrap_ci(units, stat)
    n_unit = plural(len(units), unit) + ("" if n_items is None else f" ({n_items} {plural(n_items, item_unit)})")
    notes = [small_n_note(len(units), unit)] if unit == "sites" else []
    if est is None:
        notes.append("no data")
    elif lo is None:
        notes.append(NO_CI)
    elif lo == hi:                       # exact limits, before rounding: every resample gave the same value
        notes.append(ZERO_WIDTH)
    return {"metric": metric, "estimate": _r(est), "ci_low": _r(lo), "ci_high": _r(hi), "n": len(units),
            "n_unit": n_unit, "ci_method": "bootstrap",
            "note": "; ".join(x for x in notes if x)}


# ---------------------------------------------------------------- inputs (read-only)
def _check_run(con: sqlite3.Connection, run: str, tool: str, what: str) -> str:
    row = con.execute("SELECT run_id FROM runs WHERE run_id = ?", (run,)).fetchone()
    if not row:
        raise AnalysisError(f"{what} {run!r} is not in this database.")
    if store.run_tool(con, run) != tool:
        raise AnalysisError(f"{what} {run!r} was made by {store.run_tool(con, run)!r}, expected {tool!r}.")
    return run


def run_rules(con: sqlite3.Connection, run: str) -> str:
    """The rules version a run used (R1); runs recorded before versions existed used 1.0."""
    from . import ruleset
    return ruleset.of_env(store.run_env(con, run))


def check_rules_versions(con: sqlite3.Connection, runs: dict[str, str | None], mixed_rules: bool = False) -> None:
    """Refuse to compare AccessAudit-IN runs made with different rules versions (R1), unless mixed_rules: a difference
    between them could then come from the rules instead of the websites. The plain axe-core baseline runs none of the AccessAudit-IN
    rules, so it is not checked here (its axe-core rules are compared finding by finding in T6)."""
    versions = {label: run_rules(con, r) for label, r in runs.items() if r}
    if len(set(versions.values())) > 1 and not mixed_rules:
        shown = ", ".join(f"{label} {r} uses rules {versions[label]}" for label, r in runs.items() if r)
        raise AnalysisError(f"The runs use different rules versions ({shown}); a difference could come from the rules. "
                            "Compare runs made with the same rules (a paired run gives both), or pass "
                            "--allow-mixed-rules to compare them anyway.")


def request_caps(env: dict | None) -> dict | str:
    """The request caps a run was made with (crawl safety, 2026-12-07), from its software record."""
    if not env or "request_cap_site" not in env:
        return "not recorded (runs before 2026-12-07)"
    return {"per site": env["request_cap_site"], "per run": env.get("request_cap_run")}


def pick_runs(con: sqlite3.Connection, run: str | None = None, baseline: str | None = None,
              wave2: str | None = None, no_baseline: bool = False, mixed_rules: bool = False) -> dict:
    """{"run", "baseline", "wave2"}: the AccessAudit-IN run (default latest 'accessaudit'), the plain-axe run (default latest
    'axe-plain', or None if there is none) and an optional second wave (only when asked for). The two waves must use
    the same rules version unless mixed_rules (check_rules_versions)."""
    ours = _check_run(con, run, "accessaudit", "Run") if run else latest_run(con, "accessaudit")
    if not ours:
        raise AnalysisError("No AccessAudit-IN run in this database.")
    if not run and store.run_pair(con, ours):     # R1: never choose one half of a paired run silently
        pair = sorted((ours, store.run_pair(con, ours)), key=lambda r: run_rules(con, r))
        raise AnalysisError("The latest run is half of a paired run (one crawl, two rules versions): "
                            + " and ".join(f"{r} (rules {run_rules(con, r)})" for r in pair)
                            + ". Pass --run with the one to analyse.")
    if no_baseline and baseline:
        raise AnalysisError("Give either a baseline run or --no-baseline, not both.")
    if not (no_baseline or baseline):            # never choose between several baselines silently
        bases = store.runs_of(con, "axe-plain")
        if len(bases) > 1:
            raise AnalysisError(f"{len(bases)} baseline runs in this database: {', '.join(bases)}. Pass --baseline "
                                "with the one to compare (or --no-baseline).")
    base = None if no_baseline else \
        _check_run(con, baseline, "axe-plain", "Baseline run") if baseline else latest_run(con, "axe-plain")
    w2 = _check_run(con, wave2, "accessaudit", "Wave-2 run") if wave2 else None
    if w2 == ours:
        raise AnalysisError("The wave-2 run is the same run as wave 1.")
    check_rules_versions(con, {"wave 1": ours, "wave 2": w2}, mixed_rules)
    if base:
        check_baseline_pairing(con, ours, base)
    return {"run": ours, "baseline": base, "wave2": w2}


def _page_keys(con: sqlite3.Connection, run: str) -> set[tuple[str, str]]:
    return {(site, page_key(url)) for site, url in con.execute("SELECT site_id, url FROM pages WHERE run_id = ?", (run,))}


def baseline_left_out(con: sqlite3.Connection, ours: str, base: str) -> dict[str, str]:
    """Sites not covered by both runs -> why, in plain words. T6 compares only the sites both runs cover (decision
    of 2026-11-17, the same principle as the matching-pages rule); these sites are named in T6 instead."""
    a = {s for (s,) in con.execute("SELECT site_id FROM sites WHERE run_id = ?", (ours,))}
    b = {s for (s,) in con.execute("SELECT site_id FROM sites WHERE run_id = ?", (base,))}
    audited = {s for (s,) in con.execute("SELECT DISTINCT site_id FROM pages WHERE run_id = ? AND status = 'ok'",
                                         (ours,))}
    out = {}
    for site in sorted(a ^ b):
        if site in b:
            out[site] = "not in the AccessAudit-IN run"
        elif site in audited:
            out[site] = "not in the baseline run"
        else:
            out[site] = "not in the baseline run; no page audited in the AccessAudit-IN run either"
    return out


def check_baseline_pairing(con: sqlite3.Connection, ours: str, base: str) -> None:
    """A baseline only means something for the same pages: on every site both runs cover, the same page paths (as
    `accessaudit compare` matches them). Otherwise refuse and name the first differences. Sites only one run covers
    are left out of T6 and named there (baseline_left_out)."""
    gone = set(baseline_left_out(con, ours, base))
    if len(gone) == len({s for (s,) in con.execute("SELECT site_id FROM sites WHERE run_id IN (?, ?)", (ours, base))}):
        raise AnalysisError(f"Baseline run {base} covers none of the sites of run {ours}.")
    a = {k for k in _page_keys(con, ours) if k[0] not in gone}
    b = {k for k in _page_keys(con, base) if k[0] not in gone}
    if a != b:
        diff = sorted(a ^ b)[:5]
        shown = ", ".join(f"{site}{path} ({'ours only' if (site, path) in a else 'baseline only'})"
                          for site, path in diff)
        raise AnalysisError(f"Baseline run {base} does not cover the same pages as run {ours}: {shown}"
                            + (" ..." if len(a ^ b) > 5 else "") + ". Run the baseline on the same targets file.")


def load_sites(con: sqlite3.Connection, run: str) -> list[SiteResult]:
    """Every site of a run, rebuilt read-only with store.load_site (pages, findings, journeys, stored summary)."""
    ids = [r[0] for r in con.execute("SELECT site_id FROM sites WHERE run_id = ? ORDER BY rowid", (run,))]
    return [store.load_site(con, run, i) for i in ids]


def labeller(site_ids: bool = False, key: str | None = None):
    """site_id -> label in the outputs. Default: the export's keyed pseudonym (S-...), so outputs can be shared
    (decision D7). site_ids=True shows the stored ids, for private use only. A missing key is refused up front."""
    if site_ids:
        return lambda site_id: site_id
    try:
        store.pseudonym("check", key)
    except RuntimeError:
        raise AnalysisError("Set ACCESSAUDIT_PSEUDONYM_KEY (outputs are pseudonymised by default), or use "
                            "--named for a private analysis that shows site ids.")
    return lambda site_id: store.pseudonym(site_id, key)


def page_labeller(site_ids: bool = False, key: str | None = None):
    """(site_id, url, role) -> page label: its template role, else the export's keyed page pseudonym (P-...);
    with site_ids (private use) the URL path instead."""
    def label(site_id: str, url: str, role: str) -> str:
        if role:
            return role
        return page_key(url) if site_ids else store.page_pseudonym(site_id, url, key)
    return label


def sector_order(sectors) -> list[str]:
    """The protocol's groups first, in protocol order, then any other sector (e.g. demo) alphabetically."""
    present = set(sectors)
    return [g for g in config.TARGET_GROUPS if g in present] + sorted(present - set(config.TARGET_GROUPS))


PAGE_STATUSES = ("ok", "error", "skipped_robots", "skipped_non_html", "blocked_by_protection")
COVERAGE_COLUMNS = ["sector", "sites", "sites_without_audited_page", "pages", *(f"pages_{s}" for s in PAGE_STATUSES),
                    "pages_with_coverage_notes"]


def coverage_table(sites: list[SiteResult]) -> list[dict]:
    """T0: what was and was not audited, per sector (threat to validity: report excluded pages and sites).
    Plain counts with their denominators in the same row; a final "all" row sums the sectors."""
    rows = []
    for sector in sector_order(s.sector for s in sites) + ["all"]:
        group = [s for s in sites if sector == "all" or s.sector == sector]
        pages = [p for s in group for p in s.pages]
        row = {"sector": sector, "sites": len(group),
               "sites_without_audited_page": sum(1 for s in group if not any(p.status == "ok" for p in s.pages)),
               "pages": len(pages)}
        for st in PAGE_STATUSES:
            row[f"pages_{st}"] = sum(1 for p in pages if p.status == st)
        row["pages_with_coverage_notes"] = sum(1 for p in pages if p.notes)
        rows.append(row)
    return rows


# ---------------------------------------------------------------- attrition and the primary sample
ATTRITION_COLUMNS = ["sector", "subgroup", "intended", "reached", "failed_robots", "failed_blocked", "failed_error",
                     "retried", "replaced", "replacements", "replacements_reached", "final"]


def site_outcome(site: SiteResult) -> str:
    """'reached' when at least one page was audited; otherwise why not: bot protection or rate limiting ('blocked'),
    robots.txt ('robots'), or any other failure ('error'). A site not reached is 'not testable by automated tools'."""
    statuses = {p.status for p in site.pages}
    if "ok" in statuses:
        return "reached"
    if "blocked_by_protection" in statuses:
        return "blocked"
    if statuses and statuses <= {"skipped_robots"}:
        return "robots"
    return "error"


def originals(sites: list[SiteResult]) -> list[SiteResult]:
    """The primary analysis sample: the sites drawn by the selection rule, without replacements (protocol)."""
    return [s for s in sites if not s.replaces]


def attrition_table(sites: list[SiteResult]) -> list[dict]:
    """T8: from the intended sample to the final one, per sector and subgroup, then per sector ("all") and overall.
    Counts only, from the stored results: intended = original sites; failed by reason = originals not reached;
    retried and replaced = originals the targets file marks so; final = reached originals + reached replacements."""
    def row(sector: str, subgroup: str, group: list[SiteResult]) -> dict:
        orig = originals(group)
        repl = [s for s in group if s.replaces]
        replaced = {s.replaces for s in repl}
        out = [site_outcome(s) for s in orig]
        reached_repl = sum(1 for s in repl if site_outcome(s) == "reached")
        return {"sector": sector, "subgroup": subgroup, "intended": len(orig), "reached": out.count("reached"),
                "failed_robots": out.count("robots"), "failed_blocked": out.count("blocked"),
                "failed_error": out.count("error"), "retried": sum(1 for s in orig if s.retried),
                "replaced": sum(1 for s in orig if s.site_id in replaced), "replacements": len(repl),
                "replacements_reached": reached_repl, "final": out.count("reached") + reached_repl}
    rows = []
    for sector in sector_order(s.sector for s in sites):
        in_sector = [s for s in sites if s.sector == sector]
        for sub in sorted({s.subgroup for s in in_sector}):
            rows.append(row(sector, sub or "-", [s for s in in_sector if s.subgroup == sub]))
        rows.append(row(sector, "all", in_sector))
    rows.append(row("all", "all", sites))
    return rows


def score_groups(sites: list[SiteResult], metric: str = "site_score") -> dict[str, list[float]]:
    """sector -> site scores (sites without a score, i.e. not reached, are left out), in database order."""
    g: dict[str, list[float]] = {}
    for s in sites:
        v = s.summary.get(metric)
        if v is not None:
            g.setdefault(s.sector, []).append(float(v))
    return g


# ---------------------------------------------------------------- RQ1: how accessible are regulated platforms?
IMPACTS = ("critical", "serious", "moderate", "minor")
T1_COLUMNS = ["sector", *ROW_COLUMNS]
PDF_RATE_NOT_STORED = ("not computed: this database was written before checked PDFs were stored "
                       "(documents table, B6 step 4b)")


def _site_pdfs(site: SiteResult) -> tuple[int, int, int]:
    """(tagged, readable, unreadable) PDFs of one site, each PDF counted once however many pages link it.
    Tagged = structure tree and MarkInfo/Marked, exactly what DOC-TAGGED checks."""
    seen: dict[str, dict] = {}
    for p in _ok_pages(site):
        for d in p.documents:
            seen.setdefault(d.get("url", ""), d)
    readable = [d for d in seen.values() if d.get("ok")]
    return (sum(1 for d in readable if d.get("tagged") and d.get("marked")), len(readable),
            len(seen) - len(readable))


def _ok_pages(site: SiteResult):
    return [p for p in site.pages if p.status == "ok"]


def _ratio(pairs, scale: float = 1.0):
    """sum(numerators) / sum(denominators) over site units, or None when nothing was counted."""
    den = sum(d for _, d in pairs)
    return scale * sum(n for n, _ in pairs) / den if den else None


def rq1_table(sites: list[SiteResult], documents_stored: bool = True) -> list[dict]:
    """T1, per sector (regulated_finance answers RQ1; the others are context, not tested here):
    median site score; % audited pages with a critical violation; page violations per audited page by impact;
    journey completion rate (completed / (completed + blocked), as scoring.site_summary counts it); PDF tagging rate.
    Everything except the site-score median is built from pages or journeys, so the bootstrap resamples sites."""
    rows = []
    for sector in sector_order(s.sector for s in sites):
        group = [s for s in sites if s.sector == sector]
        audited = [s for s in group if _ok_pages(s)]
        scores = [s.summary["site_score"] for s in audited if s.summary.get("site_score") is not None]
        n_pages = sum(len(_ok_pages(s)) for s in audited)
        out = [bootstrap_row("median site score (0-100)", scores, statistics.median)]
        crit = [(sum(1 for p in _ok_pages(s) if any(f.outcome == "violation" and f.impact == "critical"
                                                    for f in p.findings)), len(_ok_pages(s))) for s in audited]
        out.append(bootstrap_row("audited pages with a critical violation (%)", crit, lambda u: _ratio(u, 100),
                                 n_items=n_pages, item_unit="pages"))
        for imp in IMPACTS:
            per = [(sum(1 for p in _ok_pages(s) for f in p.findings if f.outcome == "violation" and f.impact == imp),
                    len(_ok_pages(s))) for s in audited]
            out.append(bootstrap_row(f"{imp} page violations per audited page", per, _ratio,
                                     n_items=n_pages, item_unit="pages"))
        jr = [(sum(1 for j in s.journeys if j.status == "completed"),
               sum(1 for j in s.journeys if j.status in ("completed", "blocked"))) for s in group]
        jr = [u for u in jr if u[1]]                         # sites with at least one attempted journey
        out.append(bootstrap_row("keyboard journeys completed (%)", jr, lambda u: _ratio(u, 100),
                                 n_items=sum(t for _, t in jr), item_unit="journeys"))
        if documents_stored:
            pdfs = [_site_pdfs(s) for s in audited]
            units = [(t, r) for t, r, _ in pdfs if r]           # sites with at least one readable PDF
            row = bootstrap_row("PDF tagging rate (%)", units, lambda u: _ratio(u, 100),
                                n_items=sum(r for _, r in units), item_unit="PDFs")
            unreadable = sum(u for _, _, u in pdfs)
            if unreadable:
                lost = (f"{unreadable} {plural(unreadable, 'PDFs')} could not be read and "
                        f"{'is' if unreadable == 1 else 'are'} not counted")
                row["note"] = "; ".join(x for x in (row["note"], lost) if x)
            out.append(row)
        else:
            out.append({"metric": "PDF tagging rate (%)", "estimate": None, "ci_low": None, "ci_high": None,
                        "n": None, "n_unit": "PDFs", "ci_method": "", "note": PDF_RATE_NOT_STORED})
        rows += [{"sector": sector, **r} for r in out]
    return rows


# ---------------------------------------------------------------- RQ2: do they differ from other platforms?
RQ2_COMPARISONS = (("regulated_finance", "government"), ("regulated_finance", "commercial"))   # protocol, D2 (a)
T2_COLUMNS = ["comparison", "metric", "group_a", "group_b", "n_a", "n_b", "median_a", "median_b", "median_diff",
              "ci_low", "ci_high", "cliffs_delta", "effect", "U", "p_value", "p_holm", "note"]


def _num(x, digits: int = 4):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(x, digits)


def rq2_table(groups: dict[str, list[float]]) -> list[dict]:
    """T2: exactly the protocol's two tests on the site score (Mann-Whitney U two-sided, Cliff's delta, bootstrap
    CI of the median difference, via study.compare), Holm-corrected together. Always two rows, so the reader sees
    a test that could not be run instead of a missing line. Association only, never cause."""
    rows = []
    for a, b in RQ2_COMPARISONS:
        r = compare(groups, a, b)
        row = {"comparison": f"{a} vs {b}", "metric": "site_score", "group_a": a, "group_b": b,
               "n_a": r["n_a"], "n_b": r["n_b"], "note": r.get("note", "")}
        if "note" not in r:
            row.update(median_a=r["median_a"], median_b=r["median_b"], median_diff=r["median_diff"],
                       ci_low=r["ci95"][0], ci_high=r["ci95"][1], cliffs_delta=r["cliffs_delta"], effect=r["effect"],
                       U=_num(r["U"], 1), p_value=_num(r["p_value"]))
            if row["p_value"] is None:
                row["note"] = "U and p not computed (scipy not installed); delta and the CI are shown"
        rows.append({c: row.get(c) for c in T2_COLUMNS})
    for row, p in zip(rows, holm([r["p_value"] for r in rows])):
        row["p_holm"] = _num(p)
    return rows


# ---------------------------------------------------------------- RQ3: India-specific barriers
# The India rules and the outcome each reports (docs/RULES.md); a test checks this against india_rules.py.
INDIA_RULES = {"IN-LANG-01": "violation", "IN-CAPTCHA-01": "violation", "IN-CAPTCHA-02": "needs_review",
               "IN-KYC-01": "needs_review", "IN-OTP-01": "needs_review", "IN-FORM-01": "needs_review",
               "IN-STMT-01": "advisory"}
T3_COLUMNS = ["sector", "rule_id", "outcome", *ROW_COLUMNS]
ADVISORY_RULE_NAMES = {"IN-STMT-01": "accessibility statement"}   # advisory rules, named in the RQ3 headline


def rq3_table(sites: list[SiteResult]) -> list[dict]:
    """T3: for every India rule (also those found nowhere: 0% is a result), per sector and for all sectors:
    % of sites with at least one finding (Wilson; n = sites with an audited page) and findings per audited page
    (bootstrap over sites). Violation and needs review are never added together. These rules exist only in AccessAudit-IN
    tool, so a plain axe-core run cannot report them by construction."""
    pairs = dict.fromkeys((r, o) for r, o in INDIA_RULES.items())
    for s in sites:                                   # an outcome not in the catalogue is still reported
        for p in _ok_pages(s):
            for f in p.findings:
                if f.rule_id.startswith("IN-"):
                    pairs.setdefault((f.rule_id, f.outcome), None)
    rows = []
    for sector in sector_order(s.sector for s in sites) + ["all"]:
        audited = [s for s in sites if (sector == "all" or s.sector == sector) and _ok_pages(s)]
        n_pages = sum(len(_ok_pages(s)) for s in audited)
        for rule, outcome in pairs:
            counts = [(sum(1 for p in _ok_pages(s) for f in p.findings if f.rule_id == rule and f.outcome == outcome),
                       len(_ok_pages(s))) for s in audited]
            k = sum(1 for c, _ in counts if c)
            rows.append({"sector": sector, "rule_id": rule, "outcome": outcome,
                         **wilson_row("sites with at least one finding (%)", k, len(audited))})
            rows.append({"sector": sector, "rule_id": rule, "outcome": outcome,
                         **bootstrap_row("findings per audited page", counts, _ratio, n_items=n_pages,
                                         item_unit="pages")})
    return rows


# ---------------------------------------------------------------- RQ4: journeys vs page scans
JOURNEY_STATUSES = ("completed", "blocked", "not_found", "error")
T4_COLUMNS = ["sector", *ROW_COLUMNS]
T4B_COLUMNS = ["site", "sector", "goal", "blocking_rules", "start_page"]


def _start_page(site: SiteResult, url: str):
    """The audited page a journey started on (matched by requested or final URL), or None."""
    return next((p for p in _ok_pages(site) if url in (p.url, p.final_url)), None)


def _axe_critical(page) -> int:
    """Decision D3 (a): "the page scan" = axe-core's critical violations in the AccessAudit-IN run on that page."""
    return sum(1 for f in page.findings if f.source == "axe" and f.outcome == "violation" and f.impact == "critical")


def _count_row(metric: str, count: int, n: int, unit: str, note: str = "") -> dict:
    return {"metric": metric, "estimate": count, "ci_low": None, "ci_high": None, "n": n, "n_unit": plural(n, unit),
            "ci_method": "count", "note": note}


def rq4_tables(sites: list[SiteResult], site_label, page_label) -> tuple[list[dict], list[dict]]:
    """T4 per sector and for all sectors: journeys by status (counts), completion and blocked rates (bootstrap over
    sites), and the protocol's count: blocked journeys whose start page has zero axe critical violations, also as a
    share of the blocked journeys that can be judged, i.e. whose start page was audited. Blocked journeys whose start
    page was not audited are a separate count: they are in neither the numerator nor the denominator.
    T4b lists those blocked-on-clean-page journeys (site and page labels follow the pseudonym setting)."""
    rows, listing = [], []
    for sector in sector_order(s.sector for s in sites) + ["all"]:
        group = [s for s in sites if sector == "all" or s.sector == sector]
        journeys = [(s, j) for s in group for j in s.journeys]
        for st in JOURNEY_STATUSES:
            rows.append({"sector": sector, **_count_row(f"journeys {st.replace('_', ' ')} (count)",
                                                        sum(1 for _, j in journeys if j.status == st),
                                                        len(journeys), "journeys")})
        units, no_page, clean_total, judgeable_total = [], 0, 0, 0
        for s in group:
            blocked = [j for j in s.journeys if j.status == "blocked"]
            clean, judgeable = 0, 0
            for j in blocked:
                page = _start_page(s, j.url)
                if page is None:
                    no_page += 1
                    continue
                judgeable += 1
                if _axe_critical(page) == 0:
                    clean += 1
                    if sector == "all":
                        listing.append({"site": site_label(s.site_id), "sector": s.sector, "goal": j.goal,
                                        "blocking_rules": ";".join(sorted({f.rule_id for f in j.findings})),
                                        "start_page": page_label(s.site_id, page.url, page.role)})
            judgeable_total += judgeable
            clean_total += clean
            attempted = sum(1 for j in s.journeys if j.status in ("completed", "blocked"))
            if attempted:
                units.append({"completed": sum(1 for j in s.journeys if j.status == "completed"),
                              "attempted": attempted, "blocked": len(blocked), "judgeable": judgeable,
                              "clean": clean})
        n_j = sum(u["attempted"] for u in units)
        rows.append({"sector": sector, **bootstrap_row(
            "keyboard journeys completed (%)", units,
            lambda us: _ratio([(u["completed"], u["attempted"]) for u in us], 100), n_items=n_j, item_unit="journeys")})
        rows.append({"sector": sector, **bootstrap_row(
            "keyboard journeys blocked (%)", units,
            lambda us: _ratio([(u["blocked"], u["attempted"]) for u in us], 100), n_items=n_j, item_unit="journeys")})
        rows.append({"sector": sector, **_count_row(
            "blocked journeys whose start page has zero axe critical violations (count)", clean_total, judgeable_total,
            "blocked journeys with an audited start page")})
        rows.append({"sector": sector, **_count_row(
            "blocked journeys whose start page was not audited (count)", no_page, judgeable_total + no_page,
            "blocked journeys", "cannot be judged; left out of the share below" if no_page else "")})
        judged = [u for u in units if u["judgeable"]]
        rows.append({"sector": sector, **bootstrap_row(
            "blocked journeys whose start page has zero axe critical violations "
            "(% of blocked journeys with an audited start page)", judged,
            lambda us: _ratio([(u["clean"], u["judgeable"]) for u in us], 100),
            n_items=sum(u["judgeable"] for u in judged), item_unit="blocked journeys with an audited start page")})
    return rows, sorted(listing, key=lambda r: (r["sector"], r["site"], r["goal"]))


# ---------------------------------------------------------------- RQ5: verified fixes
FIX_STATES = ("verified", "not_verified", "not_attempted")
T5_COLUMNS = ["rule_id", "page_violations", "fix_suggested", *FIX_STATES, *ROW_COLUMNS]


def fix_state(fix: dict | None) -> str | None:
    """None = no fix suggested; verified; not_verified = applied, check still failed; not_attempted = suggested but
    not checked (iframe / shadow DOM, verification budget, page not restored, or verification switched off)."""
    if not fix or "kind" not in fix:
        return None
    if fix.get("verified") is True:
        return "verified"
    if "did not make the check pass" in (fix.get("verify_note") or ""):
        return "not_verified"
    return "not_attempted"


def rq5_table(sites: list[SiteResult]) -> list[dict]:
    """T5, overall ("all rules") and per rule, page violations on audited pages only (journey findings never get
    fix suggestions). Decision D4 (a): share verified = verified / fixes suggested, with not attempted counted
    apart; verified / all page violations is shown too. Both with a bootstrap over sites."""
    per_site: list[dict[str, dict[str, int]]] = []
    rules: set[str] = set()
    for s in sites:
        counts: dict[str, dict[str, int]] = {}
        for p in _ok_pages(s):
            for f in p.findings:
                if f.outcome != "violation":
                    continue
                for key in (f.rule_id, "all rules"):
                    c = counts.setdefault(key, {"page_violations": 0, "fix_suggested": 0, **dict.fromkeys(FIX_STATES, 0)})
                    c["page_violations"] += 1
                    st = fix_state(f.fix)
                    if st:
                        c["fix_suggested"] += 1
                        c[st] += 1
                rules.add(f.rule_id)
        if counts:
            per_site.append(counts)
    rows = []
    for rule in ["all rules", *sorted(rules)]:
        units = [c[rule] for c in per_site if rule in c]
        totals = {k: sum(u[k] for u in units) for k in ("page_violations", "fix_suggested", *FIX_STATES)}
        sugg = [u for u in units if u["fix_suggested"]]
        rows.append({"rule_id": rule, **totals, **bootstrap_row(
            "verified / fixes suggested (%)", sugg, lambda us: _ratio([(u["verified"], u["fix_suggested"]) for u in us], 100),
            n_items=totals["fix_suggested"], item_unit="fixes suggested")})
        rows.append({"rule_id": rule, **totals, **bootstrap_row(
            "verified / all page violations (%)", units,
            lambda us: _ratio([(u["verified"], u["page_violations"]) for u in us], 100),
            n_items=totals["page_violations"], item_unit="page violations")})
    return rows


# ---------------------------------------------------------------- baseline: AccessAudit-IN vs plain axe-core
T6_COLUMNS = ["part", "rule_id", *ROW_COLUMNS]


BASELINE_PAGES = ("refuse", "matching", "all")


def baseline_table(con: sqlite3.Connection, ours: str, base: str, pages: str = "refuse",
                   site_label=lambda site_id: site_id) -> list[dict]:
    """T6 from compare.compare_runs (same pages, only the checks differ). Aggregates only, no URLs or site names.
    The validity check comes first: the shared axe rules must give identical results on every page compared.
    pages: what to do with pages where they do not (e.g. the page content changed between the two runs):
    'refuse' stops the analysis (default); 'matching' compares only the pages where they agree and counts the pages
    left out; 'all' compares every page and says how many disagree (sensitivity analysis)."""
    if pages not in BASELINE_PAGES:
        raise AnalysisError(f"baseline pages must be one of {BASELINE_PAGES}, not {pages!r}.")
    gone = baseline_left_out(con, ours, base)       # sites only one run covers: left out, named in a row below
    r = compare_runs(con, ours, base, exclude_sites=set(gone))
    differ = r["shared_axe_rule_mismatches"]
    if differ and pages == "refuse":
        raise AnalysisError(f"Baseline run {base} is not a valid comparison: shared axe rules differ on "
                            f"{len(differ)} pages (same pages, same axe version expected). If the page content "
                            "changed between the runs, use --baseline-pages matching (primary) or all (sensitivity).")
    left_out = {(m["site_id"], m["page"]) for m in differ} if pages == "matching" else set()
    if left_out:
        r = compare_runs(con, ours, base, exclude=left_out, exclude_sites=set(gone))
        assert r["shared_axe_rules_identical"]
    a, b = pages_with_findings(con, ours), pages_with_findings(con, base)
    per_site: dict[str, dict[str, int]] = {}
    for key in a:                     # denominators: the same pages as the numerators (left-out pages excluded)
        if key in b and a[key]["status"] == "ok" and b[key]["status"] == "ok" and key not in left_out \
                and key[0] not in gone:
            per_site.setdefault(key[0], {"pages": 0, "plain_100": 0, "crit_only_ours": 0})["pages"] += 1
    for part, field in (("plain_axe_100_but_ours_finds_violations", "plain_100"), ("critical_only_in_ours", "crit_only_ours")):
        for page in r[part]:
            per_site[page["site_id"]][field] += 1
    units = list(per_site.values())
    if not differ:
        validity = [_count_row("shared axe rules give identical results (pages compared)", r["pages_compared"],
                               r["pages_compared"], "pages", "validity check passed")]
    elif pages == "matching":
        validity = [_count_row("shared axe rules give identical results (pages compared)", r["pages_compared"],
                               r["pages_compared"], "pages", "validity check passed on the pages compared"),
                    _count_row("pages left out: shared axe rules differ between the runs", len(differ),
                               r["pages_compared"] + len(differ), "pages audited by both",
                               "primary comparison on the matching pages only")]
    else:
        validity = [_count_row("shared axe rules give identical results (pages compared)",
                               r["pages_compared"] - len(differ), r["pages_compared"], "pages",
                               f"sensitivity analysis: all pages, including {len(differ)} {plural(len(differ), 'pages')} where "
                               "the shared axe rules differ")]
    if gone:
        n_sites = len({s for (s,) in con.execute("SELECT site_id FROM sites WHERE run_id IN (?, ?)", (ours, base))})
        validity.append(_count_row(
            "sites left out: not covered by both runs", len(gone), n_sites, "sites in either run",
            "; ".join(f"{site_label(s)}: {why}" for s, why in sorted(gone.items(), key=lambda kv: site_label(kv[0])))))
    rows = [{"part": "validity", "rule_id": "", **v} for v in validity]
    for field, metric in (("plain_100", "pages plain axe-core scores 100 where our tool finds violations (%)"),
                          ("crit_only_ours", "pages with a critical violation found only by our tool (%)")):
        rows.append({"part": "pages", "rule_id": "", **bootstrap_row(
            metric, units, lambda us, f=field: _ratio([(u[f], u["pages"]) for u in us], 100),
            n_items=r["pages_compared"], item_unit="pages")})
    rows.append({"part": "journeys", "rule_id": "", **_count_row(
        "blocked journeys on pages plain axe-core scores 100 (count)",
        len(r["journeys_blocked_where_plain_axe_scores_100"]), r["pages_compared"], "pages compared")})
    for source, rules in r["only_ours"].items():           # only AccessAudit-IN has these checks: present by construction
        for rule, n in rules.items():
            rows.append({"part": source, "rule_id": rule, **_count_row(
                "findings only our tool reports (count)", n, r["pages_compared"], "pages compared",
                "plain axe-core has no such check")})
    return rows


# ---------------------------------------------------------------- two waves (descriptive only, decision D5)
T7_COLUMNS = ["part", "outcome", *ROW_COLUMNS]


def waves_table(con: sqlite3.Connection, before: str, after: str) -> list[dict]:
    """T7 from diff.diff_runs: the four counts per outcome, kept apart (fixed, new, persisting, persisting with the
    element moved), journey changes, excluded pages, and the median change in site score with a bootstrap over
    sites (only sites scored in both waves). No significance test: the protocol names none."""
    r = diff_runs(con, before, after)
    rows = []
    for outcome, counts in r["totals"].items():
        n = sum(counts.values())
        for change, k in counts.items():
            rows.append({"part": "findings", "outcome": outcome,
                         **_count_row(f"{change.replace('_', ' ')} (count)", k, n, "findings matched")})
    changes: dict[str, int] = {}
    for site in r["sites"]:
        for j in site["journeys"]:
            changes[j["change"]] = changes.get(j["change"], 0) + 1
    n_j = sum(changes.values())
    for change in sorted(changes):
        rows.append({"part": "journeys", "outcome": "", **_count_row(f"journeys {change} (count)", changes[change], n_j,
                                                                     "journeys in both waves")})
    rows.append({"part": "pages", "outcome": "", **_count_row("pages not audited in both waves (count)",
                                                              len(r["excluded_pages"]), len(r["excluded_pages"]) +
                                                              sum(len(s["pages"]) for s in r["sites"]), "pages",
                                                              "excluded from the comparison")})
    deltas = [s["score_change"] for s in r["sites"] if s["score_change"] is not None]
    rows.append({"part": "site score", "outcome": "",
                 **bootstrap_row("median change in site score (wave 2 - wave 1)", deltas, statistics.median)})
    return rows


# ---------------------------------------------------------------- V1: headline findings, written from the tables
def _f(x, column: str = "") -> str:
    """A number as the pages show it (labels.num: one decimal; p three, Cliff's delta two), so a headline and its
    table cell always match."""
    return num(x, column)


def _ci(row: dict) -> str:
    return f"95% CI {_f(row['ci_low'])} to {_f(row['ci_high'])}" if row.get("ci_low") is not None else "no CI: n < 2"


def _row(rows: list[dict], **match) -> dict | None:
    return next((r for r in rows if all(r.get(k) == v for k, v in match.items())), None)


def _reason(row: dict) -> str:
    """A row's note as the reason after "not computed:": lower case first, no final full stop, no brackets inside
    (they become "; "), and "at least" instead of ">=", so a headline never nests brackets."""
    text = (row.get("note") or "no data").strip().rstrip(".").replace(">=", "at least")
    text = re.sub(r"\s*\(([^()]*)\)", r"; \1", text)
    return text[:1].lower() + text[1:]


def _not_computed(row: dict | None, what: str) -> str | None:
    if row is None:
        return f"{what}: no data in this run."
    if row.get("estimate") is None:
        return f"{what}: not computed: {_reason(row)}."
    return None


def _src(table: str, columns: dict | None = None, **match) -> dict:
    """Where a headline figure was copied from: table name, the row's identifying cells, and (when the names differ)
    which table column holds each figure field."""
    out = {"table": table, "match": match}
    if columns:
        out["columns"] = columns
    return out


def headline_figures(t1: list[dict], t2: list[dict], t3: list[dict], t4: list[dict], t5: list[dict],
                     t0: list[dict] | None = None, t6: list[dict] | None = None,
                     t7: list[dict] | None = None) -> dict[str, dict]:
    """N1: every headline figure, copied unchanged (estimate, CI, n) from its table row, keyed by a stable id. This is
    the "figures" part of numbers.json; the headlines, verdict and tiles are written from it and from nothing else."""
    from .numbers import count, figure
    figs: dict[str, dict] = {}
    if t0 is not None:
        tot = _row(t0, sector="all")
        if tot:
            figs["coverage.sites"] = count("original sites in the sample", tot["sites"], tot["sites"], "sites")
            figs["coverage.sites_reached"] = count("sites with at least one audited page",
                                                   tot["sites"] - tot["sites_without_audited_page"], tot["sites"],
                                                   plural(tot["sites"], "sites"))
            figs["coverage.pages_audited"] = count("pages audited", tot["pages_ok"], tot["pages"],
                                                   plural(tot["pages"], "pages"))
    for sector in sector_order(r["sector"] for r in t1):
        m = "median site score (0-100)"
        figs[f"rq1.median_site_score.{sector}"] = figure(
            f"median site score, {sector.replace('_', ' ')}", _row(t1, sector=sector, metric=m), " / 100",
            _src("T1_rq1_finance", sector=sector, metric=m), sector=sector)
        m = "audited pages with a critical violation (%)"
        figs[f"rq1.pages_with_critical.{sector}"] = figure(
            f"audited pages with a critical violation, {sector.replace('_', ' ')}", _row(t1, sector=sector, metric=m),
            "%", _src("T1_rq1_finance", sector=sector, metric=m), sector=sector)
    for r in t2:
        figs[f"rq2.{r['group_b']}"] = figure(
            f"median site score difference, {r['group_a'].replace('_', ' ')} minus {r['group_b'].replace('_', ' ')}",
            {"estimate": r.get("median_diff"), "ci_low": r.get("ci_low"), "ci_high": r.get("ci_high"),
             "n": (r["n_a"] or 0) + (r["n_b"] or 0), "n_unit": "sites", "ci_method": "bootstrap",
             "note": r.get("note") or ""}, " points",
            _src("T2_rq2_sector_tests", {"estimate": "median_diff"}, comparison=r["comparison"]),
            comparison=r["comparison"], group_a=r["group_a"], group_b=r["group_b"], n_a=r["n_a"], n_b=r["n_b"],
            median_a=r.get("median_a"), median_b=r.get("median_b"), cliffs_delta=r.get("cliffs_delta"),
            effect=r.get("effect"), p_holm=r.get("p_holm"),
            significant=None if r.get("p_holm") is None else r["p_holm"] < config.ALPHA)
    prev = [r for r in t3 if r["sector"] == "all" and r["metric"] == "sites with at least one finding (%)"]
    rules = list(dict.fromkeys(r["rule_id"] for r in prev))
    found = list(dict.fromkeys(r["rule_id"] for r in prev if (r["estimate"] or 0) > 0))
    n_sites = prev[0]["n"] if prev else 0
    figs["rq3.rules_checked"] = count("India rules checked", len(rules))
    figs["rq3.rules_found"] = count("India rules found on at least one site", len(found), n_sites,
                                    prev[0]["n_unit"] if prev else "sites")
    barriers = [r for r in prev if r["estimate"] and r["outcome"] != "advisory"]     # advisory is not a barrier
    if barriers:
        top = max(barriers, key=lambda r: r["estimate"])                              # first of ties
        figs["rq3.most_common"] = figure(
            f"sites with at least one {top['rule_id']} finding", top, "%",
            _src("T3_rq3_india_rules", sector="all", rule_id=top["rule_id"], outcome=top["outcome"],
                 metric=top["metric"]), rule_id=top["rule_id"], outcome=top["outcome"])
    for r in prev:
        if r["outcome"] == "advisory" and r["estimate"]:
            figs[f"rq3.advisory.{r['rule_id']}"] = figure(
                f"sites with at least one {r['rule_id']} finding (advisory)", r, "%",
                _src("T3_rq3_india_rules", sector="all", rule_id=r["rule_id"], outcome="advisory", metric=r["metric"]),
                rule_id=r["rule_id"], outcome="advisory")
    m_count = "blocked journeys whose start page has zero axe critical violations (count)"
    m_excl = "blocked journeys whose start page was not audited (count)"
    m_share = ("blocked journeys whose start page has zero axe critical violations "
               "(% of blocked journeys with an audited start page)")
    m_done = "keyboard journeys completed (%)"
    for fid, metric, label, unit in (
            ("rq4.journeys_completed", m_done, "keyboard journeys completed", "%"),
            ("rq4.blocked_on_clean_page", m_count, "blocked keyboard journeys that started on a page axe-core "
                                                   "found no critical violation on", ""),
            ("rq4.blocked_not_judged", m_excl, "blocked keyboard journeys whose start page was not audited", ""),
            ("rq4.blocked_on_clean_page_share", m_share, "blocked journeys on pages axe-core calls clean", "%")):
        row = _row(t4, sector="all", metric=metric)
        if row is not None:
            figs[fid] = figure(label, row, unit, _src("T4_rq4_journeys", sector="all", metric=metric))
    m = "verified / fixes suggested (%)"
    row = _row(t5, rule_id="all rules", metric=m)
    if row is not None:
        figs["rq5.fixes_verified"] = figure("suggested fixes that were verified", row, "%",
                                            _src("T5_rq5_fix_verification", rule_id="all rules", metric=m))
    if t6 is not None:
        for fid, metric, label in (
                ("baseline.plain_100_ours_finds", "pages plain axe-core scores 100 where our tool finds violations (%)",
                 "pages plain axe-core scores 100 where our tool finds violations"),
                ("baseline.critical_only_ours", "pages with a critical violation found only by our tool (%)",
                 "pages with a critical violation found only by our tool")):
            figs[fid] = figure(label, _row(t6, part="pages", metric=metric), "%",
                               _src("T6_baseline", part="pages", metric=metric))
        v = [r for r in t6 if r["part"] == "validity"]
        figs["baseline.pages_compared"] = figure("pages compared with plain axe-core", v[0], "",
                                                 _src("T6_baseline", part="validity", metric=v[0]["metric"]))
        if len(v) > 1:
            figs["baseline.pages_left_out"] = figure("pages left out of the baseline comparison", v[1], "",
                                                     _src("T6_baseline", part="validity", metric=v[1]["metric"]))
    if t7 is not None:
        m = "median change in site score (wave 2 - wave 1)"
        figs["waves.median_score_change"] = figure("median change in site score, wave 2 minus wave 1",
                                                   _row(t7, part="site score", metric=m), " points",
                                                   _src("T7_waves", part="site score", metric=m))
    return figs


def headlines_from(figs: dict[str, dict]) -> list[dict]:
    """V1: one short set of sentences per research question, written only from the headline figures (numbers.json),
    each with its n and 95% interval. Wording describes associations, never causes."""
    out = []
    med = figs.get("rq1.median_site_score.regulated_finance")
    line = _not_computed(med, "Regulated finance, median site score") or (
        f"Regulated finance: median site score {_f(med['estimate'])} ({_ci(med)}), n = {med['n']} {med['n_unit']}.")
    out.append({"rq": "RQ1", "anchor": "rq1", "lines": [line]})

    lines = []
    for fid in (k for k in figs if k.startswith("rq2.")):          # table order (numbers.json keeps it)
        r = figs[fid]
        label = plain(r["comparison"])
        if r.get("estimate") is None:
            lines.append(f"{label}: not computed: {_reason(r)}.")
            continue
        p = f"Holm-adjusted p {_f(r['p_holm'], 'p_holm')}" if r.get("p_holm") is not None else "p not computed"
        lines.append(f"{label}: median difference {_f(r['estimate'])} (95% CI {_f(r['ci_low'])} to "
                     f"{_f(r['ci_high'])}), Cliff's delta {_f(r['cliffs_delta'], 'cliffs_delta')} ({r['effect']}), {p}, "
                     f"n = {r['n_a']} + {r['n_b']} sites. An association, not a cause.")
    out.append({"rq": "RQ2", "anchor": "rq2", "lines": lines or ["No sector comparison in this run."]})

    total, found, top = figs.get("rq3.rules_checked"), figs.get("rq3.rules_found"), figs.get("rq3.most_common")
    advisory = [figs[k] for k in figs if k.startswith("rq3.advisory.")]
    if not total or not total["estimate"]:
        lines = ["No India-specific results in this run."]
    elif not found["estimate"]:
        lines = [f"None of the {total['estimate']} India rules was found on any audited site (n = {found['n']} "
                 f"{found['n_unit']})."]
    else:
        lines = [f"The most common India-specific barrier is {top['rule_id']} ({plain(top['outcome']).lower()}): "
                 f"{_f(top['estimate'])}% of sites ({_ci(top)}), n = {top['n']} {top['n_unit']}."
                 if top else "No India-specific barrier (violation or needs review) was found on any audited site."]
        lines.append(f"{found['estimate']} of {total['estimate']} India rules were found on at least one site.")
        for a in advisory:
            name = ADVISORY_RULE_NAMES.get(a["rule_id"])
            lines.append(f"Advisory, beyond WCAG 2.1 AA: {a['rule_id']}{f' ({name})' if name else ''} was found on "
                         f"{_f(a['estimate'])}% of sites ({_ci(a)}), n = {a['n']} {a['n_unit']}.")
    out.append({"rq": "RQ3", "anchor": "rq3", "lines": lines})

    count, excl = figs.get("rq4.blocked_on_clean_page"), figs.get("rq4.blocked_not_judged")
    share = figs.get("rq4.blocked_on_clean_page_share")
    if count is None:
        lines = ["No keyboard journeys in this run."]
    else:
        line = (f"{count['estimate']} blocked keyboard {plural(count['estimate'], 'journeys')} started on a page where "
                f"axe-core found no critical violation")
        line += (f": {_f(share['estimate'])}% of {count['n']} {count['n_unit']} ({_ci(share)}), n = {share['n']} "
                 f"{share['n_unit']}." if share and share.get("estimate") is not None else
                 f" ({count['n']} {count['n_unit']}; share not computed).")
        lines = [line]
        if excl and excl["estimate"]:
            lines.append(f"{excl['estimate']} blocked {plural(excl['estimate'], 'journeys')} had no audited start "
                         f"page and {'is' if excl['estimate'] == 1 else 'are'} not counted.")
    out.append({"rq": "RQ4", "anchor": "rq4", "lines": lines})

    fx = figs.get("rq5.fixes_verified")
    line = _not_computed(fx, "Verified fixes") or (
        f"{_f(fx['estimate'])}% of suggested fixes were verified ({_ci(fx)}), n = {fx['n']} {fx['n_unit']}.")
    out.append({"rq": "RQ5", "anchor": "rq5", "lines": [line]})
    return out


def headlines(t1: list[dict], t2: list[dict], t3: list[dict], t4: list[dict], t5: list[dict]) -> list[dict]:
    """The headlines for these tables, through the same figures numbers.json holds (so nothing is typed in)."""
    from .numbers import round_trip
    return headlines_from(round_trip(headline_figures(t1, t2, t3, t4, t5)))


# ---------------------------------------------------------------- outputs: CSV tables, SVG figures, analysis.html
HEADERS = {"sector": "Sector", "metric": "Measure", "estimate": "Estimate", "ci_low": "95% CI low",
           "ci_high": "95% CI high", "n": "n", "n_unit": "n counts", "ci_method": "Interval", "note": "Note",
           "rule_id": "Rule", "outcome": "Outcome", "part": "Part", "comparison": "Comparison", "group_a": "Group A",
           "group_b": "Group B", "n_a": "n A", "n_b": "n B", "median_a": "Median A", "median_b": "Median B",
           "median_diff": "Median difference", "cliffs_delta": "Cliff's delta", "effect": "Effect size", "U": "U",
           "p_value": "p", "p_holm": "p (Holm)", "site": "Site", "goal": "Journey", "blocking_rules": "Blocking rules",
           "start_page": "Start page", "page_violations": "Page violations", "fix_suggested": "Fixes suggested",
           "verified": "Verified", "not_verified": "Not verified", "not_attempted": "Not attempted",
           "sites": "Sites", "sites_without_audited_page": "Sites without an audited page", "pages": "Pages",
           "pages_ok": "Audited", "pages_error": "Failed to load", "pages_skipped_robots": "Skipped: robots.txt",
           "pages_skipped_non_html": "Skipped: not HTML", "pages_blocked_by_protection": "Excluded: bot protection",
           "pages_with_coverage_notes": "With coverage notes"}
PLAIN_COLUMNS = {"sector", "comparison", "group_a", "group_b", "metric", "outcome"}   # ids shown as plain labels
# The T6 metric ids keep "our tool" (they are keys in numbers.json sources and the CSV tables); pages show
# "AccessAudit-IN" instead (labels.plain).
NUMERIC = {"estimate", "ci_low", "ci_high", "n", "n_a", "n_b", "median_a", "median_b", "median_diff", "cliffs_delta",
           "U", "p_value", "p_holm", "page_violations", "fix_suggested", "verified", "not_verified", "not_attempted",
           *(c for c in COVERAGE_COLUMNS if c != "sector")}


def _run_info(con: sqlite3.Connection, run: str | None, sites: int | None = None, private: bool = False) -> dict | None:
    """Run date (never the clock time); the run id itself only in a private analysis (it contains the time)."""
    if not run:
        return None
    started = con.execute("SELECT started_at FROM runs WHERE run_id = ?", (run,)).fetchone()[0] or ""
    info = {"date": started[:10], "tool": store.run_tool(con, run)}
    if sites is not None:
        info["sites"] = sites
    if private:
        info["run_id"] = run
    return info


def _write_csv(path, columns: list[str], rows: list[dict]) -> None:
    import csv
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(columns)
        for r in rows:
            w.writerow([store.csv_safe(r.get(c)) if isinstance(r.get(c), str) else ("" if r.get(c) is None else r.get(c))
                        for c in columns])


def _scipy_version() -> str:
    try:
        import scipy
        return scipy.__version__
    except ImportError:
        return "absent"


def baseline_intro(t6: list[dict] | None, pages: str, no_baseline: bool) -> list[str]:
    """The sentence(s) above T6 on the analysis page, from the validity rows."""
    if t6 is None:
        return ["The comparison with plain axe-core was left out of this analysis, so it is not shown."] if no_baseline \
            else ["No plain axe-core run of these pages is in this database, so this comparison is not shown."]
    validity = [r for r in t6 if r["part"] == "validity"]
    sites = next((r for r in validity if r["metric"].startswith("sites left out")), None)
    validity = [r for r in validity if r is not sites]
    extra = ([f"{_n_sites(sites['estimate'])} not covered by both runs {'is' if sites['estimate'] == 1 else 'are'} "
              f"left out of this comparison and named in the table."] if sites else [])
    if validity[0]["note"] == "validity check passed":
        return ["The shared axe rules gave identical results on every page compared (validity check passed)."] + extra
    if pages == "matching":
        return [f"Primary comparison: the {validity[0]['estimate']} pages where the shared axe rules gave identical "
                f"results; {validity[1]['estimate']} pages where they differed between the two runs are left out."] \
            + extra
    return [f"Sensitivity analysis: all {validity[0]['n']} pages, of which "
            f"{validity[0]['n'] - validity[0]['estimate']} gave different results for the shared axe rules."] + extra


def _n_sites(k: int) -> str:
    return f"{k} {plural(k, 'sites')}"


def run_analysis(db_path, out_dir, *, run: str | None = None, baseline: str | None = None, wave2: str | None = None,
                 site_ids: bool = False, key: str | None = None, baseline_pages: str = "refuse",
                 no_baseline: bool = False, mixed_rules: bool = False) -> dict:
    """The whole B6 analysis: read-only database in, tables/*.csv, figures/*.svg, numbers.json (N1), analysis.html and
    manifest.json out.
    No generation time is written anywhere, so the same database always gives byte-identical files."""
    import json
    from pathlib import Path

    from markupsafe import Markup

    from . import __version__, figures, project_view, theme
    from .report import _asset, jinja_env

    site_label = labeller(site_ids, key)                   # refuses up front without a key (decision D7)
    page_label = page_labeller(site_ids, key)
    con = store.connect_readonly(Path(db_path))
    runs = pick_runs(con, run, baseline, wave2, no_baseline, mixed_rules)
    every_site = load_sites(con, runs["run"])
    sites = originals(every_site)              # primary analysis: original sites only (protocol); replacements below
    t0 = coverage_table(sites)
    t1 = rq1_table(sites, documents_stored=store._has_table(con, "documents"))
    t2 = rq2_table(score_groups(sites))
    t8 = attrition_table(every_site)
    t9 = rq2_table(score_groups(every_site))   # sensitivity analysis: the same tests with the replacement sites
    t3 = rq3_table(sites)
    t4, t4b = rq4_tables(sites, site_label, page_label)
    t5 = rq5_table(sites)
    t6 = baseline_table(con, runs["run"], runs["baseline"], baseline_pages, site_label) if runs["baseline"] else None
    t7 = waves_table(con, runs["run"], runs["wave2"]) if runs["wave2"] else None
    scores: dict[str, list[float]] = {}
    for s in sites:
        if s.summary.get("site_score") is not None:
            scores.setdefault(s.sector, []).append(s.summary["site_score"])

    tables = {"T0_coverage": (COVERAGE_COLUMNS, t0), "T1_rq1_finance": (T1_COLUMNS, t1),
              "T2_rq2_sector_tests": (T2_COLUMNS, t2), "T3_rq3_india_rules": (T3_COLUMNS, t3),
              "T4_rq4_journeys": (T4_COLUMNS, t4), "T4b_blocked_on_clean_pages": (T4B_COLUMNS, t4b),
              "T5_rq5_fix_verification": (T5_COLUMNS, t5)}
    tables["T8_attrition"] = (ATTRITION_COLUMNS, t8)
    tables["T9_sensitivity_with_replacements"] = (T2_COLUMNS, t9)
    if t6 is not None:
        tables["T6_baseline"] = (T6_COLUMNS, t6)
    if t7 is not None:
        tables["T7_waves"] = (T7_COLUMNS, t7)
    fig_makers = {"F1_site_scores": lambda st: figures.f1_site_scores(t1, scores, st),
            "F2_sector_comparison": lambda st: figures.f2_sector_comparison(t2, st),
            "F3_india_rule_prevalence": lambda st: figures.f3_india_rules(t3, st),
            "F4_journey_outcomes": lambda st: figures.f4_journeys(t4, st),
            "F5_fix_verification": lambda st: figures.f5_fix_verification(t5, st)}
    if t7 is not None:
        fig_makers["F6_score_change"] = lambda st: figures.f6_score_change(t7, st)

    out = Path(out_dir)
    (out / "tables").mkdir(parents=True, exist_ok=True)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    for name, (cols, rows) in tables.items():
        _write_csv(out / "tables" / f"{name}.csv", cols, rows)
    for name, make in fig_makers.items():
        (out / "figures" / f"{name}.svg").write_text(make(True), encoding="utf-8")
    print_makers = {"F1_site_scores": lambda st, lay: figures.f1_site_scores(t1, scores, st, lay),     # V6
                    "F2_sector_comparison": lambda st, lay: figures.f2_sector_comparison(t2, st, lay),
                    "F3_india_rule_prevalence": lambda st, lay: figures.f3_india_rules(t3, st, lay),
                    "F4_journey_outcomes": lambda st, lay: figures.f4_journeys(t4, st, lay),
                    "F5_fix_verification": lambda st, lay: figures.f5_fix_verification(t5, st, lay)}
    if t7 is not None:
        print_makers["F6_score_change"] = lambda st, lay: figures.f6_score_change(t7, st, lay)
    print_files = figures.write_print_figures(out / "figures" / "print", print_makers)

    from . import numbers as nb
    figs = headline_figures(t1, t2, t3, t4, t5, t0=t0, t6=t6, t7=t7)
    nums = nb.write(out / "numbers.json", {          # N1: written, then read back: the page uses only what the file holds
        "schema": nb.SCHEMA, "kind": "analysis", "pseudonymised": not site_ids,
        "run": nb.run_reference(runs["run"], site_ids, key), "baseline_run": nb.run_reference(runs["baseline"], site_ids, key),
        "wave2_run": nb.run_reference(runs["wave2"], site_ids, key), "baseline_pages": baseline_pages if runs["baseline"] else None,
        "results_db_sha256": nb.file_sha256(db_path), "code_commit": nb.code_commit(),
        "rules_version": nb.rules_version(store.run_env(con, runs["run"]) or {}),
        "tool_version": __version__, "alpha": config.ALPHA, "figures": figs})
    heads = headlines_from(nums["figures"])                       # V1: written from numbers.json, never typed in
    axe = con.execute("SELECT tool_version, axe_version FROM runs WHERE run_id = ?", (runs["run"],)).fetchone()
    from .environment import differences
    envs = {label: store.run_env(con, runs[key]) if runs[key] else None
            for label, key in (("wave 1", "run"), ("baseline", "baseline"), ("wave 2", "wave2"))}
    private = site_ids
    m = {"database": Path(db_path).name, "pseudonymised": not site_ids,
         "wave1": _run_info(con, runs["run"], len(sites), private),
         "primary_sites": len(sites), "replacement_sites": len(every_site) - len(sites), "baseline": _run_info(con, runs["baseline"], None, private),
         "baseline_pages": baseline_pages if runs["baseline"] else None,
         "wave2": _run_info(con, runs["wave2"], None, private), "tool_version": axe[0] or __version__,
         "rules_versions": {label: run_rules(con, runs[k]) for label, k in (("wave 1", "run"), ("wave 2", "wave2"))
                            if runs[k]},
         "mixed_rules_allowed": bool(mixed_rules and runs["wave2"] and run_rules(con, runs["run"]) != run_rules(con, runs["wave2"])),
         "axe_version": axe[1] or "", "seed": config.ANALYSIS_SEED, "bootstrap_n": config.BOOTSTRAP_N,
         "z_95": config.Z_95, "min_n_for_ci": config.ANALYSIS_MIN_N_FOR_CI, "scipy": _scipy_version(),
         "interval_methods": INTERVAL_METHODS,
         "environments": envs, "environment_differences": differences(envs),
         "request_caps": {label: request_caps(envs[label]) for label, key in
                          (("wave 1", "run"), ("baseline", "baseline"), ("wave 2", "wave2")) if runs[key]},
         "headlines": [{"rq": h["rq"], "lines": h["lines"]} for h in heads],
         "protocol_tests": [f"Mann-Whitney U (two-sided), {a} vs {b}, site score" for a, b in RQ2_COMPARISONS]
         + ["Holm correction over these two tests"],
         "numbers": "numbers.json",
         "tables": [f"tables/{n}.csv" for n in tables], "figures": [f"figures/{n}.svg" for n in fig_makers],
         "print_figures": [f"figures/print/{n}" for n in print_files]}
    (out / "manifest.json").write_text(json.dumps(m, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    def t(name, label, caption):
        cols, rows = tables[name]
        return {"label": label, "caption": " ".join(x for x in (caption, interval_caption(rows)) if x),
                "columns": cols, "rows": rows, "id": name, "short": label.split(".")[0]}
    import inspect
    from .study import bootstrap_median_diff
    t2_seed = inspect.signature(bootstrap_median_diff).parameters["seed"].default
    # Wide screens and print: the SVG; narrow screens: the same chart as an HTML list (figures._html_*, same rows).
    inline = {name: {"svg": Markup(make(False)), "narrow": Markup(make("html"))} for name, make in fig_makers.items()}
    sections = [
        {"id": "coverage", "title": "What was audited", "figure": None, "intro": [
            "Pages that failed to load, were disallowed by robots.txt or were bot-protection pages are excluded from "
            "every number below; they are counted here."],
         "tables": [t("T0_coverage", "T0. Coverage per sector", "Counts of sites and pages by audit status.")]},
        {"id": "attrition", "title": "Attrition and replacements", "figure": None, "intro": [
            "From the intended sample to the final one. A site not reached is reported as not testable by automated "
            "tools: it is counted here, never scored or ranked. Every other table uses the original sites only "
            "(primary analysis); T9 repeats the RQ2 tests with the replacement sites (sensitivity analysis)."],
         "tables": [t("T8_attrition", "T8. Attrition per sector and subgroup", "Counts of sites."),
                    t("T9_sensitivity_with_replacements", "T9. RQ2 tests including replacement sites",
                      "Sensitivity analysis: the same tests as T2 on original and replacement sites.")]},
        {"id": "rq1", "title": "RQ1. How accessible are SEBI/RBI-regulated platforms?", "intro": [
            "Descriptive, as the protocol says. The other sectors are shown for context; RQ2 tests the difference."],
         "figure": inline["F1_site_scores"], "figure_caption": "F1. One dot per site; the bar marks the median and "
                                                               "the line under it its 95% CI.",
         "tables": [t("T1_rq1_finance", "T1. Descriptive measures per sector", "Estimate, 95% CI and n per measure.")]},
        {"id": "rq2", "title": "RQ2. Do they differ from government and commercial platforms?", "intro": [
            "Exactly the protocol's two tests on the site score, Holm-corrected together. A difference is an "
            "association, not a cause."],
         "figure": inline["F2_sector_comparison"], "figure_caption": "F2. Median difference with its 95% CI; the "
                                                                     "dashed line marks no difference.",
         "tables": [t("T2_rq2_sector_tests", "T2. Sector comparisons on the site score",
                      "Mann-Whitney U, Cliff's delta and the 95% CI of the median difference: percentile bootstrap "
                      f"that resamples sites within each group ({config.BOOTSTRAP_N} resamples, seed {t2_seed}).")]},
        {"id": "rq3", "title": "RQ3. Which India-specific barriers exist, and how common are they?", "intro": [
            "Violations and findings that need review are kept apart. These checks are unique to AccessAudit-IN."],
         "figure": inline["F3_india_rule_prevalence"], "figure_caption": "F3. Share of sites with at least one "
                                                                         "finding, all sectors, with 95% CI.",
         "tables": [t("T3_rq3_india_rules", "T3. India-specific rules per sector",
                      "Share of sites with a finding and findings per audited page.")]},
        {"id": "rq4", "title": "RQ4. Does the journey agent find barriers that page scans miss?", "intro": [
            "The protocol's count: blocked keyboard journeys whose start page has no critical axe-core violation."],
         "figure": inline["F4_journey_outcomes"], "figure_caption": "F4. Journey outcomes per sector, counts written "
                                                                   "beside each bar.",
         "tables": [t("T4_rq4_journeys", "T4. Keyboard journeys per sector",
                      "Counts and rates with 95% CI. The share of blocked journeys on pages axe-core calls clean is "
                      "out of the blocked journeys whose start page was audited; those whose start page was not "
                      "audited are counted on their own row and left out of that share."),
                    t("T4b_blocked_on_clean_pages", "T4b. Blocked journeys on pages axe-core calls clean",
                      "One row per journey.")]},
        {"id": "rq5", "title": "RQ5. How often can suggested fixes be verified?", "intro": [
            "Share verified among fixes suggested; fixes not attempted (iframe, budget, page not restored) are "
            "counted apart. Verified among all page violations is shown too."],
         "figure": inline["F5_fix_verification"], "figure_caption": "F5. Share of suggested fixes that were "
                                                                    "verified, with 95% CI.",
         "tables": [t("T5_rq5_fix_verification", "T5. Fix verification per rule", "Counts and shares with 95% CI.")]},
        {"id": "baseline", "title": "AccessAudit-IN and plain axe-core", "figure": None,
         "intro": baseline_intro(t6, baseline_pages, no_baseline),
         "tables": [t("T6_baseline", "T6. Baseline comparison", "Aggregates only.")] if t6 is not None else []},
    ]
    if t7 is not None:                       # review fix 8: no "Two waves" section without a second wave
        sections.append({"id": "waves", "title": "Two waves", "figure": inline.get("F6_score_change"),
                         "figure_caption": "F6. Median change in site score with its 95% CI.",
                         "intro": ["Descriptive only: the protocol names no test for waves."],
                         "tables": [t("T7_waves", "T7. Wave 1 and wave 2",
                                      "Counts kept apart; median score change with 95% CI.")]})
    toc = [("verdict-h", "In short"), ("headlines", "Headline findings"), ("method", "How to read the numbers")] + [(s["id"], s["title"].split(".")[0] if s["id"].startswith("rq")
                                                      else s["title"]) for s in sections]
    html = jinja_env().get_template("analysis.html.j2").render(
        m=m, project=project_view(), sections=sections, toc=toc, headers=HEADERS, numeric=NUMERIC, plain_columns=PLAIN_COLUMNS, headlines=heads, numbers=nums,
        verdict=nb.analysis_verdict(nums), tile_items=nb.analysis_tiles(nums),
        note_chars=config.ANALYSIS_NOTE_INLINE_CHARS, analysis_js=_asset("analysis.js"),
        css=Markup(theme.css_variables()) + "\n" + _asset("report.css") + "\n" + _asset("analysis.css") + "\n"
        + Markup(figures.page_css()), js=_asset("report.js"), theme_init=_asset("theme-init.js"))
    (out / "analysis.html").write_text(html, encoding="utf-8")
    return {"html": out / "analysis.html", "manifest": out / "manifest.json", "numbers": out / "numbers.json",
            "tables": list(tables), "figures": list(fig_makers), "runs": runs}
