"""No step can hang a run: each site runs in its own child process (accessaudit/isolate.py), stopped after its limit,
and page scripts have a time limit (accessaudit/pagejs.py). Made-up pages on 127.0.0.1 only."""
import sqlite3
import threading
import time
from functools import partial
from pathlib import Path
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import multiprocessing

import pytest
import yaml

import isolate_workers
from accessaudit import auditor, cli, config, crawler, isolate, pagejs, store
from accessaudit.analysis import site_outcome
from accessaudit.bench import demo_target

PAGE = "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{t}</title></head><body><main><h1>{t}</h1>" \
       "{extra}</main></body></html>"
# Spins for ever once loaded: every later script in the page waits, and no timer inside the page can fire.
SPIN = "<script>addEventListener('load', () => setTimeout(() => { for (;;) {} }, 50));</script>"
# Replaces a built-in the way some sites' scripts do; page scripts that use a Map then fail with a TypeError.
BREAKS = "<script>Map.prototype.set = undefined;</script>"
SLACK_S = 6       # starting a process and a browser, and the checks below; far below any hang


class _Quiet(SimpleHTTPRequestHandler):
    seen: list

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        super().do_GET()


@pytest.fixture()
def site(tmp_path):
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "a.html").write_text(PAGE.format(t="A", extra=""), encoding="utf-8")
    (folder / "b.html").write_text(PAGE.format(t="B", extra="<p><a href='doc.pdf'>Annual report (PDF)</a></p>"),
                                   encoding="utf-8")
    (folder / "spin.html").write_text(PAGE.format(t="Spin", extra=SPIN), encoding="utf-8")
    (folder / "breaks.html").write_text(PAGE.format(t="Breaks", extra=BREAKS), encoding="utf-8")
    (folder / "doc.pdf").write_bytes(b"%PDF-1.4\n% made-up bytes; the parser is replaced in the test\n")
    seen: list = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(type("H", (_Quiet,), {"seen": seen}), directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    crawler.clear_cache()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/", seen
    httpd.shutdown()
    httpd.server_close()


def _cut_off(target, limit_s, **kw):
    """run_site with a short limit; returns (result, seconds taken, ledger events seen here, child pid)."""
    events, pids = [], []
    t0 = time.monotonic()
    r = isolate.run_site(target, {"delay": 0, **kw.pop("audit_kwargs", {})}, limit_s=limit_s,
                         on_ledger=lambda *e: events.append(e), on_start=pids.append, **kw)
    return r, time.monotonic() - t0, events, pids[0]


def _gone(pid):
    """The child and everything in its process group stopped (shown separately, so a failure says which)."""
    left = {"group still running": isolate.group_alive(pid),
            "unjoined children": [c.pid for c in multiprocessing.active_children()]}
    assert not left["group still running"] and not left["unjoined children"], left
    return True


def test_stop_waits_for_the_whole_group_not_only_the_child(monkeypatch):
    """The child exits at once but another process of its group takes a moment (Playwright's driver shutting down):
    _stop must not return while that process still runs."""
    class Child:
        pid = 4242
        def is_alive(self):
            return False
        def join(self, t=None):
            time.sleep(min(t or 0, 0.01))
    left = {"checks": 3}
    def group_alive(pgid, proc=None):
        left["checks"] -= 1
        return left["checks"] > 0          # still running for the first two checks
    monkeypatch.setattr(isolate.os, "killpg", lambda pgid, sig: None)
    monkeypatch.setattr(isolate, "group_alive", group_alive)
    isolate._stop(Child())
    assert left["checks"] == 0             # it kept checking until the group was gone


def test_group_check_reads_linux_proc_and_skips_zombies(tmp_path):
    def stat(pid, name, state, pgrp):
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / "stat").write_text(f"{pid} ({name}) {state} 1 {pgrp} {pgrp} 0 -1 4194560 0\n")
    stat(10, "node driver", "Z", 77)          # stopped, not yet collected: a name with a space and ')' is read right
    stat(11, "x) S 1 77", "S", 5)             # a name that looks like fields does not fool the parser
    (tmp_path / "self").mkdir()
    assert not isolate.group_alive(77, proc=tmp_path)
    stat(12, "chrome", "S", 77)
    assert isolate.group_alive(77, proc=tmp_path)
    assert not isolate.group_alive(5, proc=tmp_path / "10")   # a folder without process entries: nothing running


def test_group_check_ignores_zombies_and_sees_running_processes(tmp_path):
    import subprocess
    import sys
    live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        assert isolate.group_alive(live.pid)
    finally:
        live.kill()
    if Path("/proc").is_dir():          # Linux: the killed process is a zombie until collected, and is not counted
        time.sleep(0.5)                 # killed, not yet collected (no wait() so far)
        assert not isolate.group_alive(live.pid)
    live.wait()
    assert not isolate.group_alive(live.pid)


# ---------------------------------------------------------------- a step that never returns is cut off on time
def test_a_page_script_that_spins_for_ever_is_cut_off_on_time(site):
    base, _ = site
    r, took, events, pid = _cut_off({"id": "spin", "pages": [{"url": base + "spin.html", "role": "home"}]}, 12)
    assert 12 <= took <= 12 + 2 * config.KILL_GRACE_S + SLACK_S
    assert [p.status for p in r.pages] == ["error"]
    assert r.pages[0].error == "hung: page 0 (home), no step finished; stopped after 12 s"
    assert events == [(0, "page", base + "spin.html", "error")]        # the hung step gets its ledger row
    assert site_outcome(r) == "error" and r.finished_at and r.started_at
    assert _gone(pid)                                                   # the child and its group were stopped


def test_a_promise_that_never_settles_is_cut_off_after_the_last_finished_step(site):
    base, _ = site
    target = {"id": "wait", "pages": [base + "a.html", base + "b.html"],
              "journeys": [{"url": base + "a.html", "goal": "Login", "match": ["login"]}]}
    r, took, events, pid = _cut_off(target, 12, audit=isolate_workers.promise_never_settles)
    assert took <= 12 + 2 * config.KILL_GRACE_S + SLACK_S
    assert [p.error for p in r.pages] == ["not kept: the site was stopped after a later step hung",
                                         "hung: page 1, after page 0 (ok); stopped after 12 s"]
    assert [(j.status, j.reason) for j in r.journeys] == [("error", "not requested: the site was stopped after a "
                                                                    "step hung")]
    assert events == [(0, "page", base + "a.html", "ok"), (1, "page", base + "b.html", "error")]
    assert _gone(pid)


def test_a_pdf_parse_that_never_returns_is_cut_off_on_time(site):
    base, seen = site
    target = {"id": "pdf", "pages": [{"url": base + "a.html", "role": "home"}, {"url": base + "b.html", "role": "document"}]}
    r, took, events, pid = _cut_off(target, 20, audit=isolate_workers.pdf_parse_never_returns,
                                    audit_kwargs={"verify_fixes": False})
    assert "/doc.pdf" in seen                                           # the PDF was fetched, then parsing hung
    assert took <= 20 + 2 * config.KILL_GRACE_S + SLACK_S
    assert r.pages[1].error == "hung: page 1 (document), after page 0 (ok); stopped after 20 s"
    assert [e[3] for e in events] == ["ok", "error"]
    assert _gone(pid)


def test_page_scripts_have_a_time_limit(browser):
    page = browser.new_page()
    try:
        page.set_content("<p>x</p>")
        t0 = time.monotonic()
        with pytest.raises(pagejs.EvaluateTimeout):
            pagejs.evaluate(page, "() => new Promise(() => {})", timeout_ms=300)
        assert time.monotonic() - t0 < 5
        # everything else is exactly page.evaluate: arguments, async results, errors from the script
        assert pagejs.evaluate(page, "({a, b}) => a + b", {"a": 2, "b": 3}) == 5
        assert pagejs.evaluate(page, "async (n) => { await new Promise(r => setTimeout(r, 10)); return [n, null]; }",
                               7) == [7, None]
        assert pagejs.evaluate(page, "() => document.querySelector('p').textContent") == "x"
        with pytest.raises(Exception, match="boom") as e:
            pagejs.evaluate(page, "() => { throw new Error('boom'); }")
        assert not isinstance(e.value, pagejs.EvaluateTimeout)
        assert pagejs.evaluate(page, "() => '100%' + ' @SCRIPT@'") == "100% @SCRIPT@"   # no template surprises
    finally:
        page.close()


# ---------------------------------------------------------------- normal sites are unchanged
def test_a_normal_site_gives_the_same_result_in_a_child_process(server, browser):
    target = demo_target(server.base)
    keep = ("index.html", "captcha.html", "multilang.html", "private/secret.html")
    target["pages"] = [p for p in target["pages"] if (p if isinstance(p, str) else p["url"]).endswith(keep)]
    target["journeys"] = [j for j in target["journeys"] if j["url"].endswith(("index.html", "trap.html"))]

    def view(s):
        return ([(p.url, p.status, p.score, sorted((f.rule_id, f.outcome, f.selector, bool(f.fix and f.fix.get("verified")))
                                                  for f in p.findings)) for p in s.pages],
                [(j.url, j.status, sorted(f.rule_id for f in j.findings)) for j in s.journeys])
    crawler.clear_cache()
    here = auditor.audit_site(browser, target, delay=0)
    events = []
    there = isolate.run_site(target, {"delay": 0}, on_ledger=lambda *e: events.append(e))
    assert view(there) == view(here)
    assert there.summary == here.summary and there.site_id == here.site_id
    assert len(events) == len(target["pages"]) + len(target["journeys"])


def test_a_failing_child_is_recorded_as_ended_and_the_run_goes_on(site):
    """Step 4 (2026-11-17): a site whose process fails is saved with its pages as errors, not the end of the run."""
    base, _ = site
    events = []
    r = isolate.run_site({"id": "x", "pages": [base + "a.html", base + "b.html"]}, {"delay": 0},
                         audit=isolate_workers.fails, on_ledger=lambda *e: events.append(e))
    assert [p.error for p in r.pages] == [
        "audit process ended: error: ValueError: broken on purpose; on page 0, no step finished",
        "not requested: the audit process ended on an earlier step"]
    assert events == [(0, "page", base + "a.html", "error")]
    assert not multiprocessing.active_children()


def test_a_child_that_dies_mid_site_is_recorded_and_its_finished_steps_named(site):
    base, _ = site
    r = isolate.run_site({"id": "x", "pages": [base + "a.html", base + "b.html", base + "spin.html"]}, {"delay": 0},
                         audit=isolate_workers.dies_after_first_page)
    assert [p.status for p in r.pages] == ["error"] * 3
    assert r.pages[0].error == "not kept: the audit process ended after a later step"
    assert r.pages[1].error.startswith("audit process ended: no result")
    assert r.pages[1].error.endswith("; on page 1, after page 0 (ok)")
    assert r.pages[2].error == "not requested: the audit process ended on an earlier step"
    assert r.summary["pages_audited"] == 0
    assert not multiprocessing.active_children()


def test_batch_and_baseline_go_on_after_a_site_process_fails(site, tmp_path, monkeypatch):
    """The re-run's baseline stopped at one site whose process ended; now that site is saved and the next one runs."""
    import importlib.util
    base, _ = site
    monkeypatch.setattr(config, "ISOLATE_SITES", True)
    real = isolate.run_site
    monkeypatch.setattr(isolate, "run_site", lambda t, kw, **o: real(t, kw, audit=isolate_workers.fails_on_one_site, **o))
    targets = [{"id": "bad", "name": "Bad", "sector": "commercial", "pages": [base + "a.html"]},
               {"id": "good", "name": "Good", "sector": "commercial", "pages": [base + "b.html"]}]
    assert _batch(tmp_path, targets) == 0
    con = sqlite3.connect(tmp_path / "out" / "results.db")
    assert [r for r in con.execute("SELECT site_id, status, substr(error, 1, 21) FROM pages ORDER BY rowid")] == [
        ("bad", "error", "audit process ended: "), ("good", "ok", "")]
    con.close()
    spec = importlib.util.spec_from_file_location("baseline_axe", Path(__file__).resolve().parents[1] / "scripts" /
                                                  "baseline_axe.py")
    baseline_axe = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline_axe)
    db = tmp_path / "base.db"
    baseline_axe.run_baseline(None, targets, db, delay=0, isolated=True, version="test")
    con = sqlite3.connect(db)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites ORDER BY rowid")] == ["bad", "good"]
    assert con.execute("SELECT status FROM pages WHERE site_id = 'good'").fetchone()[0] == "ok"
    con.close()


def test_a_page_that_breaks_built_ins_is_a_page_error_not_a_crash(site, browser):
    """As on a real login page: the site replaces Map.prototype.set, axe-core's page script then fails with
    "TypeError: ... is not a function", and the page is recorded as an error while the other page is audited."""
    from urllib.parse import urlparse
    base, _ = site
    r = auditor.audit_site(browser, {"id": "x", "pages": [base + "breaks.html", base + "a.html"]}, delay=0,
                           check_pdfs=False, verify_fixes=False)
    assert urlparse(r.pages[0].url).path == "/breaks.html"
    assert r.pages[0].status == "error" and "is not a function" in r.pages[0].error
    assert r.pages[1].status == "ok"


def test_stopping_the_parent_stops_the_child(site):
    base, _ = site
    pids = []

    def interrupt(*event):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        isolate.run_site({"id": "x", "pages": [base + "a.html", base + "b.html"]}, {"delay": 0},
                         on_ledger=interrupt, on_start=pids.append)
    assert _gone(pids[0])


# ---------------------------------------------------------------- batch: hung site saved once, resume still works
def _batch(tmp_path, targets, *extra):
    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({"title": "T", "targets": targets}), encoding="utf-8")
    return cli.main(["batch", str(f), "--out", str(tmp_path / "out"), "--delay", "2", "--no-pdfs", *extra])


def test_batch_records_a_hung_site_as_error_and_resume_does_not_visit_it_again(site, tmp_path, monkeypatch):
    base, seen = site
    monkeypatch.setattr(config, "ISOLATE_SITES", True)
    monkeypatch.setattr(config, "SITE_TIME_LIMIT_S", 8)      # read by the parent only: the child keeps 15 min
    monkeypatch.setattr(config, "SITE_HANG_MARGIN_S", 4)
    targets = [{"id": "s0", "name": "Hangs", "sector": "commercial",
                "pages": [{"url": base + "spin.html", "role": "home"}, {"url": base + "a.html", "role": "contact"}]},
               {"id": "s1", "name": "Fine", "sector": "commercial", "pages": [base + "a.html", base + "b.html"]}]
    assert _batch(tmp_path, targets) == 0
    con = sqlite3.connect(tmp_path / "out" / "results.db")
    assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    assert [r for r in con.execute("SELECT site_id, status, error FROM pages ORDER BY rowid")] == [
        ("s0", "error", "hung: page 0 (home), no step finished; stopped after 12 s"),
        ("s0", "error", "not requested: the site was stopped after a step hung"),
        ("s1", "ok", ""), ("s1", "ok", "")]
    assert [r for r in con.execute("SELECT site_id, item, kind, url, status FROM ledger ORDER BY rowid")] == [
        ("s0", 0, "page", base + "spin.html", "error"),
        ("s0", -1, "site:requests", "upper bound: the process gave no count", "40"),   # the site cap, as a bound
        ("s1", 0, "page", base + "a.html", "ok"), ("s1", 1, "page", base + "b.html", "ok"),
        ("s1", -1, "site:requests", "", "3")]                                          # robots.txt and two pages
    assert site_outcome(store.load_site(con, store.latest_run(con), "s0")) == "error"    # T8: failed_error
    con.close()
    seen.clear()
    assert _batch(tmp_path, targets, "--resume") == 0 and seen == []          # both saved: nothing requested again
    con = sqlite3.connect(tmp_path / "out" / "results.db")
    assert con.execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM ledger").fetchone()[0] == 5
    con.close()


# ---------------------------------------------------------------- the hung record (pure)
def test_hung_record_names_the_step_after_the_last_finished_one():
    t = {"id": "x", "sector": "government", "subgroup": "portal", "retried": True,
         "pages": [{"url": "https://x.test/", "role": "home"}, "https://x.test/b"],
         "journeys": [{"url": "https://x.test/", "goal": "Login"}, {"url": "https://x.test/", "goal": "Contact"}]}
    r = isolate.hung_site(t, [], "start", 1020)
    assert r.pages[0].error == "hung: page 0 (home), no step finished; stopped after 17 min"
    assert {p.status for p in r.pages} | {j.status for j in r.journeys} == {"error"}
    assert (r.subgroup, r.retried, r.sector) == ("portal", True, "government")
    r = isolate.hung_site(t, [(0, "page", "u", "ok"), (1, "page", "u", "error"), (0, "journey", "u", "completed")],
                          "s", 1020)
    assert [p.error.split(":")[0] for p in r.pages] == ["not kept", "not kept"]
    assert [j.reason for j in r.journeys] == ["not kept: the site was stopped after a later step hung",
                                             "hung: journey 1 (Contact), after journey 0 (completed); "
                                             "stopped after 17 min"]
    assert isolate.hung_step(r) == (1, "journey", "https://x.test/")
    assert isolate.hung_site(t, [], "s", 60, checks="axe-plain").journeys == []        # the baseline has no journeys


# ---------------------------------------------------------------- baseline: run ledger and --resume (2026-11-17)
def _baseline_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("baseline_axe", Path(__file__).resolve().parents[1] / "scripts" /
                                                  "baseline_axe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_baseline_writes_a_ledger_and_resume_continues_the_same_run(site, browser, tmp_path):
    base, seen = site
    baseline_axe = _baseline_module()
    targets = [{"id": "s1", "name": "One", "sector": "commercial", "pages": [base + "a.html"]},
               {"id": "s2", "name": "Two", "sector": "commercial", "pages": [base + "b.html"]}]
    db = tmp_path / "r.db"
    run = baseline_axe.run_baseline(browser, targets[:1], db, delay=0, targets_sha256="abc")   # stopped after s1
    seen.clear()
    assert baseline_axe.run_baseline(browser, targets, db, delay=0, resume=run) == run
    assert "/a.html" not in seen and "/b.html" in seen                     # s1 was not visited again
    con = sqlite3.connect(db)
    assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    assert [r[0] for r in con.execute("SELECT site_id FROM sites ORDER BY rowid")] == ["s1", "s2"]
    assert [r for r in con.execute("SELECT site_id, item, kind, status FROM ledger ORDER BY rowid")] == [
        ("s1", 0, "page", "ok"), ("s1", -1, "site:requests", "2"),        # robots.txt and the page
        ("s2", 0, "page", "ok"), ("s2", -1, "site:requests", "1")]        # robots.txt already read: the page only
    assert store.run_env(con, run)["targets_sha256"] == "abc"
    con.close()


def test_latest_run_never_picks_a_run_marked_aborted(tmp_path):
    from accessaudit import compare
    con = store.connect(tmp_path / "r.db")
    good = store.new_run(con, tool="axe-plain")
    bad = store.new_run(con, tool="axe-plain", notes="ABORTED DUPLICATE: stopped by hand. Never use it.")
    con.execute("UPDATE runs SET started_at = '2999-01-01' WHERE run_id = ?", (bad,))
    con.commit()
    assert store.latest_run(con, "axe-plain") == good == compare.latest_run(con, "axe-plain")
    assert store.latest_run(con, None) == good
    assert cli._latest_run(con) == good
    con.close()
