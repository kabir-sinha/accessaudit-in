"""Run one site's audit in its own child process, so no step can hang the run.

The page and site time limits (config.PAGE_TIME_LIMIT_S, SITE_TIME_LIMIT_S) are checked between steps, so a step
that never returns (a page script that spins, a PDF parser that loops) is not stopped by them. Here the parent starts
a child process for the site and waits at most the site limit plus config.SITE_HANG_MARGIN_S. A child still running
then is stopped together with its browser, and the site is recorded as an error: "hung: <last step>".

Only the parent writes to the database. The child has no connection: it sends each ledger event ("ledger", item,
kind, url, status) and finally ("done", SiteResult) through a pipe. So a stopped child can never leave a half-written
site; the parent saves either the child's result or the hung record, in one transaction as before."""
from __future__ import annotations

import datetime as dt
import multiprocessing
import os
import signal
import time
from pathlib import Path

from . import config, scoring
from .auditor import page_entries
from .models import JourneyResult, PageResult, SiteResult


class SiteProcessError(RuntimeError):
    """The child process failed (an exception, or it ended without a result): the run stops, as an exception in
    audit_site always did, and `batch --resume` continues from this site."""


def _child(conn, target: dict, audit_kwargs: dict, headless: bool, audit=None) -> None:
    """Child process: its own process group (so the parent can stop it with its browser), its own browser, one site."""
    os.setsid()
    from . import auditor
    audit = audit or auditor.audit_site
    try:
        with auditor.open_browser(headless=headless) as browser:
            site = audit(browser, target, progress=lambda *event: conn.send(("ledger", *event)), **audit_kwargs)
        conn.send(("done", site))
    except BaseException as e:      # reported to the parent, which records the site as ended and goes on
        conn.send(("failed", f"{type(e).__name__}: {(str(e).strip().splitlines() or [''])[0]}"[:config.ERROR_MAX_CHARS]))
    finally:
        conn.close()


def _version_child(conn, headless: bool) -> None:
    from . import auditor
    try:
        with auditor.open_browser(headless=headless) as browser:
            conn.send(("done", browser.version))
    except BaseException as e:
        conn.send(("failed", f"{type(e).__name__}: {e}"[:config.ERROR_MAX_CHARS]))
    finally:
        conn.close()


def browser_version(headless: bool = True) -> str:
    """The browser version for the run record, read in a short child process: the parent never starts Playwright
    itself (one Playwright per process; the parent only waits for and stops site processes)."""
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_version_child, args=(child, headless), daemon=True)
    proc.start()
    child.close()
    try:
        if not parent.poll(config.NAV_TIMEOUT_MS / 1000):
            raise SiteProcessError("the browser did not start")
        kind, value = parent.recv()
        if kind != "done":
            raise SiteProcessError(f"the browser did not start: {value}")
        return value
    finally:
        proc.join(config.KILL_GRACE_S)
        if proc.is_alive():
            proc.kill()
        parent.close()


def _stop(proc) -> None:
    """Stop the child and everything it started (Playwright's driver and, through it, the browser): first politely,
    then outright after config.KILL_GRACE_S."""
    if proc.pid is None:
        return
    for sig, wait in ((signal.SIGTERM, config.KILL_GRACE_S), (signal.SIGKILL, config.KILL_GRACE_S)):
        try:
            os.killpg(proc.pid, sig)    # the child's own group (os.setsid in _child)
        except (ProcessLookupError, PermissionError):
            if proc.is_alive():         # killed before it made its own group: the process alone
                proc.kill() if sig == signal.SIGKILL else proc.terminate()
        end = time.monotonic() + wait   # wait for the whole group, not only the child: join() returns as soon as the
        while time.monotonic() < end:   # child is gone, while Playwright's driver in its group may still be exiting
            proc.join(0.05)
            if not proc.is_alive() and not group_alive(proc.pid):
                return


def group_alive(pgid: int, proc: Path = Path("/proc")) -> bool:
    """True while a running process of the group exists. On Linux a stopped process stays listed as a zombie until its
    new parent collects it, and signal 0 still finds it, so /proc is read and zombies are not counted; elsewhere
    (macOS) signal 0 only checks. proc: the /proc folder (a made-up one in tests)."""
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                state, _ppid, pgrp = (entry / "stat").read_text().rsplit(")", 1)[1].split()[:3]
            except (OSError, ValueError):
                continue                                # the process ended while it was being checked
            if int(pgrp) == pgid and state not in ("Z", "X"):
                return True
        return False
    try:
        os.killpg(pgid, 0)
        return True
    except (ProcessLookupError, PermissionError):
        return False


def hung_site(target: dict, events: list[tuple], started_at: str, limit_s: float, checks: str = "full") -> SiteResult:
    """Pure: the record of a site whose child was stopped. Every page and journey is an error; the item after the last
    finished step carries "hung: ...", items finished before it "not kept: ..." (their results lived in the stopped
    process) and later items "not requested: ...". events = the ledger events received, (item, kind, url, status)."""
    minutes = f"{limit_s / 60:.0f} min" if limit_s >= 60 else f"{limit_s:.0f} s"
    return _cut_short(target, events, started_at, checks,
                      lambda step, after: f"hung: {step}, {after}; stopped after {minutes}",
                      "the site was stopped after a later step hung", "the site was stopped after a step hung")


def ended_site(target: dict, events: list[tuple], started_at: str, why: str, checks: str = "full") -> SiteResult:
    """Pure: the record of a site whose child process ended without a result (it crashed, or its browser connection
    broke): the same shape as hung_site, with "audit process ended: <why>" on the step it was on, so the run goes
    on with the next site instead of stopping."""
    return _cut_short(target, events, started_at, checks,
                      lambda step, after: f"audit process ended: {why}; on {step}, {after}",
                      "the audit process ended after a later step", "the audit process ended on an earlier step")


def _cut_short(target: dict, events: list[tuple], started_at: str, checks: str, first, kept: str,
               later: str) -> SiteResult:
    """Every page and journey of a site cut short is an error: "not kept: <kept>" for steps finished before it (their
    results lived in the child), first(step, after) for the step it was on, "not requested: <later>" after it."""
    steps = [("page", i, url, role) for i, (url, role) in enumerate(page_entries(target)[: config.MAX_PAGES_PER_SITE])]
    if checks == "full":
        steps += [("journey", k, j["url"], j.get("goal", "")) for k, j in enumerate(target.get("journeys", []))]
    last = events[-1] if events else None
    done_at = next((n for n, (kind, i, _u, _l) in enumerate(steps) if last and (kind, i) == (last[1], last[0])), -1)
    after = f"after {last[1]} {last[0]} ({last[3]})" if last else "no step finished"

    def label(kind, i, what):
        return f"{kind} {i}" + (f" ({what})" if what else "")
    reasons = []
    for n, (kind, i, _url, what) in enumerate(steps):
        if n <= done_at:
            reasons.append(f"not kept: {kept}")
        elif n == done_at + 1:
            reasons.append(first(label(kind, i, what), after))
        else:
            reasons.append(f"not requested: {later}")
    pages = [PageResult(url=url, final_url="", title="", status="error", error=r, role=what)
             for (kind, _i, url, what), r in zip(steps, reasons) if kind == "page"]
    journeys = [JourneyResult(goal=what, url=url, status="error", reason=r, tabs_used=0)
                for (kind, _i, url, what), r in zip(steps, reasons) if kind == "journey"]
    site = SiteResult(site_id=target["id"], name=target.get("name", target["id"]), sector=target.get("sector", "unspecified"),
                      started_at=started_at, pages=pages, journeys=journeys,
                      subgroup=str(target.get("subgroup", "") or ""), replaces=str(target.get("replaces", "") or ""),
                      retried=target.get("retried") is True)
    site.summary = scoring.site_summary(pages, journeys)
    site.finished_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    return site


def hung_step(site: SiteResult, prefix: str = "hung: ") -> tuple[int, str, str] | None:
    """(item, kind, url) of the step a hung (or ended, prefix "audit process ended: ") record names, for its ledger
    row; None if no step carries the prefix."""
    for kind, items in (("page", site.pages), ("journey", site.journeys)):
        for i, x in enumerate(items):
            if (x.error if kind == "page" else x.reason).startswith(prefix):
                return i, kind, x.url
    return None


def run_site(target: dict, audit_kwargs: dict, *, on_ledger=None, headless: bool = True,
             limit_s: float | None = None, audit=None, on_start=None) -> SiteResult:
    """Audit one site in a child process and return its SiteResult (or the hung or ended record). on_ledger(item, kind, url,
    status) is called in this process for every ledger event, as audit_site's progress callback was. audit_kwargs are
    audit_site's keyword arguments (not browser, target or progress). For tests: audit replaces audit_site (a
    module-level function the child can import), on_start(pid) receives the child's process id."""
    limit_s = config.SITE_TIME_LIMIT_S + config.SITE_HANG_MARGIN_S if limit_s is None else limit_s
    started_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    ctx = multiprocessing.get_context("spawn")      # a clean interpreter on every platform (macOS default)
    parent, child = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(child, target, audit_kwargs, headless, audit), daemon=True)
    events: list[tuple] = []
    deadline = time.monotonic() + limit_s

    def ended(why: str) -> SiteResult:
        """The child ended without a result: record the site (pages and journeys as errors) and let the run go on."""
        site = ended_site(target, events, started_at, why, audit_kwargs.get("checks", "full"))
        step = hung_step(site, "audit process ended: ")
        if step and on_ledger:
            on_ledger(step[0], step[1], step[2], "error")
        return site
    proc.start()
    child.close()                                   # the parent keeps only its reading end
    try:
        if on_start:
            on_start(proc.pid)
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                _stop(proc)
                site = hung_site(target, events, started_at, limit_s, audit_kwargs.get("checks", "full"))
                step = hung_step(site)
                if step and on_ledger:
                    on_ledger(step[0], step[1], step[2], "error")
                return site
            if not parent.poll(min(left, 1.0)):
                if not proc.is_alive() and not parent.poll():
                    return ended(f"no result (exit code {proc.exitcode})")
                continue
            try:
                msg = parent.recv()
            except EOFError:
                return ended("no result (its connection closed)")
            if msg[0] == "ledger":
                events.append(msg[1:])
                if on_ledger:
                    on_ledger(*msg[1:])
            elif msg[0] == "done":
                proc.join(config.KILL_GRACE_S)
                return msg[1]
            else:
                return ended(f"error: {str(msg[1])[:200]}")
    finally:
        _stop(proc)                                 # also on Ctrl+C: the child is in its own group, so the parent must stop it
        parent.close()
