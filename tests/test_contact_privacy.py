"""The contact goes into the User-Agent of the tool's requests and nowhere else: not into results.db (runs.env_json included),
reports, snapshots or the find-pages file, even when a page echoes the User-Agent back. Made-up page on 127.0.0.1."""
import csv
import gzip
import json
import sqlite3
import threading
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import pytest
import yaml

from accessaudit import auditor, cli, config, crawler

CONTACT = "study" + "@" + "example.test"

# The page writes the User-Agent into its title, a paragraph, an image without alt text (so it lands in a finding's
# evidence) and a login link (text and URL-encoded address, so it lands in the find-pages suggestions).
ECHO_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Echo</title></head><body><main>
<h1>Echo</h1><p id="ua"></p><img id="pic" src="pic.png"><a id="go" href="/login">Login</a>
<script>const ua = navigator.userAgent; document.title = 'Echo ' + ua;
document.getElementById('ua').textContent = ua; document.getElementById('pic').setAttribute('data-ua', ua);
const a = document.getElementById('go'); a.textContent = 'Login ' + ua; a.href = '/login?ua=' + encodeURIComponent(ua);
</script></main></body></html>"""


class _Echo(SimpleHTTPRequestHandler):
    agents: list

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.agents.append(self.headers.get("User-Agent", ""))
        return super().do_GET()


@pytest.fixture()
def echo_site(tmp_path):
    folder = tmp_path / "site"
    folder.mkdir()
    (folder / "index.html").write_text(ECHO_HTML, encoding="utf-8")
    agents: list = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(type("H", (_Echo,), {"agents": agents}),
                                                          directory=str(folder)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    crawler.clear_cache()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/", agents
    httpd.shutdown()
    httpd.server_close()
    crawler.clear_cache()


def _all_text(folder) -> str:
    """Every file under folder as text (gzip snapshots unpacked), lower case."""
    out = []
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        data = f.read_bytes()
        if data[:2] == b"\x1f\x8b":
            data = gzip.decompress(data)
        out.append(data.decode("utf-8", "replace"))
    return "\n".join(out).lower()


@pytest.mark.parametrize("isolated", [False, True], ids=["in-process", "child-process"])
def test_the_contact_is_sent_but_never_written_to_any_output(echo_site, tmp_path, monkeypatch, browser, isolated):
    base, agents = echo_site
    monkeypatch.setenv(config.CONTACT_ENV, CONTACT)
    monkeypatch.setattr(config, "ISOLATE_SITES", isolated)   # child process: the contact reaches it via the environment

    @contextmanager
    def shared_browser(headless=True):          # the session's browser: Playwright allows one per process
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)   # this process only: a child opens its own
    targets = tmp_path / "t.yaml"
    targets.write_text(yaml.safe_dump({"title": "Echo", "targets": [
        {"id": "echo", "name": "Echo", "sector": "commercial", "pages": [{"url": base, "role": "home"}],
         "journeys": [{"url": base, "goal": "Login", "match": ["login"]}]}]}), encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["batch", str(targets), "--out", str(out), "--delay", "2"]) == 0
    websites = tmp_path / "w.csv"
    with open(websites, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([["id", "name", "group", "official_website", "confirmed"],
                                  ["echo", "Echo", "commercial", base, "yes"]])
    crawler.clear_cache()
    assert cli.main(["find-pages", str(websites), "--out", str(out / "pages.csv"), "--delay", "2"]) == 0

    assert agents and all(CONTACT in a for a in agents)              # every request carried the contact
    text = _all_text(out)
    assert CONTACT.lower() not in text and quote(CONTACT, safe="").lower() not in text
    assert crawler.CONTACT_REDACTED in text                           # the page did echo it: the test is real
    assert {p.suffix for p in out.rglob("*") if p.is_file()} >= {".db", ".html", ".gz", ".csv"}
    con = sqlite3.connect(out / "results.db")
    [env] = [json.loads(e) for (e,) in con.execute("SELECT env_json FROM runs")]
    con.close()
    assert env["contact_set"] == "yes"


def test_redaction_is_a_no_op_without_a_contact(monkeypatch):
    monkeypatch.delenv(config.CONTACT_ENV, raising=False)
    assert crawler.redact_contact("Mozilla/5.0 (compatible; x)") == "Mozilla/5.0 (compatible; x)"
