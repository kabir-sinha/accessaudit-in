"""Command line.

  accessaudit demo                    audit the bundled demo site, write report
  accessaudit bench                   check results against planted barriers (exit 1 on any miss)
  accessaudit audit URL [URL ...]     audit public pages of one site
  accessaudit batch targets.yaml      audit many sites -> SQLite + report (the research dataset)
  accessaudit study results.db        compare sectors (e.g. regulated vs not)
  accessaudit export results.db       anonymised CSV dataset
  accessaudit serve results.db        local dashboard on http://127.0.0.1:8765 (read-only)
  accessaudit sample results.db       stratified sample -> blind labelling sheet (labels/)
  accessaudit agreement A.csv B.csv   Cohen's kappa + per-rule precision from two labellers
  accessaudit compare results.db      AccessAudit-IN vs the plain axe-core baseline on the same pages
  accessaudit diff results.db         wave comparison: fixed / new / persisting + change report
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from urllib.parse import urlparse

import yaml

from . import __version__, config, crawler, ruleset


def _print_summary(site) -> None:
    s = site.summary
    print(f"\n{site.name} [{site.sector}]  score={s.get('site_score')}  pages={s.get('pages_audited')}  "
          f"violations={s.get('violations_by_impact')}  journeys={s.get('journeys_completed')}/{s.get('journeys_attempted')}")


RULES_HELP = ("rules version (R1): 1.0 (wave 1), 1.1, or paired = one crawl evaluated with both, stored as two runs "
              f"(default {config.RULES_VERSION})")


def _request_cap_args(parser, run: bool = True) -> None:
    """Crawl safety: request caps (crawler.DEFAULT_*); batch also stops on a STOP file in --out or Ctrl-C (exit 3)."""
    parser.add_argument("--max-requests-per-site", type=_positive_int, default=crawler.DEFAULT_SITE_REQUEST_CAP,
                        help="at most this many requests to one site (default %(default)s)")
    if run:
        parser.add_argument("--max-requests-per-run", type=_positive_int, default=crawler.DEFAULT_RUN_REQUEST_CAP,
                            help="at most this many requests in the run; then it stops and --resume continues it "
                                 "(default %(default)s). A file named STOP in --out, or Ctrl-C, also stops the run "
                                 "after the current page (exit status 3)")


def _caps(site: int, run: int | None = None) -> dict:
    """The request caps in force, for a run's software record (run None: the command has no run cap)."""
    return {"request_cap_site": site, "request_cap_run": run}


def _positive_int(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def _rules_arg(parser) -> None:
    parser.add_argument("--rules", choices=(*config.RULES_VERSIONS, "paired"), default=config.RULES_VERSION,
                        help=RULES_HELP)


def _by_version(site, versions: tuple[str, ...]) -> dict:
    """{version: SiteResult} of one audited site: the primary result and its pair (a hung record has no pair: the same
    record stands for both runs)."""
    return {v: site if n == 0 else (site.paired or site) for n, v in enumerate(versions)}


def _new_runs(con, versions: tuple[str, ...], env_for, notes: str, browser: str) -> dict[str, str]:
    """{version: run id}: one run, or a pair of runs made from one crawl (store.new_paired_runs)."""
    from . import store
    if len(versions) == 1:
        return {versions[0]: store.new_run(con, notes=notes, browser=browser, env=env_for(versions[0]))}
    return store.new_paired_runs(con, {v: env_for(v) for v in versions}, notes=notes, browser=browser)


def _save_versions(con, runs: dict[str, str], site) -> None:
    """Save a site to every run of the audit in one transaction (a paired run stopped between the two saves neither)."""
    from . import store
    items = list(_by_version(site, tuple(runs)).items())
    for n, (v, s) in enumerate(items):
        store.save_site(con, runs[v], s, commit=n == len(items) - 1)


def _pair_reports(sites: list, versions: tuple[str, ...], out: Path, title: str, **kw) -> list[Path]:
    """The report of every version after the first, in out/rules-<version>/ (paired runs)."""
    from .report import write_reports
    written = []
    for v in versions[1:]:
        paths = write_reports([_by_version(s, versions)[v] for s in sites], out / f"rules-{v}", f"{title} (rules {v})",
                              rules=v, **kw)
        written.append(paths["html"])
    return written


def cmd_demo(a) -> int:
    from .auditor import open_browser, audit_site
    from .bench import demo_target
    from .demo_server import DemoServer
    from .report import write_reports
    from .environment import run_environment
    from .auditor import rule_versions_for
    versions = rule_versions_for(a.rules)
    with DemoServer() as srv, open_browser(headless=not a.headed) as b:
        site = audit_site(b, demo_target(srv.base), out_dir=Path(a.out), delay=0, rules=a.rules)
        version = b.version
    from . import store
    Path(a.out).mkdir(parents=True, exist_ok=True)
    db_path = Path(a.out) / "results.db"
    db_path.unlink(missing_ok=True)              # the demo database always holds one fresh run (or one fresh pair)
    con = store.connect(db_path)
    runs = _new_runs(con, versions,
                     lambda v: run_environment(version, rules=v) | _caps(crawler.DEFAULT_SITE_REQUEST_CAP),
                     "Demo site (planted barriers)",
                     "chromium")
    _save_versions(con, runs, site)
    con.close()                                  # saved first, so numbers.json records the finished database's hash
    # named: the bundled demo site is a made-up site on this computer, not a real one
    title = "Demo Bank (planted barriers)"
    paths = write_reports([site], Path(a.out), title, delay=0, run_id=runs[versions[0]], db_path=db_path,
                          named=True, rules=versions[0])
    extra = _pair_reports([site], versions, Path(a.out), title, delay=0, db_path=db_path, named=True)
    _print_summary(site)
    print(f"Report:   {paths['html']}\nJSON:     {paths['json']}\nDatabase: {db_path}  (view: accessaudit serve {db_path})")
    for v, html in zip(versions[1:], extra):
        print(f"Report (rules {v}, same page loads): {html}")
    return 0


def cmd_bench(a) -> int:
    from .auditor import open_browser, audit_site
    from .bench import demo_target, evaluate
    from .demo_server import DemoServer
    from .auditor import PAIRED, rule_versions_for
    with DemoServer() as srv, open_browser() as b:      # one crawl, every rules version (R1): rules 1.0 and current
        site = audit_site(b, demo_target(srv.base), delay=0, rules=PAIRED)
    ok = True
    for v, s in _by_version(site, rule_versions_for(PAIRED)).items():
        res = evaluate(s, v)
        print(f"Rules {v}")
        for c in res["checks"]:
            print(("PASS " if c["ok"] else "FAIL ") + c["check"] + (f"  ({c['detail']})" if c["detail"] and not c["ok"] else ""))
        print(f"\nRules {v}: {res['passed']}/{res['total']} checks passed\n")
        ok = ok and res["passed"] == res["total"]
    return 0 if ok else 1


def _parse_journey(spec: str, url: str) -> dict:
    goal, _, words = spec.partition(":")
    match = [w.strip() for w in words.split(",") if w.strip()] or [goal]
    return {"url": url, "goal": goal.strip(), "match": match}


def _bad_urls(urls: list[str]) -> bool:
    """True (after printing why) if any target is not an auditable web address."""
    from . import crawler
    try:
        crawler.check_target_urls(urls)
    except crawler.TargetURLError as e:
        print(e, file=sys.stderr)
        return True
    return False


def _drifted() -> bool:
    """True (after printing why) if installed packages differ from requirements-lock.txt (E1): both waves must run
    on the same software."""
    from .environment import EnvironmentDrift, require_no_drift
    try:
        require_no_drift()
    except EnvironmentDrift as e:
        print(e, file=sys.stderr)
        return True
    return False


def _unconfirmed(target_list: list[dict]) -> bool:
    """True (after printing why) if any "scheme assumed" target has not been confirmed by hand (B4 safeguard)."""
    from . import targets
    try:
        targets.require_confirmed(target_list)
    except targets.UnconfirmedTargetError as e:
        print(e, file=sys.stderr)
        return True
    return False


def _no_contact(urls: list[str]) -> bool:
    """True (after printing why) if real sites are targeted while no contact is configured."""
    from . import crawler
    try:
        crawler.require_contact(urls)
    except crawler.ContactError as e:
        print(e, file=sys.stderr)
        return True
    return False


def _no_key(a) -> bool:
    """U5: reports are pseudonymised unless --named, so without the key refuse before any page is loaded (True)."""
    from . import store
    if getattr(a, "named", False):
        return False
    try:
        store.pseudonym("check")
    except RuntimeError:
        print("Set ACCESSAUDIT_PSEUDONYM_KEY (reports are pseudonymised by default), or use --named for a private "
              "report with real site names and addresses.", file=sys.stderr)
        return True
    return False


def cmd_audit(a) -> int:
    from .auditor import open_browser, audit_site
    from .report import write_reports
    host = urlparse(a.urls[0]).hostname or "site"
    target = {"id": a.id or host, "name": a.name or host, "sector": a.sector, "pages": a.urls,
              "journeys": [_parse_journey(j, a.urls[0]) for j in a.journey]}
    if _bad_urls(a.urls + [j["url"] for j in target["journeys"]]) or _no_contact(a.urls) or _no_key(a):
        return 2
    out = Path(a.out)
    snaps = None if a.no_snapshots else out / "snapshots" / "audit" / (a.id or "site")   # never the host name
    from .auditor import rule_versions_for
    versions = rule_versions_for(a.rules)
    with open_browser(headless=not a.headed) as b:
        site = audit_site(b, target, out_dir=out, delay=a.delay, check_pdfs=not a.no_pdfs, snapshot_dir=snaps,
                          rules=a.rules, request_cap=a.max_requests_per_site)
    paths = write_reports([site], out, f"{target['name']}", delay=a.delay, named=a.named,
                          rules=versions[0])
    extra = _pair_reports([site], versions, out, target["name"], delay=a.delay, named=a.named)
    _print_summary(site)
    print(f"Report: {paths['html']}")
    for v, html in zip(versions[1:], extra):
        print(f"Report (rules {v}, same page loads): {html}")
    return 0


def _disk_ok(out: Path, n_pages: int) -> bool:
    """Print the disk estimate and refuse (False) when less than config.DISK_MIN_FREE_GB is free where the run writes."""
    import shutil
    where = out
    while not where.exists():
        where = where.parent
    free_gb = shutil.disk_usage(where).free / 1e9
    need_gb = n_pages * config.DISK_ESTIMATE_MB_PER_PAGE / 1000
    print(f"Disk: about {need_gb:.1f} GB needed for {n_pages} pages (estimate), {free_gb:.0f} GB free.")
    if free_gb < config.DISK_MIN_FREE_GB:
        print(f"Refusing to start: less than {config.DISK_MIN_FREE_GB} GB free.", file=sys.stderr)
        return False
    return True


def cmd_batch(a) -> int:
    import hashlib
    from . import auditor, crawler, store
    from .auditor import page_entries
    from .report import write_reports
    raw = Path(a.targets).read_bytes()
    spec = yaml.safe_load(raw.decode("utf-8"))
    urls = [u for t in spec["targets"] for u, _role in page_entries(t)] + \
           [j["url"] for t in spec["targets"] for j in t.get("journeys", [])]
    if _drifted() or _unconfirmed(spec["targets"]) or _bad_urls(urls) or _no_contact(urls) or _no_key(a):   # before anything is created
        return 2
    out = Path(a.out)
    if not _disk_ok(out, sum(len(page_entries(t)) for t in spec["targets"])):
        return 2
    control = crawler.RunControl(out, a.max_requests_per_site, a.max_requests_per_run)
    if control.stop_file.exists():
        print(f"{control.stop_file} exists and would stop the run: remove it, then start or resume.", file=sys.stderr)
        return 2
    targets_sha = hashlib.sha256(raw).hexdigest()
    caps = _caps(a.max_requests_per_site, a.max_requests_per_run)
    con = store.connect(out / "results.db")
    from .environment import run_environment
    versions = auditor.rule_versions_for(a.rules)
    done: set[str] = set()
    runs: dict[str, str] = {}
    if a.resume:      # the same run continues: sites saved in full are skipped, a site cut off mid-way starts again
        latest = store.latest_run(con)
        if latest is None:
            print(f"No run to resume in {out / 'results.db'}.", file=sys.stderr)
            return 2
        found = {ruleset.of_env(store.run_env(con, r)): r for r in (latest, store.run_pair(con, latest)) if r}
        if set(found) != set(versions):
            print(f"Run {latest} used rules {' and '.join(sorted(found))}, not {' and '.join(versions)}; resume with "
                  "the same --rules.", file=sys.stderr)
            return 2
        runs = {v: found[v] for v in versions}
        run_id = runs[versions[0]]
        recorded = (store.run_env(con, run_id) or {}).get("targets_sha256")
        if recorded != targets_sha:
            print(f"{a.targets} is not the targets file run {run_id} started with; resume refused.", file=sys.stderr)
            return 2
        done = store.done_sites(con, run_id)
        for r in runs.values():
            store.mark_unfinished(con, r)
        control.used = store.requests_used(con, run_id)
        print(f"Resuming {run_id}: {len(done)} of {len(spec['targets'])} sites already done, "
              f"{control.used} requests made so far.")
    else:
        run_id = None
    todo = [t for t in spec["targets"] if t["id"] not in done]
    audited: dict = {}

    def finish(t, site) -> str:
        """Count a site's requests; save it unless the run must stop (then it is audited again on --resume)."""
        n = control.count(site)
        if getattr(site, "stopped", ""):
            store.ledger_add(con, run_id, t["id"], -1, "site:stopped", "", f"{site.stopped}: not saved, audited again "
                             "on --resume")
            return site.stopped
        _save_versions(con, runs, site)
        store.ledger_add(con, run_id, t["id"], -1, "site:requests", crawler.count_note(site), str(n))
        audited[site.site_id] = site
        _print_summary(site)
        return ""
    if config.ISOLATE_SITES:     # each site in its own process, stopped if it runs past its limit (isolate.py)
        from . import isolate
        if run_id is None and todo:
            version = isolate.browser_version(headless=not a.headed)  # for the run record
            runs = _new_runs(con, versions,
                             lambda v: run_environment(version, rules=v) | {"targets_sha256": targets_sha} | caps,
                             spec.get("notes", ""), f"chromium {version}")
            run_id = runs[versions[0]]
        with control.ctrl_c():
            for t in todo:
                control.stopped = control.why_stop()
                if control.stopped:
                    break
                for j in t.get("journeys", []):
                    j.setdefault("match", [j["goal"]])
                print(f"Auditing {t['id']} ({len(t.get('pages', []))} pages) ...", flush=True)
                snaps = None if a.no_snapshots else out / "snapshots" / run_id / t["id"]   # internal only (E3)

                def ledger(item, kind, url, status, sid=t["id"]):
                    store.ledger_add(con, run_id, sid, item, kind, url, status)
                site = isolate.run_site(t, {"out_dir": out, "delay": a.delay, "check_pdfs": not a.no_pdfs,
                                            "snapshot_dir": snaps, "rules": a.rules, **control.site_kwargs()},
                                        on_ledger=ledger, headless=not a.headed)
                control.stopped = finish(t, site)
                if control.stopped:
                    break
        todo = []                # the loop below is the in-process path (tests that patch functions in this process)
    for start in range(0, max(len(todo), 1), config.BROWSER_RESTART_SITES):
        chunk = todo[start:start + config.BROWSER_RESTART_SITES]
        if not chunk or control.stopped:
            break
        with auditor.open_browser(headless=not a.headed) as b:     # a fresh browser every BROWSER_RESTART_SITES sites
            if run_id is None:
                runs = _new_runs(con, versions,
                                 lambda v, b=b: run_environment(b.version, rules=v) | {"targets_sha256": targets_sha}
                                 | caps, spec.get("notes", ""), f"chromium {b.version}")
                run_id = runs[versions[0]]
            for t in chunk:
                control.stopped = control.why_stop()
                if control.stopped:
                    break
                for j in t.get("journeys", []):
                    j.setdefault("match", [j["goal"]])
                print(f"Auditing {t['id']} ({len(t.get('pages', []))} pages) ...", flush=True)
                crawler.clear_cache()        # robots.txt is read again for every site, when it is audited
                snaps = None if a.no_snapshots else out / "snapshots" / run_id / t["id"]   # internal only (E3)

                def ledger(item, kind, url, status, sid=t["id"]):
                    store.ledger_add(con, run_id, sid, item, kind, url, status)
                with control.ctrl_c():
                    site = auditor.audit_site(b, t, out_dir=out, delay=a.delay, check_pdfs=not a.no_pdfs,
                                              snapshot_dir=snaps, progress=ledger, rules=a.rules,
                                              **control.site_kwargs())
                control.stopped = finish(t, site)
                if control.stopped:
                    break
    if run_id is None:
        print("No targets in the file.", file=sys.stderr)
        return 2
    if control.stopped:     # what finished is saved, what did not is in the ledger; --resume continues the run
        n_done = len(store.done_sites(con, run_id))
        store.ledger_add(con, run_id, "", -1, "run:stopped", "", f"{control.stopped}: {n_done} of "
                         f"{len(spec['targets'])} sites saved, {control.used} requests made")
        con.commit()
        print(f"Run {run_id} stopped ({control.stopped}): {n_done} of {len(spec['targets'])} sites saved, "
              f"{control.used} requests made. To continue: accessaudit batch {a.targets} --out {a.out} --resume"
              + (f" (remove {control.stop_file} first)" if control.stop_file.exists() else
                 " (with a higher --max-requests-per-run if the run's cap stopped it)"))
        return 3
    # sites audited now keep every detail for the report; sites done before a resume come back from the database
    sites = [audited.get(t["id"]) or store.load_site(con, run_id, t["id"]) for t in spec["targets"]]
    for s in sites:           # a site saved before a resume: its pair comes back from the pair's run
        if s is not None and len(versions) > 1 and s.site_id not in audited:
            s.paired = store.load_site(con, runs[versions[1]], s.site_id)
    con.commit()
    title = spec.get("title", "Batch audit")
    kept = [s for s in sites if s is not None]
    paths = write_reports(kept, out, title, delay=a.delay, run_id=run_id, db_path=out / "results.db", named=a.named,
                          rules=versions[0])
    extra = _pair_reports(kept, versions, out, title, delay=a.delay, db_path=out / "results.db", named=a.named)
    print(f"\nRun {run_id}\nDatabase: {out / 'results.db'}\nReport:   {paths['html']}")
    for v, html in zip(versions[1:], extra):
        print(f"Run {runs[v]} (rules {v}, same page loads)\nReport:   {html}")
    return 0


def cmd_find_pages(a) -> int:
    """Suggest the signup, login, contact and document pages from each confirmed website's home page."""
    from . import page_finder
    from .auditor import open_browser
    try:
        sites, skipped = page_finder.read_sites(Path(a.websites))
    except (OSError, page_finder.SitesFileError) as e:
        print(e, file=sys.stderr)
        return 2
    out = Path(a.out)
    order = [s["id"] for s in sites]
    keep: list[dict] = []
    if a.ids and not a.retry_failed:
        print("--ids is used with --retry-failed.", file=sys.stderr)
        return 2
    if a.retry_failed:     # the same identification, robots rules and spacing; only which sites are visited changes
        if not out.exists():
            print(f"{out} not found: --retry-failed needs the earlier suggestions file.", file=sys.stderr)
            return 2
        try:
            previous, failed = page_finder.read_previous(out)
        except (OSError, page_finder.SitesFileError) as e:
            print(e, file=sys.stderr)
            return 2
        if a.ids:          # only these failed sites are retried
            wanted = {i.strip() for i in a.ids.split(",") if i.strip()}
            unknown = sorted(wanted - failed)
            if unknown:
                print(f"Not a failed site in {out}: {', '.join(unknown)}", file=sys.stderr)
                return 2
            failed &= wanted
        sites = [s for s in sites if s["id"] in failed]
        keep = [r for r in previous if r["id"] not in {s["id"] for s in sites}]   # every other row stays as it was
        if not sites:
            print(f"No site in {out} needs a retry.")
            return 0
    urls = [s["url"] for s in sites]
    if _drifted() or _bad_urls(urls) or _no_contact(urls):   # before any request
        return 2
    if out.exists() and not (a.force or a.retry_failed):
        print(f"{out} exists; use --force to replace it.", file=sys.stderr)
        return 2
    for line in skipped:
        print(f"Skipped {line}", file=sys.stderr)
    with open_browser(headless=not a.headed) as b:
        results = page_finder.find_all(b, sites, delay=a.delay)
    page_finder.write_suggestions(out, results, overwrite=True, keep=keep, order=order)
    ok = sum(r["status"] == "ok" for r in results)
    what = "retried" if a.retry_failed else "read"
    print(f"{ok} of {len(sites)} home pages {what} successfully ({len(skipped)} rows skipped). Suggestions: {out}\n"
          "Check each suggestion on the site and copy the confirmed URLs into the targets file.")
    return 0


def _latest_run(con) -> str:
    from . import store
    run_id = store.latest_run(con, None)          # any tool; never a run marked aborted
    if not run_id:
        raise SystemExit("No runs in database.")
    return run_id


def cmd_study(a) -> int:
    from .study import compare, groups_from_db
    con = sqlite3.connect(a.db)
    run_id = a.run or _latest_run(con)
    groups = groups_from_db(con, run_id, a.metric)
    print(json.dumps({k: {"n": len(v), "values": v} for k, v in groups.items()}, indent=1))
    names = sorted(groups)
    ga, gb = (a.a, a.b) if a.a and a.b else ((names + ["", ""])[0], (names + ["", ""])[1])
    print(json.dumps(compare(groups, ga, gb, a.metric), indent=1))
    return 0


def _release_failed(e) -> int:
    print(e, file=sys.stderr)
    for h in e.hits:
        print(f"  {h}", file=sys.stderr)
    return 2


def cmd_export(a) -> int:
    from . import release_scan, store
    con = sqlite3.connect(a.db)
    run_id = a.run or _latest_run(con)
    out = Path(a.out)
    try:
        if a.named:       # private: names and URLs, never released, so not scanned
            print("Named export: private use only, not released and not scanned.", file=sys.stderr)
            files = store.export_dataset(con, run_id, out, anonymise=False)
        else:
            staged = release_scan.release(out, lambda d: store.export_dataset(con, run_id, d))
            files = [out / f.name for f in staged]
    except release_scan.ReleaseBlocked as e:
        return _release_failed(e)
    except RuntimeError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    print("\n".join(str(f) for f in files))
    return 0


def cmd_sample(a) -> int:
    from . import store
    from .validation import KEY_COLUMNS, SHEET_BLIND, SHEET_UNBLIND, build_sheet, write_csv
    try:
        con = store.connect_readonly(Path(a.db))
    except FileNotFoundError:
        print(f"No database at {a.db}.", file=sys.stderr)
        return 2
    run_id = a.run or _latest_run(con)
    out = Path(a.out)
    sheet = out / "sheet.csv"
    if sheet.exists() and not a.force:
        print(f"{sheet} already exists (it may hold someone's labels). Use --force to replace it.", file=sys.stderr)
        return 2
    rows, manifest = build_sheet(con, run_id, a.pages_per_sector, a.seed, a.include_advisory)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(sheet, rows, SHEET_UNBLIND if a.unblind else SHEET_BLIND)
    write_csv(out / "key.csv", rows, KEY_COLUMNS)
    manifest.update({"blind": not a.unblind, "tool_version": __version__})
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"Sampled {sum(manifest['pages_sampled'].values())} pages {manifest['pages_sampled']} -> {len(rows)} findings to label.")
    print(f"Sheet: {sheet}  ({'blind: severity and outcome hidden' if not a.unblind else 'unblind'})")
    print(f"Key:   {out / 'key.csv'}  (keep it away from the labellers)")
    print("Each labeller fills the 'label' column with barrier / not_barrier / unsure in their own copy.")
    return 0


def cmd_agreement(a) -> int:
    from .validation import LabelError, agreement, read_key, read_labels, write_csv
    out = Path(a.out) if a.out else Path(a.a).parent
    key_path = Path(a.key) if a.key else Path(a.a).parent / "key.csv"
    try:
        r = agreement(read_labels(a.a), read_labels(a.b), read_key(key_path),
                      read_labels(a.resolved) if a.resolved else None)
    except (LabelError, FileNotFoundError) as e:
        print(e, file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    (out / "agreement.json").write_text(json.dumps(r, indent=1), encoding="utf-8")
    write_csv(out / "disagreements.csv", r["disagreements"], ["item_id", "rule_id", "label_a", "label_b"])
    write_csv(out / "precision.csv", r["precision"],
              ["rule_id", "outcome", "confirmed", "rejected", "n", "precision", "ci95_low", "ci95_high"])

    def kline(name, k, extra=""):
        if k["kappa"] is None:
            return f"{name}: undefined (n = {k['n']}){extra}"
        ci = f", 95% CI {k['ci95'][0]:.2f} to {k['ci95'][1]:.2f}" if k["ci95"] else ""
        return f"{name}: {k['kappa']:.2f} ({k['label']}){ci}, n = {k['n']}{extra}"
    print(f"Items: {r['items']} (labelled by both: {r['labelled_by_both']}, blank: {r['blank']})")
    print(kline("Kappa, all labels", r["kappa_all_labels"]))
    kd = r["kappa_decisive"]
    print(kline("Kappa, decisive only", kd, f"; {kd['excluded_unsure']} item(s) excluded for 'unsure'"))
    print(f"Disagreements to resolve: {len(r['disagreements'])} -> {out / 'disagreements.csv'}")
    print(f"Precision per rule ({r['precision_basis']}; Wilson 95%, z = {config.Z_95}):")
    for p in r["precision"]:
        print(f"  {p['rule_id']:<16} {p['outcome']:<13} {p['confirmed']}/{p['n']} = {p['precision']:.2f}"
              f"  [{p['ci95_low']:.2f}, {p['ci95_high']:.2f}]")
    print(f"Written: {out / 'agreement.json'}, {out / 'precision.csv'}")
    return 0


def cmd_compare(a) -> int:
    from . import store
    from .compare import compare_runs, latest_run
    try:
        con = store.connect_readonly(Path(a.db))
    except FileNotFoundError:
        print(f"No database at {a.db}.", file=sys.stderr)
        return 2
    ours, base = a.ours or latest_run(con, "accessaudit"), a.baseline or latest_run(con, "axe-plain")
    if not ours or not base:
        print("Need one run of each tool in the database. Create the baseline with "
              "`python scripts/baseline_axe.py ... --db <same results.db>`.", file=sys.stderr)
        return 2
    r = compare_runs(con, ours, base)
    out = Path(a.out) if a.out else Path(a.db).parent
    out.mkdir(parents=True, exist_ok=True)
    (out / "compare.json").write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"AccessAudit-IN {ours}  vs  plain axe-core {base}: {r['pages_compared']} pages audited by both.")
    print("Found only by AccessAudit-IN (violations + needs review):")
    for source, rules in r["only_ours"].items():
        print(f"  {source}: {sum(rules.values())}  ({', '.join(f'{k} x{v}' for k, v in rules.items())})")
    print(f"Pages plain axe scores 100 but AccessAudit-IN finds violations: {len(r['plain_axe_100_but_ours_finds_violations'])}")
    for p in r["plain_axe_100_but_ours_finds_violations"]:
        print(f"  {p['site_id']}{p['page']}: ours {p['score_ours']} ({', '.join(p['violations_ours'])})")
    print(f"Pages with a critical violation only AccessAudit-IN reports: {len(r['critical_only_in_ours'])}")
    print(f"Keyboard journeys blocked on pages plain axe scores 100: {len(r['journeys_blocked_where_plain_axe_scores_100'])}")
    for j in r["journeys_blocked_where_plain_axe_scores_100"]:
        print(f"  {j['site_id']}{j['page']} [{j['goal']}]: {j['reason']}")
    if r["shared_axe_rules_identical"]:
        print("Sanity check: shared axe rules identical in both runs - OK")
        print(f"Written: {out / 'compare.json'}")
        return 0
    print(f"WARNING: shared axe rules differ on {len(r['shared_axe_rule_mismatches'])} page(s); the comparison is not "
          f"valid until this is explained (see {out / 'compare.json'}).", file=sys.stderr)
    return 1


def cmd_compare_rules(a) -> int:
    """R1: the two runs of a paired run (one crawl, two rules versions): validity check, then the changed rules side by
    side. Exit 1 when anything outside the changed rules differs (the comparison is then not valid)."""
    from . import rules_compare, store
    from .validation import write_csv
    try:
        con = store.connect_readonly(Path(a.db))
    except FileNotFoundError:
        print(f"No database at {a.db}.", file=sys.stderr)
        return 2
    try:
        old, new = rules_compare.pair_of(con, a.run)
    except rules_compare.PairError as e:
        print(e, file=sys.stderr)
        return 2
    r = rules_compare.compare(con, old, new, named=a.named)
    out = Path(a.out) if a.out else Path(a.db).parent
    out.mkdir(parents=True, exist_ok=True)
    (out / "rules_comparison.json").write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    write_csv(out / "rules_comparison.csv", r["rows"], rules_compare.COLUMNS)
    print(f"Rules {r['rules_old']} vs {r['rules_new']} on the same page loads: {r['pages']} pages, "
          f"{r['journeys']} journeys")
    print(f"{'rule':<15}{'findings':>12}{'violation':>12}{'needs review':>15}{'advisory':>11}{'pages':>10}"
          f"{'sites':>9}{'only old/new':>15}")
    for row in r["rows"]:
        pair = lambda k: f"{row[k + '_old']} → {row[k + '_new']}"
        print(f"{row['rule_id']:<15}{pair('findings'):>12}{pair('violation'):>12}{pair('needs_review'):>15}"
              f"{pair('advisory'):>11}{pair('pages'):>10}{pair('sites'):>9}{row['only_old']:>8}/{row['only_new']}")
    if r["valid"]:
        print("Validity check: pages, journeys and every unchanged rule identical in both runs - OK")
        print(f"Written: {out / 'rules_comparison.csv'}, {out / 'rules_comparison.json'}")
        return 0
    print("Validity check FAILED: " + ", ".join(f"{k} x{n}" for k, n in r["problems"].items()) +
          "; the comparison is not valid until this is explained.", file=sys.stderr)
    return 1


def cmd_check_output(a) -> int:
    """U3: audit the generated report.html / analysis.html from the local file: axe-core + AccessAudit-IN rules, Tab only, 200% zoom,
    320 px. Exit 0 only when nothing is left."""
    from . import selfcheck
    paths = [Path(p) for p in a.html]
    missing = [str(p) for p in paths if not p.is_file()]
    if missing:
        print(f"No such file: {', '.join(missing)}", file=sys.stderr)
        return 2
    left = selfcheck.run(paths)
    for name, items in left.items():
        print(f"{name}: {'no problems left' if not items else f'{len(items)} problem(s)'} "
              f"({', '.join(c[0] for c in selfcheck.CONDITIONS)}; Tab only; file only, no network)")
        for item in items:
            print(f"  {item}")
    return 0 if not any(left.values()) else 1


def cmd_print_figures(a) -> int:
    """V6: vector PDFs of the print figures an analysis wrote (figures/print/*.svg), printed by Chromium offline."""
    from . import figures
    from .auditor import open_browser
    folder = Path(a.analysis) / "figures" / "print"
    if not any(folder.glob("*.svg")):
        print(f"No print figures in {folder}: run `accessaudit analyse` first.", file=sys.stderr)
        return 2
    with open_browser() as b:
        written = figures.write_pdfs(folder, b)
    print(f"{len(written)} PDFs in {folder}")
    return 0


def cmd_analyse(a) -> int:
    from .analysis import AnalysisError, run_analysis
    from .diff import DiffError
    if not Path(a.db).is_file():
        print(f"No database at {a.db}.", file=sys.stderr)
        return 2
    from . import release_scan
    try:
        if a.site_ids:    # private: site ids shown, never released, so not scanned
            r = run_analysis(a.db, a.out, run=a.run, baseline=a.baseline, wave2=a.wave2, site_ids=True,
                             baseline_pages=a.baseline_pages, no_baseline=a.no_baseline,
                             mixed_rules=a.allow_mixed_rules)
        else:
            r = release_scan.release(Path(a.out), lambda d: run_analysis(a.db, d, run=a.run, baseline=a.baseline,
                                                                          wave2=a.wave2,
                                                                          baseline_pages=a.baseline_pages,
                                                                          no_baseline=a.no_baseline,
                                                                          mixed_rules=a.allow_mixed_rules))
            r = r | {"html": Path(a.out) / "analysis.html", "manifest": Path(a.out) / "manifest.json"}
    except release_scan.ReleaseBlocked as e:
        return _release_failed(e)
    except (AnalysisError, DiffError) as e:
        print(e, file=sys.stderr)
        return 2
    if a.site_ids:
        print("Private analysis: site ids are shown. Do not share these files.", file=sys.stderr)
    print(f"{len(r['tables'])} tables, {len(r['figures'])} figures\nPage:     {r['html']}\nManifest: {r['manifest']}")
    return 0


def cmd_combine(a) -> int:
    from . import store
    try:
        counts = store.combine_runs(Path(a.out), [(Path(db), run) for db, run in a.take])
    except (store.CombineError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        return 2
    for run, tables in counts.items():
        print(f"{run}: " + ", ".join(f"{n} {t}" for t, n in tables.items() if n))
    print(f"Combined {len(counts)} runs into {a.out}; every source database is unchanged (SHA-256 before and after).")
    return 0


def cmd_diff(a) -> int:
    from . import store
    from .diff import STATUSES, DiffError, default_pair, diff_runs, pseudonymise, render_change_report
    from .validation import write_csv
    try:
        con = store.connect_readonly(Path(a.db))
    except FileNotFoundError:
        print(f"No database at {a.db}.", file=sys.stderr)
        return 2
    if bool(a.before) != bool(a.after):
        print("Give both --before and --after, or neither (then the two latest runs are used, if that choice is "
              "unambiguous).", file=sys.stderr)
        return 2
    try:
        pair = (a.before, a.after) if a.before else default_pair(con)
    except DiffError as e:
        print(e, file=sys.stderr)
        return 2
    if not pair:
        print("Need two AccessAudit-IN runs in this database to compare.", file=sys.stderr)
        return 2
    from .analysis import AnalysisError, check_rules_versions
    try:                 # R1: two waves made with different rules versions are not compared unless asked for
        check_rules_versions(con, {"before": pair[0], "after": pair[1]}, a.allow_mixed_rules)
    except AnalysisError as e:
        print(e, file=sys.stderr)
        return 2
    if not a.named:      # pseudonymised by default, as analyse: refuse before any work without the key
        try:
            store.pseudonym("check")
        except RuntimeError:
            print("Set ACCESSAUDIT_PSEUDONYM_KEY (the change report is pseudonymised by default), or use --named for "
                  "a private report with real site names.", file=sys.stderr)
            return 2
    try:
        r = diff_runs(con, *pair)
    except DiffError as e:
        print(e, file=sys.stderr)
        return 2
    if not a.named:
        r = pseudonymise(con, r)

    def build(out: Path) -> None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "diff.json").write_text(json.dumps(r, indent=1, ensure_ascii=False), encoding="utf-8")
        write_csv(out / "diff.csv", [i for s in r["sites"] for i in s["items"]],
                  ["site_id", "page", "rule_id", "outcome", "impact", "status", "selector", "selector_after"])
        (out / "change_report.html").write_text(render_change_report(r, a.title or f"{r['before']} → {r['after']}"),
                                                encoding="utf-8")
    from . import release_scan
    try:
        if a.named:      # private: real names, never released, so not scanned
            build(Path(a.out))
        else:            # shareable: written only if the geo/PII release scan finds nothing (as analyse)
            release_scan.release(Path(a.out), build)
    except release_scan.ReleaseBlocked as e:
        return _release_failed(e)
    if a.named:
        print("Private change report: real site names are shown. Do not share these files.", file=sys.stderr)
    labels = {"fixed": "fixed", "new": "new", "persisting": "persisting", "persisting_moved": "persisting (element moved)"}
    print(f"Wave comparison {r['before']} -> {r['after']} (violations; pages audited in both waves)")
    for s in r["sites"]:
        c = s["counts"]["violation"]
        score = (f"score {s['site_score_before']} -> {s['site_score_after']} ({s['score_change']:+})"
                 if s["score_change"] is not None else "score n/a")
        print(f"  {s['name']}: " + " · ".join(f"{c[st]} {labels[st]}" for st in STATUSES) + f" · {score}")
        for j in s["journeys"]:
            if j["change"] in ("fixed", "new"):
                print(f"    journey {j['goal']} ({j['page']}): {'barrier fixed' if j['change'] == 'fixed' else 'new barrier'}")
    t = r["totals"]["violation"]
    print("Total: " + " · ".join(f"{t[st]} {labels[st]}" for st in STATUSES))
    if r["excluded_pages"]:
        print(f"Pages not compared (blocked/skipped/missing in a wave): {len(r['excluded_pages'])}")
    for d in r["environment_differences"]:
        print(f"Note: the two waves ran on different software: {d}", file=sys.stderr)
    out = Path(a.out)
    print(f"Written: {out / 'change_report.html'}, {out / 'diff.json'}, {out / 'diff.csv'}")
    return 0


def cmd_serve(a) -> int:
    try:
        import uvicorn
        from .dashboard import create_app
    except ImportError:
        print('The dashboard needs extra packages: pip install -e ".[serve]"', file=sys.stderr)
        return 2
    try:
        app = create_app(Path(a.db))
    except FileNotFoundError:
        print(f"No database at {a.db}. Run `accessaudit demo` first, or pass the results.db of a batch run.", file=sys.stderr)
        return 2
    print(f"Dashboard: http://127.0.0.1:{a.port}/   (read-only, this computer only; Ctrl+C to stop)")
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")   # loopback only, by design
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="accessaudit", description="Independent accessibility audits of Indian digital services.")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="audit the bundled demo site")
    d.add_argument("--out", default="out/demo")
    d.add_argument("--headed", action="store_true", help="show the browser window")
    _rules_arg(d)
    d.set_defaults(fn=cmd_demo)

    sub.add_parser("bench", help="measure detection against planted barriers").set_defaults(fn=cmd_bench)

    au = sub.add_parser("audit", help="audit public pages of one site")
    au.add_argument("urls", nargs="+")
    au.add_argument("--id"); au.add_argument("--name")
    au.add_argument("--sector", default="unspecified",
                    help="e.g. regulated_finance, government, commercial")
    au.add_argument("--journey", action="append", default=[],
                    help='"Goal:word1,word2" e.g. "Login:login,log in,sign in,लॉग इन" (runs on the first URL)')
    au.add_argument("--out", default="out/audit")
    au.add_argument("--no-snapshots", action="store_true", help="do not keep internal HTML snapshots of audited pages")
    au.add_argument("--delay", type=float, default=config.MIN_DELAY_SECONDS)
    au.add_argument("--no-pdfs", action="store_true")
    au.add_argument("--headed", action="store_true")
    _request_cap_args(au, run=False)
    au.add_argument("--named", action="store_true",
                    help="real site names and addresses in the report (private use only; default: pseudonymised)")
    _rules_arg(au)
    au.set_defaults(fn=cmd_audit)

    ba = sub.add_parser("batch", help="audit many sites from a YAML file")
    ba.add_argument("targets"); ba.add_argument("--out", default="out/batch")
    ba.add_argument("--delay", type=float, default=config.MIN_DELAY_SECONDS)
    ba.add_argument("--no-pdfs", action="store_true")
    ba.add_argument("--headed", action="store_true", help="visible browser (some sites block headless)")
    ba.add_argument("--no-snapshots", action="store_true", help="do not keep internal HTML snapshots of audited pages")
    ba.add_argument("--resume", action="store_true",
                    help="continue the latest run in --out: sites saved in full are not audited again")
    _request_cap_args(ba)
    ba.add_argument("--named", action="store_true",
                    help="real site names and addresses in the report (private use only; default: pseudonymised)")
    _rules_arg(ba)
    ba.set_defaults(fn=cmd_batch)

    st = sub.add_parser("study", help="compare sectors")
    st.add_argument("db"); st.add_argument("--run"); st.add_argument("--metric", default="site_score")
    st.add_argument("--a", help="group A sector"); st.add_argument("--b", help="group B sector")
    st.set_defaults(fn=cmd_study)

    ex = sub.add_parser("export", help="anonymised CSV dataset")
    ex.add_argument("db"); ex.add_argument("--run"); ex.add_argument("--out", default="out/dataset")
    ex.add_argument("--named", action="store_true", help="keep real names (internal use only)")
    ex.set_defaults(fn=cmd_export)

    sa = sub.add_parser("sample", help="stratified sample of findings -> blind labelling sheet")
    sa.add_argument("db"); sa.add_argument("--run")
    sa.add_argument("--pages-per-sector", type=int, default=config.VALIDATION_PAGES_PER_SECTOR)
    sa.add_argument("--seed", type=int, default=config.VALIDATION_SEED)
    sa.add_argument("--out", default="labels")
    sa.add_argument("--include-advisory", action="store_true", help="also label advisory (WCAG 2.2 / best practice) findings")
    sa.add_argument("--unblind", action="store_true", help="show the tool's impact and outcome to labellers")
    sa.add_argument("--force", action="store_true", help="replace an existing sheet.csv")
    sa.set_defaults(fn=cmd_sample)

    ag = sub.add_parser("agreement", help="Cohen's kappa + per-rule precision from two labelled sheets")
    ag.add_argument("a", help="labeller A's sheet"); ag.add_argument("b", help="labeller B's sheet")
    ag.add_argument("--key", help="key.csv from `sample` (default: next to sheet A)")
    ag.add_argument("--resolved", help="sheet with labels agreed after discussing disagreements")
    ag.add_argument("--out", help="output folder (default: folder of sheet A)")
    ag.set_defaults(fn=cmd_agreement)

    cp = sub.add_parser("compare", help="AccessAudit-IN vs the plain axe-core baseline on the same pages")
    cp.add_argument("db"); cp.add_argument("--ours", help="the AccessAudit-IN run id (default: latest)")
    cp.add_argument("--baseline", help="axe-plain run id (default: latest)")
    cp.add_argument("--out", help="folder for compare.json (default: next to the database)")
    cp.set_defaults(fn=cmd_compare)

    cr = sub.add_parser("compare-rules", help="rules 1.0 vs 1.1 from a paired run: validity check + per-rule table")
    cr.add_argument("db"); cr.add_argument("--run", help="either run of the pair (default: the latest pair)")
    cr.add_argument("--out", help="folder for rules_comparison.csv/.json (default: next to the database)")
    cr.add_argument("--named", action="store_true", help="also name the runs and where a check failed (private use)")
    cr.set_defaults(fn=cmd_compare_rules)

    cb = sub.add_parser("combine", help="copy named runs from one or more databases into a new analysis database "
                                        "(sources read-only and unchanged)")
    cb.add_argument("out", help="the new database (refused if it exists)")
    cb.add_argument("--take", nargs=2, action="append", required=True, metavar=("DB", "RUN"),
                    help="a source database and the run id to copy from it; repeat for every run")
    cb.set_defaults(fn=cmd_combine)

    df = sub.add_parser("diff", help="wave comparison: fixed / new / persisting + accessible change report")
    df.add_argument("db"); df.add_argument("--before", help="earlier run id"); df.add_argument("--after", help="later run id")
    df.add_argument("--out", default="out/diff"); df.add_argument("--title", help="report title")
    df.add_argument("--allow-mixed-rules", action="store_true",
                    help="compare runs made with different rules versions (refused by default: R1)")
    df.add_argument("--named", action="store_true",
                    help="real site names and page addresses in the report and summary (private use only; default: "
                         "keyed pseudonyms, as analyse)")
    df.set_defaults(fn=cmd_diff)

    an = sub.add_parser("analyse", help="RQ1-RQ5 analysis (B6): CSV tables, SVG figures, analysis.html")
    an.add_argument("db"); an.add_argument("--out", default="out/analysis")
    an.add_argument("--run", help="the AccessAudit-IN run (default: latest)")
    an.add_argument("--baseline", help="plain-axe run of the same pages (default: latest, if any)")
    an.add_argument("--no-baseline", action="store_true", help="leave the baseline comparison (T6) out")
    an.add_argument("--baseline-pages", choices=("refuse", "matching", "all"), default="refuse",
                    help="pages where the shared axe rules differ between the two runs (e.g. the content changed): "
                         "refuse (default) stops; matching compares the other pages only (primary); all keeps them "
                         "(sensitivity)")
    an.add_argument("--wave2", help="second wave of the same sites (only when given)")
    an.add_argument("--allow-mixed-rules", action="store_true",
                    help="compare waves made with different rules versions (refused by default: R1)")
    an.add_argument("--named", "--site-ids", dest="site_ids", action="store_true",
                    help="show stored site ids instead of keyed pseudonyms (private use only); --site-ids is the "
                         "earlier name of this flag")
    an.set_defaults(fn=cmd_analyse)

    pf = sub.add_parser("print-figures", help="vector PDFs (A4 and paper column) of an analysis's figures")
    pf.add_argument("analysis", help="the --out folder of accessaudit analyse")
    pf.set_defaults(fn=cmd_print_figures)

    co = sub.add_parser("check-output", help="accessibility self-check of a generated report.html or analysis.html")
    co.add_argument("html", nargs="+", help="local HTML files generated by AccessAudit-IN (opened as file://, no network)")
    co.set_defaults(fn=cmd_check_output)

    fp = sub.add_parser("find-pages", help="suggest signup/login/contact/document pages from confirmed home pages")
    fp.add_argument("websites", nargs="?", default="data/targets/websites_todo.csv",
                    help="CSV with id, official_website, confirmed (only rows with confirmed = yes are visited)")
    fp.add_argument("--out", default="data/targets/pages_suggested.csv")
    fp.add_argument("--delay", type=float, default=config.MIN_DELAY_SECONDS)
    fp.add_argument("--headed", action="store_true", help="visible browser (some sites block headless)")
    fp.add_argument("--force", action="store_true", help="replace an existing suggestions file")
    fp.add_argument("--retry-failed", action="store_true",
                    help="visit again only the sites whose status in --out was not ok; all other rows stay unchanged")
    fp.add_argument("--ids", help="with --retry-failed: comma-separated ids of the failed sites to retry (default: all)")
    fp.set_defaults(fn=cmd_find_pages)

    sv = sub.add_parser("serve", help="local read-only dashboard for a results.db")
    sv.add_argument("db", nargs="?", default="out/demo/results.db")
    sv.add_argument("--port", type=int, default=config.DASHBOARD_PORT)
    sv.set_defaults(fn=cmd_serve)

    a = p.parse_args(argv)
    if getattr(a, "delay", config.MIN_DELAY_SECONDS) < 2.0:
        print("Refusing delay < 2 s between requests to a real site (politeness rule).", file=sys.stderr)
        return 2
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
