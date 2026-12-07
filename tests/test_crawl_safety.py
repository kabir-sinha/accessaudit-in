"""Crawl safety (X09): request caps per site and per run, and the stop switch (a STOP file or Ctrl-C) that ends a run
between pages so that --resume can continue it. Made-up pages on 127.0.0.1 and the bundled demo site only."""
import datetime as real_dt
import hashlib
import importlib.util
import signal
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import types
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import pytest
import yaml

from accessaudit import auditor, cli, config, crawler, demo_server, report, store

ROOT = Path(__file__).resolve().parents[1]
PAGE = "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{t}</title></head><body><main><h1>{t}</h1>" \
       "{extra}<p><a href='a.html'>Home</a></p></main></body></html>"


class _Seen(SimpleHTTPRequestHandler):
    seen: list

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        super().do_GET()

    def do_HEAD(self):
        self.seen.append("HEAD " + self.path)
        super().do_HEAD()


@pytest.fixture()
def site(tmp_path):
    folder = tmp_path / "site"
    folder.mkdir()
    for name in ("a", "c", "d", "e", "f"):
        (folder / f"{name}.html").write_text(PAGE.format(t=name.upper(), extra=""), encoding="utf-8")
    (folder / "b.html").write_text(PAGE.format(t="B", extra="<p><a href='doc.pdf'>Annual report (PDF)</a></p>"),
                                   encoding="utf-8")
    (folder / "doc.pdf").write_bytes(b"%PDF-1.4\n% made-up bytes\n")
    seen: list = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(type("H", (_Seen,), {"seen": seen}), directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    crawler.clear_cache()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/", seen
    httpd.shutdown()
    crawler.clear_cache()


@pytest.fixture()
def shared(browser, monkeypatch):
    """batch, demo and bench open a browser; in this process they get the session's (one sync browser per thread)."""
    @contextmanager
    def same(headless=True):
        yield browser
    monkeypatch.setattr(auditor, "open_browser", same)


def _targets(base: str) -> list[dict]:
    return [{"id": f"s{i}", "name": f"Site {i}", "sector": "commercial",
             "pages": [{"url": base + p, "role": r} for p, r in pages]}
            for i, pages in enumerate([[("a.html", "home"), ("c.html", "contact")],
                                       [("d.html", "home"), ("e.html", "contact")],
                                       [("f.html", "home"), ("a.html", "contact")]])]


def _batch(tmp_path, targets, *extra, out="out"):
    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({"title": "T", "targets": targets}), encoding="utf-8")
    return cli.main(["batch", str(f), "--out", str(tmp_path / out), "--delay", "2", "--no-pdfs", *extra])


def _db(tmp_path, out="out"):
    return sqlite3.connect(tmp_path / out / "results.db")


def _pages(con) -> list[tuple]:
    return [r for r in con.execute("SELECT site_id, url, status, score, n_rules_failed FROM pages "
                                   "ORDER BY site_id, url")]


# ---------------------------------------------------------------- the budget


def test_the_budget_counts_exactly_and_refuses_the_request_past_its_cap():
    b = crawler.RequestBudget(3)
    for _ in range(3):
        b.take()
    assert (b.used, b.left()) == (3, 0)
    with pytest.raises(crawler.CapReached) as e:
        b.take()
    assert (e.value.scope, str(e.value), b.used) == ("site", "the site's request cap (3) was reached", 3)
    run = crawler.RequestBudget(10, run_left=2)          # what is left of the run is smaller than the site cap
    run.take(), run.take()
    with pytest.raises(crawler.CapReached) as e:
        run.take()
    assert (e.value.scope, str(e.value)) == ("run", "the run's request cap was reached")
    assert crawler.RequestBudget(None, None).left() == float("inf")
    assert crawler.requests_left() == float("inf")        # no budget in use: nothing is counted


def test_every_request_counts_once_and_robots_txt_once_per_host(site):
    base, seen = site
    budget = crawler.RequestBudget(4)
    before = crawler.use_budget(budget)
    try:
        throttle = crawler.Throttle(0, robots=False)
        throttle.wait(base + "a.html")
        throttle.wait(base + "c.html")
        assert budget.used == 2
        assert crawler.robots_check(base + "a.html").allowed and crawler.robots_check(base + "c.html").allowed
        assert budget.used == 3 and seen.count("/robots.txt") == 1          # read once, then cached
        crawler.clear_cache()
        budget.used = 4                                                      # the cap is reached
        with pytest.raises(crawler.CapReached):
            crawler.robots_check(base + "a.html")
        assert seen.count("/robots.txt") == 1 and not crawler._ROBOTS_CACHE   # not fetched, nothing cached
        with pytest.raises(crawler.CapReached):
            throttle.wait(base + "a.html")
    finally:
        crawler.use_budget(before)


# ---------------------------------------------------------------- one site with a small cap


def _one_site(base):
    return {"id": "t", "name": "T", "sector": "commercial",
            "pages": [{"url": base + "a.html", "role": "home"}, {"url": base + "b.html", "role": "document"},
                      {"url": base + "c.html", "role": "contact"}],
            "journeys": [{"url": base + "a.html", "goal": "Contact", "match": ["contact"]}]}


def test_a_small_site_cap_records_what_was_not_requested_and_makes_no_further_request(site, browser):
    base, seen = site
    s = auditor.audit_site(browser, _one_site(base), delay=0, verify_fixes=False, request_cap=3)
    assert s.requests_used == 3 and s.stopped == ""                        # a site cap never stops the run
    assert [p.status for p in s.pages] == ["ok", "ok", "error"]
    assert s.pages[2].error == "not requested: the site's request cap (3) was reached"
    assert [d["error"] for d in s.pages[1].documents] == ["skipped: request cap"]
    assert [(j.status, j.reason) for j in s.journeys] == [("error", "not requested: the site's request cap (3) "
                                                                    "was reached")]
    assert seen == ["/robots.txt", "/a.html", "/b.html"]                  # nothing past the cap


def test_the_pdf_download_is_skipped_when_only_its_head_request_fits(site, browser):
    base, seen = site
    s = auditor.audit_site(browser, _one_site(base), delay=0, verify_fixes=False, request_cap=4)
    assert s.requests_used == 4
    assert [d["error"] for d in s.pages[1].documents] == ["skipped: request cap"]
    assert seen == ["/robots.txt", "/a.html", "/b.html", "HEAD /doc.pdf"]  # the GET is never sent


# ---------------------------------------------------------------- default caps change nothing


@pytest.fixture()
def frozen(monkeypatch, shared):
    """The demo with a fixed clock and a fixed port, so two runs can be compared byte for byte."""
    fixed = real_dt.datetime(2026, 11, 19, 12, 0, 0, tzinfo=real_dt.timezone.utc)

    class Frozen(real_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed if tz else fixed.replace(tzinfo=None)
    fake = types.SimpleNamespace(datetime=Frozen, timezone=real_dt.timezone, timedelta=real_dt.timedelta,
                                 date=real_dt.date)
    for module in (auditor, store, report):
        monkeypatch.setattr(module, "dt", fake)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()

    class FixedPort(demo_server.DemoServer):
        def __init__(self, port_=0, directory=None):
            super().__init__(port, directory)
    monkeypatch.setattr(demo_server, "DemoServer", FixedPort)
    real = auditor.audit_site
    used = []

    def demo(out: Path, **cap) -> dict:
        def counted(*a, **k):
            result = real(*a, **{**k, **cap})
            used.append(result.requests_used)
            return result
        monkeypatch.setattr(auditor, "audit_site", counted)
        crawler.clear_cache()
        assert cli.main(["demo", "--out", str(out)]) == 0
        return {f: hashlib.sha256((out / f).read_bytes()).hexdigest() for f in ("results.json", "numbers.json",
                                                                                 "report.html")}
    return demo, used


def test_default_caps_change_nothing_in_the_demo_outputs(frozen, tmp_path):
    demo, used = frozen
    uncapped = demo(tmp_path / "none", request_cap=None)
    n = used[-1]
    assert 0 < n < crawler.DEFAULT_SITE_REQUEST_CAP
    assert demo(tmp_path / "default") == uncapped                          # byte for byte
    assert demo(tmp_path / "exact", request_cap=n) == uncapped              # a cap exactly at the demo's count
    assert used[1:] == [n, n]
    assert demo(tmp_path / "short", request_cap=n - 1) != uncapped          # one less: exactly the last item is cut
    import json
    data = json.loads((tmp_path / "short" / "results.json").read_text(encoding="utf-8"))
    site = data["sites"][0] if "sites" in data else data[0]
    reasons = [j["reason"] for j in site["journeys"]]
    assert reasons[-1] == f"not requested: the site's request cap ({n - 1}) was reached"
    assert all("request cap" not in r for r in reasons[:-1])
    assert all("request cap" not in (p.get("error") or "") for p in site["pages"])


def test_default_caps_change_nothing_in_the_bench(monkeypatch, capsys, shared):
    real = auditor.audit_site

    def bench(**cap) -> str:
        monkeypatch.setattr(auditor, "audit_site", lambda *a, **k: real(*a, **{**k, **cap}))
        crawler.clear_cache()
        assert cli.main(["bench"]) == 0
        return capsys.readouterr().out
    uncapped = bench(request_cap=None)
    assert "Rules 1.0: 45/45 checks passed" in uncapped and "Rules 1.1: 54/54 checks passed" in uncapped
    assert bench() == uncapped


# ---------------------------------------------------------------- the stop switch and the run cap (batch)


def _stop_after(monkeypatch, out: Path, site_id: str, after_item: int | None = None):
    """Write the STOP file when site_id finishes (after_item None) or after its item number after_item."""
    real = auditor.audit_site

    def wrapped(browser, t, **k):
        if t["id"] == site_id and after_item is not None:
            inner = k["progress"]

            def progress(item, kind, url, status):
                inner(item, kind, url, status)
                if item == after_item and kind == "page":
                    (out / crawler.STOP_FILE).write_text("test\n", encoding="utf-8")
            k["progress"] = progress
        result = real(browser, t, **k)
        if t["id"] == site_id and after_item is None:
            (out / crawler.STOP_FILE).write_text("test\n", encoding="utf-8")
        return result
    monkeypatch.setattr(auditor, "audit_site", wrapped)
    return real


def test_a_stop_file_ends_the_run_between_sites_and_resume_gives_the_same_results(site, tmp_path, monkeypatch, capsys,
                                                                                  shared):
    base, seen = site
    targets = _targets(base)
    assert _batch(tmp_path, targets, out="whole") == 0                      # the same run without a stop
    real = _stop_after(monkeypatch, tmp_path / "out", "s0")
    assert _batch(tmp_path, targets) == 3
    out = capsys.readouterr().out
    assert "stopped (stopped by the operator): 1 of 3 sites saved" in out and "--resume" in out
    con = _db(tmp_path)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites")] == ["s0"]
    stop = con.execute("SELECT status FROM ledger WHERE kind = 'run:stopped'").fetchall()
    assert stop == [("stopped by the operator: 1 of 3 sites saved, 3 requests made",)]
    env = store.run_env(con, store.latest_run(con))
    assert (env["request_cap_site"], env["request_cap_run"]) == (40, 1000)
    con.close()
    monkeypatch.setattr(auditor, "audit_site", real)
    assert _batch(tmp_path, targets, "--resume") == 2                       # the STOP file is still there: refused
    assert "remove it" in capsys.readouterr().err
    (tmp_path / "out" / crawler.STOP_FILE).unlink()                          # the operator removes it
    assert _batch(tmp_path, targets, "--resume") == 0
    assert "3 requests made so far" in capsys.readouterr().out
    con, whole = _db(tmp_path), _db(tmp_path, "whole")
    assert _pages(con) == _pages(whole)                                     # as if it had never stopped
    assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    con.close(), whole.close()


def test_a_stop_file_mid_site_leaves_that_site_unsaved_and_resume_audits_it_again(site, tmp_path, monkeypatch, shared):
    base, seen = site
    targets = _targets(base)
    real = _stop_after(monkeypatch, tmp_path / "out", "s1", after_item=0)
    assert _batch(tmp_path, targets) == 3
    con = _db(tmp_path)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites")] == ["s0"]             # s1 is not saved
    assert con.execute("SELECT site_id, kind, status FROM ledger WHERE item = -1 AND site_id = 's1'").fetchall() == [
        ("s1", "site:stopped", "stopped by the operator: not saved, audited again on --resume")]
    assert "/e.html" not in seen                                                          # s1's second page
    con.close()
    monkeypatch.setattr(auditor, "audit_site", real)
    (tmp_path / "out" / crawler.STOP_FILE).unlink()
    seen.clear()
    assert _batch(tmp_path, targets, "--resume") == 0
    assert [p for p in seen if p != "/robots.txt"] == ["/d.html", "/e.html", "/f.html", "/a.html"]   # s1 again, s2
    con = _db(tmp_path)
    assert sorted(r[0] for r in con.execute("SELECT site_id FROM sites")) == ["s0", "s1", "s2"]
    assert all(r[0] == "ok" for r in con.execute("SELECT status FROM pages"))
    con.close()


def test_the_run_cap_stops_before_the_next_site_and_resume_continues_with_a_higher_cap(site, tmp_path, capsys, shared):
    base, _ = site
    targets = _targets(base)
    assert _batch(tmp_path, targets, "--max-requests-per-run", "3") == 3    # s0: robots.txt and two pages
    out = capsys.readouterr().out
    assert "the run's request cap (3) was reached" in out and "--max-requests-per-run" in out
    con = _db(tmp_path)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites")] == ["s0"]
    con.close()
    assert _batch(tmp_path, targets, "--resume", "--max-requests-per-run", "100") == 0
    con = _db(tmp_path)
    assert sorted(r[0] for r in con.execute("SELECT site_id FROM sites")) == ["s0", "s1", "s2"]
    assert store.requests_used(con, store.latest_run(con)) == 9
    con.close()


def test_the_run_cap_reached_mid_site_leaves_that_site_unsaved(site, tmp_path, capsys, shared):
    base, seen = site
    assert _batch(tmp_path, _targets(base), "--max-requests-per-run", "5") == 3   # s1 gets 2 of its 3 requests
    assert "the run's request cap was reached" in capsys.readouterr().out
    con = _db(tmp_path)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites")] == ["s0"]
    assert con.execute("SELECT status FROM ledger WHERE kind = 'site:stopped'").fetchall() == [
        ("the run's request cap was reached: not saved, audited again on --resume",)]
    assert "/e.html" not in seen
    con.close()


def test_a_stop_file_left_over_refuses_the_start_before_anything_is_created(site, tmp_path, capsys):
    base, _ = site
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / crawler.STOP_FILE).write_text("x\n", encoding="utf-8")
    assert _batch(tmp_path, _targets(base)) == 2
    assert "remove it" in capsys.readouterr().err and not (tmp_path / "out" / "results.db").exists()


@pytest.mark.parametrize("flag", ["--max-requests-per-site", "--max-requests-per-run"])
def test_caps_must_be_positive(site, tmp_path, flag):
    base, _ = site
    with pytest.raises(SystemExit) as e:
        _batch(tmp_path, _targets(base), flag, "0")
    assert e.value.code == 2


def test_ctrl_c_stops_an_isolated_run_after_the_current_page_without_a_traceback(site, tmp_path):
    base, _ = site
    targets = [{"id": f"s{i}", "name": f"Site {i}", "sector": "commercial",
                "pages": [{"url": base + p, "role": r} for p, r in (("a.html", "home"), ("c.html", "contact"),
                                                                    ("d.html", "document"))]} for i in range(3)]
    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({"title": "T", "targets": targets}), encoding="utf-8")
    code = ("import sys; from accessaudit import cli; "
            f"sys.exit(cli.main(['batch', {str(f)!r}, '--out', {str(tmp_path / 'out')!r}, '--delay', '2', "
            "'--no-pdfs']))")
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True)          # sites in child processes (config.ISOLATE_SITES is on there)
    lines: list[str] = []
    threading.Thread(target=lambda: lines.extend(proc.stdout), daemon=True).start()
    deadline = time.monotonic() + 60
    while not any(ln.startswith("Auditing s0") for ln in lines) and time.monotonic() < deadline:
        time.sleep(0.2)
    time.sleep(1.0)
    proc.send_signal(signal.SIGINT)
    assert proc.wait(timeout=120) == 3
    err = proc.stderr.read()
    out = "".join(lines)
    assert "Traceback" not in err and "Stopping after the current page" in out
    assert "stopped (stopped by the operator)" in out
    assert (tmp_path / "out" / crawler.STOP_FILE).exists()
    con = _db(tmp_path)
    assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert con.execute("SELECT COUNT(*) FROM sites").fetchone()[0] < 3
    assert con.execute("SELECT COUNT(*) FROM ledger WHERE kind = 'run:stopped'").fetchone()[0] == 1
    con.close()


# ---------------------------------------------------------------- the baseline script


def _baseline():
    spec = importlib.util.spec_from_file_location("baseline_axe", ROOT / "scripts" / "baseline_axe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_baseline_stops_at_its_run_cap_and_resume_continues_it(site, browser, tmp_path):
    base, _ = site
    b = _baseline()
    targets = _targets(base)
    db = tmp_path / "r.db"
    control = crawler.RunControl(tmp_path, 40, 3)
    run = b.run_baseline(browser, targets, db, delay=0, targets_sha256="abc", control=control)
    assert control.stopped == "the run's request cap (3) was reached"
    con = sqlite3.connect(db)
    assert [r[0] for r in con.execute("SELECT site_id FROM sites")] == ["s0"]
    assert store.run_env(con, run)["request_cap_run"] == 3
    con.close()
    crawler.clear_cache()
    again = crawler.RunControl(tmp_path, 40, 100)
    assert b.run_baseline(browser, targets, db, delay=0, resume=run, control=again) == run and again.stopped == ""
    con = sqlite3.connect(db)
    assert sorted(r[0] for r in con.execute("SELECT site_id FROM sites")) == ["s0", "s1", "s2"]
    con.close()


def test_the_baseline_refuses_to_start_while_a_stop_file_exists(site, tmp_path, capsys):
    base, _ = site
    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({"targets": _targets(base)}), encoding="utf-8")
    (tmp_path / crawler.STOP_FILE).write_text("x\n", encoding="utf-8")
    assert _baseline().main([str(f), "--db", str(tmp_path / "r.db"), "--delay", "2"]) == 2
    assert "remove it" in capsys.readouterr().err and not (tmp_path / "r.db").exists()


# ---------------------------------------------------------------- wave 1 under the default caps (local data only)


WAVE1 = ROOT / "data" / "runs" / "wave1" / "results.db"
RERUN = ROOT / "data" / "runs" / "rerun_v11" / "results.db"


def _requests_per_site(db: Path) -> dict[str, dict[str, int]]:
    """{run: {site: requests}} counted from what a run stored: page and journey loads that were requested, two per
    PDF tried (HEAD and GET, an upper bound) and one robots.txt per host."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    out: dict[str, dict[str, int]] = {}
    for run, site in con.execute("SELECT run_id, site_id FROM sites"):
        pages = con.execute("SELECT url, status, COALESCE(error, '') FROM pages WHERE run_id = ? AND site_id = ?",
                            (run, site)).fetchall()
        journeys = con.execute("SELECT url, COALESCE(reason, '') FROM journeys WHERE run_id = ? AND site_id = ?",
                               (run, site)).fetchall()
        pdfs = {u for u, e in con.execute("SELECT url, COALESCE(error, '') FROM documents WHERE run_id = ? AND "
                                         "site_id = ?", (run, site)) if not e.startswith("skipped")}
        hosts = {urlparse(u).netloc for u, *_ in pages} | {urlparse(u).netloc for u, _ in journeys}
        n = sum(1 for _, s, e in pages if s != "skipped_robots" and not e.startswith("not requested")) + \
            sum(1 for _, r in journeys if not r.startswith("not requested")) + 2 * len(pdfs) + len(hosts)
        out.setdefault(run, {})[site] = n
    con.close()
    return out


@pytest.mark.skipif(not (WAVE1.exists() and RERUN.exists()), reason="the wave-1 databases are local only")
def test_wave1_and_the_rerun_stay_far_below_the_default_caps():
    for db in (WAVE1, RERUN):
        for run, sites in _requests_per_site(db).items():
            assert max(sites.values()) <= 21 < crawler.DEFAULT_SITE_REQUEST_CAP, run
            assert sum(sites.values()) <= 427 < crawler.DEFAULT_RUN_REQUEST_CAP, run
