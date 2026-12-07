"""Orchestrates one site audit: pages -> axe + India rules + PDFs + fixes -> score,
then keyboard journeys. Never crashes the whole run because one page fails."""
from __future__ import annotations

import copy
import datetime as dt
import logging
import re
import time
from contextlib import contextmanager
from dataclasses import fields, is_dataclass
from pathlib import Path
from urllib.parse import urlparse

from . import config, crawler, docs_check, fixes, india_rules, pagejs, ruleset, scoring
from .axe_runner import axe_source, run_axe
from .journey import run_journey_versions
from .models import Finding, JourneyResult, PageResult, SiteResult

log = logging.getLogger("accessaudit")   # debug entries only; nothing is shown unless logging is switched on


@contextmanager
def open_browser(headless: bool = True):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        # --deny-permission-prompts: any permission request (location, notifications, camera, microphone) is refused
        browser = pw.chromium.launch(headless=headless, args=["--deny-permission-prompts"])
        try:
            yield browser
        finally:
            browser.close()


CHECKS = ("full", "axe-plain")   # full = AccessAudit-IN; axe-plain = the plain axe-core baseline (B5)
PAIRED = "paired"                # --rules paired: one crawl, evaluated with rules 1.0 and the current version (R1)


def rule_versions_for(rules: str | None) -> tuple[str, ...]:
    """The rules versions one audit evaluates: (version,) or, for a paired run, (1.0, current). The first is the
    primary: its result is the one returned, the others ride along (SiteResult.paired)."""
    if rules == PAIRED:
        return (ruleset.V1, config.RULES_VERSION)
    return (ruleset.check(rules or config.RULES_VERSION),)


def new_context(browser, inject_axe: bool = True):
    """A fresh, non-persistent context (no cookies, storage or profile from earlier sites), the same identity for every
    site: fixed viewport, Indian English locale and time zone, no permissions granted, service workers and downloads
    off, no HAR or trace recording. Every request that is not a GET is aborted before it leaves the browser and
    counted per page in ctx.blocked_requests, so no page script can post a form, beacon or API call on the tool's behalf."""
    ctx = browser.new_context(permissions=[], service_workers="block", accept_downloads=False,
                              user_agent=crawler.user_agent(), viewport=config.VIEWPORT,
                              bypass_csp=True, locale="en-IN", timezone_id="Asia/Kolkata")
    blocked: dict = {}

    def only_get(route):
        req = route.request
        try:
            if req.method == "GET":
                route.continue_()
                return
            try:
                key = req.frame.page
            except Exception:       # a request without a page (none expected: service workers are blocked)
                key = None
            blocked[key] = blocked.get(key, 0) + 1
            route.abort()
        except Exception as e:      # the page closed while the request was in flight
            log.debug("route handling failed: %s", type(e).__name__)

    ctx.route("**/*", only_get)
    ctx.blocked_requests = blocked
    if inject_axe:   # plain-loading baseline injects axe into the top frame only, after load
        ctx.add_init_script(axe_source())  # axe available in every frame, before page scripts
    ctx.set_default_navigation_timeout(config.NAV_TIMEOUT_MS)
    return ctx


def _blocked(ctx, page) -> int:
    return getattr(ctx, "blocked_requests", {}).get(page, 0)


class _Clock:
    """Time left before a deadline (time.monotonic); None = no limit."""

    def __init__(self, deadline: float | None):
        self.deadline = deadline

    def left_ms(self) -> float:
        return float("inf") if self.deadline is None else (self.deadline - time.monotonic()) * 1000

    def over(self) -> bool:
        return self.left_ms() <= 0


def _is_homepage(url: str) -> bool:
    return urlparse(url).path in ("", "/", "/index.html", "/index.htm", "/home")


# Bot-protection / WAF interstitials. Auditing these would record the WAF page
# as the bank's result and corrupt the dataset, so they are detected and excluded.
_BLOCK_TITLE = re.compile(r"^(access denied|attention required|just a moment|request rejected|forbidden|"
                          r"request unsuccessful|security check|are you a robot|captcha|403 forbidden|"
                          r"the requested url was rejected|bot verification)", re.IGNORECASE)
_BLOCK_BODY = re.compile(r"(incapsula incident id|cloudflare ray id|reference #\d+\.[0-9a-f]+\.\d+|"
                         r"the requested url was rejected\. please consult with your administrator|"
                         r"checking your browser before accessing|enable javascript and cookies to continue|"
                         r"you don't have permission to access .* on this server|support id is: ?\d+)", re.IGNORECASE)


def looks_blocked(title: str, body_text: str) -> bool:
    """Pure function (unit-tested). Short page + WAF title/body signature => blocked."""
    t = (title or "").strip()
    b = (body_text or "")[:3000]
    short = len(b) < 1500
    return bool(short and (_BLOCK_TITLE.search(t) or _BLOCK_BODY.search(b)))


_DOM_STABLE_JS = """
({quiet, cap}) => new Promise(resolve => {
  let last = performance.now();
  const start = last;
  const obs = new MutationObserver(() => { last = performance.now(); });
  obs.observe(document, {subtree: true, childList: true, attributes: true, characterData: true});
  const tick = () => {
    const now = performance.now();
    if (now - last >= quiet || now - start >= cap) { obs.disconnect(); resolve(now - start); }
    else setTimeout(tick, 100);
  };
  setTimeout(tick, 100);
})"""


def _load(page, url: str, plain: bool = False):
    if plain:   # baseline option B: what a default axe user gets - the load event, no extra settling
        return page.goto(url, wait_until="load")
    resp = page.goto(url, wait_until="domcontentloaded")
    try:
        page.wait_for_load_state("networkidle", timeout=config.SETTLE_TIMEOUT_MS)
    except Exception as e:  # busy sites (analytics, chat widgets) never go idle; the audit continues after the settle cap
        log.debug("networkidle not reached for %s: %s", url, type(e).__name__)
    try:
        # JS frameworks often render after the network is idle (timers, hydration).
        # Wait until the DOM has not changed for DOM_QUIET_MS (capped).
        pagejs.evaluate(page, _DOM_STABLE_JS, {"quiet": config.DOM_QUIET_MS, "cap": config.SETTLE_TIMEOUT_MS})
    except Exception as e:  # e.g. the page navigated away mid-wait; the audit continues on what has loaded
        log.debug("DOM-stable wait failed for %s: %s", url, type(e).__name__)
    return resp


def audit_page(ctx, url: str, *, throttle: crawler.Throttle, ignore_robots: bool = False,
               shots_dir: Path | None = None, verify_fixes: bool = True, check_pdfs: bool = True,
               shot_name: str = "page", is_homepage: bool | None = None,
               pdf_cache: dict | None = None, checks: str = "full", plain_loading: bool = False,
               snapshot_path: Path | None = None, pdfs_tried: set | None = None,
               deadline: float | None = None, rules: str | None = None,
               other_findings: dict | None = None) -> PageResult:
    """checks='axe-plain' runs the same loading and exclusion steps but only axe's WCAG 2.1 A/AA rules,
    so a baseline differs from AccessAudit-IN in the checks alone (B5, option A). plain_loading=True also uses
    a default load (option B, robustness check only).
    pdfs_tried: PDF links already requested for this site (shared across its pages, so at most
    config.AUDIT_MAX_PDFS_PER_SITE downloads per site); None = counted for this page only.
    deadline (time.monotonic): the page's time budget. Page-load waits are cut to the time left; the budget is checked
    between steps, and PDFs, fix verification and the screenshot are skipped (with a note) once it has run out.
    rules: the rules version, or "paired" (rule_versions_for). The result is the first version's; the findings of the
    other versions are put in other_findings {version: {"findings", "notes"}} (same page load, same axe and PDF
    results; notes = any extra fix-verification notes for that version only)."""
    versions = rule_versions_for(rules)
    pdfs_tried = set() if pdfs_tried is None else pdfs_tried
    clock = _Clock(deadline)
    if checks not in CHECKS:
        raise ValueError(f"checks must be one of {CHECKS}")
    robots = crawler.robots_check(url, ignore_robots)
    if not robots.allowed:
        return PageResult(url=url, final_url=url, title="", status="skipped_robots",
                          error=robots.reason[:config.ERROR_MAX_CHARS])
    throttle.wait(url)
    page = ctx.new_page()
    result: PageResult | None = None
    try:
        if deadline is not None:
            if clock.over():
                raise TimeoutError("page time limit reached before loading")
            page.set_default_navigation_timeout(max(1.0, min(config.NAV_TIMEOUT_MS, clock.left_ms())))
            page.set_default_timeout(max(1.0, clock.left_ms()))
        resp = _load(page, url, plain=plain_loading)
        ctype = (resp.headers.get("content-type", "") if resp else "").lower()
        if resp is not None and resp.status in (401, 403, 429, 503):
            body = pagejs.evaluate(page, "() => document.body ? document.body.innerText : ''")
            if looks_blocked(page.title() or "", body) or resp.status in (403, 429):
                return (result := PageResult(url=url, final_url=page.url, title="", status="blocked_by_protection",
                                             error=f"HTTP {resp.status}: likely bot protection or rate limiting "
                                                   "(excluded)."))
        if resp is not None and resp.status >= 400:
            return (result := PageResult(url=url, final_url=page.url, title="", status="error",
                                         error=f"HTTP {resp.status}"))
        if ctype and "html" not in ctype:
            return (result := PageResult(url=url, final_url=page.url, title="", status="skipped_non_html",
                                         error=ctype))

        title = page.title() or ""
        if looks_blocked(title, pagejs.evaluate(page, "() => document.body ? document.body.innerText : ''")):
            return (result := PageResult(url=url, final_url=page.url, title=title, status="blocked_by_protection",
                                         error="Bot-protection / WAF page served instead of content (excluded from "
                                               "results, never worked around)."))
        if clock.over():
            raise TimeoutError("page time limit reached while loading")
        result = PageResult(url=url, final_url=page.url, title=title, status="ok")
        result.lang = pagejs.evaluate(page, "() => document.documentElement.getAttribute('lang') || ''")
        if snapshot_path is not None:      # the HTML as audited: after loading, before any check or test fix
            result.notes += save_snapshot(crawler.redact_contact(page.content()), snapshot_path)
            result.snapshot = str(snapshot_path) if snapshot_path.exists() else ""

        if checks == "axe-plain":
            findings, passed, failed, meta = run_axe(page, page.url, all_frames=not plain_loading, advisory=False)
            result.notes += coverage_notes(meta)
            result.findings = findings
            result.rules_passed, result.rules_failed = passed, failed
            result.score = scoring.page_score(scoring.failed_rules_for_scoring(result))
            return result
        findings, passed, failed, meta = run_axe(page, page.url)
        result.notes += coverage_notes(meta)
        axe_findings = findings
        data = india_rules.collect(page, versions)
        home = _is_homepage(page.url) if is_homepage is None else is_homepage
        india = {v: india_rules.evaluate(data, page.url, is_homepage=home, rules=v) for v in versions}
        findings = axe_findings + india[versions[0]]
        doc_findings: list[Finding] = []

        if check_pdfs:
            for link in docs_check.pdf_links(page):
                href = link["href"]
                try:
                    if not crawler.same_site(href, page.url) or not crawler.allowed(href, ignore_robots):
                        continue
                except crawler.CapReached:          # robots.txt of the PDF's host would need a request
                    result.documents.append({"url": href, "text": link["text"], "ok": False,
                                             "error": "skipped: request cap"})
                    continue
                if pdf_cache is not None and href in pdf_cache:   # same PDF linked from many pages
                    facts = pdf_cache[href]
                    result.documents.append({"url": href, "text": link["text"], **facts})
                    doc_findings += docs_check.findings_for_pdf(facts, href)
                    continue
                if href in pdfs_tried:          # requested before and failed: not asked for again
                    continue
                if len(pdfs_tried) >= config.AUDIT_MAX_PDFS_PER_SITE:
                    result.documents.append({"url": href, "text": link["text"], "ok": False, "error": "skipped: cap"})
                    continue
                if clock.over() or throttle.pending(href) * 1000 >= clock.left_ms():
                    result.documents.append({"url": href, "text": link["text"], "ok": False,
                                             "error": "skipped: time limit"})
                    continue
                if crawler.requests_left() < 1:
                    result.documents.append({"url": href, "text": link["text"], "ok": False,
                                             "error": "skipped: request cap"})
                    continue
                pdfs_tried.add(href)
                throttle.wait(href)
                body = b""
                try:
                    head = ctx.request.head(href, timeout=config.NAV_TIMEOUT_MS)
                    size = int(head.headers.get("content-length", "0") or 0)
                    if size <= config.MAX_PDF_BYTES and crawler.requests_left() < 1:
                        result.documents.append({"url": href, "text": link["text"], "ok": False,
                                                 "error": "skipped: request cap"})
                    elif size <= config.MAX_PDF_BYTES:   # unknown size (0) is allowed, re-checked below
                        throttle.wait(href)
                        r = ctx.request.get(href, timeout=config.NAV_TIMEOUT_MS)
                        if r.ok:
                            body = r.body()
                            if len(body) > config.MAX_PDF_BYTES:
                                body = b""
                    else:
                        result.documents.append({"url": href, "text": link["text"], "ok": False,
                                                 "error": f"skipped: {size // 1_048_576} MB > limit"})
                except Exception:
                    body = b""
                if not body:
                    continue
                facts = docs_check.analyse_pdf(body)
                if pdf_cache is not None:
                    pdf_cache[href] = facts
                result.documents.append({"url": href, "text": link["text"], **facts})
                doc_findings += docs_check.findings_for_pdf(facts, href)
        findings += doc_findings

        hint = "hi" if any(i["script"] == "Devanagari" for i in data.get("indic", [])) and not result.lang else "en"
        if verify_fixes and clock.over():
            result.notes.append("Fix verification skipped: the page time limit was reached.")
        elif verify_fixes:
            result.notes += fixes.attach_fixes(page, findings, page_lang_hint=hint)
        for v in versions[1:]:          # paired run: the other versions' findings from the same page load
            mine = _share_fixes(india[v], india[versions[0]])
            todo = [f for f in mine if f.outcome == "violation" and f.fix is None]
            notes = fixes.attach_fixes(page, todo, page_lang_hint=hint) if todo and verify_fixes and not clock.over() \
                else []
            if other_findings is not None:      # after the fixes, so shared findings carry the same fix
                other_findings[v] = {"findings": copy.deepcopy(axe_findings) + mine + copy.deepcopy(doc_findings),
                                     "notes": notes}

        result.findings = findings
        result.rules_passed, result.rules_failed = passed, failed
        result.score = scoring.page_score(scoring.failed_rules_for_scoring(result))
        if shots_dir is not None and not clock.over():
            shots_dir.mkdir(parents=True, exist_ok=True)
            p = shots_dir / f"{shot_name}.png"
            page.screenshot(path=str(p), full_page=False)
            result.screenshot = str(p)
        return result
    except Exception as e:
        result = PageResult(url=url, final_url=url, title="", status="error", error=crawler._one_line(e))
        return result
    finally:
        if result is not None:
            result.blocked_requests = _blocked(ctx, page)
        page.close()


def _share_fixes(findings: list[Finding], primary: list[Finding]) -> list[Finding]:
    """A paired run's findings for another rules version, with the fix of the identical primary finding (same rule,
    outcome, element and evidence) copied instead of verified again; others keep fix None."""
    done = {(f.rule_id, f.outcome, f.selector, f.snippet): f.fix for f in primary}
    for f in findings:
        f.fix = copy.deepcopy(done.get((f.rule_id, f.outcome, f.selector, f.snippet)))
    return findings


def audit_page_versions(ctx, url: str, *, rules: str | None = None, **kwargs) -> dict[str, PageResult]:
    """audit_page for every rules version of `rules` (rule_versions_for), from one page load: {version: PageResult}.
    Everything but the findings and the score is the same in each."""
    versions = rule_versions_for(rules)
    others: dict[str, dict] = {}
    first = audit_page(ctx, url, rules=rules, other_findings=others, **kwargs)
    out = {versions[0]: first}
    for v in versions[1:]:
        r = copy.deepcopy(first)
        if v in others:
            r.findings = others[v]["findings"]
            r.notes += [n for n in others[v]["notes"] if n not in r.notes]
            r.score = scoring.page_score(scoring.failed_rules_for_scoring(r))
        out[v] = r
    return out


def save_snapshot(html: str, path: Path) -> list[str]:
    """Write an internal, gzip-compressed HTML snapshot of an audited page (E3). Returns page notes: a snapshot over
    config.SNAPSHOT_MAX_BYTES is not written. Gzip, so it cannot be opened by double-click in a browser that would
    then fetch the page's third-party scripts; snapshots are never exported, shown or committed."""
    import gzip
    data = html.encode("utf-8")
    if len(data) > config.SNAPSHOT_MAX_BYTES:
        return [f"Snapshot skipped: {len(data) / 1_048_576:.1f} MB over the "
                f"{config.SNAPSHOT_MAX_BYTES / 1_048_576:.0f} MB limit."]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(data, mtime=0))
    return []


def snapshot_name(index: int, role: str) -> str:
    """File name of a page's snapshot: its position in the targets file and its template role - never the URL."""
    return f"{index + 1:02d}-{role or 'page'}.html.gz"


def coverage_notes(meta: dict) -> list[str]:
    """Pure: axe run metadata -> notes about content that was not checked (shown in the report and dashboard)."""
    n = meta.get("frames_unreachable", 0)
    if not n:
        return []
    return [f"Coverage: {n} frame{'s' if n != 1 else ''} could not be checked by axe-core "
            f"(cross-origin or detached); barriers inside {'them' if n != 1 else 'it'} are not counted."]


def page_entries(target: dict) -> list[tuple[str, str]]:
    """(url, role) for every page of a target. A page is written either as a plain URL or as
    {url: ..., role: ...} with role one of config.PAGE_ROLES."""
    out = []
    for p in target.get("pages", []):
        url, role = (p, "") if isinstance(p, str) else (p["url"], p.get("role", "") or "")
        if role and role not in config.PAGE_ROLES:
            raise ValueError(f"Unknown page role {role!r} for {url}; expected one of {config.PAGE_ROLES}")
        out.append((url, role))
    return out


def _stops_on_block(target: dict) -> bool:
    """A site is stopped at its first bot-protection or rate-limit answer. Only the bundled demo target served on this
    computer is exempt: it plants a challenge page before its journeys to test that the page is detected."""
    urls = [u for u, _ in page_entries(target)] + [j["url"] for j in target.get("journeys", [])]
    return not (target.get("demo") is True and urls and
                all((urlparse(u).hostname or "") in crawler.LOCAL_HOSTS for u in urls))


def audit_site(browser, target: dict, *, out_dir: Path | None = None, ignore_robots: bool = False,
               delay: float = config.MIN_DELAY_SECONDS, verify_fixes: bool = True,
               check_pdfs: bool = True, checks: str = "full", plain_loading: bool = False,
               snapshot_dir: Path | None = None, progress=None, rules: str | None = None,
               request_cap: int | None = crawler.DEFAULT_SITE_REQUEST_CAP, run_requests_left: int | None = None,
               stop_file: Path | None = None) -> SiteResult:
    """target = {id, name, sector, pages: [urls], journeys: [{url, goal, match}]} (+ subgroup, replaces, retried)
    checks='axe-plain': the baseline - same pages, no journeys (they are an AccessAudit-IN addition).
    snapshot_dir: where to keep internal HTML snapshots of audited pages (E3); None = no snapshots.
    progress(item, kind, url, status): called after each page and journey (the run ledger).
    Run safety: each page has config.PAGE_TIME_LIMIT_S and the site config.SITE_TIME_LIMIT_S; after a bot-protection
    or rate-limit answer nothing more is requested from the site. Pages and journeys not requested are recorded with
    the reason, never left out.
    rules: the rules version, or "paired": one crawl evaluated with rules 1.0 (the returned SiteResult) and the current
    version (its .paired), so a difference between them can come from the rules alone (R1).
    Crawl safety: at most request_cap requests to the site and run_requests_left for the run (None = no cap); the
    items after a cap are recorded as not requested. stop_file: when it exists, the site stops before its next page or
    journey. The result carries .requests_used and .stopped (why the run must stop, "" if it need not); a site stopped
    that way is not complete and is not saved by the callers."""
    versions = rule_versions_for(rules)
    budget = crawler.RequestBudget(request_cap, run_requests_left)
    run_stop = ""            # the operator's stop or the run's cap: the run ends after this site
    started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    sites = {v: SiteResult(site_id=target["id"], name=target.get("name", target["id"]),
                           sector=target.get("sector", "unspecified"), started_at=started,
                           subgroup=str(target.get("subgroup", "") or ""), replaces=str(target.get("replaces", "") or ""),
                           retried=target.get("retried") is True, rules_version=v) for v in versions}
    throttle = crawler.Throttle(delay, robots=not ignore_robots)
    pdf_cache: dict = {}
    pdfs_tried: set = set()
    site_end = time.monotonic() + config.SITE_TIME_LIMIT_S
    stop_on_block = _stops_on_block(target)
    stop_status, stop_reason = "", ""
    ctx = new_context(browser, inject_axe=not plain_loading)
    shots = (out_dir / "screens" / target["id"]) if out_dir else None
    def halt() -> str:
        """Why nothing more may be requested from this site now ("" = go on): the stop switch or a request cap."""
        nonlocal run_stop
        if stop_file is not None and Path(stop_file).exists():
            run_stop = "stopped by the operator"
            return f"not requested: {run_stop}"
        if budget.left() < 1:
            try:
                budget.take()
            except crawler.CapReached as e:
                return capped(e)
        return ""

    def capped(e: "crawler.CapReached") -> str:
        nonlocal run_stop
        if e.scope == "run":
            run_stop = str(e)
        return f"not requested: {e}"
    previous_budget = crawler.use_budget(budget)
    try:
        for i, (url, role) in enumerate(page_entries(target)[: config.MAX_PAGES_PER_SITE]):
            if not stop_reason and time.monotonic() + throttle.pending(url) >= site_end:
                stop_status = "error"
                stop_reason = f"not requested: the site time limit ({config.SITE_TIME_LIMIT_S // 60} min) was reached"
            if not stop_reason:
                stop_reason = halt()
                stop_status = "error" if stop_reason else stop_status
            results = None
            if not stop_reason:
                try:
                    results = audit_page_versions(
                        ctx, url, throttle=throttle, ignore_robots=ignore_robots,
                        shots_dir=shots, verify_fixes=verify_fixes, check_pdfs=check_pdfs,
                        shot_name=f"p{i:02d}", is_homepage=(i == 0),
                        pdf_cache=pdf_cache, checks=checks, plain_loading=plain_loading,
                        snapshot_path=(snapshot_dir / snapshot_name(i, role)) if snapshot_dir else None,
                        pdfs_tried=pdfs_tried, deadline=min(time.monotonic() + config.PAGE_TIME_LIMIT_S, site_end),
                        rules=rules)
                except crawler.CapReached as e:     # robots.txt or the page itself would go past a cap: not requested
                    stop_status, stop_reason = "error", capped(e)
            if results is None:
                results = {v: PageResult(url=url, final_url="", title="", status=stop_status, error=stop_reason)
                           for v in versions}
            result = results[versions[0]]
            if stop_on_block and result.status == "blocked_by_protection" and not stop_reason:
                stop_status = "blocked_by_protection"
                stop_reason = "not requested: the site answered an earlier page with bot protection or rate limiting"
            for v, r in results.items():
                r.role = role
                for attr in ("snapshot", "screenshot"):     # stored relative to the out folder, never absolute
                    if getattr(r, attr) and out_dir is not None:
                        setattr(r, attr, str(Path(getattr(r, attr)).resolve().relative_to(Path(out_dir).resolve())))
                sites[v].pages.append(r)
            if progress:
                progress(i, "page", url, result.status)
        for k, j in enumerate(target.get("journeys", []) if checks == "full" else []):
            url = j["url"]
            if not stop_reason and time.monotonic() + throttle.pending(url) >= site_end:
                stop_reason = f"not requested: the site time limit ({config.SITE_TIME_LIMIT_S // 60} min) was reached"
            if not stop_reason:
                stop_reason = halt()
            allowed = None
            if not stop_reason:
                try:
                    allowed = crawler.allowed(url, ignore_robots)
                    if allowed:
                        throttle.wait(url)
                except crawler.CapReached as e:     # robots.txt or the journey's page would go past a cap
                    stop_reason = capped(e)
            if stop_reason:
                done = {v: JourneyResult(goal=j["goal"], url=url, status="error", reason=stop_reason, tabs_used=0)
                        for v in versions}
            elif not allowed:
                continue
            else:
                page = ctx.new_page()
                try:
                    page.set_default_timeout(max(1.0, (site_end - time.monotonic()) * 1000))
                    _load(page, url)
                    done = run_journey_versions(page, j, page.url, versions)
                except Exception as e:
                    done = {v: JourneyResult(goal=j["goal"], url=url, status="error", reason=crawler._one_line(e),
                                             tabs_used=0) for v in versions}
                finally:
                    page.close()
            for v in versions:
                sites[v].journeys.append(done[v])
            if progress:
                progress(k, "journey", url, done[versions[0]].status)
    finally:
        ctx.close()
        crawler.use_budget(previous_budget)
    finished = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for s in sites.values():
        s.summary = scoring.site_summary(s.pages, s.journeys)
        s.finished_at = finished
        _redact(s)
        s.requests_used = budget.used      # not dataclass fields: never stored or reported, read by the run's callers
        s.stopped = run_stop
    site = sites[versions[0]]
    if len(versions) > 1:
        site.paired = sites[versions[1]]
    return site


def _redact(obj):
    """Every text of a site result with the contact replaced (crawler.redact_contact), in place: the database and the
    reports are written from this result, so a page that echoes the User-Agent cannot carry the contact into them."""
    if not crawler.contact():
        return obj
    if isinstance(obj, str):
        return crawler.redact_contact(obj)
    if isinstance(obj, list):
        return [_redact(v) for v in obj]
    if isinstance(obj, dict):
        return {_redact(k): _redact(v) for k, v in obj.items()}
    if is_dataclass(obj):
        for f in fields(obj):
            setattr(obj, f.name, _redact(getattr(obj, f.name)))
    return obj


def all_findings(site: SiteResult) -> list[Finding]:
    """Page findings, then journey findings once each (scoring.unique_journey_findings): what reports list."""
    return [f for p in site.pages for f in p.findings] + scoring.unique_journey_findings(site.journeys)
