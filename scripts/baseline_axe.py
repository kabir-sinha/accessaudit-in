"""Plain axe-core baseline (B5): audit the same pages with axe-core alone, for "AccessAudit-IN vs plain axe".

Main comparison (option A): identical page loading to AccessAudit-IN (same browser settings, DOM-stable wait,
axe in every frame, same robots.txt / politeness / bot-protection exclusion) - only the checks differ: axe's
WCAG 2.1 A/AA rules, no India rules, no PDF checks, no fix verification, no keyboard journeys.
Robustness check (option B, --plain-loading): a default load (load event, top frame only), like a typical
axe user. The run is stored in the same database and schema with runs.tool = 'axe-plain'.

    python scripts/baseline_axe.py --demo --db out/compare/results.db     # both tools on the demo site
    python scripts/baseline_axe.py targets/pilot.yaml --db out/pilot/results.db   # real sites: owner only
    accessaudit compare out/compare/results.db
"""
from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

from accessaudit import config, crawler, isolate, store, targets as target_lists
from accessaudit.environment import EnvironmentDrift, require_no_drift, run_environment
from accessaudit.auditor import audit_site, open_browser, page_entries

LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _all_local(targets: list[dict]) -> bool:
    urls = [url for t in targets for url, _role in page_entries(t)]
    return bool(urls) and all(urlparse(u).hostname in LOOPBACK for u in urls)


def run_baseline(browser, targets: list[dict], db: Path, delay: float, plain_loading: bool = False,
                 notes: str = "", isolated: bool = False, version: str = "", headless: bool = True,
                 resume: str | None = None, targets_sha256: str = "") -> str:
    """Audit every target with plain axe into a new 'axe-plain' run; return its run id.
    isolated=True: each site in its own child process with its own browser (accessaudit/isolate.py), stopped and
    recorded as "hung: ..." if it runs past the site limit plus the margin, or as "audit process ended: ..." if its
    process ends without a result; browser may then be None and version gives the browser version for the run record.
    Every page is written to the run ledger as soon as it is done. resume: continue that run instead of starting a
    new one; sites already saved are skipped (a site cut off mid-way starts again), as `batch --resume` does."""
    con = store.connect(db)
    how = "option B: default loading, top frame only" if plain_loading else "option A: identical loading"
    version = browser.version if browser is not None else version
    if resume:
        run = resume
        done = store.done_sites(con, run)
        store.mark_unfinished(con, run)
        targets = [t for t in targets if t["id"] not in done]
    else:
        run = store.new_run(con, notes=f"Plain axe-core baseline ({how}). {notes}".strip(),
                            browser=f"chromium {version}", tool="axe-plain",
                            env=run_environment(version) | ({"targets_sha256": targets_sha256} if targets_sha256 else {}))
    kwargs = dict(delay=delay, checks="axe-plain", plain_loading=plain_loading, verify_fixes=False, check_pdfs=False)

    def plain(t):
        def ledger(item, kind, url, status, sid=t["id"]):
            store.ledger_add(con, run, sid, item, kind, url, status)
        if isolated:
            return isolate.run_site(t, kwargs, headless=headless, on_ledger=ledger)
        return audit_site(browser, t, progress=ledger, **kwargs)
    later = []
    for t in targets:
        site = plain(t)
        if robots_5xx(site):        # the site's server answered robots.txt with an error: try once more at the end
            later.append((t, site))
        else:
            store.save_site(con, run, site)
    for t, first in later:
        for i, p in enumerate(first.pages):
            store.ledger_add(con, run, t["id"], i, "page:attempt-1", p.url, f"{p.status}: {p.error}"[:300])
        crawler.clear_cache()       # forget the 5xx answer so robots.txt is read again
        site = plain(t)
        for i, p in enumerate(site.pages):
            store.ledger_add(con, run, t["id"], i, "page:attempt-2", p.url, f"{p.status}: {p.error}"[:300])
            p.notes.append("Baseline: robots.txt answered with a server error on the first attempt; the site was "
                           "retried once at the end of the run (both attempts are in the run ledger).")
        store.save_site(con, run, site)
    con.close()
    return run


def robots_5xx(site) -> bool:
    """True when a page was skipped because the site's robots.txt answered with a 5xx server error."""
    return any(p.status == "skipped_robots" and p.error.startswith("robots.txt HTTP 5") for p in site.pages)


def run_ours(browser, targets: list[dict], db: Path, delay: float, notes: str = "") -> str:
    con = store.connect(db)
    run = store.new_run(con, notes=notes, browser=f"chromium {browser.version}", env=run_environment(browser.version))
    for t in targets:
        store.save_site(con, run, audit_site(browser, t, delay=delay))
    con.close()
    return run


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Plain axe-core baseline on the same pages (tool='axe-plain').")
    p.add_argument("targets", nargs="?", help="targets YAML (same file as `accessaudit batch`)")
    p.add_argument("--demo", action="store_true", help="audit the bundled demo site with both tools")
    p.add_argument("--db", required=True, help="results.db to add the baseline run to")
    p.add_argument("--delay", type=float, default=config.MIN_DELAY_SECONDS)
    p.add_argument("--plain-loading", action="store_true", help="option B: default loading (robustness check only)")
    p.add_argument("--headed", action="store_true")
    p.add_argument("--resume", action="store_true",
                   help="continue the latest baseline run in --db (same targets file): saved sites are skipped")
    a = p.parse_args(argv)
    if bool(a.targets) == a.demo:
        print("Give either a targets file or --demo.", file=sys.stderr)
        return 2
    db = Path(a.db)
    crawler.clear_cache()
    if a.demo:
        from accessaudit.bench import demo_target
        from accessaudit.demo_server import DemoServer
        with DemoServer() as srv, open_browser(headless=not a.headed) as b:
            targets = [demo_target(srv.base)]
            ours = run_ours(b, targets, db, delay=0, notes="Demo site (planted barriers)")
            base = run_baseline(b, targets, db, delay=0, plain_loading=a.plain_loading, notes="Demo site")
        print(f"AccessAudit-IN: {ours}\nPlain axe:  {base}\nDatabase:   {db}\nCompare:    accessaudit compare {db}")
        return 0
    try:   # real-site runs must use the locked versions (E1), so both waves run on the same software
        require_no_drift()
    except EnvironmentDrift as e:
        print(e, file=sys.stderr)
        return 2
    raw = Path(a.targets).read_bytes()
    targets = yaml.safe_load(raw.decode("utf-8"))["targets"]
    targets_sha = hashlib.sha256(raw).hexdigest()
    resume = None
    if a.resume:    # never a run marked aborted; only a run started with this same targets file
        con = store.connect(db)
        resume = store.latest_run(con, "axe-plain")
        recorded = (store.run_env(con, resume) or {}).get("targets_sha256") if resume else None
        n_done = len(store.done_sites(con, resume)) if resume else 0
        con.close()
        if resume is None:
            print(f"No baseline run to resume in {db}.", file=sys.stderr)
            return 2
        if recorded != targets_sha:
            print(f"{a.targets} is not the targets file baseline run {resume} started with (or that run predates "
                  "the record); resume refused.", file=sys.stderr)
            return 2
        print(f"Resuming {resume}: {n_done} of {len(targets)} sites already done.")
    try:   # "scheme assumed" entries must be confirmed by hand first (B4 safeguard)
        target_lists.require_confirmed(targets)
    except target_lists.UnconfirmedTargetError as e:
        print(e, file=sys.stderr)
        return 2
    try:   # only http(s) web addresses with a host, no credentials - before anything else happens
        crawler.check_target_urls([url for t in targets for url, _role in page_entries(t)])
    except crawler.TargetURLError as e:
        print(e, file=sys.stderr)
        return 2
    if a.delay < 2.0 and not _all_local(targets):
        print("Refusing delay < 2 s between requests to a real site (politeness rule).", file=sys.stderr)
        return 2
    try:   # real sites must be able to reach the operator; the demo server and .test sites need no contact
        crawler.require_contact([url for t in targets for url, _role in page_entries(t)])
    except crawler.ContactError as e:
        print(e, file=sys.stderr)
        return 2
    if config.ISOLATE_SITES:       # each site in its own process (accessaudit/isolate.py)
        base = run_baseline(None, targets, db, delay=a.delay, plain_loading=a.plain_loading, isolated=True,
                            version=isolate.browser_version(headless=not a.headed), headless=not a.headed,
                            resume=resume, targets_sha256=targets_sha)
    else:
        with open_browser(headless=not a.headed) as b:
            base = run_baseline(b, targets, db, delay=a.delay, plain_loading=a.plain_loading, resume=resume,
                                targets_sha256=targets_sha)
    print(f"Plain axe run {base} -> {db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
