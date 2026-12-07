"""Local dashboard: `accessaudit serve results.db` (FR11).

Server-rendered pages (FastAPI + Jinja), no single-page app: every view is plain HTML with a shareable URL,
filters are GET forms, so everything works with JavaScript off. The dashboard is a *viewer*:
- the database is opened read-only for every request, so audit evidence can never change;
- it only answers on 127.0.0.1 / localhost (trusted-host check also blocks DNS-rebinding);
- a strict Content-Security-Policy allows only the app's own /static files (no inline script or style);
- templates, CSS and JS are the report's own, so both look and behave the same.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import statistics
from pathlib import Path

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, Response
from markupsafe import Markup
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import __version__, config, project_view, ruleset, store, theme
from .labels import display_name
from .models import Finding, SiteResult
from .report import (_OUTCOME_LABEL, _OUTCOME_PLURAL, _asset, jinja_env, sector_overview, severity_bar,
                     site_view)
from .analysis import originals, rq2_table, score_groups
from .study import compare
from .wcag import sc_ref

ALLOWED_HOSTS = ["127.0.0.1", "localhost"]
SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                                "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
# FastAPI ships optional OpenTelemetry support that can be switched on by OTEL_* environment variables.
# The dashboard must never send anything anywhere, so every part of it is turned off explicitly.
NO_TELEMETRY = {"auto_configure": False, "tracing": False, "metrics": False, "logs": False}
_STATIC = {  # path -> (media type, file in templates/ or a function producing the text)
    "theme.css": ("text/css", lambda: theme.css_variables()),
    "report.css": ("text/css", "report.css"),
    "dashboard.css": ("text/css", "dashboard.css"),
    "theme-init.js": ("text/javascript", "theme-init.js"),
    "report.js": ("text/javascript", "report.js"),
}


def when(iso: str | None) -> str:
    """'2026-10-05T15:30:00+00:00' -> '05 Oct 2026, 21:00 IST' (local time zone of this computer)."""
    if not iso:
        return "–"
    try:
        t = dt.datetime.fromisoformat(iso)
    except ValueError:
        return iso
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.astimezone().strftime("%d %b %Y, %H:%M %Z").strip()


_SORTS = {
    "score": lambda s: (s.summary.get("site_score") is None, s.summary.get("site_score") or 0, s.name),
    "critical": lambda s: (-s.summary.get("violations_by_impact", {}).get("critical", 0), s.name),
    "name": lambda s: s.name.lower(),
}
_SORT_LABELS = {"score": "Score, worst first", "critical": "Most critical violations", "name": "Name, A–Z"}
_SEVERITY_SQL = ("CASE f.outcome WHEN 'violation' THEN 0 WHEN 'needs_review' THEN 1 ELSE 2 END, "
                 "CASE f.impact WHEN 'critical' THEN 0 WHEN 'serious' THEN 1 WHEN 'moderate' THEN 2 ELSE 3 END")


def _run_or_404(con: sqlite3.Connection, run_id: str) -> dict:
    row = con.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise StarletteHTTPException(404)
    return dict(row)


def _site_summaries(con: sqlite3.Connection, run_id: str) -> list[SiteResult]:
    """Sites with their stored summaries only (no pages/findings): enough for overview tables. Database order, as
    the analysis reads them, so the bootstrap intervals match numbers.json; `replaces` marks a replacement site."""
    rows = con.execute("SELECT * FROM sites WHERE run_id = ? ORDER BY rowid", (run_id,)).fetchall()
    return [SiteResult(site_id=r["site_id"], name=r["name"], sector=r["sector"], started_at=r["started_at"],
                       summary=json.loads(r["summary_json"] or "{}"),
                       replaces=(r["replaces"] or "") if "replaces" in r.keys() else "")
            for r in rows]


def _counts(con: sqlite3.Connection, run_id: str, table: str, column: str, site_ids: set[str]) -> dict[str, int]:
    """{value: count} of findings.outcome or journeys.status over the given sites of a run."""
    out: dict[str, int] = {}
    for site_id, value, n in con.execute(f"SELECT site_id, {column}, COUNT(*) FROM {table} WHERE run_id = ?"
                                         f" GROUP BY site_id, {column}", (run_id,)):
        if site_id in site_ids:
            out[value] = out.get(value, 0) + n
    return out


NEEDS_REVIEW_TITLE = "Could not be decided automatically"   # B7: the "needs review" list on a site page


def count_original_sites(con: sqlite3.Connection, runs: list[dict]) -> list[dict]:
    """B6: the runs list uses the one definition of "pages audited" (status ok, original sites only): n_sites and
    n_pages and n_violations of each run count the original sites; n_replacements counts the replacement sites apart."""
    has_replaces = "replaces" in {c[1] for c in con.execute("PRAGMA table_info(sites)")}
    for r in runs:
        repl = {s for (s,) in con.execute("SELECT site_id FROM sites WHERE run_id = ? AND replaces != ''",
                                          (r["run_id"],))} if has_replaces else set()
        r["n_replacements"] = len(repl)
        r["n_sites"] -= len(repl)
        r["n_pages"] = sum(1 for (s,) in con.execute("SELECT site_id FROM pages WHERE run_id = ? AND status = 'ok'",
                                                     (r["run_id"],)) if s not in repl)
        r["n_violations"] = sum(n for s, n in con.execute(
            "SELECT site_id, COUNT(*) FROM findings WHERE run_id = ? AND outcome = 'violation' GROUP BY site_id",
            (r["run_id"],)) if s not in repl)
    return runs


def describe_runs(con: sqlite3.Connection, runs: list[dict]) -> dict[str, dict]:
    """B7: run_id -> {"label", "description"}: a short plain description written from what the run recorded (tool,
    rules version, paired half, sites), instead of its stored notes, which may name scripts or plan ids. A baseline
    run with fewer sites than the audit run started before it is a "Partial baseline (stopped)"."""
    out = {}
    audits = sorted((r for r in runs if r.get("tool", "accessaudit") != "axe-plain"), key=lambda r: r["started_at"] or "")
    for r in runs:
        env = store.run_env(con, r["run_id"]) or {}
        if r.get("tool") == "axe-plain":
            before = [a for a in audits if (a["started_at"] or "") <= (r["started_at"] or "")]
            partial = bool(before) and r["n_sites"] < before[-1]["n_sites"]
            out[r["run_id"]] = {
                "label": "Partial baseline (stopped)" if partial else "Plain axe-core (baseline)", "partial": partial,
                "description": "Plain axe-core on the same pages as the audit, loaded the same way"
                               + (", stopped before every site was checked." if partial else ", for comparison.")}
        else:
            rules = ruleset.of_env(env)          # runs recorded before versions existed used 1.0
            out[r["run_id"]] = {"label": "", "partial": False, "description": (
                "Audit with WCAG 2.1 AA checks, India-specific checks, keyboard-only journeys and PDF checks; "
                f"rules {rules}" + ("; one half of a paired run (same page loads, other rules version)."
                                    if env.get("paired_with") else "."))}
    return out


def _chart(rows: list[dict]) -> list[dict]:
    """Bars for the median-score-per-sector chart (only sectors with a scored site)."""
    return [{"sector": r["sector"], "median": r["median"], "n": r["scored"]} for r in rows if r["median"] is not None]


def run_summary(totals: dict) -> str:
    """The run page's one-line summary: violations, audited pages and the sites with at least one audited page,
    e.g. "2313 WCAG 2.1 AA violations found on 119 audited pages across 38 sites." (counts only, no "x of y")."""
    if not totals["pages"]:
        return "No page could be audited in this run, so no accessibility result is reported."
    from .labels import count
    return (f"{count(totals['violations'], 'WCAG 2.1 AA violation')} found on "
            f"{count(totals['pages'], 'audited page')} across {count(totals['sites_reached'], 'site')}.")


def sites_note(shown: list, n_counted: int, include: bool, has_replacements: bool, sector: str = "") -> str:
    """The one line above the sites table, counted from the sites shown: original sites only (primary analysis) or
    with the replacement sites (marked in the table). With a sector filter it says "x of y" and names the sector."""
    from .labels import count, plain
    n, total = len(shown), (n_counted if sector else len(shown))
    where = f" in {plain(sector)}" if sector else ""
    if has_replacements and not include:
        noun = "original site" if total == 1 else "original sites"
        lead = f"Showing {n} of the {total} {noun}{where}" if sector else f"Showing the {n} {noun}"
        return f"{lead} (primary analysis)."
    lead = f"Showing {n} of {total}" if sector else f"Showing {n}"
    noun = "site" if total == 1 else "sites"
    if not has_replacements:
        return f"{lead} {noun}{where}."
    r = sum(1 for s in shown if s.replaces)
    return f"{lead} {noun}{where}, including {count(r, 'replacement')} (marked)."


def create_app(db_path: Path) -> FastAPI:
    db_path = Path(db_path)
    store.connect_readonly(db_path).close()          # fail fast if the file is missing
    app = FastAPI(title="AccessAudit-IN dashboard", docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry=NO_TELEMETRY)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
    env = jinja_env()
    env.filters["when"] = when

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.update(SECURITY_HEADERS)
        return response

    def db() -> sqlite3.Connection:
        return store.connect_readonly(db_path)      # one short-lived read-only connection per request

    def page(name: str, status: int = 200, **ctx) -> HTMLResponse:
        html = env.get_template(f"dashboard/{name}").render(project=project_view(), version=__version__, db_name=db_path.name, **ctx)
        return HTMLResponse(html, status_code=status)

    @app.get("/static/{name}")
    def static(name: str) -> Response:
        if name not in _STATIC:
            raise StarletteHTTPException(404)
        media, src = _STATIC[name]
        text = src() if callable(src) else str(_asset(src))
        return Response(text, media_type=media, headers={"Cache-Control": "no-cache"})

    @app.get("/", response_class=HTMLResponse)
    def runs_list():
        con = db()
        try:
            runs = count_original_sites(con, store.list_runs(con))
            about = describe_runs(con, runs)
        finally:
            con.close()
        return page("runs.html.j2", runs=runs, about=about, crumbs=[])

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_overview(run_id: str, sector: str = "", sort: str = "score", a: str = "", b: str = "", repl: str = ""):
        # B6: by default every figure on this page counts the original sites only (the study's primary analysis,
        # as in numbers.json and the paper); repl=1 includes the replacement sites (the sensitivity analysis).
        include = repl == "1"
        con = db()
        try:
            run = _run_or_404(con, run_id)
            about = describe_runs(con, count_original_sites(con, store.list_runs(con)))[run_id]
            sites = _site_summaries(con, run_id)
            counted = sites if include else originals(sites)
            ids = {s.site_id for s in counted}
            n_findings = _counts(con, run_id, "findings", "outcome", ids)
            n_journeys = _counts(con, run_id, "journeys", "status", ids)
        finally:
            con.close()
        groups = score_groups(counted)
        sectors = sorted({s.sector for s in counted})
        shown = [s for s in counted if not sector or s.sector == sector]   # the table follows the toggle
        shown.sort(key=_SORTS.get(sort, _SORTS["score"]))
        by_impact = {k: sum(s.summary.get("violations_by_impact", {}).get(k, 0) for s in counted)
                     for k in theme.SEVERITIES}
        scores = [s.summary["site_score"] for s in counted if s.summary.get("site_score") is not None]
        totals = {
            "sites": len(counted), "pages": sum(s.summary.get("pages_audited", 0) for s in counted),
            "sites_reached": sum(1 for s in counted if s.summary.get("pages_audited", 0)),
            "violations": n_findings.get("violation", 0), "critical": by_impact["critical"],
            "needs_review": n_findings.get("needs_review", 0),
            "journeys": n_journeys.get("completed", 0) + n_journeys.get("blocked", 0),   # the goal was found
            "journeys_ok": n_journeys.get("completed", 0),
            "journeys_not_found": n_journeys.get("not_found", 0), "journeys_error": n_journeys.get("error", 0),
            "median_score": round(statistics.median(scores), 1) if scores else None,
        }
        n_replacements = len(sites) - len(originals(sites))
        primary = rq2_table(groups)      # the protocol's two tests, Holm-adjusted together (= numbers.json)
        # Exploratory pair: sectors with at least one scored site. Default = the two largest groups (ties: A-Z),
        # because a comparison needs data; the reader can choose any other pair.
        testable = sorted(groups)
        largest = sorted(groups, key=lambda g: (-len(groups[g]), g))
        ga = a if a in groups else (largest[0] if largest else "")
        gb = b if b in groups and b != ga else next((g for g in largest if g != ga), "")
        study = compare(groups, ga, gb) if ga and gb else None
        return page("run.html.j2", run=run, about=about, totals=totals, headline=run_summary(totals), bar=severity_bar(by_impact),
                    chart=_chart(sector_overview(counted)), sectors=sectors, sector=sector, sort=sort,
                    sorts=_SORT_LABELS, sites=shown, n_all_sites=len(counted), study=study, testable=testable,
                    target_n=config.STUDY_TARGET_GROUP_SIZE, primary=primary, include=include,
                    n_replacements=n_replacements, alpha=config.ALPHA, crumbs=[("Runs", "/")],
                    sites_note=sites_note(shown, len(counted), include, bool(n_replacements), sector))

    @app.get("/runs/{run_id}/sites/{site_id}", response_class=HTMLResponse)
    def site_page(run_id: str, site_id: str):
        con = db()
        try:
            run = _run_or_404(con, run_id)
            site = store.load_site(con, run_id, site_id)
        finally:
            con.close()
        if site is None:
            raise StarletteHTTPException(404)
        view = site_view(site)
        view["name"] = display_name(view["name"])                # B7: display only; the database is unchanged
        for g in view["groups"]:
            if g["outcome"] == "needs_review":
                g["outcome_label"] = NEEDS_REVIEW_TITLE
        return page("site.html.j2", run=run, s=view, max_evidence=config.REPORT_MAX_EVIDENCE_PER_RULE,
                    outcome_labels={**_OUTCOME_PLURAL, "needs_review": NEEDS_REVIEW_TITLE},
                    crumbs=[("Runs", "/"), (run_id, f"/runs/{run_id}")])

    @app.get("/runs/{run_id}/findings", response_class=HTMLResponse)
    def findings_list(run_id: str, site: str = "", outcome: str = "", impact: str = "", rule: str = "",
                      wcag: str = "", page_no: int = Query(1, alias="page", ge=1)):
        con = db()
        try:
            run = _run_or_404(con, run_id)
            where, args = ["f.run_id = ?"], [run_id]
            for col, val in (("f.site_id", site), ("f.outcome", outcome), ("f.impact", impact), ("f.rule_id", rule)):
                if val:
                    where.append(f"{col} = ?")
                    args.append(val)
            if wcag:   # stored as "1.1.1,4.1.2": match one whole criterion
                where.append("(',' || f.wcag || ',') LIKE ?")
                args.append(f"%,{wcag},%")
            sql_where = " AND ".join(where)
            total = con.execute(f"SELECT COUNT(*) FROM findings f WHERE {sql_where}", args).fetchone()[0]
            size = config.DASHBOARD_PAGE_SIZE
            last = max(1, -(-total // size))
            page_no = min(page_no, last)
            rows = [dict(r) for r in con.execute(
                f"SELECT f.rowid AS id, f.site_id, s.name AS site_name, f.page_url, f.rule_id, f.source, f.outcome,"
                f" f.impact, f.wcag, f.selector FROM findings f JOIN sites s ON s.run_id = f.run_id AND s.site_id = f.site_id"
                f" WHERE {sql_where} ORDER BY {_SEVERITY_SQL}, f.rule_id COLLATE NOCASE, f.rowid LIMIT ? OFFSET ?",
                args + [size, (page_no - 1) * size])]
            options = {
                "site": sorted(((r[0], display_name(r[1])) for r in con.execute(
                    "SELECT site_id, name FROM sites WHERE run_id=?", (run_id,))), key=lambda o: (o[1].casefold(), o[0])),
                "outcome": [(o, _OUTCOME_LABEL[o]) for o in _OUTCOME_LABEL],
                "impact": [(i, i.capitalize()) for i in theme.SEVERITIES],
                "rule": [(r[0], r[0]) for r in con.execute("SELECT DISTINCT rule_id FROM findings WHERE run_id=? ORDER BY rule_id COLLATE NOCASE", (run_id,))],
            }
        finally:
            con.close()
        chosen = {"site": site, "outcome": outcome, "impact": impact, "rule": rule, "wcag": wcag}
        query = {k: v for k, v in chosen.items() if v}
        return page("findings.html.j2", run=run, rows=rows, total=total, page_no=page_no, last=last, size=size,
                    options=options, chosen=chosen, query=query, outcome_labels=_OUTCOME_LABEL,
                    crumbs=[("Runs", "/"), (run_id, f"/runs/{run_id}")])

    @app.get("/runs/{run_id}/findings/{finding_id}", response_class=HTMLResponse)
    def finding_detail(run_id: str, finding_id: int):
        con = db()
        try:
            run = _run_or_404(con, run_id)
            r = con.execute("SELECT f.*, s.name AS site_name FROM findings f JOIN sites s ON s.run_id = f.run_id"
                            " AND s.site_id = f.site_id WHERE f.run_id = ? AND f.rowid = ?", (run_id, finding_id)).fetchone()
        finally:
            con.close()
        if r is None:
            raise StarletteHTTPException(404)
        f = Finding(rule_id=r["rule_id"], source=r["source"], outcome=r["outcome"], impact=r["impact"], url=r["page_url"],
                    selector=r["selector"] or "", snippet=r["snippet"] or "", message=r["message"] or "",
                    wcag=[w for w in (r["wcag"] or "").split(",") if w], fix=json.loads(r["fix_json"]) if r["fix_json"] else None)
        refs = [x for x in (sc_ref(w) for w in f.wcag) if x]
        return page("finding.html.j2", run=run, f=f, fid=finding_id, site_id=r["site_id"], site_name=r["site_name"],
                    refs=refs, outcome_label=_OUTCOME_LABEL.get(f.outcome, f.outcome),
                    crumbs=[("Runs", "/"), (run_id, f"/runs/{run_id}"), ("Findings", f"/runs/{run_id}/findings")])

    @app.exception_handler(StarletteHTTPException)
    def not_found(request: Request, exc: StarletteHTTPException):
        if exc.status_code == 404:
            return page("404.html.j2", status=404, crumbs=[("Runs", "/")], path=request.url.path)
        return HTMLResponse(Markup.escape(str(exc.detail)), status_code=exc.status_code)

    return app
