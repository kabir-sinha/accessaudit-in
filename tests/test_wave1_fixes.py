"""Fixes from the pilot: journey goal rule, journey findings counted once, AES-encrypted PDFs, baseline retry after a
robots.txt server error. Made-up pages on 127.0.0.1 only."""
import io
import sqlite3
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from accessaudit import config, crawler, scoring
from accessaudit.auditor import all_findings
from accessaudit.docs_check import analyse_pdf
from accessaudit.journey import is_goal
from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult

CONTACT = ["contact", "grievance", "complaint", "संपर्क"]


# ---------------------------------------------------------------- 1. journey goal: role and short name
def test_the_pilot_false_completions_no_longer_reach_the_goal():
    ticker = ("1. Form 3 under the Foreign Assets of Small Taxpayers Disclosure Scheme is now available; "
              "complaint handling dates are extended")
    assert len(ticker) > config.JOURNEY_GOAL_NAME_MAX_CHARS
    assert not is_goal("spinbutton", "Contact", CONTACT)          # a number box named "Contact"
    assert not is_goal("link", ticker, CONTACT)                   # a long news-ticker link
    assert is_goal("link", "Contact Us", CONTACT) and is_goal("button", "संपर्क करें", CONTACT)
    assert is_goal("menuitem", "Grievance", CONTACT) and is_goal("tab", "Contact", CONTACT)
    assert not is_goal("textbox", "Contact number", CONTACT) and not is_goal("heading", "Contact", CONTACT)
    assert config.JOURNEY_GOAL_ROLES == ("link", "button", "menuitem", "tab")


# ---------------------------------------------------------------- 2. journey findings counted once
def _f(rule, selector, outcome="violation", impact="serious", message="m"):
    return Finding(rule, "journey", outcome, impact, "https://bank.test/", selector, "<a>", message)


def test_journey_findings_are_counted_once_per_site_but_kept_as_evidence():
    name = _f("JRN-NAME", "#lang input")
    focus = _f("JRN-FOCUS", "html > body > a", "needs_review", "moderate")
    journeys = [JourneyResult("Login", "https://bank.test/", "completed", "", 9, findings=[name, focus]),
                JourneyResult("Open account / Sign up", "https://bank.test/", "blocked", "", 53,
                              findings=[_f("JRN-NAME", "#lang input"), _f("JRN-FOCUS", "html > body > a",
                                                                          "needs_review", "moderate"),
                                        _f("JRN-TRAP", "div > a", impact="critical")]),
                JourneyResult("Contact / Grievance", "https://bank.test/", "blocked", "", 60,
                              findings=[_f("JRN-REACH", "", impact="critical", message="'Contact Us' not reached"),
                                        _f("JRN-REACH", "", impact="critical", message="'Help' not reached")])]
    unique = scoring.unique_journey_findings(journeys)
    assert [f.rule_id for f in unique] == ["JRN-NAME", "JRN-FOCUS", "JRN-TRAP", "JRN-REACH", "JRN-REACH"]
    s = scoring.site_summary([], journeys)
    assert s["violations_by_impact"]["serious"] == 1 and s["violations_by_impact"]["critical"] == 3
    assert s["findings_by_outcome"]["needs_review"] == 1
    site = SiteResult("bank", "Bank", "regulated_finance", "", journeys=journeys,
                      pages=[PageResult("https://bank.test/", "https://bank.test/", "", "ok")])
    assert len(all_findings(site)) == 5                                    # what the report lists
    assert sum(len(j.findings) for j in site.journeys) == 7                # raw evidence kept


# ---------------------------------------------------------------- 3. AES-encrypted PDF with an empty user password
def test_an_aes_encrypted_pdf_with_an_empty_user_password_is_read():
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.add_metadata({"/Title": "Account opening form"})
    w.encrypt(user_password="", owner_password="owner-only", algorithm="AES-256")
    buf = io.BytesIO()
    w.write(buf)
    facts = analyse_pdf(buf.getvalue())
    assert facts["encrypted"] is True and facts["ok"] is True, facts["error"]
    assert facts["pages"] == 1 and facts["title"] == "Account opening form"


# ---------------------------------------------------------------- 4. baseline retry after a robots.txt 5xx
class _Flaky(SimpleHTTPRequestHandler):
    seen: list
    errors: list           # how many more robots.txt requests answer 503

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append(self.path)
        if self.path == "/robots.txt" and self.errors and self.errors[0] > 0:
            self.errors[0] -= 1
            self.send_response(503)
            self.end_headers()
            return
        return super().do_GET()


@pytest.fixture()
def flaky(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><html lang='en'><title>Home</title><main><h1>Home</h1>"
                                         "</main></html>", encoding="utf-8")
    seen, errors = [], [1]
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(type("H", (_Flaky,), {"seen": seen, "errors": errors}),
                                                          directory=str(tmp_path)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    crawler.clear_cache()
    yield f"http://127.0.0.1:{httpd.server_address[1]}/", seen, errors
    httpd.shutdown()
    httpd.server_close()
    crawler.clear_cache()


def _baseline():
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("baseline_axe", Path(__file__).resolve().parents[1] / "scripts"
                                                  / "baseline_axe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_site_whose_robots_txt_answered_5xx_is_retried_once_at_the_end(flaky, browser, tmp_path):
    base, seen, errors = flaky
    target = {"id": "t", "name": "T", "sector": "commercial", "pages": [{"url": base, "role": "home"}]}
    db = tmp_path / "r.db"
    run = _baseline().run_baseline(browser, [target], db, delay=0)
    con = sqlite3.connect(db)
    assert [r[0] for r in con.execute("SELECT status FROM pages WHERE run_id = ?", (run,))] == ["ok"]
    kinds = [(k, s.split(":")[0]) for k, s in con.execute("SELECT kind, status FROM ledger WHERE run_id = ? "
                                                         "ORDER BY rowid", (run,))]
    # each attempt: a live row as the page is done (since 2026-11-17), then its record with the error
    assert kinds == [("page", "skipped_robots"), ("page:attempt-1", "skipped_robots"), ("page", "ok"),
                     ("page:attempt-2", "ok"), ("site:requests", "3")]    # robots.txt twice, the page once
    assert "retried once" in con.execute("SELECT notes FROM pages").fetchone()[0]
    assert seen.count("/robots.txt") == 2 and seen.count("/") == 1          # the page itself loaded once


def test_a_second_server_error_stays_skipped_with_both_attempts_recorded(flaky, browser, tmp_path):
    base, seen, errors = flaky
    errors[0] = 2
    target = {"id": "t", "name": "T", "sector": "commercial", "pages": [{"url": base, "role": "home"}]}
    run = _baseline().run_baseline(browser, [target], tmp_path / "r.db", delay=0)
    con = sqlite3.connect(tmp_path / "r.db")
    assert [r[0] for r in con.execute("SELECT status FROM pages WHERE run_id = ?", (run,))] == ["skipped_robots"]
    assert [r[0] for r in con.execute("SELECT kind FROM ledger WHERE run_id = ? ORDER BY rowid", (run,))] == [
        "page", "page:attempt-1", "page", "page:attempt-2", "site:requests"]   # each attempt: live row, then record
    assert "/" not in seen
