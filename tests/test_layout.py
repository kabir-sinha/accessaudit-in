"""U4: one column, details in <details>/<summary>, one figure per section, severity as colour + text + icon, and a
print stylesheet, for report.html and analysis.html (demo site and made-up .test data only)."""
import re
from pathlib import Path

import pytest

from accessaudit import analysis
from accessaudit.report import write_reports
from test_analysis import save, study_sites
from test_analysis_output import KEY
from test_report import _open

SEVERITIES = ("critical", "serious", "moderate", "minor")


@pytest.fixture(scope="module")
def both(demo_site, tmp_path_factory):
    root = tmp_path_factory.mktemp("layout")
    report = Path(write_reports([demo_site], root / "r", "Layout", delay=0, key="test-key-only")["html"]).resolve()
    db = root / "a.db"
    save(db, [demo_site] + study_sites())
    analysis.run_analysis(db, root / "a", key=KEY)
    return {"report": report, "analysis": (root / "a" / "analysis.html").resolve()}


# ---------------------------------------------------------------- static structure
def test_analysis_sections_hold_at_most_one_figure(both):
    html = both["analysis"].read_text(encoding="utf-8")
    sections = re.findall(r'<section class="analysis-section"(.*?)\n    </section>', html, flags=re.S)
    assert len(sections) >= 8
    for sec in sections:
        assert sec.count("<figure") <= 1


def test_report_folds_its_method_and_every_finding(both):
    html = both["report"].read_text(encoding="utf-8")
    method = html[html.index('id="method"'):]
    assert '<details class="fold"><summary>Show the method and its limits</summary>' in method
    assert html.count('<details class="finding"') >= 5


def test_every_severity_shows_colour_text_and_a_shape(both):
    html = both["report"].read_text(encoding="utf-8")
    badges = re.findall(r'<span class="badge has-icon (\w+)">(.*?)</span>', html, flags=re.S)
    assert badges
    for impact, inner in badges:
        assert f'class="sev-icon sev-{impact}"' in inner and impact.capitalize() in inner
    legend = re.findall(r"<ul class=\"legend\">(.*?)</ul>", html, flags=re.S)
    assert legend
    for ul in legend:
        for impact in SEVERITIES:
            assert re.search(rf'class="sev-icon sev-{impact}".*?</svg>{impact.capitalize()} <b>\d+</b>', ul, flags=re.S)
    assert 'class="swatch' not in html                                  # no colour-only key left


# ---------------------------------------------------------------- in the browser
@pytest.mark.browser
def test_every_analysis_table_is_inside_a_details_section(browser, both):
    ctx, pg = _open(browser, both["analysis"])
    assert pg.evaluate("[...document.querySelectorAll('table')].every(t => t.closest('details.fold'))")
    assert pg.evaluate("document.querySelectorAll('table').length") >= 9
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("page", ["report", "analysis"])
def test_one_column_at_desktop_width(browser, both, page):
    ctx, pg = _open(browser, both[page], viewport={"width": 1600, "height": 900})
    cols = pg.evaluate("getComputedStyle(document.querySelector('.layout')).gridTemplateColumns")
    assert len(cols.split()) == 1, cols
    toc, main = pg.locator(".toc").bounding_box(), pg.locator("main").bounding_box()
    assert toc["y"] + toc["height"] <= main["y"] + 1                   # contents above the page, not beside it
    ctx.close()


@pytest.mark.browser
def test_severity_shapes_differ_in_greyscale(browser, both):
    """Shapes, not colours, tell severities apart: each icon draws a different element or outline."""
    ctx, pg = _open(browser, both["report"])
    shapes = pg.evaluate("""() => ['critical','serious','moderate','minor'].map(k => {
        const s = document.querySelector('.sev-icon.sev-' + k); return s ? s.innerHTML : null; })""")
    assert all(shapes) and len(set(shapes)) == 4
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("page", ["report", "analysis"])
def test_print_opens_every_section_and_hides_navigation(browser, both, page):
    ctx, pg = _open(browser, both[page])
    pg.emulate_media(media="print")
    assert not pg.locator(".toc").is_visible()
    assert pg.locator(".verdict").is_visible() and pg.locator(".tiles").is_visible()
    for body in pg.locator("details.fold > .fold-body").all():
        assert body.is_visible()
    tables = pg.locator("table")
    assert tables.count() and all(t.is_visible() for t in tables.all() if not t.evaluate(
        "e => !!e.closest('[hidden]')"))
    ctx.close()


@pytest.mark.browser
@pytest.mark.parametrize("page", ["report", "analysis"])
def test_details_are_closed_on_screen_and_open_with_the_keyboard(browser, both, page):
    ctx, pg = _open(browser, both[page])
    fold = pg.locator("details.fold").first
    assert fold.get_attribute("open") is None and not fold.locator(".fold-body").is_visible()
    fold.locator("summary").focus()
    pg.keyboard.press("Enter")
    assert fold.locator(".fold-body").is_visible()
    ctx.close()
