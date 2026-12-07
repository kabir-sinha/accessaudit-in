"""Self-contained HTML report (one file, works offline) + JSON dump.

All content is in the HTML; a small inline script only adds conveniences
(theme switch, findings filter, copy buttons), so the report still works with
JavaScript off. The report must pass the tool's own audit with zero violations in
light and dark mode (tests/test_integration.py) - an accessibility tool with an
inaccessible report would lose all credibility.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import statistics
from importlib import resources
from pathlib import Path
from urllib.parse import urlparse

from jinja2 import Environment, PackageLoader, select_autoescape
from markupsafe import Markup, escape

from . import __version__, config, project_view, theme
from .auditor import all_findings
from .axe_runner import AXE_VERSION
from .models import SiteResult
from .wcag import sc_ref

_ORDER = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3}
_OUTCOME_LABEL = {"violation": "Violation", "needs_review": "Needs review", "advisory": "Advisory"}
_OUTCOME_ORDER = {"violation": 0, "needs_review": 1, "advisory": 2}
_OUTCOME_PLURAL = {"violation": "Violations", "needs_review": "Needs review", "advisory": "Advisory"}
_PAGE_STATUS = {
    "ok": "Audited",
    "error": "Failed to load",
    "skipped_robots": "Skipped: robots.txt",
    "skipped_non_html": "Skipped: not HTML",
    "blocked_by_protection": "Excluded: bot protection",
}
_JOURNEY_STATUS = {"completed": "Completed", "blocked": "Blocked", "not_found": "Goal not found", "error": "Error"}


def _groups(site: SiteResult) -> list[dict]:
    g: dict[tuple, dict] = {}
    for f in all_findings(site):
        key = (f.rule_id, f.outcome)
        e = g.setdefault(key, {"rule_id": f.rule_id, "outcome": f.outcome,
                               "outcome_label": _OUTCOME_LABEL.get(f.outcome, f.outcome),
                               "impact": f.impact, "wcag": f.wcag, "message": f.message.split(". Fix")[0],
                               "help_url": f.help_url, "entries": [], "count": 0})
        if _ORDER.get(f.impact, 9) < _ORDER.get(e["impact"], 9):
            e["impact"] = f.impact
        e["entries"].append(f)
        e["count"] += 1
        e["wcag"] = sorted(set(e["wcag"]) | set(f.wcag), key=lambda x: [int(n) for n in x.split(".")])
    out = list(g.values())
    for e in out:
        e["wcag_refs"] = [r for r in (sc_ref(s) for s in e["wcag"]) if r]
        # Same snippet + same fix on many elements (one template bug) -> show once with a count.
        uniq: dict[tuple, dict] = {}
        for f in e["entries"]:
            k = (f.snippet, json.dumps((f.fix or {}).get("value")), f.url)
            if k in uniq:
                uniq[k]["dupes"] += 1
            else:
                uniq[k] = {"f": f, "dupes": 0}
        e["shown"] = list(uniq.values())
    out.sort(key=lambda e: (_OUTCOME_ORDER.get(e["outcome"], 9), _ORDER.get(e["impact"], 9), -e["count"]))
    return out


def _script_lang(ch: str) -> str | None:
    cp = ord(ch)
    for name, spec in config.INDIC_SCRIPTS.items():
        lo, hi = spec["range"]
        if lo <= cp <= hi:
            return config.SCRIPT_DEFAULT_LANG[name]
    return None


def indic_spans(text) -> Markup:
    """Escape text and wrap every run of Indic script in <span lang="..">,
    so the generated report never makes the mistake IN-LANG-01 detects."""
    s = str(text or "")
    out, buf, cur = [], [], None

    def flush():
        if not buf:
            return
        text_run = "".join(buf)
        tail = ""
        if cur:  # trailing spaces/quotes after the last Indic letter belong outside the span
            core = text_run.rstrip(" \t\n\"'()-–,.!?")
            core = core if core else text_run
            tail = text_run[len(core):]
            text_run = core
        chunk = escape(text_run)
        out.append(Markup(f'<span lang="{cur}">') + chunk + Markup("</span>") if cur else chunk)
        if tail:
            out.append(escape(tail))
        buf.clear()

    for ch in s:
        lang = _script_lang(ch)
        if lang is None and cur is not None and (ch.isspace() or ch in ",.!?-–\"'()"):
            buf.append(ch)  # keep spaces/punctuation inside the current Indic run
            continue
        if lang != cur:
            flush()
            cur = lang
        buf.append(ch)
    flush()
    return Markup("").join(out)


def _asset(name: str) -> Markup:
    """Inline a CSS/JS file from templates/ verbatim (not parsed by Jinja, so
    braces in CSS/JS can never be mistaken for template syntax)."""
    return Markup(resources.files("accessaudit").joinpath("templates", name).read_text(encoding="utf-8"))


def _plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def severity_bar(by_impact: dict) -> list[dict]:
    """Segments for the stacked severity bar: share of violations per impact."""
    total = sum(by_impact.get(k, 0) for k in theme.SEVERITIES)
    out, x = [], 0.0
    for k in theme.SEVERITIES:
        pct = round(100 * by_impact.get(k, 0) / total, 2) if total else 0.0
        out.append({"impact": k, "count": by_impact.get(k, 0), "pct": pct, "x": round(x, 2)})  # x = SVG offset
        x += pct
    return out


def headline(totals: dict) -> str:
    """One plain-language sentence for readers who stop after the first line."""
    if not totals["pages"]:
        return "No page could be audited in this run, so no accessibility result is reported."
    parts = [f"{_plural(totals['violations'], 'WCAG 2.1 AA violation')} "
             f"found on {_plural(totals['pages'], 'audited page')} across {_plural(totals['sites'], 'site')}"]
    if totals["violations"]:
        parts[0] += f"; {totals['critical']} {'is' if totals['critical'] == 1 else 'are'} critical"
    if totals["journeys"]:
        parts.append(f"{totals['journeys_ok']} of {_plural(totals['journeys'], 'keyboard journey')} where the goal "
                     f"was found {'was' if totals['journeys_ok'] == 1 else 'were'} completed")
    return ". ".join(parts) + "."


def page_rows(site: SiteResult) -> list[dict]:
    rows = []
    for p in site.pages:
        rows.append({"url": p.url, "title": p.title, "status": p.status,
                     "status_label": _PAGE_STATUS.get(p.status, p.status), "score": p.score,
                     "violations": sum(1 for f in p.findings if f.outcome == "violation"),
                     "needs_review": sum(1 for f in p.findings if f.outcome == "needs_review"),
                     "note": p.error, "notes": p.notes})
    return rows


def sector_overview(sites: list[SiteResult]) -> list[dict]:
    """Descriptive numbers per sector (no significance tests here: those run in
    `accessaudit study`, exactly as docs/STUDY_PROTOCOL.md specifies)."""
    by: dict[str, list[SiteResult]] = {}
    for s in sites:
        by.setdefault(s.sector, []).append(s)
    rows = []
    for sector, group in sorted(by.items()):
        scores = [s.summary.get("site_score") for s in group if s.summary.get("site_score") is not None]
        rows.append({
            "sector": sector, "sites": len(group), "scored": len(scores),
            "median": round(statistics.median(scores), 1) if scores else None,
            "min": min(scores) if scores else None, "max": max(scores) if scores else None,
            "critical": sum(s.summary.get("violations_by_impact", {}).get("critical", 0) for s in group),
            "journeys_ok": sum(s.summary.get("journeys_completed", 0) for s in group),
            "journeys": sum(s.summary.get("journeys_attempted", 0) for s in group),
        })
    return rows


def page_link(url: str) -> Markup:
    """A page in a report: a link showing the address path in a named report; in a pseudonymised report the page
    label (role or P-...) as plain text, because there is no address to link to."""
    if re.match(r"https?://", url or ""):
        return Markup('<a href="{}">{}</a>').format(url, urlparse(url).path or "/")
    return Markup('<span class="page-label">{}</span>').format(url)


def jinja_env() -> Environment:
    """One template environment for every generated page (report and dashboard)."""
    env = Environment(loader=PackageLoader("accessaudit", "templates"), autoescape=select_autoescape(["html", "j2"]))
    env.filters["indic"] = indic_spans
    from .labels import display_name, plain, wcag_list
    env.filters["display_name"] = display_name               # B7: consistent title case for site names (display only)
    env.filters["plain"] = plain                             # review fix 3: ids shown as plain labels
    env.filters["wcag_list"] = wcag_list                     # WCAG 2.2 criteria carry "(2.2)"
    from .labels import count, num
    env.filters["num"] = num                                 # review fix 4: one decimal on every page
    env.filters["count"] = count                             # "1 site", "2 sites"
    env.filters["urlpath"] = lambda u: (urlparse(u).path or "/")
    env.filters["pagelink"] = page_link                      # U5: a link only for a real address (named report)
    from .fixes import fix_diff
    env.filters["fix_diff"] = fix_diff                       # V5: before / change / after of a verified fix
    from . import guidance
    env.filters["who"] = guidance.who                        # U6: who is affected, one plain line per finding
    env.filters["how"] = lambda rule_id: guidance.how(rule_id)   # U6: how to fix, one plain line per finding
    env.globals["glossary_terms"] = guidance.GLOSSARY        # U7: terms defined at first use and at the end
    env.globals["define"] = dict(guidance.GLOSSARY)
    return env


def site_view(s: SiteResult) -> dict:
    """Template data for one site: the stored result plus grouped findings, bar segments and page rows."""
    v = s.to_dict()
    v["groups"] = _groups(s)
    v["bar"] = severity_bar(s.summary.get("violations_by_impact", {}))
    v["page_rows"] = page_rows(s)
    v["outcome_counts"] = {o: sum(1 for g in v["groups"] if g["outcome"] == o) for o in _OUTCOME_ORDER}
    from .figures import JOURNEY_OUTCOMES, journey_markers, journey_path
    sid = re.sub(r"[^a-z0-9]+", "-", s.site_id.lower()).strip("-") or "site"
    for i, j in enumerate(v["journeys"]):
        j["status_label"] = _JOURNEY_STATUS.get(j["status"], j["status"])
        j["path"] = {**journey_markers(j), "text": JOURNEY_OUTCOMES[journey_markers(j)["kind"]]}   # V4
        j["path_svg"] = Markup(journey_path(j, f"jp-{sid}-{i + 1}"))
    return v


def generated_stamp(now: dt.datetime | None = None) -> tuple[str, str]:
    """(text, machine-readable value) for the "Generated" line of a report: the date only, unless
    config.REPORT_SHOW_TIME asks for the clock time and time zone as well."""
    now = now or dt.datetime.now().astimezone()
    if now.tzinfo is None:          # only a naive time gets this computer's zone; an aware one keeps its own
        now = now.astimezone()
    if config.REPORT_SHOW_TIME:
        return now.strftime("%d %b %Y, %H:%M %Z").strip(), now.isoformat(timespec="minutes")
    return now.strftime("%d %b %Y"), now.date().isoformat()


# ---------------------------------------------------------------- U5: private by default
_URL = re.compile(r"(?:https?:)?//[^\s\"'<>)]+|\bwww\.[^\s\"'<>)]+", re.I)
_MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
ADDRESS_REMOVED, EMAIL_REMOVED = "[address removed]", "[e-mail removed]"


def _site_tokens(site: SiteResult) -> list[str]:
    """Words that name this site (site_tokens) from a stored site result."""
    urls = [u for p in site.pages for u in (p.url, p.final_url)] + [j.url for j in site.journeys]
    return site_tokens(site.name, site.site_id, urls)


def site_tokens(name: str, site_id: str, urls) -> list[str]:
    """Words that name a site: its name, id, every host it was audited on (with and without www) and the host's
    first label when it is a word of at least 4 letters (e.g. "examplebank" of examplebank.test). Longest first."""
    tokens = {name, site_id}
    for u in urls:
        host = (urlparse(u).hostname or "").lower()
        if host:
            bare = host[4:] if host.startswith("www.") else host
            tokens |= {host, bare}
            label = bare.split(".")[0]
            if len(label) >= 4 and not label.isdigit():
                tokens.add(label)
    return sorted((t for t in tokens if t and len(t) >= 3), key=len, reverse=True)


def scrubber(tokens: list[str], label: str):
    """text -> the same text with every web address, e-mail address and word naming the site replaced."""
    names = re.compile("|".join(rf"(?<!\w){re.escape(t)}(?!\w)" for t in tokens), re.I) if tokens else None

    def scrub(value):
        if isinstance(value, str):
            value = _MAIL.sub(EMAIL_REMOVED, _URL.sub(ADDRESS_REMOVED, value))
            return names.sub(label, value) if names else value
        if isinstance(value, list):
            return [scrub(v) for v in value]
        if isinstance(value, dict):
            return {k: scrub(v) for k, v in value.items()}
        return value
    return scrub


def pseudonymise(sites: list[SiteResult], key: str | None = None) -> list[SiteResult]:
    """Copies of the sites for a shareable report: the keyed site pseudonym (S-...) instead of the name and id, each
    page's template role or keyed page pseudonym (P-...) instead of its address and title, and in every text (evidence
    snippets, selectors, messages, fixes, journey steps, notes) web and e-mail addresses removed and the site's name
    and hosts replaced by its pseudonym. The stored results are not changed. Same key as the dataset export."""
    import copy

    from .store import page_pseudonym, pseudonym
    out = []
    for site in sites:
        s = copy.deepcopy(site)
        label = pseudonym(site.site_id, key)
        scrub = scrubber(_site_tokens(site), label)
        pages: dict[str, str] = {}
        for p in s.pages:
            name = p.role or page_pseudonym(site.site_id, p.url, key)
            pages[p.url] = pages[p.final_url or p.url] = name

        def page_of(url: str) -> str:
            return pages.get(url) or page_pseudonym(site.site_id, url, key)

        def clean(f):
            f.url = page_of(f.url)
            f.selector, f.snippet, f.message = scrub(f.selector), scrub(f.snippet), scrub(f.message)
            f.fix = scrub(f.fix)
        for p in s.pages:
            p.url = p.final_url = pages[p.url]
            p.title, p.error, p.notes, p.documents = "", scrub(p.error), scrub(p.notes), scrub(p.documents)
            p.screenshot = ""
            for f in p.findings:
                clean(f)
        for j in s.journeys:
            j.url, j.goal, j.reason = page_of(j.url), scrub(j.goal), scrub(j.reason)
            for st in j.steps:
                st.name, st.selector, st.note = scrub(st.name), scrub(st.selector), scrub(st.note)
            for f in j.findings:
                clean(f)
        s.site_id = s.name = label
        out.append(s)
    return out


def scrub_title(title: str, sites: list[SiteResult], key: str | None = None) -> str:
    """The report title with every audited site's name and hosts replaced by its pseudonym."""
    from .store import pseudonym
    for site in sites:
        title = scrubber(_site_tokens(site), pseudonym(site.site_id, key))(title)
    return title


def report_numbers(sites: list[SiteResult], run_id: str | None = None, db_path=None, private: bool = True,
                   key: str | None = None, rules: str | None = None) -> dict:
    """N1: every headline figure of report.html (numbers.json next to it). These describe the pages audited in this
    run (counts of what was found), not a sample estimate, so no interval is computed; n says what each counts.
    rules: the rules version the sites were audited with; by default the one the run recorded in the database, or
    config.RULES_VERSION when there is no database."""
    from . import numbers as nb
    from . import store
    env = {"rules_version": rules} if rules else None
    if env is None and run_id and db_path and Path(db_path).is_file():
        con = store.connect_readonly(Path(db_path))
        try:
            env = store.run_env(con, run_id) or {}
        finally:
            con.close()
    finds = [f for s in sites for f in all_findings(s)]
    by_impact = {k: sum(1 for f in finds if f.outcome == "violation" and f.impact == k) for k in theme.SEVERITIES}
    pages = sum(s.summary.get("pages_audited", 0) for s in sites)
    every_page = sum(len(s.pages) for s in sites)
    scores = [s.summary.get("site_score") for s in sites if s.summary.get("site_score") is not None]
    attempted = sum(s.summary.get("journeys_attempted", 0) for s in sites)
    every_journey = sum(len(s.journeys) for s in sites)
    not_found = sum(1 for s in sites for j in s.journeys if j.status == "not_found")
    replacements = [s for s in sites if s.replaces]
    fixes = sum(1 for f in finds if f.fix)
    n_sites = len(sites)
    figs = {
        "sites": nb.count("sites in this report", n_sites),
        "pages_audited": nb.count("pages audited", pages, every_page, _unit(every_page, "page", "pages") + " requested"),
        "pages_not_audited": nb.count("pages not audited (failed, robots.txt or bot protection)",
                                      sum(s.summary.get("pages_failed_to_load", 0) + s.summary.get("pages_skipped_robots", 0)
                                          + s.summary.get("pages_blocked_by_protection", 0) for s in sites), every_page,
                                      _unit(every_page, "page", "pages") + " requested"),
        "median_site_score": {**nb.count("site score" if n_sites == 1 else "median site score",
                                         round(statistics.median(scores), 1) if scores else None, len(scores),
                                         _unit(len(scores), "site", "sites") + " with an audited page",
                                         "the median of the site's page scores" if n_sites == 1 else
                                         "the median of the site scores"), "unit": " / 100", "ci_method": "none"},
        "violations": nb.count("violations of WCAG 2.1 AA", sum(1 for f in finds if f.outcome == "violation"), pages,
                               _unit(pages, "audited page", "audited pages")),
        **{f"violations_{k}": nb.count(f"{k} violations", by_impact[k], pages, _unit(pages, "audited page", "audited pages"))
           for k in theme.SEVERITIES},
        "needs_review": nb.count("findings that need human review", sum(1 for f in finds if f.outcome == "needs_review"),
                                 pages, _unit(pages, "audited page", "audited pages")),
        "advisory": nb.count("advisory findings (beyond WCAG 2.1 AA)", sum(1 for f in finds if f.outcome == "advisory"),
                             pages, _unit(pages, "audited page", "audited pages")),
        "journeys_completed": nb.count("keyboard journeys completed", sum(s.summary.get("journeys_completed", 0) for s in sites),
                                       attempted, _unit(attempted, "journey attempted", "journeys attempted")),
        "journeys_not_found": nb.count("keyboard journeys whose goal was not found on the page", not_found,
                                       every_journey, _unit(every_journey, "journey", "journeys")),
        "fixes_verified": nb.count("suggested fixes verified", sum(1 for f in finds if f.fix and f.fix.get("verified")),
                                   fixes, _unit(fixes, "fix suggested", "fixes suggested")),
    }
    if replacements:   # one definition of "pages audited": the study counts original sites only (B6)
        orig = [s for s in sites if not s.replaces]
        figs["pages_audited_original_sites"] = nb.count(
            "pages audited on the original sites", sum(s.summary.get("pages_audited", 0) for s in orig), pages,
            _unit(pages, "page audited", "pages audited") + f" in this report, {len(replacements)} "
            + _unit(len(replacements), "replacement site", "replacement sites") + " included")
    return {"schema": nb.SCHEMA, "kind": "report", "pseudonymised": not private,
            "run": nb.run_reference(run_id, private, key), "results_db_sha256": nb.file_sha256(db_path) if db_path else None,
            "code_commit": nb.code_commit(), "rules_version": nb.rules_version(env), "tool_version": __version__,
            "figures": figs}


def _unit(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def totals_from(numbers: dict) -> dict:
    """The report's headline figures as the template uses them, read only from numbers.json."""
    f = numbers["figures"]
    return {"sites": f["sites"]["estimate"], "pages": f["pages_audited"]["estimate"],
            "violations": f["violations"]["estimate"], "critical": f["violations_critical"]["estimate"],
            "needs_review": f["needs_review"]["estimate"], "advisory": f["advisory"]["estimate"],
            "journeys": f["journeys_completed"]["n"], "journeys_ok": f["journeys_completed"]["estimate"],
            "journeys_not_found": (f.get("journeys_not_found") or {}).get("estimate", 0),
            "pages_original": (f.get("pages_audited_original_sites") or {}).get("estimate"),
            "fixes": f["fixes_verified"]["n"], "fixes_verified": f["fixes_verified"]["estimate"],
            "not_audited": f["pages_not_audited"]["estimate"], "median_score": f["median_site_score"]["estimate"],
            "by_impact": {k: f[f"violations_{k}"]["estimate"] for k in theme.SEVERITIES}}


def render_html(sites: list[SiteResult], title: str, delay: float = config.MIN_DELAY_SECONDS,
                now: dt.datetime | None = None, numbers: dict | None = None, named: bool = True) -> str:
    """The report page. numbers = what numbers.json holds (write_reports passes the file's content); without it the
    same figures are built and passed through JSON, so the page never uses a figure the file would not hold."""
    from .numbers import round_trip
    tpl = jinja_env().get_template("report.html.j2")
    nums = numbers if numbers is not None else round_trip(report_numbers(sites))
    totals = totals_from(nums)
    ordered = sorted(sites, key=lambda s: (s.summary.get("site_score") is None, s.summary.get("site_score") or 0))
    view = [site_view(s) for s in ordered]
    generated, generated_iso = generated_stamp(now)
    run = {"title": title, "generated": generated, "generated_iso": generated_iso,
           "tool_version": __version__, "axe_version": AXE_VERSION, "delay": delay}
    from .numbers import report_tiles, report_verdict
    return tpl.render(sites=view, totals=totals, run=run, project=project_view(), headline=headline(totals), numbers=nums,
                      verdict=report_verdict(nums), tile_items=report_tiles(nums), named=named,
                      bar=severity_bar(totals["by_impact"]), sectors=sector_overview(sites) if len({s.sector for s in sites}) > 1 else [],
                      max_evidence=config.REPORT_MAX_EVIDENCE_PER_RULE, outcome_labels=_OUTCOME_PLURAL, score_k=config.SCORE_K,
                      css=Markup(theme.css_variables()) + "\n" + _asset("report.css"), js=_asset("report.js"),
                      theme_init=_asset("theme-init.js"))


def write_reports(sites: list[SiteResult], out_dir: Path, title: str, delay: float = config.MIN_DELAY_SECONDS,
                  run_id: str | None = None, db_path=None, named: bool = False, key: str | None = None,
                  rules: str | None = None) -> dict:
    """report.html, results.json and numbers.json (N1). Private by default (U5): pseudonymised with the keyed
    pseudonyms unless named=True (real names and addresses, for private use only, with a notice on the page).
    rules: the rules version the sites were audited with (report_numbers)."""
    from . import numbers as nb
    if not named:
        title, sites = scrub_title(title, sites, key), pseudonymise(sites, key)   # refuses without a key
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "report.html"
    json_path = out_dir / "results.json"
    nums = nb.write(out_dir / "numbers.json", report_numbers(sites, run_id, db_path, private=named, key=key,
                                                                   rules=rules))
    html_path.write_text(render_html(sites, title, delay, numbers=nums, named=named), encoding="utf-8")
    json_path.write_text(json.dumps([s.to_dict() for s in sites], ensure_ascii=False, indent=1), encoding="utf-8")
    return {"html": html_path, "json": json_path, "numbers": out_dir / "numbers.json"}
