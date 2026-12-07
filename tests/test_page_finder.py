"""Page finder (accessaudit/page_finder.py, `accessaudit find-pages`): made-up pages on 127.0.0.1 only."""
import csv
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from accessaudit import cli, config, crawler, environment, page_finder as F

HOME = "https://www.bank.example/"


def _links(*pairs):
    return [{"href": h, "text": t} for h, t in pairs]


# ---------------------------------------------------------------- matching (pure)
def test_suggest_matches_english_and_hindi_text_and_the_path():
    found = F.suggest(_links(("https://www.bank.example/a1", "Open an account"),
                             ("https://www.bank.example/b2", "लॉग इन"),
                             ("https://www.bank.example/support/grievance-redressal", "Help"),
                             ("https://www.bank.example/c3", "Schedule of charges"),
                             ("https://www.bank.example/about", "About us")), HOME)
    assert [s["url"] for s in found["signup"]] == ["https://www.bank.example/a1"]
    assert [s["url"] for s in found["login"]] == ["https://www.bank.example/b2"]
    assert [s["url"] for s in found["contact"]] == ["https://www.bank.example/support/grievance-redressal"]
    assert [s["url"] for s in found["document"]] == ["https://www.bank.example/c3"]


def test_suggest_ignores_other_schemes_and_the_home_page_and_ranks_other_hosts_last():
    found = F.suggest(_links(("mailto:care", "Contact us"), ("tel:+0000", "Contact"),
                             ("javascript:void(0)", "Login"), ("https://www.bank.example/#top", "Login"),
                             ("https://other.example/login", "Login now login"),
                             ("https://netbanking.bank.example/", "Login")), HOME)
    assert [(s["url"], s["note"] != "") for s in found["login"]] == [("https://netbanking.bank.example/", False),
                                                                     ("https://other.example/login", True)]
    assert found["contact"] == []


def test_suggest_keeps_at_most_the_limit_per_role_once_each_with_short_text():
    links = _links(*[(f"https://www.bank.example/login{i}", "Login " + "x" * 300) for i in range(10)],
                   ("https://www.bank.example/login0", "Login"))
    found = F.suggest(links, HOME)["login"]
    assert len(found) == config.FINDER_MAX_SUGGESTIONS
    assert len({s["url"] for s in found}) == len(found)
    assert all(len(s["text"]) <= config.FINDER_TEXT_MAX_CHARS for s in found)


def test_register_alone_is_not_a_signup_phrase_and_hindi_phrases_never_match_a_path():
    found = F.suggest(_links(("https://www.bank.example/x", "Registered office")), HOME)
    assert all(v == [] for v in found.values())


def test_pacer_keeps_the_delay_between_any_two_loads():
    now, slept = [100.0], []
    pacer = F.Pacer(5.0, clock=lambda: now[0], sleep=lambda s: (slept.append(s), now.__setitem__(0, now[0] + s)))
    pacer.wait()                  # first load: no wait
    now[0] += 1.0
    pacer.wait()                  # 1 s later, another host: waits the other 4 s
    now[0] += 7.0
    pacer.wait()                  # 7 s later: no wait
    assert slept == [4.0]


# ---------------------------------------------------------------- input and output
def _websites(path: Path, rows: list[list[str]]) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["id", "name", "group", "subgroup", "official_website", "website_source",
                                   "confirmed"], *rows])
    return path


def test_read_sites_takes_only_confirmed_https_or_local_rows(tmp_path):
    f = _websites(tmp_path / "w.csv", [["a", "A", "g", "s", "https://a.example/", "src", "yes"],
                                       ["b", "B", "g", "s", "https://b.example/", "src", ""],
                                       ["c", "C", "g", "s", "", "", "yes"],
                                       ["d", "D", "g", "s", "http://d.example/", "src", "YES"],
                                       ["e", "E", "g", "s", "http://127.0.0.1:9/", "src", "yes"]])
    sites, skipped = F.read_sites(f)
    assert sites == [{"id": "a", "url": "https://a.example/"}, {"id": "e", "url": "http://127.0.0.1:9/"}]
    assert [s.split(":")[0] for s in skipped] == ["b", "c", "d"]
    (tmp_path / "bad.csv").write_text("id,website\n", encoding="utf-8")
    with pytest.raises(F.SitesFileError):
        F.read_sites(tmp_path / "bad.csv")


def test_output_leaves_confirmed_empty_and_guards_against_csv_injection(tmp_path):
    results = [{"id": "a", "url": HOME, "status": "ok", "note": "", "suggestions": {
                   "login": [{"url": HOME + "login", "text": "=HYPERLINK(1)", "matched": "login", "note": ""}]}},
               {"id": "b", "url": HOME, "status": "skipped_robots", "note": "robots", "suggestions": {}}]
    path = F.write_suggestions(tmp_path / "s.csv", results)
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    assert all(r["confirmed"] == "" for r in rows)
    assert [(r["id"], r["role"]) for r in rows] == [("a", "signup"), ("a", "login"), ("a", "contact"),
                                                    ("a", "document"), ("b", "")]
    assert rows[1]["link_text"].startswith("'=")
    with pytest.raises(FileExistsError):
        F.write_suggestions(path, results)


def test_every_row_carries_the_sites_final_address_https_and_title(tmp_path):
    loaded = {"id": "a", "url": "http://bank.test/", "status": "ok", "note": "", "suggestions": {},
              "final_url": "https://www.bank.test/en/home", "https": "yes", "page_title": "Made-up Bank"}
    skipped = {"id": "b", "url": "https://shop.test/", "status": "skipped_robots", "note": "robots", "suggestions": {}}
    rows = F.rows([loaded, skipped])
    assert {(r["final_url"], r["https"], r["page_title"]) for r in rows if r["id"] == "a"} == {
        ("https://www.bank.test/en/home", "yes", "Made-up Bank")}
    assert [(r["final_url"], r["https"], r["page_title"]) for r in rows if r["id"] == "b"] == [("", "", "")]
    path = F.write_suggestions(tmp_path / "s.csv", [loaded])
    with open(path, encoding="utf-8") as fh:
        assert next(csv.reader(fh)) == list(F.OUT_COLUMNS)


# ---------------------------------------------------------------- the browser, on 127.0.0.1
class _Recorder(SimpleHTTPRequestHandler):
    seen: list
    redirects: dict

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        if self.path in self.redirects:
            self.send_response(302)
            self.send_header("Location", self.redirects[self.path])
            self.end_headers()
            return
        return super().do_GET()


class Site:
    """A made-up site in a folder, served on 127.0.0.1; `seen` lists every path requested."""

    def __init__(self, folder: Path, redirects: dict | None = None):
        self.seen = []
        handler = partial(type("H", (_Recorder,), {"seen": self.seen, "redirects": redirects or {}}),
                          directory=str(folder))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


HOME_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Made-up Bank</title></head><body>
<nav id="menu"><a href="/open-account.html">Open an account</a> <a href="/support.html">संपर्क करें</a>
<a href="mailto:care">Contact by mail</a> <a href="/forms.html">Downloads</a></nav>
<script>const a = document.createElement('a'); a.href = '/login.html'; a.textContent = 'Log in';
document.getElementById('menu').appendChild(a);</script></body></html>"""


@pytest.fixture()
def site(tmp_path):
    (tmp_path / "index.html").write_text(HOME_HTML, encoding="utf-8")
    for name in ("open-account.html", "support.html", "forms.html", "login.html"):
        (tmp_path / name).write_text("<!doctype html><title>x</title>", encoding="utf-8")
    crawler.clear_cache()
    s = Site(tmp_path)
    yield s, tmp_path
    s.close()
    crawler.clear_cache()


def test_finder_reads_one_home_page_including_script_built_links_and_opens_no_suggestion(site, browser):
    s, _ = site
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["status"] == "ok"
    first = {role: found[0]["url"] if found else None for role, found in r["suggestions"].items()}
    assert first == {"signup": s.base + "open-account.html", "login": s.base + "login.html",
                     "contact": s.base + "support.html", "document": s.base + "forms.html"}
    assert sorted(set(s.seen)) == ["/", "/robots.txt"]                # the home page only, plus robots.txt
    assert s.seen.count("/") == 1


def test_finder_records_the_final_address_after_a_redirect(tmp_path, browser):
    (tmp_path / "home.html").write_text(HOME_HTML, encoding="utf-8")
    crawler.clear_cache()
    s = Site(tmp_path, redirects={"/": "/home.html"})          # bound to 127.0.0.1 only
    try:
        [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    finally:
        s.close()
        crawler.clear_cache()
    assert (r["status"], r["final_url"], r["https"], r["page_title"]) == ("ok", s.base + "home.html", "no",
                                                                          "Made-up Bank")
    assert r["suggestions"]["signup"][0]["url"] == s.base + "open-account.html"
    assert s.seen.count("/") == 1 and s.seen.count("/home.html") == 1   # one page load, followed once


def test_finder_respects_robots_and_marks_disallowed_suggestions(site, browser):
    s, folder = site
    (folder / "robots.txt").write_text("User-agent: *\nDisallow: /login.html\n", encoding="utf-8")
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert "robots.txt disallows" in r["suggestions"]["login"][0]["note"]
    assert "/login.html" not in s.seen
    crawler.clear_cache()
    (folder / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    s.seen.clear()
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["status"] == "skipped_robots" and s.seen == ["/robots.txt"]


def test_unreadable_robots_means_the_site_is_not_visited(site, browser):
    s, _ = site
    crawler._ROBOTS_CACHE[s.base.rstrip("/")] = ("disallow_all", "robots.txt HTTP 503: treated as disallow all")
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["status"] == "robots_unreachable" and s.seen == []
    assert r["note"] == "robots.txt HTTP 503: treated as disallow all"


def test_robots_reasons_name_the_status_and_the_rule_for_our_agent_or_all_agents(site, browser):
    s, folder = site
    (folder / "robots.txt").write_text("User-agent: OtherBot\nDisallow: /\n\nUser-agent: AccessAudit-IN\n"
                                       "Disallow: /\n", encoding="utf-8")
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["status"] == "skipped_robots"
    assert r["note"] == "robots.txt HTTP 200; disallowed by rule 'Disallow: /' in group 'User-agent: AccessAudit-IN'"
    crawler.clear_cache()
    (folder / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["note"].endswith("disallowed by rule 'Disallow: /' in group 'User-agent: *'")
    crawler.clear_cache()
    (folder / "robots.txt").unlink()                     # 404: no rules apply (RFC 9309)
    assert crawler.robots_check(s.base) == crawler.RobotsDecision(True, "robots.txt HTTP 404: no rules apply (RFC 9309)")


def test_robots_network_error_and_server_error_are_unreachable_with_the_cause():
    crawler.clear_cache()
    try:
        d = crawler.robots_check("http://127.0.0.1:9/")          # nothing listens on port 9: connection refused
        assert (d.allowed, d.unreachable) == (False, True)
        assert d.reason.startswith("robots.txt could not be read (URLError: ") and "refused" in d.reason.lower()
    finally:
        crawler.clear_cache()


# ---------------------------------------------------------------- RFC 9309 matcher (pure, made-up .test sites)
def _decide(lines, path):
    return crawler.rfc9309_decide(lines, "https://shop.test" + path)


def test_most_specific_rule_wins_whatever_the_order():
    for lines in (["User-agent: *", "Disallow: /", "Allow: /public"],
                  ["User-agent: *", "Allow: /public", "Disallow: /"]):
        assert _decide(lines, "/public/x") == (True, "rule 'Allow: /public' in group 'User-agent: *'")
        assert _decide(lines, "/login") == (False, "rule 'Disallow: /' in group 'User-agent: *'")


def test_allow_wins_a_tie_of_equal_length():
    lines = ["User-agent: *", "Disallow: /page", "Allow: /page"]
    assert _decide(lines, "/page.html") == (True, "rule 'Allow: /page' in group 'User-agent: *'")


def test_wildcard_and_end_anchor():
    lines = ["User-agent: *", "Disallow: /*.pdf$", "Disallow: /*?sort=", "Allow: /docs/*/public"]
    assert _decide(lines, "/a/b/form.pdf")[0] is False
    assert _decide(lines, "/a/b/form.pdf?x=1")[0] is True          # '$': the path must end there
    assert _decide(lines, "/list?sort=asc") == (False, "rule 'Disallow: /*?sort=' in group 'User-agent: *'")
    assert _decide(lines, "/docs/2026/public/a.pdf") == (True, "rule 'Allow: /docs/*/public' in group "
                                                                "'User-agent: *'")   # longer than /*.pdf$


def test_group_for_our_token_replaces_star_and_no_group_allows():
    lines = ["User-agent: *", "Disallow: /", "", "User-agent: accessaudit-in", "Disallow: /private"]
    assert _decide(lines, "/") == (True, "no matching rule in group 'User-agent: AccessAudit-IN'")
    assert _decide(lines, "/private/x")[0] is False
    assert _decide(["User-agent: OtherBot", "Disallow: /"], "/") == (True, "no group for the agent or '*'")
    assert _decide(["User-agent: AccessAudit", "Disallow: /"], "/")[0] is True    # a token, not a substring


def test_a_substring_user_agent_match_in_urllib_does_not_block_what_rfc_9309_allows():
    crawler.clear_cache()
    crawler._ROBOTS_CACHE["https://shop.test"] = (["User-agent: es", "Disallow: /", "", "User-agent: *", "Allow: /"],
                                                  "robots.txt HTTP 200")
    try:
        assert crawler._stdlib_allows(crawler._ROBOTS_CACHE["https://shop.test"][0], "https://shop.test/") is False
        d = crawler.robots_check("https://shop.test/")         # 'es' occurs inside 'AccessAudit-IN', but is not it
        assert d == crawler.RobotsDecision(True, "robots.txt HTTP 200; allowed by rule 'Allow: /' in group "
                                                 "'User-agent: *'; " + crawler.SUBSTRING_DEFECT)
    finally:
        crawler.clear_cache()


def test_a_genuine_disagreement_still_blocks_even_next_to_a_substring_group(monkeypatch):
    crawler.clear_cache()
    crawler._ROBOTS_CACHE["https://shop.test"] = (["User-agent: es", "Disallow: /", "", "User-agent: *",
                                                   "Disallow: /", "Allow: /public"], "robots.txt HTTP 200")
    # urllib says no even without the 'es' group, RFC 9309 says yes (longest match). Python 3.13.6's urllib did that
    # by itself (first match wins); 3.13.18's agrees with RFC 9309 here, so the disagreement is set, not relied on.
    monkeypatch.setattr(crawler, "_stdlib_allows", lambda lines, url: False)
    try:
        d = crawler.robots_check("https://shop.test/public/a")
        assert d.allowed is False and "parsers disagree" in d.reason and crawler.SUBSTRING_DEFECT not in d.reason
    finally:
        crawler.clear_cache()
    assert crawler._substring_only(["es"]) and crawler._substring_only(["Audit", "es"])
    assert not crawler._substring_only(["es", "*"]) and not crawler._substring_only(["AccessAudit-IN/1.0"])
    assert not crawler._substring_only(["OtherBot"])


def test_when_the_parsers_disagree_the_page_is_disallowed_with_both_results(monkeypatch):
    crawler.clear_cache()
    crawler._ROBOTS_CACHE["https://shop.test"] = (["User-agent: *", "Disallow: /private"], "robots.txt HTTP 200")
    try:
        assert crawler.robots_check("https://shop.test/") == crawler.RobotsDecision(
            True, "robots.txt HTTP 200; allowed (no matching rule in group 'User-agent: *')")
        monkeypatch.setattr(crawler, "_stdlib_allows", lambda lines, url: False)
        d = crawler.robots_check("https://shop.test/")
        assert d == crawler.RobotsDecision(False, "robots.txt HTTP 200; parsers disagree: RFC 9309 matcher allowed "
                                                  "(no matching rule in group 'User-agent: *'), urllib.robotparser "
                                                  "disallowed; treated as disallowed")
        assert crawler.allowed("https://shop.test/") is False
    finally:
        crawler.clear_cache()


def test_a_load_failure_keeps_the_browsers_own_error_message(tmp_path, browser):
    (tmp_path / "index.html").write_text(HOME_HTML, encoding="utf-8")
    crawler.clear_cache()
    s = Site(tmp_path, redirects={"/": "http://127.0.0.1:9/"})       # robots.txt readable, the page cannot load
    try:
        [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    finally:
        s.close()
        crawler.clear_cache()
    assert r["status"] == "error"
    assert r["note"].startswith("home page did not load: Error: ") and "net::ERR_" in r["note"]   # the browser's own reason
    assert "\n" not in r["note"] and len(r["note"]) <= config.ERROR_MAX_CHARS + 30


def test_bot_protection_page_is_excluded_not_worked_around(site, browser):
    s, folder = site
    (folder / "index.html").write_text("<!doctype html><title>Just a moment...</title><p>Checking your browser "
                                       "before accessing.</p><a href='/login.html'>Login</a>", encoding="utf-8")
    [r] = F.find_all(browser, [{"id": "bank", "url": s.base}], delay=0)
    assert r["status"] == "blocked_by_protection" and r["suggestions"] == {}


# ---------------------------------------------------------------- the command
def _no_browser(*a, **k):
    raise AssertionError("a browser was started")


def test_command_refuses_before_any_request(tmp_path, monkeypatch, capsys):
    from accessaudit import auditor
    monkeypatch.setattr(auditor, "open_browser", _no_browser)
    monkeypatch.delenv(config.CONTACT_ENV, raising=False)
    w = _websites(tmp_path / "w.csv", [["a", "A", "g", "s", "https://a.invalid/", "src", "yes"]])
    out = tmp_path / "s.csv"
    assert cli.main(["find-pages", str(w), "--out", str(out)]) == 2                   # no contact for a real site
    assert config.CONTACT_ENV in capsys.readouterr().err
    assert cli.main(["find-pages", str(w), "--out", str(out), "--delay", "1"]) == 2   # politeness floor
    lock = tmp_path / "lock.txt"
    lock.write_text("playwright==0.0.1\n", encoding="utf-8")
    monkeypatch.setattr(environment, "LOCK_FILE", lock)
    local = _websites(tmp_path / "l.csv", [["a", "A", "g", "s", "http://127.0.0.1:9/", "src", "yes"]])
    assert cli.main(["find-pages", str(local), "--out", str(out)]) == 2                # version drift
    assert "requirements-lock.txt" in capsys.readouterr().err
    assert not out.exists()


def test_command_writes_only_the_suggestions_file(site, tmp_path, capsys, monkeypatch, browser):
    from contextlib import contextmanager
    from accessaudit import auditor

    @contextmanager
    def shared_browser(headless=True):          # the session's browser: Playwright allows one per process
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    s, folder = site
    work = tmp_path / "work"
    work.mkdir()
    w = _websites(work / "w.csv", [["bank", "Made-up Bank", "g", "s", s.base, "test", "yes"],
                                   ["other", "Other", "g", "s", "https://other.example/", "", ""]])
    out = work / "s.csv"
    assert cli.main(["find-pages", str(w), "--out", str(out), "--delay", "2"]) == 0
    assert sorted(p.name for p in work.iterdir()) == ["s.csv", "w.csv"]
    rows = list(csv.DictReader(open(out, encoding="utf-8")))
    assert {r["role"] for r in rows} == set(F.ROLES) and all(r["confirmed"] == "" for r in rows)
    assert "Skipped other" in capsys.readouterr().err
    assert cli.main(["find-pages", str(w), "--out", str(out), "--delay", "2"]) == 2   # never overwritten silently


def test_retry_failed_visits_only_the_failed_sites_and_keeps_the_ok_rows_unchanged(tmp_path, monkeypatch, browser):
    from contextlib import contextmanager
    from accessaudit import auditor

    @contextmanager
    def shared_browser(headless=True):
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    folders = []
    for name in ("one", "two"):
        f = tmp_path / name
        f.mkdir()
        (f / "index.html").write_text(HOME_HTML, encoding="utf-8")
        folders.append(f)
    (folders[1] / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    crawler.clear_cache()
    one, two = Site(folders[0]), Site(folders[1])
    try:
        w = _websites(tmp_path / "w.csv", [["two", "Two", "g", "s", two.base, "test", "yes"],
                                           ["one", "One", "g", "s", one.base, "test", "yes"]])
        out = tmp_path / "s.csv"
        assert cli.main(["find-pages", str(w), "--out", str(out), "--retry-failed", "--delay", "2"]) == 2   # no file
        assert cli.main(["find-pages", str(w), "--out", str(out), "--delay", "2"]) == 0
        rows = list(csv.DictReader(open(out, encoding="utf-8")))
        assert {(r["id"], r["site_status"]) for r in rows} == {("one", "ok"), ("two", "skipped_robots")}
        for r in rows:                                   # the owner confirms a page of the ok site
            if r["id"] == "one" and r["role"] == "login":
                r["confirmed"] = "yes"
        with open(out, "w", encoding="utf-8", newline="") as fh:
            wr = csv.DictWriter(fh, fieldnames=F.OUT_COLUMNS)
            wr.writeheader()
            wr.writerows(rows)
        before = [r for r in rows if r["id"] == "one"]
        (folders[1] / "robots.txt").unlink()
        crawler.clear_cache()
        one.seen.clear()
        assert cli.main(["find-pages", str(w), "--out", str(out), "--retry-failed", "--delay", "2"]) == 0
        after = list(csv.DictReader(open(out, encoding="utf-8")))
        assert one.seen == []                                            # the ok site is not visited again
        assert [r for r in after if r["id"] == "one"] == before          # its rows, confirmation included, unchanged
        assert {r["site_status"] for r in after if r["id"] == "two"} == {"ok"}
        assert [r["id"] for r in after][0] == "two"                      # rows keep the websites file's order
        assert not (tmp_path / "s.csv.part").exists()
        assert cli.main(["find-pages", str(w), "--out", str(out), "--retry-failed", "--delay", "2"]) == 0  # none left
        assert cli.main(["find-pages", str(w), "--out", str(out), "--ids", "one", "--delay", "2"]) == 2   # needs retry
        assert cli.main(["find-pages", str(w), "--out", str(out), "--retry-failed", "--ids", "one",
                         "--delay", "2"]) == 2                                   # 'one' is not a failed site
    finally:
        one.close()
        two.close()
        crawler.clear_cache()


def test_retry_of_named_sites_keeps_every_other_row(tmp_path, monkeypatch, browser):
    from contextlib import contextmanager
    from accessaudit import auditor

    @contextmanager
    def shared_browser(headless=True):
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text(HOME_HTML, encoding="utf-8")
    crawler.clear_cache()
    s = Site(folder)
    try:
        w = _websites(tmp_path / "w.csv", [["a", "A", "g", "s", s.base, "test", "yes"],
                                           ["b", "B", "g", "s", s.base, "test", "yes"],
                                           ["c", "C", "g", "s", s.base, "test", "yes"]])
        out = tmp_path / "s.csv"
        with open(out, "w", encoding="utf-8", newline="") as fh:      # an earlier run: a ok, b and c failed
            wr = csv.DictWriter(fh, fieldnames=F.OUT_COLUMNS)
            wr.writeheader()
            wr.writerows([{**dict.fromkeys(F.OUT_COLUMNS, ""), "id": "a", "role": "login", "site_status": "ok",
                           "confirmed": "yes"},
                          {**dict.fromkeys(F.OUT_COLUMNS, ""), "id": "b", "site_status": "error", "note": "old b"},
                          {**dict.fromkeys(F.OUT_COLUMNS, ""), "id": "c", "site_status": "blocked_by_protection",
                           "note": "old c"}])
        assert cli.main(["find-pages", str(w), "--out", str(out), "--retry-failed", "--ids", "b",
                         "--delay", "2"]) == 0
        rows = list(csv.DictReader(open(out, encoding="utf-8")))
        assert [r["id"] for r in rows][0] == "a" and rows[0]["confirmed"] == "yes"
        assert {r["site_status"] for r in rows if r["id"] == "b"} == {"ok"}
        assert [(r["site_status"], r["note"]) for r in rows if r["id"] == "c"] == [("blocked_by_protection", "old c")]
        assert s.seen.count("/") == 1                                    # only b was visited
    finally:
        s.close()
        crawler.clear_cache()
