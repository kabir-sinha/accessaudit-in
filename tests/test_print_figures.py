"""V6: print-ready figures. For every analysis figure a greyscale vector SVG at A4 text width and at a paper column's
width, a text alternative, and (accessaudit print-figures) a tagged vector PDF with no clock time in its metadata.
Made-up .test data only."""
import re
from pathlib import Path

import pytest

from accessaudit import analysis, config, figures
from test_analysis import save
from test_analysis_output import KEY, _db_with_everything
from test_private_outputs import _locals, leaks, leaky_site

NAMES = ("F1_site_scores", "F2_sector_comparison", "F3_india_rule_prevalence", "F4_journey_outcomes",
         "F5_fix_verification", "F6_score_change")


@pytest.fixture(scope="module")
def printed(tmp_path_factory):
    root = tmp_path_factory.mktemp("print")
    db, w1, base, w2 = _db_with_everything(root)
    analysis.run_analysis(db, root / "o", run=w1, baseline=base, wave2=w2, key=KEY, baseline_pages="all")
    return root / "o" / "figures" / "print"


def test_every_figure_has_both_sizes_and_a_text_alternative(printed):
    for name in NAMES:
        for size, width in (("a4", config.FIGURE_A4_WIDTH_MM), ("column", config.FIGURE_COLUMN_WIDTH_MM)):
            svg = (printed / f"{name}.{size}.svg").read_text(encoding="utf-8")
            assert f'width="{width:g}mm"' in svg
            assert figures.smallest_text_pt(svg, width) >= config.FIGURE_MIN_TEXT_PT, (name, size)
            title = re.search(r"<title[^>]*>(.+?)</title>", svg).group(1)
            assert re.search(r"<desc[^>]*>.{40,}</desc>", svg) and 'role="img"' in svg
        alt = (printed / f"{name}.txt").read_text(encoding="utf-8")
        assert alt.startswith(title.replace("&#39;", "'")) and len(alt) > 60


def test_print_figures_are_greyscale_and_use_only_system_fonts(printed):
    for svg_path in printed.glob("*.svg"):
        svg = svg_path.read_text(encoding="utf-8")
        for colour in re.findall(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b", svg):
            c = colour if len(colour) == 6 else "".join(ch * 2 for ch in colour)
            assert c[0:2] == c[2:4] == c[4:6], (svg_path.name, colour)            # grey: r = g = b
        assert "@font-face" not in svg and "<image" not in svg and "http" not in svg.replace(
            'xmlns="http://www.w3.org/2000/svg"', "")
        assert 'font-family="Helvetica, Arial' in svg and "system-ui" not in svg     # standard, non-variable
        assert "var(--" not in svg                                                 # no page theme needed


def test_journey_parts_differ_without_colour(printed):
    svg = (printed / "F4_journey_outcomes.column.svg").read_text(encoding="utf-8")
    fills = {p: re.search(rf"\.fig-{p}\{{fill:([^}}]+)\}}", svg).group(1) for p in figures.JOURNEY_PARTS}
    assert fills["completed"] != fills["not_found"] and fills["blocked"] == fills["error"] == "#fff"
    assert '<line class="fig-texture"' in svg                         # blocked: hatched with vector lines
    error = figures.stacked_counts("e", "E", [("x", {"error": 1})], ("error",), "print", figures.COLUMN)
    assert '<circle class="fig-texture"' in error                     # error: dotted


def test_screen_figures_keep_their_layout():
    assert figures.COLUMN["stacked"] and not figures.SCREEN["stacked"]
    row = {"label": "x", "estimate": None, "note": "a very long reason " * 5}
    assert figures.chart_value(row) == "not computed"                              # the reason stays in the desc
    assert "a very long reason" in figures.estimate_chart("t", "T", [row])


@pytest.mark.browser
def test_pdfs_are_tagged_vector_files_without_clock_time(browser, printed):
    from pypdf import PdfReader
    written = figures.write_pdfs(printed, browser)
    assert len(written) == 2 * len(NAMES)
    for name in written:
        raw = (printed / name).read_bytes()
        assert raw.startswith(b"%PDF") and b"/StructTreeRoot" in raw and b"/Alt" in raw     # tagged, with alt text
        assert b"/Subtype /Image" not in raw                                              # vector, no bitmap
        meta = PdfReader(printed / name).metadata
        assert set(meta) == {"/Title", "/Subject", "/Producer"} and meta["/Producer"] == "AccessAudit-IN"
        assert b"CreationDate" not in raw and b"ModDate" not in raw and b"Chromium" not in raw
        svg = (printed / name.replace(".pdf", ".svg")).read_text(encoding="utf-8")
        w_mm = float(re.search(r'width="([\d.]+)mm"', svg).group(1))
        box = PdfReader(printed / name).pages[0].mediabox
        assert abs(float(box.width) - w_mm * 72 / 25.4) < 1.5                          # printed at the stated size


def pdf_fonts(path) -> list[tuple[str, str]]:
    """(BaseFont, Subtype[/descendant Subtype]) of every font a PDF uses, including fonts inside form XObjects."""
    from pypdf import PdfReader
    found = []

    def walk(resources):
        if not resources:
            return
        resources = resources.get_object()
        for font in (resources.get("/Font") or {}).values():
            font = font.get_object()
            kinds = [str(font.get("/Subtype"))] + [str(d.get_object().get("/Subtype"))
                                                   for d in font.get("/DescendantFonts") or []]
            found.append((str(font.get("/BaseFont")), "/".join(kinds)))
        for xobject in (resources.get("/XObject") or {}).values():
            walk(xobject.get_object().get("/Resources"))
    for page in PdfReader(path).pages:
        walk(page.get("/Resources"))
    return found


@pytest.mark.browser
def test_pdfs_embed_no_type3_fonts(browser, printed):
    figures.write_pdfs(printed, browser)
    for pdf in sorted(printed.glob("*.pdf")):
        fonts = pdf_fonts(pdf)
        assert fonts, pdf.name
        assert not any("/Type3" in kind for _, kind in fonts), (pdf.name, fonts)


@pytest.mark.browser
def test_print_figures_of_a_leaky_site_leak_nothing(browser, tmp_path):
    db = tmp_path / "r.db"
    save(db, [leaky_site(tmp_path)])
    analysis.run_analysis(db, tmp_path / "a", key=KEY)
    figures.write_pdfs(tmp_path / "a" / "figures" / "print", browser)
    assert list((tmp_path / "a" / "figures" / "print").glob("*.pdf"))
    assert leaks(tmp_path / "a", _locals(tmp_path)) == []


@pytest.mark.browser
def test_cli_print_figures(browser, printed, tmp_path, monkeypatch, capsys):
    import contextlib

    from accessaudit import auditor, cli

    @contextlib.contextmanager
    def shared_browser(headless=True):
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    assert cli.main(["print-figures", str(printed.parent.parent)]) == 0
    assert "12 PDFs" in capsys.readouterr().out
    assert cli.main(["print-figures", str(tmp_path)]) == 2
