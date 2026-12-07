"""HTML report: design tokens, content, edge cases (pure) and behaviour in a real browser."""
import re
from pathlib import Path

import pytest
from playwright.sync_api import expect

from accessaudit import config, theme
from accessaudit.fixes import contrast
from accessaudit.models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult
from accessaudit.report import headline, render_html, sector_overview, severity_bar, write_reports
from accessaudit.scoring import site_summary


# ---------------------------------------------------------------- helpers
def _finding(rule="image-alt", outcome="violation", impact="critical", url="https://x.test/", **kw):
    return Finding(rule_id=rule, source="axe", outcome=outcome, impact=impact, url=url,
                   selector=kw.pop("selector", "img"), snippet=kw.pop("snippet", '<img src="a.png">'),
                   message=kw.pop("message", "Images must have alternative text"), wcag=["1.1.1"], **kw)


def _site(site_id="s1", name="Site One", sector="commercial", pages=None, journeys=None):
    pages = pages if pages is not None else [
        PageResult(url="https://x.test/", final_url="https://x.test/", title="Home", status="ok",
                   findings=[_finding()], score=80.1)]
    journeys = journeys or []
    s = SiteResult(site_id=site_id, name=name, sector=sector, started_at="2026-10-05T10:00", pages=pages, journeys=journeys)
    s.summary = site_summary(pages, journeys)
    return s



COVERAGE_NOTE = ("Coverage: 1 frame could not be checked by axe-core (cross-origin or detached); "
                 "barriers inside it are not counted.")


def test_page_notes_are_shown_in_the_pages_table():
    p = PageResult(url="https://x.test/", final_url="https://x.test/", title="Home", status="ok",
                   findings=[_finding()], score=80.1, notes=[COVERAGE_NOTE, "<b>escaped</b>"])
    html = render_html([_site(pages=[p])], "Notes")
    assert "<strong>Note:</strong> " + COVERAGE_NOTE in html
    assert "&lt;b&gt;escaped&lt;/b&gt;" in html and "<b>escaped</b>" not in html


# ---------------------------------------------------------------- design tokens
@pytest.mark.parametrize("name", sorted(theme.TOKENS))
def test_theme_colours_meet_wcag_contrast(name):
    """Every text/background pair in the theme meets WCAG 1.4.3 (4.5:1) or 1.4.11 (3:1)."""
    tok = theme.TOKENS[name]
    bad = [(fg, bg, round(contrast(tok[fg], tok[bg]), 2)) for fg, bg, need in theme.CONTRAST_PAIRS
           if contrast(tok[fg], tok[bg]) < need]
    assert not bad, bad


def test_both_themes_define_the_same_tokens():
    assert set(theme.TOKENS["light"]) == set(theme.TOKENS["dark"])


def test_theme_colour_dictionary_holds_only_colour_values():
    """The privacy scan exempts the exact identifier theme.TOKENS (the colour dictionary, not credentials). This test
    keeps that exemption safe: anything other than a #rgb / #rrggbb colour in the dictionary fails here."""
    assert set(theme.TOKENS) == {"light", "dark"}
    for scheme, colours in theme.TOKENS.items():
        for name, value in colours.items():
            assert re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", value), (scheme, name, value)


def test_css_follows_os_and_honours_manual_choice():
    css = theme.css_variables()
    assert "@media (prefers-color-scheme: dark)" in css
    assert ':root:not([data-theme="light"])' in css      # OS dark unless reader forced light
    assert ':root[data-theme="dark"]' in css             # reader forced dark


# ---------------------------------------------------------------- content
def test_report_has_no_credits_block():
    html = render_html([_site()], "No credits")
    assert "Prepared by" not in html and "Project " + "team" not in html and "Institution" not in html
    assert 'class="credits' not in html and "monogram" not in html


def test_report_is_self_contained():
    """No external scripts, stylesheets, fonts or images: works offline and leaks nothing."""
    html = render_html([_site()], "Offline")
    assert not re.search(r"<script[^>]+src=", html)
    assert not re.search(r"<link[^>]+stylesheet", html)
    assert "@import" not in html and not re.search(r"url\(\s*['\"]?https?:", html)
    assert not re.search(r"<img[^>]+src=['\"]https?:", html)


def test_report_escapes_untrusted_page_content():
    """Site names, titles and snippets come from third-party pages: they must never run as HTML."""
    evil = '<script>alert("x")</script>'
    page = PageResult(url="https://x.test/", final_url="https://x.test/", title=evil, status="ok",
                      findings=[_finding(snippet=evil + "</pre>", selector='a[href="</code>"]')], score=50.0)
    html = render_html([_site(name=evil, pages=[page])], evil)
    assert evil not in html
    assert "&lt;script&gt;" in html


def test_hindi_in_site_name_is_language_marked():
    html = render_html([_site(name="डेमो बैंक")], "Hindi")
    assert '<span lang="hi">डेमो बैंक</span>' in html


def test_headline_wording():
    base = {"sites": 1, "pages": 1, "violations": 1, "critical": 1, "journeys": 0, "journeys_ok": 0}
    assert headline(base) == "1 WCAG 2.1 AA violation found on 1 audited page across 1 site; 1 is critical."
    many = {"sites": 3, "pages": 12, "violations": 0, "critical": 0, "journeys": 2, "journeys_ok": 1}
    assert headline(many) == ("0 WCAG 2.1 AA violations found on 12 audited pages across 3 sites. "
                              "1 of 2 keyboard journeys where the goal was found was completed.")
    assert headline({**base, "pages": 0}).startswith("No page could be audited")


def test_severity_bar_shares():
    bar = severity_bar({"critical": 1, "serious": 3, "moderate": 0, "minor": 0})
    assert [b["impact"] for b in bar] == list(theme.SEVERITIES)
    assert sum(b["pct"] for b in bar) == pytest.approx(100)
    assert all(b["pct"] == 0 for b in severity_bar({}))


def test_sector_overview_only_with_several_sectors():
    one = render_html([_site("a", sector="government"), _site("b", sector="government")], "One sector")
    assert 'id="sectors"' not in one
    blocked = _site("c", sector="regulated_finance",
                    pages=[PageResult(url="https://c.test/", final_url="", title="", status="blocked_by_protection")])
    sites = [_site("a", sector="government"), _site("b", sector="regulated_finance"), blocked]
    rows = {r["sector"]: r for r in sector_overview(sites)}
    assert rows["regulated_finance"]["sites"] == 2 and rows["regulated_finance"]["scored"] == 1
    assert rows["government"]["median"] == pytest.approx(80.1)
    assert 'id="sectors"' in render_html(sites, "Two sectors")


def test_site_with_no_audited_page_renders_without_score():
    blocked = _site(pages=[PageResult(url="https://x.test/", final_url="", title="", status="blocked_by_protection")])
    html = render_html([blocked], "Blocked")
    assert "No score" in html and "Excluded: bot protection" in html
    assert "No page could be audited" in html


def test_empty_run_renders():
    html = render_html([], "Empty run")
    assert "No page could be audited" in html


def test_evidence_list_is_capped_by_config():
    n = config.REPORT_MAX_EVIDENCE_PER_RULE + 3
    page = PageResult(url="https://x.test/", final_url="https://x.test/", title="t", status="ok", score=80.1,
                      findings=[_finding(snippet=f'<img src="{i}.png">', selector=f"#i{i}") for i in range(n)])
    html = render_html([_site(pages=[page])], "Cap")
    assert html.count('class="ev"') == config.REPORT_MAX_EVIDENCE_PER_RULE
    assert "… and 3 more distinct cases" in html


def test_every_template_number_shown_comes_from_data():
    """The journey count shown must equal the data (no hard-coded demo values)."""
    j = JourneyResult(goal="Login", url="https://x.test/", status="completed", reason="Reached 'Login'", tabs_used=2,
                      steps=[JourneyStep(index=1, role="link", name="Login", selector="a")])
    html = render_html([_site(journeys=[j])], "Journeys")
    assert "Keyboard journeys completed, of 1 journey where the goal was found" in html and "2 Tab presses" in html


# ---------------------------------------------------------------- in the browser
browser_only = pytest.mark.browser


@pytest.fixture(scope="module")
def report_path(demo_site, tmp_path_factory):
    out = tmp_path_factory.mktemp("report")
    return Path(write_reports([demo_site], out, "test", delay=0, key="test-key-only")["html"]).resolve()


def _open(browser, path, **ctx_kw):
    ctx = browser.new_context(**{"viewport": {"width": 1366, "height": 800}, **ctx_kw})
    pg = ctx.new_page()
    pg.goto(path.as_uri())
    return ctx, pg


def _violations(pg):
    from accessaudit import india_rules
    from accessaudit.axe_runner import run_axe
    pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    f, _, _, _ = run_axe(pg, "report")
    f += india_rules.evaluate(india_rules.collect(pg), "report")
    return [(x.outcome, x.rule_id, x.selector) for x in f if x.outcome in ("violation", "advisory")]


@browser_only
@pytest.mark.parametrize("scheme,forced,width,js", [
    ("light", None, 1366, True), ("dark", None, 1366, True),        # OS theme
    ("light", "dark", 1366, True), ("dark", "light", 1366, True),   # reader's manual choice wins
    ("light", None, 320, True),                                      # phone width (WCAG 1.4.10 reflow)
    ("dark", None, 1366, False),                                     # JavaScript off
])
def test_report_has_no_violations_or_advisories(browser, report_path, scheme, forced, width, js):
    """Dogfooding, strict: not only zero WCAG 2.1 AA violations but zero WCAG 2.2 / best-practice advisories."""
    path = report_path
    if not js:  # axe itself needs JavaScript, so audit a copy of the report with its scripts removed
        path = report_path.with_name("report-nojs.html")
        path.write_text(re.sub(r"<script>.*?</script>", "", report_path.read_text(encoding="utf-8"), flags=re.S), encoding="utf-8")
    ctx, pg = _open(browser, path, color_scheme=scheme, viewport={"width": width, "height": 800})
    if forced:
        pg.evaluate("t => document.documentElement.setAttribute('data-theme', t)", forced)
    assert _violations(pg) == []
    ctx.close()


@browser_only
def test_multi_sector_report_has_no_violations_or_advisories(browser, tmp_path):
    """The sector overview only appears with several sectors: audit that variant too."""
    noted = [PageResult(url="https://x.test/", final_url="https://x.test/", title="Home", status="ok",
                        findings=[_finding()], score=80.1, notes=[COVERAGE_NOTE])]   # notes are audited too
    sites = [_site("a", name="Site A", sector="government", pages=noted),
             _site("b", name="Site B", sector="regulated_finance"), _site("c", name="Site C", sector="commercial")]
    path = Path(write_reports(sites, tmp_path, "Sectors", delay=0, key="test-key-only")["html"]).resolve()
    for scheme in ("light", "dark"):
        ctx, pg = _open(browser, path, color_scheme=scheme)
        assert 'id="sectors"' in pg.content()
        assert _violations(pg) == [], scheme
        ctx.close()


@browser_only
def test_report_reflows_at_320px_without_horizontal_scroll(browser, report_path):
    ctx, pg = _open(browser, report_path, viewport={"width": 320, "height": 640})
    pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    assert pg.evaluate("document.documentElement.scrollWidth") <= 320
    ctx.close()


@browser_only
def test_report_survives_wcag_text_spacing(browser, report_path):
    """WCAG 1.4.12: with the bookmarklet spacing applied nothing may overflow the page."""
    ctx, pg = _open(browser, report_path, viewport={"width": 390, "height": 800})
    pg.add_style_tag(content="* { line-height: 1.5 !important; letter-spacing: .12em !important; word-spacing: .16em !important; }"
                             " p { margin-bottom: 2em !important; }")
    assert pg.evaluate("document.documentElement.scrollWidth") <= 390
    ctx.close()


@browser_only
def test_report_without_javascript_shows_everything_and_no_dead_controls(browser, report_path):
    ctx, pg = _open(browser, report_path, java_script_enabled=False)
    assert pg.locator("details.finding").count() > 0
    assert pg.locator("[data-enhance]:visible").count() == 0       # controls that need JS stay hidden
    ctx.close()


@browser_only
def test_findings_filter_and_expand(browser, report_path):
    ctx, pg = _open(browser, report_path)
    groups = pg.locator("details.finding")
    total = groups.count()
    n_violation = pg.locator('details.finding[data-outcome="violation"]').count()
    status = pg.locator(".fstatus").first
    assert status.inner_text() == f"Showing {total} of {total} rules."
    pg.locator('.ftools input[value="violation"]').first.uncheck()
    assert pg.locator("details.finding:visible").count() == total - n_violation
    assert status.inner_text() == f"Showing {total - n_violation} of {total} rules."
    pg.get_by_role("button", name="Expand all").first.click()
    assert pg.locator("details.finding[open]").count() == total - n_violation   # hidden ones stay closed
    pg.get_by_role("button", name="Collapse all").first.click()
    assert pg.locator("details.finding[open]").count() == 0
    ctx.close()


@browser_only
def test_theme_switch_applies_and_is_remembered(browser, report_path):
    ctx, pg = _open(browser, report_path, color_scheme="light")
    bg_light = pg.evaluate("getComputedStyle(document.body).backgroundColor")
    pg.get_by_role("radio", name="Dark").check()
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    assert pg.evaluate("getComputedStyle(document.body).backgroundColor") != bg_light
    pg.reload()
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    assert pg.get_by_role("radio", name="Dark").is_checked()
    pg.get_by_role("radio", name="Auto").check()
    pg.reload()
    assert pg.evaluate("document.documentElement.dataset.theme") is None
    ctx.close()


@browser_only
def test_copy_button_copies_and_announces(browser, report_path):
    ctx, pg = _open(browser, report_path)
    ctx.grant_permissions(["clipboard-read", "clipboard-write"])
    pg.locator("details.finding").first.evaluate("d => d.open = true")
    btn = pg.locator("details.finding").first.locator("button.copy").first
    expected = btn.get_attribute("data-copy")
    btn.click()
    expect(btn).to_contain_text("Copied")                  # clipboard write is asynchronous: wait for it
    expect(pg.locator('[role="status"]').last).to_have_text("Copied to clipboard.")
    assert pg.evaluate("navigator.clipboard.readText()") == expected
    ctx.close()


@browser_only
def test_keyboard_reaches_controls_with_visible_focus(browser, report_path):
    """First Tab = skip link; every focused control shows an outline (WCAG 2.4.7)."""
    ctx, pg = _open(browser, report_path)
    pg.keyboard.press("Tab")
    assert pg.evaluate("document.activeElement.className") == "skip"
    for _ in range(8):
        pg.keyboard.press("Tab")
        style = pg.evaluate("(() => { const s = getComputedStyle(document.activeElement); return [s.outlineStyle, s.outlineWidth]; })()")
        focused_in_seg = pg.evaluate("!!document.activeElement.closest('.seg')")
        assert focused_in_seg or (style[0] != "none" and style[1] != "0px"), pg.evaluate("document.activeElement.outerHTML")
    ctx.close()


@browser_only
def test_print_includes_collapsed_evidence(browser, report_path):
    ctx, pg = _open(browser, report_path)
    pg.emulate_media(media="print")
    first = pg.locator("details.finding").first
    assert first.get_attribute("open") is None
    assert first.locator(".f-body").is_visible()          # ::details-content shown in print
    assert not pg.locator(".toc").is_visible() and not pg.locator(".ftools").first.is_visible()
    ctx.close()


@browser_only
def test_forced_colours_mode_keeps_report_usable(browser, report_path):
    """Windows High Contrast: badges keep a border and their text; no violations."""
    ctx, pg = _open(browser, report_path)
    pg.emulate_media(forced_colors="active")
    assert pg.locator(".badge").first.evaluate("e => getComputedStyle(e).borderStyle") == "solid"
    assert _violations(pg) == []
    ctx.close()


# ---------------------------------------------------------------- no clock time in shared reports by default
CLOCK = re.compile(r"\b\d{1,2}:\d{2}\b|\b(IST|UTC|GMT)\b|[+-]\d{2}:\d{2}\b")


def test_report_shows_the_date_but_no_clock_time_by_default():
    import datetime as dt
    now = dt.datetime(2026, 10, 5, 21, 3, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    assert config.REPORT_SHOW_TIME is False
    html = render_html([_site()], "Date only", now=now)
    meta = html[html.index('<dl class="meta">'):html.index("</dl>")]
    assert "05 Oct 2026" in meta and 'datetime="2026-10-05"' in meta
    assert not CLOCK.search(meta), CLOCK.search(meta).group(0)


def test_clock_time_appears_only_when_configured(monkeypatch):
    import datetime as dt
    monkeypatch.setattr(config, "REPORT_SHOW_TIME", True)
    now = dt.datetime(2026, 10, 5, 21, 3, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    html = render_html([_site()], "With time", now=now)
    assert "21:03" in html


def test_change_report_shows_no_clock_time_by_default():
    from accessaudit.diff import render_change_report
    empty = {"before": "run-a", "after": "run-b", "sites": [], "excluded_pages": [], "median_score_change": None,
             "totals": {o: dict.fromkeys(("fixed", "new", "persisting", "persisting_moved"), 0)
                        for o in ("violation", "needs_review")}}
    html = render_change_report(empty, "Waves")
    meta = html[html.index('<dl class="meta">'):html.index("</dl>")]
    assert "<dt>Generated</dt>" in meta and not CLOCK.search(meta)


# ---------------------------------------------------------------- V4: journey paths in the report
@browser_only
def test_report_draws_every_demo_journey_with_its_ending(report_path):
    html = report_path.read_text(encoding="utf-8")
    from accessaudit.bench import load_truth
    gt = load_truth()
    journeys = gt["journeys"] + gt["v1_1"]["journeys"]          # every demo journey (rules 1.1 fixtures included)
    svgs = re.findall(r'<svg[^>]*class="jpath".*?</svg>', html, flags=re.S)
    assert len(svgs) == len(journeys) == 7
    titles = " | ".join(re.findall(r'<title id="jp-[^"]+">([^<]+)</title>', html))
    assert titles.count("goal reached at stop") == sum(j["expect_status"] == "completed" for j in journeys) == 4
    assert "stuck here (keyboard trap) at stop 3" in titles                   # trap.html
    assert "shows the goal but is announced differently at stop 2" in titles  # label.html
    assert "goal not reached by Tab" in titles                                 # index.html (JRN-REACH)
    # same in the list: a marked stop for every journey that ends on one (all but index.html's goal not reached)
    assert html.count('<strong class="stop-mark">') == len(journeys) - 1 and html.count('class="stops-end"') == 1


# ---------------------------------------------------------------- V5: before / after of verified fixes
def test_verified_fix_shows_before_change_after_and_recheck():
    fix = {"kind": "attr", "attr": "alt", "value": "Bank logo", "verified": True, "explain": "Give the image a text alternative."}
    unverified = {**fix, "verified": False, "verify_note": "Applying this change did not make the check pass."}
    html = render_html([_site(pages=[PageResult(url="https://x.test/", final_url="https://x.test/", title="Home",
                                                status="ok", score=80.1,
                                                findings=[_finding(fix=fix, snippet='<img src="logo.png">'),
                                                          _finding(fix=unverified, selector="img.b",
                                                                   snippet='<img src="b.png">')])])], "Fix")
    assert html.count('class="fix-diff"') == 1                                         # verified fixes only (D6)
    block = html[html.index('class="fix-diff"'):]
    assert "Before</p><pre><code>&lt;img src=&#34;logo.png&#34;&gt;" in block
    assert '<ins><span class="visually-hidden">added: </span> alt=&#34;Bank logo&#34;</ins>' in block
    assert "Re-checked image-alt on this element: passes." in html
    assert "did not make the check pass" in html                                       # unverified keeps its reason


def test_fix_diff_escapes_hostile_snippets():
    fix = {"kind": "attr", "attr": "alt", "value": "<script>x</script>", "verified": True, "explain": "e"}
    html = render_html([_site(pages=[PageResult(url="https://x.test/", final_url="https://x.test/", title="Home",
                                                status="ok", score=80.1,
                                                findings=[_finding(fix=fix, snippet='<img onerror="alert(1)" src="x">')])])],
                       "Esc")
    block = html[html.index('class="fix-diff"'):html.index("Re-checked")]
    assert "<script>" not in block and 'onerror="alert' not in block and "&lt;script&gt;" in block


@browser_only
def test_demo_report_shows_before_and_after_for_every_verified_fix(report_path):
    html = report_path.read_text(encoding="utf-8")
    boxes = re.findall(r'<div class="fix">.*?</div>\s*</div>|<div class="fix">.*?(?=<div class="fix">|</details>)', html, flags=re.S)
    verified = [b for b in boxes if '<span class="badge ok">Verified</span>' in b]
    assert verified and all('class="fix-diff"' in b and "Re-checked" in b for b in verified)
    assert all('class="fix-diff"' not in b for b in boxes if "Not verified" in b)


def test_report_counts_not_found_journeys_and_original_site_pages_apart():
    """B6: journeys "where the goal was found" with not-found ones counted apart; with replacement sites, the pages
    audited on the original sites (the study's definition) are stated too."""
    from accessaudit.report import report_numbers
    found = JourneyResult(goal="Login", url="https://x.test/", status="completed", reason="r", tabs_used=1)
    lost = JourneyResult(goal="Help", url="https://x.test/", status="not_found", reason="r", tabs_used=0)
    orig = _site(journeys=[found, lost])
    repl = _site(journeys=[lost])
    repl.site_id, repl.replaces = "y", "z"
    f = report_numbers([orig, repl])["figures"]
    assert f["journeys_completed"]["estimate"] == 1 and f["journeys_completed"]["n"] == 1
    assert f["journeys_not_found"]["estimate"] == 2
    assert f["pages_audited_original_sites"]["estimate"] == orig.summary["pages_audited"]
    assert "pages_audited_original_sites" not in report_numbers([orig])["figures"]
    html = render_html([orig, repl], "B6")
    assert "goal not found on 2 more journeys" in html and "on the original sites" in html
