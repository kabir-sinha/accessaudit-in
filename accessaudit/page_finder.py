"""Page finder: suggests a site's signup, login, contact and document pages from the links on its home page.

Suggestions only: the owner checks each one and copies the confirmed URLs into the targets file. Per site the
finder reads robots.txt, loads the home page once with the audit's own loader and reads its links. It never clicks,
types, submits a form, logs in or opens a suggested page; bot-protection pages are reported and excluded.
"""
from __future__ import annotations

import csv
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from . import config, crawler, pagejs

ROLES = tuple(r for r in config.PAGE_ROLES if r != "home")
OUT_COLUMNS = ("id", "role", "rank", "suggested_url", "link_text", "matched", "note", "site_status", "final_url",
               "https", "page_title", "confirmed")

_LINKS_JS = """
(max) => Array.from(document.querySelectorAll('a[href]')).slice(0, max).map(a => {
  const img = a.querySelector('img[alt]');
  const name = a.getAttribute('aria-label') || a.innerText || a.title || (img ? img.alt : '') || '';
  return {href: a.href, text: name.replace(/\\s+/g, ' ').trim()};
})"""


class SitesFileError(ValueError):
    """The websites file is missing a column the finder needs."""


# ---------------------------------------------------------------- input
def read_sites(path: Path) -> tuple[list[dict], list[str]]:
    """Rows of websites_todo.csv the owner confirmed (confirmed = yes) -> [{id, url}], plus a line per row
    left out and why. Real sites must use https://; plain http:// is accepted only for 127.0.0.1 and .test sites."""
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = {"id", "official_website", "confirmed"} - set(reader.fieldnames or [])
        if missing:
            raise SitesFileError(f"{path.name}: missing column(s) {', '.join(sorted(missing))}")
        rows = list(reader)
    sites, skipped = [], []
    for r in rows:
        sid, url = (r["id"] or "").strip(), (r["official_website"] or "").strip()
        if (r["confirmed"] or "").strip().lower() != "yes":
            skipped.append(f"{sid}: website not confirmed yet")
        elif not url:
            skipped.append(f"{sid}: no website")
        elif urlparse(url).scheme.lower() != "https" and not crawler.is_local_or_test(url):
            skipped.append(f"{sid}: not an https:// address")
        else:
            sites.append({"id": sid, "url": url})
    return sites, skipped


# ---------------------------------------------------------------- matching (pure)
def _letters(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _site_host(url: str) -> str:
    h = (urlparse(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


def on_site(url: str, home: str) -> bool:
    """Same host as the home page, or a subdomain of it (login.bank.example belongs to www.bank.example)."""
    h, base = (urlparse(url).hostname or "").lower(), _site_host(home)
    return h == base or h.endswith("." + base)


def suggest(links: list[dict], home: str) -> dict[str, list[dict]]:
    """For each role, at most FINDER_MAX_SUGGESTIONS links whose text (weight 2) or path (weight 1) contains one of
    the role's phrases. Links on the site come first; links to another host are kept but marked for checking.
    Only http(s) links count (mailto:, tel: and javascript: are ignored), and the home page itself is never offered."""
    home_key = home.split("#")[0].rstrip("/")
    out: dict[str, list[dict]] = {}
    for role in ROLES:
        found: dict[str, dict] = {}
        for order, link in enumerate(links):
            url = (link.get("href") or "").split("#")[0]
            if urlparse(url).scheme.lower() not in crawler.WEB_SCHEMES or url.rstrip("/") == home_key:
                continue
            text, path = (link.get("text") or "").lower(), _letters(urlparse(url).path + urlparse(url).query)
            # a Hindi phrase has no Latin letters, so it is looked for in the link text only
            hits = [k for k in config.FINDER_KEYWORDS[role] if k in text or (_letters(k) and _letters(k) in path)]
            if not hits:
                continue
            score = sum(2 if k in text else 1 for k in hits)
            same = on_site(url, home)
            if url not in found or score > found[url]["score"]:
                found[url] = {"url": url, "text": (link.get("text") or "")[:config.FINDER_TEXT_MAX_CHARS],
                              "matched": "; ".join(hits), "score": score, "same": same, "order": order,
                              "note": "" if same else "other host: check it belongs to the organisation"}
        ranked = sorted(found.values(), key=lambda f: (not f["same"], -f["score"], f["order"]))
        out[role] = ranked[:config.FINDER_MAX_SUGGESTIONS]
    return out


# ---------------------------------------------------------------- loading
class Pacer:
    """At least `delay` seconds between two page loads, whatever the host (the finder visits many sites in a row)."""

    def __init__(self, delay: float = config.MIN_DELAY_SECONDS, clock=time.monotonic, sleep=time.sleep):
        self.delay, self._clock, self._sleep, self._last = delay, clock, sleep, None

    def wait(self) -> None:
        if self._last is not None:
            gap = self._clock() - self._last
            if gap < self.delay:
                self._sleep(self.delay - gap)
        self._last = self._clock()


def find_site(browser, site: dict, pacer: Pacer) -> dict:
    """Load one home page (robots.txt first) and return its status and suggestions. The note says exactly why a site
    was not read: the robots.txt HTTP status or network error and the rule that disallowed the page, or the browser's
    error message."""
    from .auditor import _load, looks_blocked, new_context
    url = crawler.check_target_url(site["url"])
    result = {"id": site["id"], "url": url, "status": "ok", "note": "", "suggestions": {},
              "final_url": "", "https": "", "page_title": ""}
    robots = crawler.robots_check(url)
    if not robots.allowed:     # unreadable robots.txt and a disallowing rule are told apart, with the exact reason
        return result | {"status": "robots_unreachable" if robots.unreachable else "skipped_robots",
                         "note": robots.reason}
    pacer.wait()
    ctx = new_context(browser, inject_axe=False)
    try:
        page = ctx.new_page()
        try:
            resp = _load(page, url)
        except Exception as e:   # timeout, DNS or TLS failure: reported with the browser's own message
            return result | {"status": "error", "note": f"home page did not load: {crawler._one_line(e)}"}
        # what the home page really was, after any redirect: the address rule uses the final domain
        result |= {"final_url": page.url, "https": "yes" if urlparse(page.url).scheme == "https" else "no",
                   "page_title": (page.title() or "").strip()[:config.FINDER_TITLE_MAX_CHARS]}
        body = pagejs.evaluate(page, "() => document.body ? document.body.innerText : ''")
        if resp is not None and (resp.status in (403, 429) or looks_blocked(page.title() or "", body)):
            return result | {"status": "blocked_by_protection",
                             "note": f"bot protection or rate limiting (HTTP {resp.status}; excluded)"}
        if resp is not None and resp.status >= 400:
            return result | {"status": "error", "note": f"HTTP {resp.status}"}
        if _site_host(page.url) != _site_host(url):
            result["note"] = f"home page redirected to another host ({urlparse(page.url).hostname}): check"
        links = pagejs.evaluate(page, _LINKS_JS, config.FINDER_MAX_LINKS)
        result["suggestions"] = suggest(links, page.url)
        for role_list in result["suggestions"].values():
            for s in role_list:   # robots.txt already read for this host, so this asks nothing new of the site
                if urlparse(s["url"]).netloc == urlparse(page.url).netloc and not crawler.allowed(s["url"]):
                    s["note"] = "robots.txt disallows this page: it cannot be audited"
        return result
    finally:
        ctx.close()


def find_all(browser, sites: list[dict], delay: float = config.MIN_DELAY_SECONDS) -> list[dict]:
    pacer = Pacer(delay)
    return [find_site(browser, s, pacer) for s in sites]


# ---------------------------------------------------------------- output
def rows(results: list[dict]) -> list[dict]:
    """One row per suggestion; a role with none gets one empty row, a site that was not loaded one row with its status.
    Every row repeats its site's final address, https (yes/no) and page title. `confirmed` is always left empty."""
    out = []
    for r in results:
        base = {"id": r["id"], "site_status": r["status"], "confirmed": "",
                **{k: r.get(k, "") for k in ("final_url", "https", "page_title")}}
        if r["status"] != "ok":
            out.append(base | {"role": "", "rank": "", "suggested_url": "", "link_text": "", "matched": "",
                               "note": r["note"]})
            continue
        for role in ROLES:
            found = r["suggestions"].get(role, [])
            if not found:
                out.append(base | {"role": role, "rank": "", "suggested_url": "", "link_text": "", "matched": "",
                                   "note": "; ".join(x for x in (r["note"], "no matching link on the home page") if x)})
            for i, s in enumerate(found, start=1):
                out.append(base | {"role": role, "rank": i, "suggested_url": s["url"], "link_text": s["text"],
                                   "matched": s["matched"], "note": "; ".join(x for x in (r["note"], s["note"]) if x)})
    return out


def _clean(v):
    """A cell as written: no contact (a page may echo the User-Agent) and no spreadsheet formula (CSV injection)."""
    from .store import csv_safe
    return csv_safe(crawler.redact_contact(v)) if isinstance(v, str) else v


def write_suggestions(path: Path, results: list[dict], overwrite: bool = False, keep: list[dict] | None = None,
                      order: list[str] | None = None) -> Path:
    """CSV of suggestions; link text comes from third-party pages, so every cell passes _clean. `keep` are rows of an
    earlier file written back unchanged (a retry keeps the ok sites as they were, confirmations included); `order` is
    the site ids in the websites file, so a retried site goes back to its place."""
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path} exists; use --force to replace it")
    new = [{k: _clean(v) for k, v in r.items()} for r in rows(results)]
    out = list(keep or []) + new
    if order:
        place = {sid: i for i, sid in enumerate(order)}
        out.sort(key=lambda r: place.get(r["id"], len(place)))      # stable: a site's rows stay in their order
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")    # written in full first, so an interrupted run leaves the old file
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=OUT_COLUMNS, extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    tmp.replace(path)
    return path


def read_previous(path: Path) -> tuple[list[dict], set[str]]:
    """An earlier suggestions file -> (all its rows, ids of the sites that were not read)."""
    with open(path, encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = set(OUT_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise SitesFileError(f"{path.name}: missing column(s) {', '.join(sorted(missing))}")
        prev = list(reader)
    return prev, {r["id"] for r in prev if r["site_status"] != "ok"}
