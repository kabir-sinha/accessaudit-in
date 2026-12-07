"""Dashboard (`accessaudit serve`): routes, filters, security headers, read-only access."""
import re

import pytest
from fastapi.testclient import TestClient

from accessaudit import store
from accessaudit.dashboard import SECURITY_HEADERS, create_app
from accessaudit.models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult
from accessaudit.scoring import site_summary

EVIL = '<script>alert("x")</script>'


COVERAGE_NOTE = ("Coverage: 1 frame could not be checked by axe-core (cross-origin or detached); "
                 "barriers inside it are not counted.")


def _site(site_id, sector, score, name=None, n_crit=1, snippet='<img src="a.png">', notes=()):
    url = f"https://{site_id}.test/"
    findings = [Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical", url=url,
                        selector=f"#img{i}", snippet=snippet, message="Images must have alternative text",
                        wcag=["1.1.1"], fix={"kind": "attr", "attr": "alt", "value": "x", "verified": True,
                                              "explain": "Give the image a text alternative."})
                for i in range(n_crit)]
    findings.append(Finding(rule_id="IN-OTP-01", source="india", outcome="needs_review", impact="moderate", url=url,
                            selector="#otp", snippet="<p>Resend OTP in 30s</p>", message="OTP timer", wcag=["2.2.1"]))
    pages = [PageResult(url=url, final_url=url, title=f"{site_id} home", status="ok", score=score, findings=findings,
                        notes=list(notes)),
             PageResult(url=url + "x", final_url="", title="", status="skipped_robots")]
    journeys = [JourneyResult(goal="Login", url=url, status="completed", reason="Reached 'Login'", tabs_used=2,
                              steps=[JourneyStep(index=1, role="link", name="Login", selector="a")])]
    s = SiteResult(site_id=site_id, name=name or f"Site {site_id}", sector=sector, started_at="2026-10-05T10:00",
                   pages=pages, journeys=journeys)
    s.summary = site_summary(pages, journeys)
    return s


SITES = [
    _site("bank1", "regulated_finance", 61.0, n_crit=3), _site("bank2", "regulated_finance", 70.0),
    _site("bank3", "regulated_finance", 55.0), _site("gov1", "government", 80.1), _site("gov2", "government", 89.5),
    _site("evil", "commercial", 90.0, name=EVIL, snippet=EVIL, notes=[COVERAGE_NOTE]),   # strict tests audit the note
]


@pytest.fixture(scope="module")
def db_path(tmp_path_factory):
    path = tmp_path_factory.mktemp("dash") / "results.db"
    con = store.connect(path)
    run = store.new_run(con, notes="synthetic test run")
    for s in SITES:
        store.save_site(con, run, s)
    con.close()
    return path


@pytest.fixture(scope="module")
def run_id(db_path):
    return store.list_runs(store.connect_readonly(db_path))[0]["run_id"]


@pytest.fixture(scope="module")
def client(db_path):
    return TestClient(create_app(db_path), base_url="http://127.0.0.1")


# ---------------------------------------------------------------- step 4: shell, runs list, security
def test_runs_list(client, run_id):
    r = client.get("/")
    assert r.status_code == 200
    assert f'href="/runs/{run_id}"' in r.text and "Audit with WCAG 2.1 AA checks" in r.text
    assert "synthetic test run" not in r.text                        # B7: stored notes are not shown
    assert "Prepared by" not in r.text and "Project " + "team" not in r.text and "Institution" not in r.text   # no credits block


def test_security_headers_on_every_response(client):
    for path in ("/", "/static/report.css", "/does-not-exist"):
        r = client.get(path)
        for k, v in SECURITY_HEADERS.items():
            assert r.headers[k] == v, (path, k)


def test_pages_have_no_inline_script_or_style(client):
    """Strict CSP: only the app's own /static files, so pages must not rely on inline code."""
    html = client.get("/").text
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html)
    assert "<style" not in html and ' style="' not in html
    assert not re.search(r'(src|href)="https?://', html)          # nothing loaded from the internet


def test_unknown_host_is_rejected(db_path):
    """Trusted-host check: a page served under another name (DNS rebinding) gets nothing."""
    evil = TestClient(create_app(db_path), base_url="http://attacker.example")
    assert evil.get("/").status_code == 400


def test_static_files(client):
    assert client.get("/static/theme.css").headers["content-type"].startswith("text/css")
    assert "--accent" in client.get("/static/theme.css").text
    assert client.get("/static/report.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/static/../store.py").status_code == 404
    assert client.get("/static/secret.txt").status_code == 404


def test_404_page_is_html_and_escaped(client):
    r = client.get("/nothing<b>here")
    assert r.status_code == 404 and "Page not found" in r.text
    assert "<b>here" not in r.text


def test_missing_database_fails_fast(tmp_path):
    with pytest.raises(FileNotFoundError):
        create_app(tmp_path / "missing.db")


def test_dashboard_never_writes(db_path, client):
    before = db_path.stat().st_mtime_ns
    for path in ("/", "/static/theme.css", "/x"):
        client.get(path)
    assert db_path.stat().st_mtime_ns == before


# ---------------------------------------------------------------- step 5: run overview
def test_run_overview_figures_chart_and_sites(client, run_id):
    html = client.get(f"/runs/{run_id}").text
    assert "Median site score by sector" in html
    for sector in ("Regulated finance", "Government", "Commercial"):    # B7: plain labels
        assert f">{sector} <" in html or f">{sector}<" in html
    assert "(n = 3)" in html and "(n = 2)" in html                      # finance 3 sites, government 2
    assert ">61.0<" in html                                            # median of 55, 61, 70
    assert html.count(f'href="/runs/{run_id}/sites/') == len(SITES)


def test_sector_filter_and_sort(client, run_id):
    html = client.get(f"/runs/{run_id}", params={"sector": "government", "sort": "name"}).text
    assert "Showing 2 of 6 sites in Government" in html
    assert html.index("Site gov1") < html.index("Site gov2")
    assert '/sites/bank1"' not in html


def test_study_panel_compares_chosen_sectors(client, run_id):
    html = client.get(f"/runs/{run_id}", params={"a": "government", "b": "regulated_finance"}).text
    assert "Government <span class=\"muted\">vs</span> Regulated finance" in html
    assert "Cliff's delta" in html and "2 vs 3" in html
    assert "Small groups" in html                                     # n < 15 warning shown


def test_study_panel_with_tiny_group_shows_note(client, run_id):
    html = client.get(f"/runs/{run_id}", params={"a": "commercial", "b": "government"}).text
    assert "Needs at least 2 sites per group" in html


def test_unknown_run_is_404(client):
    assert client.get("/runs/run-nope").status_code == 404
    assert client.get("/runs/run-nope/findings").status_code == 404


# ---------------------------------------------------------------- step 6: site page
def test_site_page_reuses_report_components(client, run_id):
    r = client.get(f"/runs/{run_id}/sites/bank1")
    assert r.status_code == 200
    html = r.text
    assert '<h1 id="h-bank1">Site bank1</h1>' in html
    assert 'class="ring' in html and "Keyboard journeys" in html and "Findings by rule" in html
    assert "image-alt" in html and "3 instances" in html
    assert client.get(f"/runs/{run_id}/sites/nope").status_code == 404


def test_site_page_shows_page_notes(client, run_id):
    assert "<strong>Note:</strong> " + COVERAGE_NOTE in client.get(f"/runs/{run_id}/sites/evil").text
    assert "<strong>Note:</strong>" not in client.get(f"/runs/{run_id}/sites/bank1").text


def test_untrusted_content_is_escaped_everywhere(client, run_id):
    for path in (f"/runs/{run_id}", f"/runs/{run_id}/sites/evil", f"/runs/{run_id}/findings?site=evil"):
        html = client.get(path).text
        assert EVIL not in html, path
        assert "&lt;script&gt;" in html, path


# ---------------------------------------------------------------- step 7: findings list + detail
def _count(html):
    m = re.search(r"of (\d+) finding", html)
    return int(m.group(1)) if m else 0


def test_findings_filters(client, run_id):
    base = f"/runs/{run_id}/findings"
    total = _count(client.get(base).text)
    assert total == sum(len(p.findings) for s in SITES for p in s.pages)          # 3+1 + 5*(1+1) = 14
    assert _count(client.get(base, params={"outcome": "needs_review"}).text) == len(SITES)
    assert _count(client.get(base, params={"site": "bank1"}).text) == 4
    assert _count(client.get(base, params={"impact": "critical", "site": "bank1"}).text) == 3
    assert _count(client.get(base, params={"wcag": "1.1.1"}).text) == 8
    assert _count(client.get(base, params={"wcag": "1.1"}).text) == 0          # whole criterion only
    assert "No findings match" in client.get(base, params={"rule": "nope"}).text


def test_findings_pagination(client, run_id, monkeypatch):
    from accessaudit import config
    monkeypatch.setattr(config, "DASHBOARD_PAGE_SIZE", 5)
    base = f"/runs/{run_id}/findings"
    p1 = client.get(base).text
    assert "Showing 1–5 of 14" in p1 and "Page 1 of 3" in p1 and 'rel="next"' in p1
    p3 = client.get(base, params={"page": 3}).text
    assert "Showing 11–14 of 14" in p3 and 'rel="next"' not in p3
    assert "Page 3 of 3" in client.get(base, params={"page": 99}).text          # clamped, not an error
    assert client.get(base, params={"page": 0}).status_code == 422             # invalid input rejected


def test_finding_detail(client, run_id):
    html = client.get(f"/runs/{run_id}/findings").text
    fid = re.search(rf'href="/runs/{run_id}/findings/(\d+)">image-alt', html).group(1)
    d = client.get(f"/runs/{run_id}/findings/{fid}")
    assert d.status_code == 200
    assert "1.1.1 Non-text Content" in d.text and "pending verification" in d.text
    assert "Suggested fix" in d.text and "Verified" in d.text
    from accessaudit import guidance
    assert f"<strong>Who is affected:</strong> {guidance.who('image-alt', ['1.1.1'])}" in d.text      # U6
    assert f"<strong>How to fix:</strong> {guidance.how('image-alt')}" in d.text.replace("&#34;", '"')
    assert "<dfn>Violation</dfn>" in d.text                                                          # U7 glossary
    assert client.get(f"/runs/{run_id}/findings/999999").status_code == 404
    assert client.get(f"/runs/{run_id}/findings/abc").status_code == 422


def test_all_pages_have_no_inline_code(client, run_id):
    for path in (f"/runs/{run_id}", f"/runs/{run_id}/sites/bank1", f"/runs/{run_id}/findings"):
        html = client.get(path).text
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), path
        assert "<style" not in html and ' style="' not in html, path


def test_study_defaults_to_the_two_largest_sectors(client, run_id):
    html = client.get(f"/runs/{run_id}").text
    assert "Regulated finance <span class=\"muted\">vs</span> Government" in html     # 3 and 2 sites


# ---------------------------------------------------------------- in a real browser (strict dogfood)
@pytest.fixture(scope="module")
def live(demo_site, tmp_path_factory):
    """Real server on a free 127.0.0.1 port: demo audit + synthetic multi-sector sites in one run."""
    import socket
    import threading
    import time

    import uvicorn
    path = tmp_path_factory.mktemp("live") / "results.db"
    con = store.connect(path)
    run = store.new_run(con, notes="browser test")
    for s in [demo_site] + SITES:
        store.save_site(con, run, s)
    fid = con.execute("SELECT rowid FROM findings WHERE run_id=? AND rule_id='IN-LANG-01' LIMIT 1", (run,)).fetchone()[0]
    con.close()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(path), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    base = f"http://127.0.0.1:{port}"
    pages = {"runs": "/", "run": f"/runs/{run}", "site": f"/runs/{run}/sites/{demo_site.site_id}",
             "evil": f"/runs/{run}/sites/evil", "findings": f"/runs/{run}/findings",
             "finding": f"/runs/{run}/findings/{fid}", "404": "/nope"}
    yield base, pages
    server.should_exit = True
    thread.join(timeout=5)


def _audit(browser, url, **ctx_kw):
    from accessaudit import india_rules
    from accessaudit.axe_runner import run_axe
    block_js = ctx_kw.pop("block_js", False)
    forced = ctx_kw.pop("forced", None)
    ctx = browser.new_context(**{"viewport": {"width": 1366, "height": 800}, **ctx_kw})
    if block_js:   # JavaScript "off" for the page, while axe can still be injected by the test
        ctx.route("**/static/*.js", lambda route: route.abort())
    pg = ctx.new_page()
    pg.goto(url)
    if forced:
        pg.evaluate("t => document.documentElement.setAttribute('data-theme', t)", forced)
    pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    f, _, _, _ = run_axe(pg, url)
    f += india_rules.evaluate(india_rules.collect(pg), url)
    bad = [(x.outcome, x.rule_id, x.selector) for x in f if x.outcome in ("violation", "advisory")]
    width = pg.evaluate("document.documentElement.scrollWidth")
    ctx.close()
    return bad, width


ALL_PAGES = ["runs", "run", "site", "evil", "findings", "finding", "404"]


@pytest.mark.browser
@pytest.mark.parametrize("name", ALL_PAGES)
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_dashboard_page_is_accessible(browser, live, name, scheme):
    base, pages = live
    bad, _ = _audit(browser, base + pages[name], color_scheme=scheme)
    assert bad == [], (name, scheme, bad)


@pytest.mark.browser
@pytest.mark.parametrize("name", ["run", "site", "findings", "finding"])
@pytest.mark.parametrize("condition", ["phone-320", "no-js", "forced-dark"])
def test_dashboard_pages_in_hard_conditions(browser, live, name, condition):
    base, pages = live
    kw = {"phone-320": {"viewport": {"width": 320, "height": 640}},
          "no-js": {"block_js": True, "color_scheme": "dark"},
          "forced-dark": {"forced": "dark", "color_scheme": "light"}}[condition]
    bad, width = _audit(browser, base + pages[name], **kw)
    assert bad == [], (name, condition, bad)
    if condition == "phone-320":
        assert width <= 320, (name, width)                       # WCAG 1.4.10 reflow


@pytest.mark.browser
@pytest.mark.parametrize("width", [320, 399, 600, 1366])
def test_run_tiles_fit_on_one_line_and_size_to_their_row(browser, live, width):
    """Every tile's big value (e.g. "68.5 / 100") stays on one line inside the card's padding; the journeys tile's
    value is a bare number. Tiles in the same row share a height (grid stretch), but never take the height of a
    taller tile in another row: in one column (below 400 px) each tile is only as tall as its own content."""
    base, pages = live
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    pg = ctx.new_page()
    pg.goto(base + pages["run"])
    tiles = pg.evaluate("""() => [...document.querySelectorAll('ul.kpis > li.kpi')].map(li => {
        const v = li.querySelector('.v'), card = li.getBoundingClientRect(), cs = getComputedStyle(li);
        const r = document.createRange(); r.selectNodeContents(v); const box = r.getBoundingClientRect();
        const kids = [...li.children].map(c => c.getBoundingClientRect());
        const content = Math.max(...kids.map(k => k.bottom)) - Math.min(...kids.map(k => k.top));
        const frame = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + parseFloat(cs.borderTopWidth)
                      + parseFloat(cs.borderBottomWidth);
        return {value: v.innerText, top: Math.round(card.top), height: card.height, needed: content + frame,
                lines: Math.round(box.height / parseFloat(getComputedStyle(v).lineHeight)),
                inside: box.right <= card.right - parseFloat(cs.paddingRight) + 0.5 && box.left >= card.left,
                journeys: li.innerText.includes('Keyboard journeys')};
    })""")
    assert len(tiles) >= 5
    for tile in tiles:
        assert tile["lines"] == 1 and tile["inside"], (width, tile)
    assert next(x for x in tiles if x["journeys"])["value"].strip().isdigit()
    rows: dict[int, list[float]] = {}
    for tile in tiles:
        rows.setdefault(tile["top"], []).append(tile["height"])
    for top, heights in rows.items():                                    # same row: one height
        assert max(heights) - min(heights) < 1, (width, top, heights)
    for tile in tiles:                    # no tile taller than its own row needs (nothing copied from other rows)
        row_need = max(x["needed"] for x in tiles if x["top"] == tile["top"])
        assert tile["height"] <= row_need + 1, (width, tile)
    if width < 400:
        assert len(rows) == len(tiles)                                   # one column
        for tile in tiles:
            assert tile["height"] <= tile["needed"] + 1, (width, tile)   # only as tall as its own content
        assert tiles[0]["height"] < 120, tiles[0]                         # the "68.5 / 100" score tile
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("name", ALL_PAGES)
def test_dashboard_reflows_at_320_px_with_a_wide_font(browser, live, name):
    """CI's Linux fonts are wider than macOS's: a label that cannot wrap fits locally and overflows there. A wide
    monospace font with extra letter spacing, forced on every element, makes the local run stricter than CI."""
    base, pages = live
    ctx = browser.new_context(viewport={"width": 320, "height": 640}, bypass_csp=True)
    pg = ctx.new_page()
    pg.goto(base + pages[name])
    pg.add_style_tag(content="* { font-family: \"Courier New\", monospace !important; letter-spacing: 0.12em !important; }")
    pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    width = pg.evaluate("document.documentElement.scrollWidth")
    ctx.close()
    assert width <= 320, (name, width)


@pytest.mark.browser
def test_filters_work_by_keyboard_without_javascript(browser, live):
    base, pages = live
    ctx = browser.new_context(java_script_enabled=False)
    pg = ctx.new_page()
    pg.goto(base + pages["findings"])
    # Path 1: choose in the dropdown, Tab to "Apply", press Enter. (Enter *on* a <select> is not form
    # submission in the HTML standard - it submits on macOS Chromium but not on Linux, so the tests never rely on it.)
    pg.get_by_label("Outcome").select_option("needs_review")
    pg.get_by_label("Outcome").focus()
    for _ in range(10):
        pg.keyboard.press("Tab")
        if pg.evaluate("document.activeElement.textContent.trim()") == "Apply":
            break
    with pg.expect_navigation():
        pg.keyboard.press("Enter")
    assert "outcome=needs_review" in pg.url
    assert "Showing 1–" in pg.locator("#count").inner_text()
    assert pg.locator("tbody .badge.outcome-needs_review").count() == pg.locator("tbody tr").count() > 0
    # Path 2: Enter inside a text field submits the form (implicit submission).
    pg.get_by_label("WCAG criterion").fill("1.1.1")
    with pg.expect_navigation():
        pg.get_by_label("WCAG criterion").press("Enter")
    assert "wcag=1.1.1" in pg.url and "outcome=needs_review" in pg.url     # earlier choice kept
    ctx.close()


@pytest.mark.browser
def test_keyboard_focus_is_always_visible(browser, live):
    base, pages = live
    ctx = browser.new_context(viewport={"width": 1366, "height": 800})
    pg = ctx.new_page()
    pg.goto(base + pages["run"])
    pg.keyboard.press("Tab")
    assert pg.evaluate("document.activeElement.className") == "skip"
    for _ in range(15):
        pg.keyboard.press("Tab")
        info = pg.evaluate("(() => { const e = document.activeElement, s = getComputedStyle(e);"
                           " return [e.tagName, s.outlineStyle, s.outlineWidth, !!e.closest('.seg')]; })()")
        assert info[3] or (info[1] != "none" and info[2] != "0px"), info
    ctx.close()


@pytest.mark.browser
def test_csp_blocks_nothing_we_need(browser, live):
    """With the strict CSP active, the page loads without console CSP errors and the theme switch works."""
    base, pages = live
    ctx = browser.new_context()
    pg = ctx.new_page()
    errors = []
    pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    pg.goto(base + pages["site"])
    pg.get_by_role("radio", name="Dark").check()
    assert pg.evaluate("document.documentElement.dataset.theme") == "dark"
    pg.locator('.ftools input[value="violation"]').uncheck()        # report.js filter works here too
    assert "Showing" in pg.locator(".fstatus").inner_text()
    assert errors == [], errors
    ctx.close()


def test_baseline_runs_are_labelled_in_the_dashboard(tmp_path):
    path = tmp_path / "two.db"
    con = store.connect(path)
    ours, base = store.new_run(con), store.new_run(con, tool="axe-plain")
    for run in (ours, base):
        store.save_site(con, run, SITES[0])
    con.close()
    c = TestClient(create_app(path), base_url="http://127.0.0.1")
    assert c.get("/").text.count("Plain axe-core (baseline)") == 1
    assert "Baseline run · plain axe-core" in c.get(f"/runs/{base}").text
    assert "Baseline run" not in c.get(f"/runs/{ours}").text


# ---------------------------------------------------------------- privacy hardening
def test_telemetry_is_off_even_if_the_environment_asks_for_it(db_path, monkeypatch):
    """FastAPI can auto-export OpenTelemetry data when OTEL_* variables are set. Ours must not: with an endpoint
    configured the dashboard still starts (no exporter is created) and all telemetry switches are off."""
    from accessaudit.dashboard import NO_TELEMETRY
    assert NO_TELEMETRY == {"auto_configure": False, "tracing": False, "metrics": False, "logs": False}
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.test:4318")
    app = create_app(db_path)
    for key, value in NO_TELEMETRY.items():
        assert app._telemetry[key] is value, key
    with TestClient(app, base_url="http://127.0.0.1") as c:      # runs startup/shutdown (lifespan) too
        assert c.get("/").status_code == 200
    from fastapi.telemetry import _runtime
    assert _runtime._owned == [] and _runtime._configured == []   # nothing was set up to export


def test_serve_binds_to_loopback_only(db_path, monkeypatch, capsys):
    """`accessaudit serve` must listen on 127.0.0.1 only, and there is no option to change that."""
    import uvicorn

    from accessaudit.cli import main as cli
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: seen.update(kw))
    assert cli(["serve", str(db_path), "--port", "8799"]) == 0
    assert seen["host"] == "127.0.0.1" and seen["port"] == 8799
    with pytest.raises(SystemExit):                              # argparse rejects an unknown --host option
        cli(["serve", str(db_path), "--host", "0.0.0.0"])
    assert "unrecognized arguments" in capsys.readouterr().err


# ---------------------------------------------------------------- B6: consistency with the paper (primary analysis)
def _with_journeys(site, statuses):
    from accessaudit.scoring import site_summary
    site.journeys = [JourneyResult(goal=f"Goal {i}", url=site.pages[0].url, status=st, reason="r", tabs_used=1)
                     for i, st in enumerate(statuses)]
    site.summary = site_summary(site.pages, site.journeys)
    return site


@pytest.fixture(scope="module")
def repl_client(tmp_path_factory):
    """Original sites in three sectors, one replacement site in regulated finance with a low score."""
    sites = [_with_journeys(_site("fin1", "regulated_finance", 60.0), ["completed", "blocked", "not_found"]),
             _site("fin2", "regulated_finance", 70.0), _site("fin3", "regulated_finance", 80.0),
             _site("gov1", "government", 40.0), _site("gov2", "government", 50.0),
             _site("com1", "commercial", 65.0), _site("com2", "commercial", 75.0),
             _with_journeys(_site("fin4", "regulated_finance", 10.0), ["not_found", "not_found"])]
    sites[-1].replaces = "fin0"
    path = tmp_path_factory.mktemp("repl") / "results.db"
    con = store.connect(path)
    run = store.new_run(con)
    for s in sites:
        store.save_site(con, run, s)
    con.close()
    return TestClient(create_app(path), base_url="http://127.0.0.1"), run, sites


def test_sector_comparison_defaults_to_the_primary_analysis(repl_client):
    from accessaudit.analysis import originals, rq2_table, score_groups
    from accessaudit.labels import num
    c, run, sites = repl_client
    html = c.get(f"/runs/{run}").text
    assert "original sites only (primary analysis)" in html and "Holm-adjusted p" in html
    for row in rq2_table(score_groups(originals(sites))):          # the same tests and numbers as the analysis
        assert f"{row['n_a']} vs {row['n_b']}" in html
        assert f">{num(row['p_holm'], 'p_holm')}<" in html
    assert "3 vs 2" in html and "4 vs 2" not in html


def test_replacement_sites_are_marked_and_included_only_on_request(repl_client):
    from accessaudit.analysis import rq2_table, score_groups
    from accessaudit.labels import num
    c, run, sites = repl_client
    default = c.get(f"/runs/{run}").text
    assert default.count("Replacement site</span>") == 0                     # off: original sites only
    assert "Showing the 7 original sites (primary analysis)." in default and "/sites/fin4" not in default
    assert "7 pages audited" in default
    assert 'name="repl" value="1">' in default
    every = c.get(f"/runs/{run}", params={"repl": "1"}).text
    assert "replacement sites included (sensitivity analysis)" in every and "4 vs 2" in every
    assert every.count("Replacement site</span>") == 1                          # on: marked rows
    note = lambda html: re.findall(r'<p class="result-count">([^<]*)</p>', html)   # noqa: E731
    assert note(default) == ["Showing the 7 original sites (primary analysis)."]   # one line each, from the data
    assert note(every) == ["Showing 8 sites, including 1 replacement (marked)."]
    assert "this run also has" not in default and "Showing all sites" not in every
    assert f">{num(rq2_table(score_groups(sites))[0]['p_holm'], 'p_holm')}<" in every
    assert "8 pages audited" in every


def test_run_summary_counts_violations_pages_and_sites_reached_without_x_of_y(tmp_path):
    path = tmp_path / "reach.db"
    con = store.connect(path)
    run = store.new_run(con)
    for s in (_site("a1", "government", 70.0, n_crit=2), _site("a2", "government", 60.0)):
        store.save_site(con, run, s)
    unreached = _site("a3", "government", 50.0)
    unreached.pages = [p for p in unreached.pages if p.status != "ok"]          # no audited page
    unreached.summary = site_summary(unreached.pages, unreached.journeys)
    store.save_site(con, run, unreached)
    con.close()
    c = TestClient(create_app(path), base_url="http://127.0.0.1")
    html = c.get(f"/runs/{run}").text
    headline = re.search(r'<p class="headline">([^<]*)</p>', html).group(1)
    assert headline == "3 WCAG 2.1 AA violations found on 2 audited pages across 2 sites."
    assert " of " not in headline
    assert "2<small> sites</small>" in html                                  # the tile counts the sites reached too


def test_sites_note_counts_come_from_the_sites_shown():
    from types import SimpleNamespace as S
    from accessaudit.dashboard import sites_note
    orig, repl = S(replaces=None), S(replaces="x")
    assert sites_note([orig] * 39, 39, False, True) == "Showing the 39 original sites (primary analysis)."
    assert sites_note([orig] * 39 + [repl], 40, True, True) == "Showing 40 sites, including 1 replacement (marked)."
    assert sites_note([orig, repl, repl], 9, True, True, "government") == \
        "Showing 3 of 9 sites in Government, including 2 replacements (marked)."
    assert sites_note([orig] * 2, 6, False, True, "government") == \
        "Showing 2 of the 6 original sites in Government (primary analysis)."
    assert sites_note([orig], 1, False, False) == "Showing 1 site."


def test_score_tiles_keep_the_score_and_its_scale_on_one_line(client, run_id):
    html = client.get(f"/runs/{run_id}").text
    assert re.search(r'<span class="nowrap">\d+\.\d<small> / 100</small></span>', html)


def test_wcag_22_criteria_carry_their_version():
    from accessaudit.labels import wcag_list
    assert wcag_list(["1.1.1", "2.5.8"]) == "1.1.1, 2.5.8 (2.2)"
    assert wcag_list("2.4.7,2.4.11") == "2.4.7, 2.4.11 (2.2)"                 # stored as comma-separated text
    assert wcag_list([]) == "" and wcag_list("") == ""


def test_journey_tile_counts_goal_found_and_not_found_apart(repl_client):
    c, run, _ = repl_client
    html = c.get(f"/runs/{run}").text      # originals: fin1 has completed, blocked, not found; 6 more completed
    assert '<span class="v">7</span><span class="k">Keyboard journeys completed, of 8 journeys where the goal was found' in html
    assert "Goal not found on 1 more journey" in html                     # the replacement's 2 are not counted
    assert "Goal not found on 3 more journeys" in c.get(f"/runs/{run}", params={"repl": "1"}).text


def test_pages_audited_has_one_stated_definition(client, run_id):
    from accessaudit.guidance import GLOSSARY
    html = client.get(f"/runs/{run_id}").text
    assert "<dfn>Pages audited</dfn>: " + dict(GLOSSARY)["Pages audited"] in html
    assert 'name="repl"' not in html                                       # no replacement sites, no option


# ---------------------------------------------------------------- B7: dashboard polish
def test_runs_show_a_plain_description_and_a_partial_baseline_is_labelled(tmp_path):
    path = tmp_path / "three.db"
    con = store.connect(path)
    ours = store.new_run(con, notes="Built by scripts/x.py (option A, P5 approved).")
    for s in SITES:
        store.save_site(con, ours, s)
    partial = store.new_run(con, tool="axe-plain", notes="Plain axe-core baseline (option A: identical loading).")
    store.save_site(con, partial, SITES[0])
    full = store.new_run(con, tool="axe-plain", notes="Plain axe-core baseline (option A: identical loading).")
    for s in SITES:
        store.save_site(con, full, s)
    con.close()
    c = TestClient(create_app(path), base_url="http://127.0.0.1")
    runs = c.get("/").text
    for leak in ("scripts/", ".py", "option A", "P5"):
        assert leak not in runs
    assert runs.count("Partial baseline (stopped)") == 1 and runs.count("Plain axe-core (baseline)") == 1
    assert "stopped before every site was checked" in runs and "rules 1.0" in runs     # no recorded version: 1.0
    assert "Partial baseline (stopped) · plain axe-core" in c.get(f"/runs/{partial}").text
    assert "Baseline run · plain axe-core" in c.get(f"/runs/{full}").text
    assert "option A" not in c.get(f"/runs/{ours}").text


def test_site_names_title_case_for_display_only():
    from functools import partial

    from accessaudit.labels import display_name
    generic = partial(display_name, abbreviations=frozenset())              # generic rules only, no local file
    assert generic("RIVERSIDE BANK OF TESTLAND") == "Riverside Bank of Testland"   # made-up names only
    assert generic("XYZ BANK LTD.") == "XYZ Bank Ltd."                      # no vowel: initialism kept; "Ltd" is a word
    assert generic("ACME SERVICES LIMITED") == "Acme Services Limited"      # an initialism with vowels needs the list
    assert display_name("ACME SERVICES LIMITED", frozenset({"ACME"})) == "ACME Services Limited"
    assert generic("Rivers, Forests and Testing") == "Rivers, Forests and Testing"   # mixed case: unchanged
    assert generic("Site bank1") == "Site bank1"                            # mixed case: unchanged


def test_sample_specific_initialisms_are_read_from_a_local_file_only(tmp_path):
    from accessaudit import config
    from accessaudit.labels import local_abbreviations
    f = tmp_path / "abbr.txt"
    f.write_text("# local list\nacme\n  OTA  # trailing comment\n\n", encoding="utf-8")
    assert local_abbreviations(f) == {"ACME", "OTA"}
    assert local_abbreviations(tmp_path / "missing.txt") == frozenset()     # no file: generic rules only
    assert config.NAME_ABBREVIATIONS_FILE.startswith("data/")               # git-ignored, never in tracked code
    assert not hasattr(config, "NAME_ABBREVIATIONS")


def test_site_names_sorted_and_shown_in_title_case_while_data_is_unchanged(tmp_path):
    path = tmp_path / "names.db"
    con = store.connect(path)
    run = store.new_run(con)
    for sid, name in (("b", "beta Portal"), ("a", "ALPHA BANK OF TESTING"), ("c", "Gamma")):
        store.save_site(con, run, _site(sid, "government", 70.0, name=name))
    con.close()
    c = TestClient(create_app(path), base_url="http://127.0.0.1")
    findings = c.get(f"/runs/{run}/findings").text
    sel = findings[findings.index('id="f-site"'):]
    sel = sel[:sel.index("</select>")]
    assert re.findall(r'<option value="(\w)"', sel) == ["a", "b", "c"]    # Alpha, beta, Gamma: case-insensitive
    assert ">Alpha Bank of Testing<" in sel
    assert "Alpha Bank of Testing" in c.get(f"/runs/{run}").text
    assert '<h1 id="h-a">Alpha Bank of Testing</h1>' in c.get(f"/runs/{run}/sites/a").text
    con = store.connect_readonly(path)
    assert con.execute("SELECT name FROM sites WHERE site_id='a'").fetchone()[0] == "ALPHA BANK OF TESTING"


def test_site_page_titles_the_needs_review_list_plainly(client, run_id):
    html = client.get(f"/runs/{run_id}/sites/bank1").text
    assert "Could not be decided automatically" in html
    findings = html.split('class="findings"')[1].split("Terms used on these pages")[0]
    assert ">Needs review<" not in findings and "Could not be decided automatically" in findings


def test_is17802_tag_names_the_mapping(client, run_id):
    fid = re.search(rf'/runs/{run_id}/findings/(\d+)"', client.get(f"/runs/{run_id}/findings").text).group(1)
    for html in (client.get(f"/runs/{run_id}/findings/{fid}").text, client.get(f"/runs/{run_id}/sites/bank1").text):
        assert re.search(r"IS 17802 9\.[0-9.]+ \(mapped via EN 301 549\) · pending verification", html)


def test_runs_list_counts_original_sites_like_the_run_page(repl_client):
    c, run, sites = repl_client
    runs = c.get("/").text
    assert "7 <span class=\"muted\">+ 1 replacement</span>" in runs
    row = runs[runs.index(f'href="/runs/{run}"'):]
    assert '<td class="num">7</td>' in row[:row.index("</tr>")]                 # pages audited, originals only
