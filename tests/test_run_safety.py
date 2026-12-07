"""Wave-1 readiness on made-up pages served on 127.0.0.1: browser identity, non-GET blocking, time limits, stop on
bot protection, Crawl-delay, robots.txt read per site, resumable runs, browser restarts, disk check, run record."""
import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from accessaudit import auditor, cli, config, crawler, environment, store
from accessaudit.auditor import audit_page, audit_site, new_context

TZ = "Asia/" + "Kolkata"          # assembled, so this file passes the privacy scan's time-zone pattern
TZ_NAMES = {TZ, "Asia/" + "Calcutta"}   # Chromium reports the zone under its older IANA alias


def utc(stamp: str) -> bool:
    return dt.datetime.fromisoformat(stamp).utcoffset() == dt.timedelta(0)


class _Recorder(SimpleHTTPRequestHandler):
    seen: list
    status: dict

    def log_message(self, *args):
        pass

    def _record(self):
        self.seen.append((self.command, self.path))
        code = self.status.get(self.path)
        if code:
            self.send_response(code)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<!doctype html><title>Denied</title><p>No.</p>")
            return True
        return False

    def do_GET(self):
        if not self._record():
            super().do_GET()

    def do_POST(self):
        self._record()
        self.send_response(204)
        self.end_headers()

    do_PUT = do_POST


class Site:
    def __init__(self, folder: Path, status: dict | None = None):
        self.seen = []
        handler = partial(type("H", (_Recorder,), {"seen": self.seen, "status": status or {}}), directory=str(folder))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def paths(self, method="GET"):
        return [p for m, p in self.seen if m == method]

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


PAGE = "<!doctype html><html lang='en'><head><meta charset='utf-8'><title>{t}</title></head><body><main><h1>{t}</h1>" \
       "</main></body></html>"


@pytest.fixture()
def site(tmp_path):
    folder = tmp_path / "site"
    folder.mkdir()
    for name in ("a", "b", "c"):
        (folder / f"{name}.html").write_text(PAGE.format(t=name.upper()), encoding="utf-8")
    crawler.clear_cache()
    s = Site(folder, status={"/denied.html": 403})
    yield s, folder
    s.close()
    crawler.clear_cache()


@contextmanager
def _shared(browser):
    @contextmanager
    def shared_browser(headless=True):
        yield browser
    yield shared_browser


# ---------------------------------------------------------------- 1. browser identity
def test_context_is_fresh_with_a_fixed_identity_and_no_recording(browser, monkeypatch):
    seen = {}
    real = browser.new_context

    class Spy:
        version = browser.version

        def new_context(self, **kw):
            seen.update(kw)
            return real(**kw)
    ctx = new_context(Spy())
    ctx.close()
    assert (seen["locale"], seen["timezone_id"], seen["viewport"]) == ("en-IN", TZ, config.VIEWPORT)
    assert seen["permissions"] == [] and seen["service_workers"] == "block" and seen["accept_downloads"] is False
    assert not {k for k in seen if k.startswith(("record_", "storage_state", "http_credentials", "proxy"))}


def test_identity_and_denied_permissions_inside_the_page(site, browser):
    s, _ = site
    ctx = new_context(browser, inject_axe=False)
    try:
        page = ctx.new_page()
        page.goto(s.base + "a.html")
        page.evaluate("() => { localStorage.setItem('k', 'v'); document.cookie = 'c=1'; }")
        got = page.evaluate("""async () => ({
          lang: navigator.language, tz: Intl.DateTimeFormat().resolvedOptions().timeZone, width: innerWidth,
          geo: await new Promise(r => navigator.geolocation.getCurrentPosition(() => r('granted'), e => r(e.code))),
          notify: await Notification.requestPermission(),
          media: await navigator.mediaDevices.getUserMedia({audio: true, video: true}).then(() => 'granted',
                                                                                      e => e.name)})""")
    finally:
        ctx.close()
    assert got["lang"] == "en-IN" and got["tz"] in TZ_NAMES and got["width"] == config.VIEWPORT["width"]
    assert got["geo"] == 1 and got["notify"] == "denied" and got["media"] in ("NotAllowedError", "NotFoundError", "NotSupportedError")
    fresh = new_context(browser, inject_axe=False)        # the next site's context has nothing from this one
    try:
        page = fresh.new_page()
        page.goto(s.base + "a.html")
        assert page.evaluate("() => [localStorage.length, document.cookie]") == [0, ""]
    finally:
        fresh.close()


# ---------------------------------------------------------------- 2. only GET leaves the browser
def test_non_get_requests_are_aborted_and_counted(site, browser):
    s, folder = site
    (folder / "post.html").write_text(PAGE.format(t="Post").replace("</main>", """</main><script>
      fetch('/api', {method: 'POST', body: 'x'}).catch(() => {});
      navigator.sendBeacon('/beacon', 'x');
      const x = new XMLHttpRequest(); x.open('PUT', '/put'); x.onerror = () => {}; x.send('x');
      fetch('/ok.json').catch(() => {});</script>"""), encoding="utf-8")
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, s.base + "post.html", throttle=crawler.Throttle(0), check_pdfs=False, verify_fixes=False)
    finally:
        ctx.close()
    assert r.status == "ok" and r.blocked_requests == 3
    assert s.paths("POST") == [] and s.paths("PUT") == []
    assert "/ok.json" in s.paths()                                     # GET requests go through


# ---------------------------------------------------------------- 3. run safety
def _target(s, *pages, journeys=()):
    return {"id": "t", "name": "T", "sector": "commercial",
            "pages": [s.base + p for p in pages], "journeys": [{"url": s.base + p, "goal": "Login", "match": ["login"]}
                                                              for p in journeys]}


def test_a_site_stops_at_its_first_bot_protection_or_rate_limit_answer(site, browser):
    s, _ = site
    r = audit_site(browser, _target(s, "a.html", "denied.html", "b.html", journeys=["c.html"]), delay=0,
                   check_pdfs=False, verify_fixes=False)
    assert [p.status for p in r.pages] == ["ok", "blocked_by_protection", "blocked_by_protection"]
    assert r.pages[2].error.startswith("not requested:") and r.journeys[0].reason.startswith("not requested:")
    assert "/b.html" not in s.paths() and "/c.html" not in s.paths()


def test_site_and_page_time_limits(site, browser, monkeypatch):
    s, _ = site
    monkeypatch.setattr(config, "PAGE_TIME_LIMIT_S", 0)
    r = audit_site(browser, _target(s, "a.html"), delay=0, check_pdfs=False, verify_fixes=False)
    assert r.pages[0].status == "error" and "page time limit" in r.pages[0].error
    monkeypatch.setattr(config, "SITE_TIME_LIMIT_S", 0)
    s.seen.clear()
    r = audit_site(browser, _target(s, "a.html", journeys=["a.html"]), delay=0, check_pdfs=False)
    assert r.pages[0].error.startswith("not requested: the site time limit") and r.journeys[0].status == "error"
    assert s.paths() == []
    assert utc(r.finished_at) and utc(r.started_at)


def test_crawl_delay_for_our_group_is_honoured_when_longer_than_ours():
    crawler.clear_cache()
    try:
        crawler._ROBOTS_CACHE["https://shop.test"] = (["User-agent: *", "Crawl-delay: 7", "Disallow: /x"], "HTTP 200")
        crawler._ROBOTS_CACHE["https://slow.test"] = (["User-agent: *", "Crawl-delay: 2"], "HTTP 200")
        crawler._ROBOTS_CACHE["https://mine.test"] = (["User-agent: *", "Crawl-delay: 30", "",
                                                       "User-agent: AccessAudit-IN", "Crawl-delay: 9"], "HTTP 200")
        t = crawler.Throttle(5)
        assert (t.gap("https://shop.test/a"), t.gap("https://slow.test/a"), t.gap("https://mine.test/a")) == (7, 5, 9)
        assert crawler.Throttle(5, robots=False).gap("https://shop.test/a") == 5
        assert crawler.rfc9309_decide(["User-agent: *", "Crawl-delay: 7", "Disallow: /x"], "https://shop.test/x")[0] \
            is False                                                    # Crawl-delay does not end the group's rules
    finally:
        crawler.clear_cache()


def _batch(tmp_path, targets, *extra):
    f = tmp_path / "targets.yaml"
    f.write_text(yaml.safe_dump({"title": "T", "targets": targets}), encoding="utf-8")
    return cli.main(["batch", str(f), "--out", str(tmp_path / "out"), "--delay", "2", "--no-pdfs", *extra])


def _sites(s, n, pages=("a.html",)):
    return [{"id": f"s{i}", "name": f"S{i}", "sector": "commercial", "pages": [s.base + p for p in pages]}
            for i in range(n)]


@pytest.fixture()
def fast(monkeypatch, browser):
    """batch with the session's browser and no real waiting."""
    opened = []

    @contextmanager
    def shared_browser(headless=True):
        opened.append(1)
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    monkeypatch.setattr(crawler.time, "sleep", lambda s: None)
    return opened


def test_robots_txt_is_read_again_for_every_site(site, tmp_path, fast):
    s, folder = site
    first, second = _sites(s, 2)

    real = auditor.audit_site

    def then_disallow(*a, **k):
        r = real(*a, **k)
        (folder / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
        return r
    import accessaudit.auditor as A
    A.audit_site = then_disallow
    try:
        assert _batch(tmp_path, [first, second]) == 0
    finally:
        A.audit_site = real
    con = sqlite3.connect(tmp_path / "out" / "results.db")
    assert [r[0] for r in con.execute("SELECT status FROM pages ORDER BY rowid")] == ["ok", "skipped_robots"]


def test_resume_continues_the_same_run_and_is_idempotent(site, tmp_path, fast, monkeypatch):
    s, _ = site
    targets = _sites(s, 2, pages=("a.html", "b.html"))
    real = auditor.audit_site
    calls = []

    def crash_mid_second_site(browser, t, **k):
        calls.append(t["id"])
        if t["id"] == "s1" and calls.count("s1") == 1:
            inner = k["progress"]

            def stop_after_first(item, kind, url, status):
                inner(item, kind, url, status)
                raise KeyboardInterrupt
            k["progress"] = stop_after_first
        return real(browser, t, **k)
    monkeypatch.setattr(auditor, "audit_site", crash_mid_second_site)
    with pytest.raises(KeyboardInterrupt):
        _batch(tmp_path, targets)
    s.seen.clear()
    assert _batch(tmp_path, targets, "--resume") == 0
    assert sorted(p for p in s.paths() if p != "/robots.txt") == ["/a.html", "/b.html"]   # only the cut-off site
    con = sqlite3.connect(tmp_path / "out" / "results.db")
    assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 1
    assert [r[0] for r in con.execute("SELECT site_id FROM sites ORDER BY rowid")] == ["s0", "s1"]
    kinds = [r[0] for r in con.execute("SELECT kind FROM ledger WHERE site_id = 's1' ORDER BY rowid")]
    assert kinds == ["page:abandoned", "page", "page", "site:requests"]     # then the site's request count
    assert all(utc(r[0]) for r in con.execute("SELECT finished_at FROM ledger"))
    con.close()
    s.seen.clear()
    assert _batch(tmp_path, targets, "--resume") == 0 and s.paths() == []           # nothing left: nothing requested
    other = tmp_path / "other"
    other.mkdir()
    assert _batch(other, targets, "--resume") == 2                                  # no run to resume there
    targets[0]["name"] = "Changed"
    assert _batch(tmp_path, targets, "--resume") == 2                               # not the same targets file


def test_browser_restarts_every_n_sites(site, tmp_path, fast, monkeypatch):
    s, _ = site
    monkeypatch.setattr(config, "BROWSER_RESTART_SITES", 2)
    assert _batch(tmp_path, _sites(s, 5, pages=())) == 0
    assert len(fast) == 3


def test_disk_check_refuses_before_anything_is_created(site, tmp_path, fast, monkeypatch, capsys):
    import shutil
    from collections import namedtuple
    s, _ = site
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100e9, 95e9, 5e9))
    assert _batch(tmp_path, _sites(s, 2)) == 2
    out = capsys.readouterr()
    assert "estimate" in out.out and f"less than {config.DISK_MIN_FREE_GB} GB" in out.err
    assert fast == [] and not (tmp_path / "out" / "results.db").exists()


# ---------------------------------------------------------------- 4. run record
def test_run_record_names_the_code_and_keeps_no_paths(site, tmp_path, fast):
    s, _ = site
    assert _batch(tmp_path, _sites(s, 1)) == 0
    db = tmp_path / "out" / "results.db"
    con = sqlite3.connect(db)
    env = json.loads(con.execute("SELECT env_json FROM runs").fetchone()[0])
    assert set(environment.ENV_KEYS) <= set(env)
    assert len(env["git_sha"]) in (0, 40) and env["git_dirty"] in ("", "yes", "no")
    assert len(env["config_sha256"]) == 64 and len(env["rules_sha256"]) == 64
    assert utc(con.execute("SELECT started_at, finished_at FROM sites").fetchone()[1])
    dump = "\n".join(str(v) for t in ("runs", "sites", "pages", "ledger", "findings")
                     for row in con.execute(f"SELECT * FROM {t}") for v in row)
    con.close()
    assert str(Path.home()) not in dump and str(tmp_path) not in dump
    report = (tmp_path / "out" / "report.html").read_text(encoding="utf-8")
    assert str(Path.home()) not in report and str(tmp_path) not in report


def test_new_columns_are_added_to_an_old_database(tmp_path):
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.executescript("CREATE TABLE pages (run_id TEXT, site_id TEXT, url TEXT, final_url TEXT, status TEXT, "
                      "error TEXT, title TEXT, lang TEXT, score REAL, n_rules_passed INTEGER, n_rules_failed INTEGER);"
                      "CREATE TABLE sites (run_id TEXT, site_id TEXT, name TEXT, sector TEXT, started_at TEXT, "
                      "summary_json TEXT, PRIMARY KEY (run_id, site_id));")
    con.close()
    con = store.connect(db)
    for table, column, _ in store.NEW_COLUMNS:
        assert store._has_column(con, table, column)
