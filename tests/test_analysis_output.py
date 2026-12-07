"""B6 outputs: analysis.html, manifest.json, CSV and SVG files, the `analyse` command, and the strict
accessibility tests the report also passes (demo site and synthetic .test data only)."""
import re
from pathlib import Path

import pytest

from accessaudit import analysis, cli, store
from test_analysis import _ours_and_plain, pdf_sites, save, study_sites
from test_report import CLOCK, _open, _violations

KEY = "test-key-only"


def _db_with_everything(tmp_path):
    """Wave 1 + its plain-axe baseline + wave 2 of the same made-up sites."""
    db = tmp_path / "all.db"
    ours, plain = _ours_and_plain()
    w1 = save(db, ours)
    base = save(db, plain, tool="axe-plain")
    w2 = save(db, _ours_and_plain()[0])
    return db, w1, base, w2


def _files(out: Path) -> dict[str, bytes]:
    return {str(p.relative_to(out)): p.read_bytes() for p in sorted(out.rglob("*")) if p.is_file()}


def test_all_outputs_are_written_and_reproducible(tmp_path):
    db, w1, base, w2 = _db_with_everything(tmp_path)
    a = analysis.run_analysis(db, tmp_path / "a", run=w1, baseline=base, wave2=w2, key=KEY)
    analysis.run_analysis(db, tmp_path / "b", run=w1, baseline=base, wave2=w2, key=KEY)
    fa, fb = _files(tmp_path / "a"), _files(tmp_path / "b")
    assert fa == fb                                                          # byte-identical: no generation time
    assert {"analysis.html", "manifest.json", "tables/T6_baseline.csv", "tables/T7_waves.csv",
            "figures/F6_score_change.svg"} <= set(fa)
    assert len(a["tables"]) == 11 and len(a["figures"]) == 6


def test_default_outputs_are_pseudonymised_and_carry_no_clock_time(tmp_path):
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "o", run=w1, baseline=base, wave2=w2, key=KEY)
    for name, data in _files(tmp_path / "o").items():
        text = data.decode("utf-8")
        assert "fin1" not in text and "gov1" not in text and ".test" not in text, name
        assert w1 not in text and base not in text, name                    # run ids contain the clock time
        assert not CLOCK.search(re.sub(r"<style>.*?</style>|<script>.*?</script>", "", text, flags=re.S)), name
    assert store.pseudonym("fin1", KEY) in (tmp_path / "o" / "tables" / "T4b_blocked_on_clean_pages.csv").read_text()


def test_pdf_urls_never_reach_the_analysis_outputs(tmp_path):
    db = tmp_path / "pdf.db"
    save(db, pdf_sites())
    analysis.run_analysis(db, tmp_path / "o", key=KEY)
    for name, data in _files(tmp_path / "o").items():
        assert b".pdf" not in data and b"kyc-form-private" not in data, name
    t1 = (tmp_path / "o" / "tables" / "T1_rq1_finance.csv").read_text()
    assert "PDF tagging rate (%),50.0," in t1


def test_site_ids_mode_is_marked_private(tmp_path):
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "p", run=w1, baseline=base, wave2=w2, site_ids=True)
    html = (tmp_path / "p" / "analysis.html").read_text()
    assert 'class="notice" role="note"' in html and "Private analysis." in html
    manifest = (tmp_path / "p" / "manifest.json").read_text()
    assert '"pseudonymised": false' in manifest and w1 in manifest
    assert "fin1" in (tmp_path / "p" / "tables" / "T4b_blocked_on_clean_pages.csv").read_text()
    analysis.run_analysis(db, tmp_path / "q", run=w1, key=KEY)
    assert "Private analysis." not in (tmp_path / "q" / "analysis.html").read_text()


def test_cli_analyse_refuses_without_key_and_for_an_unpaired_baseline(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("ACCESSAUDIT_PSEUDONYM_KEY", raising=False)
    db = tmp_path / "r.db"
    save(db, study_sites())
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "o")]) == 2
    assert "Set ACCESSAUDIT_PSEUDONYM_KEY" in capsys.readouterr().err and not (tmp_path / "o").exists()
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", KEY)
    other = study_sites()
    other[0].pages = other[0].pages[:1]                # a shared site with a page missing: still refused (T6 rule)
    save(db, other, tool="axe-plain")
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "o")]) == 2
    assert "does not cover the same pages" in capsys.readouterr().err
    assert cli.main(["analyse", str(tmp_path / "missing.db")]) == 2


def test_cli_analyse_writes_everything(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", KEY)
    db = tmp_path / "r.db"
    save(db, study_sites())
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "o")]) == 0
    assert "9 tables, 5 figures" in capsys.readouterr().out
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "p"), "--site-ids"]) == 0
    assert "Private analysis" in capsys.readouterr().err


def test_cli_analyse_baseline_pages_and_no_baseline(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", KEY)
    db = tmp_path / "r.db"
    ours, plain = _ours_and_plain(extra_axe_in_plain=True)               # one page where the shared rules differ
    w1, base = save(db, ours), save(db, plain, tool="axe-plain")
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "o")]) == 2
    assert "--baseline-pages matching" in capsys.readouterr().err and not (tmp_path / "o").exists()
    for mode, sentence in (("matching", "Primary comparison: the 2 pages"), ("all", "Sensitivity analysis: all 3 pages")):
        assert cli.main(["analyse", str(db), "--out", str(tmp_path / mode), "--run", w1, "--baseline", base,
                         "--baseline-pages", mode]) == 0
        assert sentence in (tmp_path / mode / "analysis.html").read_text()
        assert f'"baseline_pages": "{mode}"' in (tmp_path / mode / "manifest.json").read_text()
        assert (tmp_path / mode / "tables" / "T6_baseline.csv").exists()
    t6 = (tmp_path / "matching" / "tables" / "T6_baseline.csv").read_text()
    assert "pages left out: shared axe rules differ between the runs,1," in t6
    capsys.readouterr()
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "n"), "--no-baseline"]) == 0
    assert "10 tables" not in capsys.readouterr().out and not (tmp_path / "n" / "tables" / "T6_baseline.csv").exists()
    assert "left out of this analysis" in (tmp_path / "n" / "analysis.html").read_text()
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "x"), "--no-baseline", "--baseline", base]) == 2
    assert "not both" in capsys.readouterr().err


def test_analysis_runs_without_scipy(tmp_path, monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "scipy", None)
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    db = tmp_path / "r.db"
    save(db, study_sites())
    analysis.run_analysis(db, tmp_path / "o", key=KEY)
    assert '"scipy": "absent"' in (tmp_path / "o" / "manifest.json").read_text()
    assert "scipy not installed" in (tmp_path / "o" / "tables" / "T2_rq2_sector_tests.csv").read_text()


# ---------------------------------------------------------------- strict accessibility (browser)
@pytest.fixture(scope="module")
def pages(demo_site, tmp_path_factory):
    """Two variants: the demo audit plus made-up sectors (shareable), and a private one with baseline and waves."""
    root = tmp_path_factory.mktemp("analysis")
    demo_db = root / "demo.db"
    save(demo_db, [demo_site] + study_sites())
    analysis.run_analysis(demo_db, root / "demo", key=KEY)
    db, w1, base, w2 = _db_with_everything(root)
    analysis.run_analysis(db, root / "full", run=w1, baseline=base, wave2=w2, site_ids=True)
    return {"demo": (root / "demo" / "analysis.html").resolve(), "full": (root / "full" / "analysis.html").resolve()}


def _nojs(path: Path) -> Path:
    p = path.with_name(path.stem + "-nojs.html")
    p.write_text(re.sub(r"<script>.*?</script>", "", path.read_text(encoding="utf-8"), flags=re.S), encoding="utf-8")
    return p


@pytest.mark.browser
@pytest.mark.parametrize("variant", ["demo", "full"])
@pytest.mark.parametrize("scheme,forced,width,js", [
    ("light", None, 1366, True), ("dark", None, 1366, True),
    ("light", "dark", 1366, True), ("dark", "light", 1366, True),
    ("light", None, 320, True), ("dark", None, 1366, False),
])
def test_analysis_page_has_no_violations_or_advisories(browser, pages, variant, scheme, forced, width, js):
    path = pages[variant] if js else _nojs(pages[variant])
    ctx, pg = _open(browser, path, color_scheme=scheme, viewport={"width": width, "height": 800})
    if forced:
        pg.evaluate("t => document.documentElement.setAttribute('data-theme', t)", forced)
    assert _violations(pg) == [], (variant, scheme, forced, width, js)
    if width == 320:
        assert pg.evaluate("document.documentElement.scrollWidth") <= 320            # reflow, WCAG 1.4.10
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("variant", ["demo", "full"])
def test_analysis_page_in_forced_colours(browser, pages, variant):
    ctx, pg = _open(browser, pages[variant])
    pg.emulate_media(forced_colors="active")
    assert _violations(pg) == []
    assert pg.locator("svg.fig text").first.evaluate("e => getComputedStyle(e).fill") != ""
    ctx.close()


@pytest.mark.browser
def test_every_figure_has_its_table_and_the_private_notice_is_visible(browser, pages):
    ctx, pg = _open(browser, pages["full"])
    assert pg.locator(".notice").is_visible() and "Private analysis" in pg.locator(".notice").inner_text()
    for svg in pg.locator("svg.fig:not(.fig-bar)").all():
        assert svg.get_attribute("role") == "img" and svg.locator("title").count() == 1
        assert svg.locator("xpath=ancestor::section//table").count() >= 1           # same numbers as a table
    ctx.close()



@pytest.mark.browser
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [912, 1366])
def test_chart_text_is_at_least_12px_and_figures_are_spaced(browser, pages, scheme, width):
    """Wide screens: F1-F5 are SVG charts whose text renders at 12 px or more, they fit without scrolling sideways,
    and a figure, its caption and the next heading never touch."""
    ctx, pg = _open(browser, pages["full"], color_scheme=scheme, viewport={"width": width, "height": 800})
    assert pg.evaluate("document.documentElement.scrollWidth") <= width             # the page itself never scrolls
    figs = pg.locator(".figure-scroll")
    assert figs.count() >= 4
    for i in range(figs.count()):
        region = figs.nth(i)
        assert region.is_visible() and not pg.locator(".fig-narrow").nth(i).is_visible()
        assert region.evaluate("r => r.scrollWidth <= r.clientWidth"), (i, width)   # no sideways scrolling
        assert region.get_attribute("role") == "region" and region.get_attribute("tabindex") == "0"
        label = pg.locator("#" + region.get_attribute("aria-labelledby"))
        assert label.evaluate("e => e.tagName") == "FIGCAPTION" and label.inner_text().strip()
        smallest = region.evaluate("""r => {
            const svg = r.querySelector('svg'); const vb = svg.viewBox.baseVal.width;
            const scale = svg.getBoundingClientRect().width / vb;
            return Math.min(...[...svg.querySelectorAll('text')].map(t =>
                parseFloat(t.getAttribute('font-size') || svg.getAttribute('font-size')) * scale));
        }""")
        assert smallest >= 12, (i, width, smallest)
        gaps = region.evaluate("""r => {
            const fig = r.closest('figure'), cap = fig.querySelector('figcaption');
            const next = fig.nextElementSibling;
            return [cap.getBoundingClientRect().top - r.getBoundingClientRect().bottom,
                    next ? next.getBoundingClientRect().top - fig.getBoundingClientRect().bottom : 99];
        }""")
        assert gaps[0] >= 12 and gaps[1] >= 20, (i, width, gaps)
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("variant", ["demo", "full"])
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 600, 911])
def test_narrow_screens_get_html_charts_with_every_label_whole(browser, pages, variant, scheme, width):
    """Below the SVG's width the page shows each chart as an HTML list: no sideways scrolling anywhere, every label
    and value fully visible inside its figure (not clipped), text at 12 px or more, and the SVG hidden."""
    ctx, pg = _open(browser, pages[variant], color_scheme=scheme, viewport={"width": width, "height": 800})
    assert pg.evaluate("document.documentElement.scrollWidth") <= width
    lists = pg.locator(".fig-narrow")
    assert lists.count() >= 4 and lists.count() == pg.locator(".figure-scroll").count()
    for i in range(lists.count()):
        assert lists.nth(i).is_visible() and not pg.locator(".figure-scroll").nth(i).is_visible()
        bad = lists.nth(i).evaluate("""l => {
            const fig = l.closest('figure').getBoundingClientRect(), out = [];
            for (const e of l.querySelectorAll('.chart-title, .chart-label, .chart-value, .chart-list svg')) {
                const r = e.getBoundingClientRect(), size = parseFloat(getComputedStyle(e).fontSize);
                if (e.scrollWidth > e.clientWidth + 1 || r.left < fig.left || r.right > fig.right + 0.5
                    || (e.tagName !== 'svg' && size < 12)) out.push(e.className.baseVal ?? e.className);
            }
            return out;
        }""")
        assert bad == [], (variant, i, width, bad)
    ctx.close()


@pytest.mark.browser
def test_print_uses_the_svg_charts_even_on_a_narrow_page(browser, pages):
    ctx, pg = _open(browser, pages["full"], viewport={"width": 320, "height": 800})
    pg.emulate_media(media="print")
    assert pg.locator(".figure-scroll svg.fig").first.is_visible()
    assert not pg.locator(".fig-narrow").first.is_visible()
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("width", [320, 399, 600, 1366])
def test_analysis_tiles_fit_and_size_to_their_row(browser, pages, width):
    """Analysis-page tiles: the big value is on one line inside the card (the blocked-journeys tile shows a bare
    count), tiles in one row share a height, and no tile takes the height of a taller tile in another row."""
    ctx, pg = _open(browser, pages["full"], viewport={"width": width, "height": 800})
    tiles = pg.evaluate("""() => [...document.querySelectorAll('ul.tiles > li.kpi')].map(li => {
        const v = li.querySelector('.v'), card = li.getBoundingClientRect(), cs = getComputedStyle(li);
        const r = document.createRange(); r.selectNodeContents(v); const box = r.getBoundingClientRect();
        const kids = [...li.children].map(c => c.getBoundingClientRect());
        const frame = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) + parseFloat(cs.borderTopWidth)
                      + parseFloat(cs.borderBottomWidth);
        return {value: v.innerText, label: li.querySelector('.k').innerText, top: Math.round(card.top),
                height: card.height, needed: Math.max(...kids.map(k => k.bottom)) - Math.min(...kids.map(k => k.top)) + frame,
                lines: Math.round(box.height / parseFloat(getComputedStyle(v).lineHeight)),
                inside: box.right <= card.right - parseFloat(cs.paddingRight) + 0.5 && box.left >= card.left};
    })""")
    assert len(tiles) >= 3
    for tile in tiles:
        assert tile["lines"] == 1 and tile["inside"], (width, tile)
        row = [x for x in tiles if x["top"] == tile["top"]]
        assert max(x["height"] for x in row) - min(x["height"] for x in row) < 1, (width, row)
        assert tile["height"] <= max(x["needed"] for x in row) + 1, (width, tile)
    blocked = [x for x in tiles if x["label"].startswith("Blocked journeys")]
    assert blocked and blocked[0]["value"].strip().isdigit() and " of " in blocked[0]["label"]
    ctx.close()


def test_html_charts_carry_the_same_numbers_as_the_tables():
    """The narrow-screen list is built from the same rows as the SVG: every row's value and CI text (ci_text, as in
    T1-T5) appears, labels included, and nothing else is invented."""
    from markupsafe import escape
    from accessaudit import figures
    m = "verified / fixes suggested (%)"
    t5 = [{"rule_id": "image-alt", "metric": m, "estimate": 75.0, "ci_low": 60.0, "ci_high": 90.0, "n": 4,
           "n_unit": "sites"}, {"rule_id": "label", "metric": m, "estimate": 50.0, "ci_low": None, "ci_high": None,
                               "n": 1, "n_unit": "sites"}]
    html = figures.f5_fix_verification(t5, "html")
    for r in t5:
        assert r["rule_id"] in html and str(escape(figures.ci_text(r, "%"))) in html
    assert html.count("<li>") == 2 and "<text" not in html and "style=" not in html
    t4 = [{"sector": "all", "metric": f"journeys {p.replace('_', ' ')} (count)", "estimate": n}
          for p, n in zip(figures.JOURNEY_PARTS, (3, 1, 2, 0))]
    html = figures.f4_journeys(t4, "html")
    assert "completed 3, blocked 1, not found 2, error 0" in html
    t1 = [{"sector": "banking", "metric": "median site score (0-100)", "estimate": 61.5, "ci_low": 55.0,
           "ci_high": 70.0, "n": 6, "n_unit": "sites"}]
    html = figures.f1_site_scores(t1, {"banking": [50.0, 61.5, 80.0]}, "html")
    assert str(escape("median " + figures.ci_text(t1[0]))) in html


def test_f5_shows_only_rules_with_a_computed_value_and_t5_gives_the_reason():
    from accessaudit import figures
    m = "verified / fixes suggested (%)"
    t5 = [{"rule_id": "all rules", "metric": m, "estimate": 80.0, "ci_low": 70.0, "ci_high": 90.0, "n": 5, "n_unit": "sites"},
          {"rule_id": "image-alt", "metric": m, "estimate": 75.0, "ci_low": 60.0, "ci_high": 90.0, "n": 4, "n_unit": "sites"},
          {"rule_id": "IN-KYC-01", "metric": m, "estimate": None, "ci_low": None, "ci_high": None, "n": 0,
           "n_unit": "sites", "note": "no data"}]
    svg = figures.f5_fix_verification(t5)
    assert "image-alt" in svg and "IN-KYC-01" not in svg and "not computed" not in svg


def test_t5_lists_rules_without_a_value_with_their_reason(tmp_path):
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "o", run=w1, baseline=base, wave2=w2, key=KEY)
    import csv
    rows = list(csv.DictReader((tmp_path / "o" / "tables" / "T5_rq5_fix_verification.csv").open(encoding="utf-8")))
    f5 = (tmp_path / "o" / "figures" / "F5_fix_verification.svg").read_text(encoding="utf-8")
    assert any(r["metric"] == "verified / fixes suggested (%)" and not r["estimate"] for r in rows)   # a case exists
    for r in rows:
        if r["metric"] == "verified / fixes suggested (%)" and not r["estimate"]:
            assert r["note"], r["rule_id"]                                           # the reason is in T5
            assert f">{r['rule_id']}<" not in f5                                   # and not drawn in F5


def test_captions_name_each_interval_method_once_and_manifest_defines_them(tmp_path):
    import html as htmlmod
    import json
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "o", run=w1, baseline=base, wave2=w2, key=KEY)
    page = htmlmod.unescape((tmp_path / "o" / "analysis.html").read_text(encoding="utf-8"))
    captions = re.findall(r"<caption>(.*?)</caption>", page, flags=re.S)
    assert len(set(captions)) == 11                   # 11 tables (T8, T9 added); sector tables repeat their caption in each panel
    for cap in captions:
        assert cap.count("Interval:") <= 1 and cap.count("bootstrap =") <= 1 and cap.count("Wilson =") <= 1
    t1 = [c for c in captions if "Estimate, 95% CI and n per measure." in c][0]
    assert "bootstrap = 95% percentile bootstrap that resamples whole sites" in t1
    t2 = [c for c in captions if "Cliff's delta" in c][0]
    assert "resamples sites within each group" in t2
    assert json.loads((tmp_path / "o" / "manifest.json").read_text())["interval_methods"] == analysis.INTERVAL_METHODS


def test_headline_card_comes_first_and_matches_the_manifest(tmp_path):
    import json
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "o", run=w1, baseline=base, wave2=w2, key=KEY)
    import html as htmlmod
    page = htmlmod.unescape((tmp_path / "o" / "analysis.html").read_text(encoding="utf-8"))
    assert page.index('id="headlines"') < page.index('id="method"') < page.index('id="rq1"')
    for anchor in ("rq1", "rq2", "rq3", "rq4", "rq5"):
        assert f'href="#{anchor}"' in page and f'id="{anchor}"' in page
    manifest = json.loads((tmp_path / "o" / "manifest.json").read_text())
    for h in manifest["headlines"]:
        for line in h["lines"]:
            assert line in page


# ---------------------------------------------------------------- V2: sector tabs and folded notes
def test_sector_tables_become_panels_and_long_notes_fold(tmp_path):
    import html as htmlmod
    db = tmp_path / "r.db"
    save(db, study_sites())
    analysis.run_analysis(db, tmp_path / "o", key=KEY)
    page = (tmp_path / "o" / "analysis.html").read_text(encoding="utf-8")
    for t in ("T0_coverage", "T1_rq1_finance", "T3_rq3_india_rules", "T4_rq4_journeys"):
        assert f'id="{t}-panel-1"' in page and f'aria-controls="{t}-panel-1"' in page, t
    assert 'id="T2_rq2_sector_tests-panel-1"' not in page                     # no sector column: plain table
    t1 = page[page.index('id="T1_rq1_finance-panel-1"'):page.index('id="T1_rq1_finance-panel-2"')]
    assert "Regulated finance" in t1 and "Government" not in htmlmod.unescape(t1).split("sector:")[1][:40]
    assert '<details class="note-more"><summary>Note<span class="visually-hidden"> on ' in page        # a long note folds
    regions = re.findall(r'role="region" aria-label="([^"]+)"', page)
    assert len(regions) == len(set(regions)), "two table regions share a name"


@pytest.mark.browser
def test_sector_tabs_work_by_keyboard(browser, pages):
    ctx, pg = _open(browser, pages["demo"])
    pg.evaluate("() => document.querySelectorAll('details.fold').forEach(d => d.open = true)")   # U4: tables fold
    box = pg.locator('[data-tabs]').nth(1)                                     # T1
    tabs = box.locator('[role="tab"]')
    assert box.locator('[role="tablist"]').is_visible() and tabs.count() >= 2
    assert tabs.nth(0).get_attribute("aria-selected") == "true"
    panels = box.locator('[role="tabpanel"]')
    assert panels.nth(0).is_visible() and not panels.nth(1).is_visible()
    tabs.nth(0).focus()
    pg.keyboard.press("ArrowRight")
    assert tabs.nth(1).get_attribute("aria-selected") == "true" and tabs.nth(1).evaluate("e => e === document.activeElement")
    assert panels.nth(1).is_visible() and not panels.nth(0).is_visible()
    pg.keyboard.press("End")
    assert tabs.nth(tabs.count() - 1).get_attribute("aria-selected") == "true"
    pg.keyboard.press("Home")
    assert tabs.nth(0).get_attribute("aria-selected") == "true"
    assert tabs.nth(1).get_attribute("tabindex") == "-1"                     # only the selected tab is a Tab stop
    ctx.close()


@pytest.mark.browser
def test_without_javascript_every_sector_is_visible(browser, pages):
    ctx, pg = _open(browser, _nojs(pages["demo"]))
    for summary in pg.locator("details.fold > summary").all():                # U4: tables fold; opening needs no JS
        summary.click()
    assert pg.locator('[role="tablist"]').count() and not pg.locator('[role="tablist"]').first.is_visible()
    panels = pg.locator(".tab-panel")
    assert panels.count() >= 8 and all(panels.nth(i).is_visible() for i in range(panels.count()))
    assert pg.locator(".panel-heading").first.is_visible()
    ctx.close()


@pytest.mark.browser
def test_print_shows_every_sector_panel(browser, pages):
    ctx, pg = _open(browser, pages["demo"])
    pg.emulate_media(media="print")
    panels = pg.locator(".tab-panel")
    assert all(panels.nth(i).is_visible() for i in range(panels.count()))
    assert not pg.locator('[role="tablist"]').first.is_visible()
    ctx.close()
