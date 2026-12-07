"""Wave comparison (FR14): what was fixed, what is new, what persists between two audits of the same sites.

Both runs must be AccessAudit-IN runs (a plain-axe baseline is never compared as a "wave"). Pages are matched by
site and URL path (compare.page_key); only pages audited in BOTH waves are compared, so a page that was blocked or
failed in one wave can never look "fixed". Page findings (axe, India rules, PDF) are matched in two passes:

  1. exact     - same page, rule, outcome and element selector           -> persisting
  2. same rule - same page, rule and outcome, but a different selector   -> persisting (element moved)
                 (the page's HTML changed; paired in order, so a redesign is not "1 fixed + 1 new")
  leftovers    - before only -> fixed;  after only -> new

The four counts are always reported separately. Keyboard journeys are compared by status (completed / blocked)
per site + goal + start page, so their findings are not counted twice.
"""
from __future__ import annotations

import json
import statistics
import sqlite3

from .compare import page_key, pages_with_findings
from .environment import differences
from .store import run_env

STATUSES = ("fixed", "new", "persisting", "persisting_moved")
OUTCOMES = ("violation", "needs_review")


class DiffError(ValueError):
    """The two runs cannot be compared as waves."""


def match_findings(before: list[dict], after: list[dict]) -> list[dict]:
    """Classify the findings of one page. Each finding: {rule_id, outcome, impact, selector}."""
    def group(findings, key):
        g: dict[tuple, list[dict]] = {}
        for f in findings:
            g.setdefault(key(f), []).append(f)
        return g

    def exact(f):   # pass 1 key: same rule, outcome and element
        return f["rule_id"], f["outcome"], f["selector"]

    def rule(f):    # pass 2 key: same rule and outcome, any element
        return f["rule_id"], f["outcome"]

    out: list[dict] = []
    # Pass 1: the same element is still failing the same rule -> persisting.
    waiting = group(after, exact)
    unmatched_before = []
    for f in before:
        if waiting.get(exact(f)):
            waiting[exact(f)].pop(0)
            out.append({**_view(f), "status": "persisting", "selector_after": f["selector"]})
        else:
            unmatched_before.append(f)
    unmatched_after = [g for fs in waiting.values() for g in fs]
    # Pass 2: same rule on the same page, different element (HTML changed) -> persisting (element moved), in order.
    waiting = group(unmatched_after, rule)
    for f in unmatched_before:
        if waiting.get(rule(f)):
            g = waiting[rule(f)].pop(0)
            out.append({**_view(f), "status": "persisting_moved", "selector_after": g["selector"]})
        else:
            out.append({**_view(f), "status": "fixed", "selector_after": ""})
    # Whatever is still waiting only exists after: new.
    for fs in waiting.values():
        for g in fs:
            out.append({**_view(g), "status": "new", "selector": "", "selector_after": g["selector"]})
    return out


def _view(f: dict) -> dict:
    return {"rule_id": f["rule_id"], "outcome": f["outcome"], "impact": f["impact"], "selector": f["selector"]}


def _page_findings(findings: list[dict]) -> list[dict]:
    """Findings compared page by page (journeys are compared by status instead; advisories are not counted)."""
    return [f for f in findings if f["source"] != "journey" and f["outcome"] in OUTCOMES]


def _counts(items: list[dict]) -> dict:
    return {o: {s: sum(1 for i in items if i["outcome"] == o and i["status"] == s) for s in STATUSES} for o in OUTCOMES}


def _tool(con: sqlite3.Connection, run: str) -> str | None:
    cols = {r[1] for r in con.execute("PRAGMA table_info(runs)")}
    row = con.execute("SELECT " + ("COALESCE(tool, 'accessaudit')" if "tool" in cols else "'accessaudit'")
                      + " FROM runs WHERE run_id = ?", (run,)).fetchone()
    return row[0] if row else None


def latest_two(con: sqlite3.Connection) -> tuple[str, str] | None:
    """The two most recent AccessAudit-IN runs, oldest first; runs marked aborted in their notes are skipped."""
    from .store import ABORTED
    cols = {r[1] for r in con.execute("PRAGMA table_info(runs)")}
    where = "AND COALESCE(tool, 'accessaudit') = 'accessaudit' " if "tool" in cols else ""
    rows = [r[0] for r in con.execute(f"SELECT run_id FROM runs WHERE COALESCE(notes, '') NOT LIKE ? {where}"
                                      "ORDER BY started_at DESC, rowid DESC LIMIT 2", (ABORTED + "%",))]
    return (rows[1], rows[0]) if len(rows) == 2 else None


def default_pair(con: sqlite3.Connection) -> tuple[str, str] | None:
    """latest_two when no run ids are given, refused (DiffError) when that choice is ambiguous: a run that is one half
    of a paired run (one crawl, two rules versions) could be compared with its own other half or with another wave."""
    from .store import run_pair
    pair = latest_two(con)
    if pair is None:
        return None
    halves = [r for r in pair if run_pair(con, r)]
    if halves:
        named = ", ".join(f"{r} (paired with {run_pair(con, r)})" for r in halves)
        raise DiffError(f"The latest runs are not an unambiguous before/after pair: {named} "
                        f"{'is' if len(halves) == 1 else 'are'} half of a paired run. Name both runs with "
                        "--before and --after.")
    return pair


def diff_runs(con: sqlite3.Connection, before: str, after: str) -> dict:
    for run in (before, after):
        tool = _tool(con, run)
        if tool is None:
            raise DiffError(f"Run {run} is not in this database.")
        if tool != "accessaudit":
            raise DiffError(f"Run {run} was made by {tool}; waves must both be AccessAudit-IN runs "
                            "(use `accessaudit compare` for the plain-axe baseline).")
    if before == after:
        raise DiffError("Choose two different runs.")
    pb, pa = pages_with_findings(con, before), pages_with_findings(con, after)
    names = dict(con.execute("SELECT site_id, name FROM sites WHERE run_id IN (?, ?)", (before, after)).fetchall())
    scores = {run: {sid: json.loads(sj or "{}").get("site_score") for sid, sj in
                    con.execute("SELECT site_id, summary_json FROM sites WHERE run_id = ?", (run,))} for run in (before, after)}
    sites: dict[str, dict] = {}
    excluded = []
    for key in sorted(set(pb) | set(pa)):
        site, page = key
        b, a = pb.get(key), pa.get(key)
        if not (b and a and b["status"] == "ok" and a["status"] == "ok"):
            excluded.append({"site_id": site, "page": page, "before": b["status"] if b else "not audited",
                             "after": a["status"] if a else "not audited"})
            continue
        items = [{"site_id": site, "page": page, **i}
                 for i in match_findings(_page_findings(b["findings"]), _page_findings(a["findings"]))]
        s = sites.setdefault(site, {"site_id": site, "name": names.get(site, site), "pages": [], "items": []})
        s["pages"].append({"page": page, "score_before": b["score"], "score_after": a["score"]})
        s["items"] += items
    # Journeys: status change per site + goal + start page.
    def journeys(run):
        return {(sid, goal, page_key(url)): (status, reason) for sid, goal, url, status, reason in con.execute(
            "SELECT site_id, goal, url, status, reason FROM journeys WHERE run_id = ?", (run,))}
    jb, ja = journeys(before), journeys(after)
    for key in sorted(set(jb) & set(ja)):
        (sb, _), (sa, ra) = jb[key], ja[key]
        change = ("fixed" if sb == "blocked" and sa == "completed" else
                  "new" if sb == "completed" and sa == "blocked" else
                  "still blocked" if sb == sa == "blocked" else "unchanged" if sb == sa else f"{sb} -> {sa}")
        s = sites.setdefault(key[0], {"site_id": key[0], "name": names.get(key[0], key[0]), "pages": [], "items": []})
        s.setdefault("journeys", []).append({"goal": key[1], "page": key[2], "before": sb, "after": sa,
                                             "change": change, "reason_after": ra})
    for s in sites.values():
        s["counts"] = _counts(s["items"])
        s.setdefault("journeys", [])
        s["site_score_before"] = scores[before].get(s["site_id"])
        s["site_score_after"] = scores[after].get(s["site_id"])
        sb_, sa_ = s["site_score_before"], s["site_score_after"]
        s["score_change"] = round(sa_ - sb_, 1) if sb_ is not None and sa_ is not None else None
    all_items = [i for s in sites.values() for i in s["items"]]
    changes = [s["score_change"] for s in sites.values() if s["score_change"] is not None]
    return {"before": before, "after": after, "sites": sorted(sites.values(), key=lambda s: s["site_id"]),
            "totals": _counts(all_items), "median_score_change": statistics.median(changes) if changes else None,
            "excluded_pages": excluded,
            "environment_differences": differences({"wave 1": run_env(con, before), "wave 2": run_env(con, after)})}


def pseudonymise(con: sqlite3.Connection, r: dict, key: str | None = None) -> dict:
    """A copy of a diff_runs result that can be shared, with the same key and labels as `analyse` and the dataset
    export: each site becomes its keyed pseudonym (S-...), each page its template role or keyed page label (P-...,
    store.page_labels), each element selector its keyed hash (H-..., store.selector_hash: the same element keeps the
    same code in both waves, while the selector, which can name the organisation or quote the page's text, is not
    shared), and in journey goals and reasons every web or e-mail address and every word naming the site (name, id,
    hosts: report.scrubber) is replaced. Counts and statuses are unchanged; the input is not."""
    import copy

    from .report import scrubber, site_tokens
    from .store import page_labels, pseudonym, selector_hash
    out = copy.deepcopy(r)
    pages: dict[tuple[str, str], str] = {}
    urls: dict[str, set[str]] = {}
    for run in (r["after"], r["before"]):              # the earlier wave's label wins when both have the page
        for (site, url), label in page_labels(con, run, key).items():
            pages[(site, page_key(url))] = label
            urls.setdefault(site, set()).add(url)
    names = {s["site_id"]: s["name"] for s in r["sites"]}

    def site_of(site_id: str) -> str:
        return pseudonym(site_id, key)

    def page_of(site_id: str, page: str) -> str:
        return pages.get((site_id, page)) or _page_pseudonym(site_id, page, key)

    for s in out["sites"]:
        sid = s["site_id"]
        label = site_of(sid)
        scrub = scrubber(site_tokens(names.get(sid, sid), sid, sorted(urls.get(sid, ()))), label)
        s["site_id"] = s["name"] = label
        for p in s["pages"]:
            p["page"] = page_of(sid, p["page"])
        for i in s["items"]:
            i["site_id"], i["page"] = label, page_of(sid, i["page"])
            i["selector"], i["selector_after"] = (selector_hash(sid, i["selector"], key),
                                                  selector_hash(sid, i["selector_after"], key))
        for j in s["journeys"]:
            j["page"], j["goal"], j["reason_after"] = page_of(sid, j["page"]), scrub(j["goal"]), scrub(j["reason_after"])
    for p in out["excluded_pages"]:
        p["site_id"], p["page"] = site_of(p["site_id"]), page_of(p["site_id"], p["page"])
    out["sites"].sort(key=lambda s: s["site_id"])          # in pseudonym order, so the order names nothing
    out["excluded_pages"].sort(key=lambda p: (p["site_id"], p["page"]))
    out["pseudonymised"] = True
    return out


def _page_pseudonym(site_id: str, page: str, key: str | None = None) -> str:
    """Keyed page label (P-...) for a page path that is not in the pages table (e.g. a journey's start page)."""
    from .store import page_pseudonym
    return page_pseudonym(site_id, "https://page.invalid" + page, key)


def headline(r: dict) -> str:
    v = r["totals"]["violation"]
    persist = v["persisting"] + v["persisting_moved"]
    fixed = f"{v['fixed']} violation was fixed" if v["fixed"] == 1 else f"{v['fixed']} violations were fixed"
    return (f"Between the two audits, {fixed}, {v['new']} {'is' if v['new'] == 1 else 'are'} new "
            f"and {persist} {'persists' if persist == 1 else 'persist'}"
            + (f" ({v['persisting_moved']} on elements that changed)." if v["persisting_moved"] else "."))


def render_change_report(r: dict, title: str, now=None) -> str:
    """Self-contained accessible HTML, same design system as the audit report."""
    from markupsafe import Markup

    from . import __version__, project_view, theme
    from .report import _asset, generated_stamp, jinja_env
    generated, generated_iso = generated_stamp(now)
    js = [j for s in r["sites"] for j in s["journeys"]]
    return jinja_env().get_template("change_report.html.j2").render(
        r=r, title=title, project=project_view(), version=__version__, statuses=STATUSES, headline=headline(r),
        journeys_fixed=sum(1 for j in js if j["change"] == "fixed"), journeys_new=sum(1 for j in js if j["change"] == "new"),
        generated=generated, generated_iso=generated_iso,
        css=Markup(theme.css_variables()) + "\n" + _asset("report.css"), js=_asset("report.js"),
        theme_init=_asset("theme-init.js"))
