"""Fast tests: no browser needed."""
import math
import re
from pathlib import Path

import pytest

from accessaudit import axe_runner, config, fixes, india_rules, scoring
from accessaudit.docs_check import analyse_pdf, findings_for_pdf
from accessaudit.fixes import contrast, guess_name, nearest_passing_fg, suggest
from accessaudit.models import Finding, PageResult
from accessaudit.study import bootstrap_median_diff, cliffs_delta, compare, magnitude
from accessaudit.wcag import SC, sc_from_axe_tags, sc_ref

DOCS = Path(__file__).resolve().parents[1] / "accessaudit" / "demo_site" / "docs"


# ------------------------------------------------------------------ WCAG
def test_axe_tags_parse_criteria_and_ignore_levels():
    assert sc_from_axe_tags(["wcag2a", "wcag21aa", "wcag111", "wcag1410", "wcag2411", "best-practice"]) == \
        ["1.1.1", "1.4.10", "2.4.11"]


def test_catalogue_counts():
    v21_aa = [k for k in SC if sc_ref(k).in_wcag21_aa()]
    assert len(v21_aa) == 49            # WCAG 2.1 A+AA = 50 SC, minus obsolete 4.1.1
    assert len([k for k, v in SC.items() if v[2] == "2.2"]) == 9


def test_is17802_reference_is_marked_unverified():
    r = sc_ref("1.1.1")
    assert r.is17802_ref == "9.1.1.1" and r.is17802_verified is False


# ------------------------------------------------------------------ India rules
def _data(**kw):
    base = {"lang": "en", "indic": [], "captchas": [], "thirdPartyCaptcha": [], "texts": [], "links": [],
            "letters": 100, "scriptLetters": {}, "placeholderOnly": []}
    base.update(kw)
    return base


def test_hindi_part_in_english_page_is_language_of_parts():
    d = _data(indic=[{"script": "Devanagari", "lang": "en", "selector": "p", "html": "<p>", "text": "नमस्ते"}],
              scriptLetters={"Devanagari": 10})
    f = india_rules.evaluate(d, "u")
    assert [x.wcag for x in f if x.rule_id == "IN-LANG-01"] == [["3.1.2"]]


def test_mostly_hindi_page_declared_english_is_language_of_page_once():
    items = [{"script": "Devanagari", "lang": "en", "selector": f"p{i}", "html": "<p>", "text": "नमस्ते"} for i in range(5)]
    f = india_rules.evaluate(_data(indic=items, scriptLetters={"Devanagari": 90}), "u")
    lang = [x for x in f if x.rule_id == "IN-LANG-01"]
    assert len(lang) == 1 and lang[0].wcag == ["3.1.1"] and lang[0].selector == "html"


@pytest.mark.parametrize("script,lang,ok", [("Devanagari", "hi", True), ("Devanagari", "mr-IN", True),
                                            ("Tamil", "hi", False), ("Bengali", "as", True), ("Gurmukhi", "en", False)])
def test_lang_matches(script, lang, ok):
    assert india_rules.lang_matches(script, lang) is ok


def test_captcha_with_audio_alternative_not_flagged():
    d = _data(captchas=[{"selector": "#c1", "html": "<img>", "alt": "x", "hasAlternative": True},
                        {"selector": "#c2", "html": "<img>", "alt": "x", "hasAlternative": False}])
    f = [x for x in india_rules.evaluate(d, "u") if x.rule_id == "IN-CAPTCHA-01"]
    assert [x.selector for x in f] == ["#c2"]


def test_blink_needs_liveness_context():
    no_ctx = _data(texts=[{"selector": "p", "text": "Do not blink while reading the terms", "html": "<p>"}])
    assert not [x for x in india_rules.evaluate(no_ctx, "u") if x.rule_id == "IN-KYC-01"]
    ctx = _data(texts=[{"selector": "h1", "text": "Video KYC liveness check", "html": ""},
                       {"selector": "p", "text": "Please blink twice", "html": ""}])
    assert [x for x in india_rules.evaluate(ctx, "u") if x.rule_id == "IN-KYC-01"]


@pytest.mark.parametrize("text,hit", [("Resend OTP in 00:30", True), ("OTP valid for 45 seconds", True),
                                      ("ओटीपी 30 सेकंड में दोबारा भेजें", True), ("2 सेकंड", False), ("OTP 30 सेकंड में दोबारा भेजें", True),
                                      ("Call us 24x7 at 1800-000", False), ("Branch timings 10:00 to 16:00", False)])
def test_otp_timer_regex(text, hit):
    d = _data(texts=[{"selector": "p", "text": text, "html": ""}])
    assert bool([x for x in india_rules.evaluate(d, "u") if x.rule_id == "IN-OTP-01"]) is hit


def test_statement_only_checked_on_homepage():
    assert not [x for x in india_rules.evaluate(_data(), "u", is_homepage=False) if x.rule_id == "IN-STMT-01"]
    assert [x for x in india_rules.evaluate(_data(), "u", is_homepage=True) if x.rule_id == "IN-STMT-01"]
    with_link = _data(links=[{"text": "Accessibility statement", "aria": "", "href": "/a11y"}])
    assert not [x for x in india_rules.evaluate(with_link, "u", is_homepage=True) if x.rule_id == "IN-STMT-01"]


# ------------------------------------------------------------------ scoring
def test_page_score_penalties():
    assert scoring.page_score({}) == 100.0
    assert scoring.page_score({"a": "critical"}) == pytest.approx(100 * math.exp(-10 / 45), abs=0.1)
    # more failed rules never increases the score
    assert scoring.page_score({"a": "minor", "b": "minor"}) < scoring.page_score({"a": "minor"})


def test_india_violations_count_once_per_rule_with_worst_impact():
    p = PageResult(url="u", final_url="u", title="", status="ok", rules_failed={"image-alt": "critical"})
    p.findings = [Finding("IN-LANG-01", "india", "violation", "moderate", "u", "", "", ""),
                  Finding("IN-LANG-01", "india", "violation", "serious", "u", "", "", ""),
                  Finding("IN-OTP-01", "india", "needs_review", "moderate", "u", "", "", "")]
    assert scoring.failed_rules_for_scoring(p) == {"image-alt": "critical", "IN-LANG-01": "serious"}


# ------------------------------------------------------------------ fixes
def test_contrast_known_values():
    assert contrast("#000000", "#ffffff") == pytest.approx(21.0)
    assert contrast("#767676", "#ffffff") == pytest.approx(4.54, abs=0.01)
    assert contrast("#777777", "#ffffff") < 4.5


@pytest.mark.parametrize("fg,bg", [("#b8b8b8", "#ffffff"), ("#555555", "#222222"), ("#ff0000", "#ff3333")])
def test_nearest_passing_colour_reaches_target(fg, bg):
    assert contrast(nearest_passing_fg(fg, bg, 4.5), bg) >= 4.5


def test_guess_name_prefers_title_then_icon_hint():
    assert guess_name('<button title="Search accounts"><i class="x"></i></button>') == ("Search accounts", False)
    assert guess_name('<button class="icon-search"></button>')[0] == "Search"
    assert guess_name('<input name="pan_number">')[0] == "Pan number"


def test_suggest_lang_fix_needs_human_confirmation():
    f = Finding("IN-LANG-01", "india", "violation", "serious", "u", "p", "",
                'Bengali text ("x") is marked as lang="en".')
    s = suggest(f)
    assert s["value"] == "bn" and s["needs_human_content"] is True


def _is_apply(js: str) -> bool:
    """The fix scripts reach the page wrapped in pagejs's time limit: recognise the apply script inside it."""
    return fixes._APPLY_JS.strip() in js


class _UndoFailsPage:
    """Fake Playwright page: applying a test fix works, the first undo raises."""
    def __init__(self):
        self.undos = 0

    def evaluate(self, js, arg):
        if _is_apply(js):
            return {"old": None, "had": False}
        self.undos += 1
        if self.undos == 1:
            raise RuntimeError("undo failed")


def _button(sel):
    return Finding("button-name", "axe", "violation", "critical", "u", sel, "<button></button>", "No name.")


def test_failed_undo_marks_later_fixes_not_verified(monkeypatch):
    monkeypatch.setattr(axe_runner, "recheck_rule", lambda page, rule, sel: True)
    first, second, third = _button("#a"), _button("#b"), _button("#c")
    notes = fixes.attach_fixes(_UndoFailsPage(), [first, second, third])
    # the fix whose own undo failed keeps its result: its check ran before the undo
    assert first.fix["verified"] is True and fixes.NOTE_NOT_RESTORED in first.fix["verify_note"]
    for later in (second, third):
        assert later.fix["verified"] is False and later.fix["verify_note"] == fixes.NOTE_DIRTY_PAGE
    assert notes == [fixes.PAGE_NOTE_DIRTY]


def test_failed_undo_keeps_a_failed_check_failed(monkeypatch):
    monkeypatch.setattr(axe_runner, "recheck_rule", lambda page, rule, sel: False)
    f = _button("#a")
    fixes.attach_fixes(_UndoFailsPage(), [f])
    assert f.fix["verified"] is False
    assert "did not make the check pass" in f.fix["verify_note"] and fixes.NOTE_NOT_RESTORED in f.fix["verify_note"]


def test_successful_undo_adds_no_notes(monkeypatch):
    class Page(_UndoFailsPage):
        def evaluate(self, js, arg):
            return {"old": None, "had": False} if _is_apply(js) else None
    monkeypatch.setattr(axe_runner, "recheck_rule", lambda page, rule, sel: True)
    a, b = _button("#a"), _button("#b")
    assert fixes.attach_fixes(Page(), [a, b]) == []
    assert a.fix["verified"] is True and b.fix["verified"] is True and "verify_note" not in b.fix



# ------------------------------------------------------------------ coverage notes
def test_coverage_note_only_when_frames_were_unreachable():
    from accessaudit.auditor import coverage_notes
    assert coverage_notes({}) == [] and coverage_notes({"frames_unreachable": 0}) == []
    [one] = coverage_notes({"frames_unreachable": 1})
    assert one.startswith("Coverage: 1 frame could not be checked") and "inside it are" in one
    [two] = coverage_notes({"frames_unreachable": 2})
    assert "2 frames could not be checked" in two and "inside them are" in two


def test_ensure_axe_counts_frames_it_cannot_reach():
    class Frame:
        def __init__(self, reachable):
            self.reachable = reachable

        def evaluate(self, js):
            if not self.reachable:
                raise RuntimeError("cross-origin frame")
            return True                     # axe already present

    class Page:
        frames = [Frame(True), Frame(False), Frame(True)]
        main_frame = frames[0]
    assert axe_runner.ensure_axe(Page()) == 1
    assert axe_runner.ensure_axe(Page(), all_frames=False) == 0   # plain-loading baseline: top frame only



def test_load_logs_debug_entries_when_waits_time_out(caplog):
    import logging
    from accessaudit.auditor import _load

    class SlowPage:
        def goto(self, url, wait_until):
            return "response"

        def wait_for_load_state(self, state, timeout):
            raise TimeoutError("never idle")

        def evaluate(self, js, arg):
            raise TimeoutError("still changing")
    with caplog.at_level(logging.DEBUG, logger="accessaudit"):
        assert _load(SlowPage(), "https://x.test/") == "response"     # behaviour unchanged: the audit continues
    msgs = [r.getMessage() for r in caplog.records if r.name == "accessaudit"]
    assert msgs == ["networkidle not reached for https://x.test/: TimeoutError",
                    "DOM-stable wait failed for https://x.test/: TimeoutError"]
    assert all(r.levelno == logging.DEBUG for r in caplog.records if r.name == "accessaudit")

# ------------------------------------------------------------------ PDFs
def test_demo_pdfs_record_no_date_and_no_tool_user():
    """The committed demo PDFs carry no creation or modification date (scripts/make_demo_pdfs.py removes them), so a
    file never records when it was made; author and creator stay ReportLab's anonymous defaults."""
    import pikepdf
    for name in ("untagged.pdf", "scanned.pdf", "tagged.pdf"):
        with pikepdf.open(DOCS / name) as pdf:
            info = {str(k): str(v) for k, v in pdf.docinfo.items()}
            assert not {"/CreationDate", "/ModDate"} & set(info), name
            assert info.get("/Author") == "anonymous" and info.get("/Creator") == "anonymous", name
            assert "/Metadata" not in pdf.Root, name                            # no XMP packet with dates either


def test_pdf_facts():
    u = analyse_pdf((DOCS / "untagged.pdf").read_bytes())
    s = analyse_pdf((DOCS / "scanned.pdf").read_bytes())
    t = analyse_pdf((DOCS / "tagged.pdf").read_bytes())
    assert (u["tagged"], u["has_text"], u["title"]) == (False, True, "")   # "untitled" counts as no title
    assert (s["has_text"], s["tagged"]) == (False, False)
    assert (t["tagged"], t["marked"], t["lang"], t["title"]) == (True, True, "en-IN", "Account opening form")
    assert not findings_for_pdf(t, "t.pdf")


def test_pdf_garbage_does_not_crash():
    facts = analyse_pdf(b"not a pdf at all")
    assert facts["ok"] is False and findings_for_pdf(facts, "x.pdf") == []


def _doc_text(facts):
    return [f for f in findings_for_pdf(facts, "x.pdf") if f.rule_id == "DOC-TEXT"]


def test_scanned_pdf_without_extraction_errors_stays_a_violation():
    s = analyse_pdf((DOCS / "scanned.pdf").read_bytes())
    assert s["text_errors"] == 0 and s["text_pages_checked"] >= 1
    [f] = _doc_text(s)
    assert (f.outcome, f.impact) == ("violation", "critical")


def test_text_extraction_errors_make_doc_text_needs_review(monkeypatch):
    import pypdf

    def broken(self, *a, **k):
        raise ValueError("cannot decode")
    monkeypatch.setattr(pypdf.PageObject, "extract_text", broken)
    facts = analyse_pdf((DOCS / "untagged.pdf").read_bytes())   # a PDF that does have text
    n = facts["text_pages_checked"]
    assert facts["has_text"] is False and facts["text_errors"] == n >= 1
    [f] = _doc_text(facts)
    assert f.outcome == "needs_review"
    assert f.message == f"Text could not be read from {n} of {n} checked pages; check whether this PDF is scanned."


def test_text_errors_on_some_pages_are_counted(monkeypatch):
    import io
    import pypdf
    w = pypdf.PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    calls = {"n": 0}

    def first_page_fails(self, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError("cannot decode")
        return ""
    monkeypatch.setattr(pypdf.PageObject, "extract_text", first_page_fails)
    facts = analyse_pdf(buf.getvalue())
    assert (facts["text_pages_checked"], facts["text_errors"], facts["has_text"]) == (3, 1, False)
    [f] = _doc_text(facts)
    assert f.outcome == "needs_review" and "1 of 3 checked pages" in f.message


# ------------------------------------------------------------------ study
def test_cliffs_delta_and_magnitude():
    assert cliffs_delta([3, 4, 5], [1, 2]) == 1.0
    assert cliffs_delta([1, 2], [1, 2]) == 0.0
    assert magnitude(0.1) == "negligible" and magnitude(-0.5) == "large"


def test_bootstrap_ci_contains_point_estimate():
    md, lo, hi = bootstrap_median_diff([80, 85, 90, 95, 70], [50, 60, 55, 65, 58])
    assert lo <= md <= hi and md == 27


def test_compare_needs_two_per_group():
    assert "note" in compare({"a": [1], "b": [2, 3]}, "a", "b")


# ------------------------------------------------------------------ data validity / safety
@pytest.mark.parametrize("title,body,blocked", [
    ("Access Denied", "You don't have permission to access /x on this server. Reference #18.6f7c2e17.1728000000.1a2b3c4d", True),
    ("Just a moment...", "Checking your browser before accessing the site.", True),
    ("Request Rejected", "The requested URL was rejected. Please consult with your administrator. Your support ID is: 1234", True),
    ("Attention Required! | Cloudflare", "Cloudflare Ray ID: 8c9", True),
    ("Home | State Bank", "Personal banking " * 400, False),                 # long real page
    ("Access denied policy", "Our policy on access to safe deposit lockers " * 200, False),
])
def test_looks_blocked(title, body, blocked):
    from accessaudit.auditor import looks_blocked
    assert looks_blocked(title, body) is blocked


def test_csv_injection_guard():
    from accessaudit.store import csv_safe
    assert csv_safe("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert csv_safe("@SUM(A1)").startswith("'") and csv_safe("normal") == "normal" and csv_safe(3) == 3


# ---------------------------------------------------------------- politeness guard on the command line
@pytest.mark.parametrize("delay", ["0", "1", "1.99"])
def test_audit_and_batch_refuse_delays_under_two_seconds(tmp_path, monkeypatch, capsys, delay):
    """Refused before anything is fetched: opening a browser here would be a test failure."""
    from accessaudit import auditor
    from accessaudit.cli import main as cli

    def no_browser(*a, **k):
        raise AssertionError("the browser must not start when the delay is refused")
    monkeypatch.setattr(auditor, "open_browser", no_browser)
    assert cli(["audit", "https://example.org/", "--delay", delay]) == 2
    assert "politeness" in capsys.readouterr().err
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: x\n    pages: [https://example.org/]\n", encoding="utf-8")
    assert cli(["batch", str(targets), "--out", str(tmp_path / "out"), "--delay", delay]) == 2
    assert "politeness" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()                       # nothing was created, nothing was audited


# ---------------------------------------------------------------- contact shown to audited sites
def test_user_agent_has_no_personal_identifier_by_default(monkeypatch):
    from accessaudit import crawler
    monkeypatch.delenv(config.CONTACT_ENV, raising=False)
    ua = crawler.user_agent()
    assert ua == config.USER_AGENT and "github" not in ua.lower() and "http" not in ua and "@" not in ua
    monkeypatch.setenv(config.CONTACT_ENV, "research-contact" + "@" + "research.example")
    assert crawler.user_agent().endswith("; contact: research-contact" + "@" + "research.example)")


def test_real_sites_need_a_contact_but_demo_and_test_sites_do_not(monkeypatch):
    from accessaudit import crawler
    monkeypatch.delenv(config.CONTACT_ENV, raising=False)
    crawler.require_contact(["http://127.0.0.1:8000/a", "http://localhost/b", "https://bank1.test/"])   # no error
    with pytest.raises(crawler.ContactError, match=config.CONTACT_ENV):
        crawler.require_contact(["http://127.0.0.1:8000/a", "https://example.org/"])
    assert not crawler.is_local_or_test("https://test.example.org/") and not crawler.is_local_or_test("https://nottest/")
    monkeypatch.setenv(config.CONTACT_ENV, "https://research.example/project")
    crawler.require_contact(["https://example.org/"])                                                    # now allowed


@pytest.mark.parametrize("bad", ["a@b.example\r\nX-Injected: 1", "x" * 201, "kontakt@bücher.example"])
def test_contact_that_could_break_a_header_is_rejected(monkeypatch, bad):
    from accessaudit import crawler
    monkeypatch.setenv(config.CONTACT_ENV, bad)
    with pytest.raises(crawler.ContactError):
        crawler.user_agent()


def test_audit_batch_and_baseline_refuse_real_sites_without_contact(tmp_path, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    from accessaudit import auditor
    from accessaudit.cli import main as cli
    monkeypatch.delenv(config.CONTACT_ENV, raising=False)

    def no_browser(*a, **k):
        raise AssertionError("the browser must not start without a contact")
    monkeypatch.setattr(auditor, "open_browser", no_browser)
    assert cli(["audit", "https://example.org/"]) == 2
    assert config.CONTACT_ENV in capsys.readouterr().err
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: x\n    pages: [https://example.org/]\n", encoding="utf-8")
    assert cli(["batch", str(targets), "--out", str(tmp_path / "out")]) == 2
    assert config.CONTACT_ENV in capsys.readouterr().err and not (tmp_path / "out").exists()
    spec = importlib.util.spec_from_file_location("baseline_axe", Path(__file__).resolve().parents[1] / "scripts" / "baseline_axe.py")
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    monkeypatch.setattr(baseline, "open_browser", no_browser)
    assert baseline.main([str(targets), "--db", str(tmp_path / "r.db")]) == 2
    assert config.CONTACT_ENV in capsys.readouterr().err and not (tmp_path / "r.db").exists()


# ---------------------------------------------------------------- only http(s) web addresses can be audited
@pytest.mark.parametrize("url", ["file:///etc/hosts", "javascript:alert(1)", "data:text/html,<p>x</p>",
                                 "ftp://example.org/", "example.org/page", "https:///path", "http://", ""])
def test_non_web_urls_are_rejected(url):
    from accessaudit import crawler
    with pytest.raises(crawler.TargetURLError, match="Only http:// and https://"):
        crawler.check_target_url(url)


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/a", "https://example.org/", "HTTPS://Example.org/x?y=1"])
def test_web_urls_are_accepted(url):
    from accessaudit import crawler
    assert crawler.check_target_url(url) == url


@pytest.mark.parametrize("url", ["https://user:secret@example.org/", "https://user@example.org/"])
def test_urls_with_credentials_are_rejected_with_the_reason(url):
    from accessaudit import crawler
    with pytest.raises(crawler.TargetURLError, match="stored in the results database and shown in reports"):
        crawler.check_target_url(url)


def test_robots_step_never_opens_non_web_urls(monkeypatch):
    """Defence in depth: even if a bad URL got this far, robots.txt is not fetched for it."""
    from accessaudit import crawler
    crawler.clear_cache()

    def no_fetch(*a, **k):
        raise AssertionError("urlopen must not be called for a non-web URL")
    monkeypatch.setattr(crawler.urllib.request, "urlopen", no_fetch)
    for url in ("file:///etc/hosts", "ftp://example.org/x", "data:text/html,x"):
        assert crawler.allowed(url) is False


def test_audit_batch_and_baseline_refuse_bad_urls_before_anything_starts(tmp_path, monkeypatch, capsys):
    import importlib.util
    from pathlib import Path

    from accessaudit import auditor
    from accessaudit.cli import main as cli
    monkeypatch.setenv(config.CONTACT_ENV, "research-contact" + "@" + "research.example")   # so only the URL check can refuse

    def no_browser(*a, **k):
        raise AssertionError("the browser must not start for a bad URL")
    monkeypatch.setattr(auditor, "open_browser", no_browser)
    assert cli(["audit", "file:///etc/hosts"]) == 2
    assert "Not a web address" in capsys.readouterr().err
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: x\n    pages: [https://example.org/, 'javascript:alert(1)']\n", encoding="utf-8")
    assert cli(["batch", str(targets), "--out", str(tmp_path / "out")]) == 2
    assert "Not a web address" in capsys.readouterr().err and not (tmp_path / "out").exists()
    spec = importlib.util.spec_from_file_location("baseline_axe", Path(__file__).resolve().parents[1] / "scripts" / "baseline_axe.py")
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    monkeypatch.setattr(baseline, "open_browser", no_browser)
    assert baseline.main([str(targets), "--db", str(tmp_path / "r.db")]) == 2
    assert "Not a web address" in capsys.readouterr().err and not (tmp_path / "r.db").exists()


# ------------------------------------------------------------------ V5: before / after of a fix
def _fx(snippet, fix):
    return Finding("image-alt", "axe", "violation", "critical", "u", "#a", snippet, "m", fix=fix)


@pytest.mark.parametrize("snippet,fix,change,parts", [
    ('<img src="a.png">', {"kind": "attr", "attr": "alt", "value": "Logo"}, 'add alt="Logo"',
     [('<img src="a.png"', ""), (' alt="Logo"', "ins"), (">", "")]),
    ('<img src="a.png" alt="">', {"kind": "attr", "attr": "alt", "value": "Logo"}, 'replace alt="" with alt="Logo"',
     [('<img src="a.png" ', ""), ('alt=""', "del"), ('alt="Logo"', "ins"), (">", "")]),
    ('<input placeholder="PAN"/>', {"kind": "attr", "attr": "aria-label", "value": "PAN"}, 'add aria-label="PAN"',
     [('<input placeholder="PAN"', ""), (' aria-label="PAN"', "ins"), ("/>", "")]),
    ('<p style="color: #777777; margin:0">x</p>', {"kind": "style", "prop": "color", "value": "#555555", "old": "#777777"},
     "set color: #555555 (was #777777)", [('<p style="', ""), ("color: #777777", "del"), ("color: #555555", "ins"),
                                          ('; margin:0">', "")]),
    ('<p class="x">x</p>', {"kind": "style", "prop": "color", "value": "#555555"}, "set color: #555555",
     [('<p class="x"', ""), (' style="color: #555555"', "ins"), (">", "")]),
])
def test_fix_diff_shows_before_change_and_after(snippet, fix, change, parts):
    d = fixes.fix_diff(_fx(snippet, fix))
    assert d["before"] == re.match(r"<[^>]+>", snippet).group(0) and d["change"] == change and d["parts"] == parts


def test_fix_diff_leaves_out_what_it_cannot_read():
    assert fixes.fix_diff(_fx('<img src="a.png">', None)) is None
    assert fixes.fix_diff(_fx('<img src="a.png">', {"axe_data": {}})) is None            # colour data only, no fix
    no_tag = fixes.fix_diff(_fx("plain text", {"kind": "attr", "attr": "alt", "value": "x"}))
    assert no_tag == {"before": None, "parts": None, "change": 'add alt="x"'}
    title = fixes.fix_diff(_fx("<html>", {"kind": "title", "value": "Login – Bank"}))
    assert title["parts"] is None and title["change"] == 'set the page title to "Login – Bank"'


def test_contrast_suggestion_keeps_its_numbers():
    f = Finding("color-contrast", "axe", "violation", "serious", "u", "p", "<p>x</p>", "m",
                fix={"axe_data": {"fgColor": "#999999", "bgColor": "#ffffff", "expectedContrastRatio": "4.5:1"}})
    s = suggest(f)
    assert (s["old"], s["background"], s["ratio_needed"]) == ("#999999", "#ffffff", 4.5)
    assert s["ratio_before"] == round(contrast("#999999", "#ffffff"), 2) < 4.5 <= s["ratio_after"]
