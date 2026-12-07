"""Accessible SVG figures for the B6 analysis (plain SVG written by the tool's own code, no chart library).

Every figure is role="img" with a <title> and a <desc> (linked by aria-labelledby) that states the main numbers in
words, and every value is also written as text on the chart, so nothing depends on colour alone (WCAG 1.1.1, 1.4.1).
The same numbers are in the matching CSV table and, in analysis.html, in an HTML table right after the figure.

Colours are classes, never hard-coded fills: inside analysis.html the page's theme colours apply; a standalone .svg
file gets its own <style> with the theme.py light colours and a prefers-color-scheme dark override. FIG_CLASSES
names the theme colour of each class and the contrast it needs against the surface (tested in both themes).
"""
from __future__ import annotations

from markupsafe import escape

from . import theme
from .labels import num, plain

W, LEFT, RIGHT = 760, 230, 250          # viewBox width; label column; value-text column
ROW, TOP = 34, 16
# V6: chart geometry. "screen" (and the A4 print copy) puts labels left of the plot; "column" (a two-column paper)
# is narrower with a larger font, so each label gets its own line above its row and the plot the full width.
SCREEN = {"W": W, "LEFT": LEFT, "RIGHT": RIGHT, "ROW": ROW, "TOP": TOP, "FONT": 13, "SMALL": 11, "stacked": False}
COLUMN = {"W": 480, "LEFT": 10, "RIGHT": 10, "ROW": 66, "TOP": 8, "FONT": 15, "SMALL": 14, "stacked": True}

# class -> (theme colour, minimum contrast against "surface"): 4.5 for text, 3.0 for marks (WCAG 1.4.3, 1.4.11)
FIG_CLASSES: dict[str, tuple[str, float]] = {
    "fig-text": ("text", 4.5), "fig-muted": ("muted", 4.5), "fig-axis": ("line-strong", 3.0),
    "fig-mark": ("accent", 3.0), "fig-ci": ("text", 3.0), "fig-zero": ("muted", 3.0),
    "fig-completed": ("ok", 3.0), "fig-blocked": ("critical", 3.0), "fig-not_found": ("moderate", 3.0),
    "fig-error": ("minor", 3.0),
}


def _fmt(x) -> str:
    """A value on a chart: one decimal (labels.num); an axis end stays a whole number when it is one."""
    return num(x)


def _tick(x) -> str:
    return num(int(x)) if x is not None and float(x).is_integer() else num(x)


def ci_text(row: dict, unit: str = "") -> str:
    """'57.5 (95% CI 50–65), n = 4 sites' - the same words in the figure, its description and the HTML table."""
    if row.get("estimate") is None:
        return f"not computed{(': ' + row['note']) if row.get('note') else ''}"
    ci = (f" (95% CI {_fmt(row['ci_low'])} to {_fmt(row['ci_high'])})" if row.get("ci_low") is not None else
          " (no CI: n < 2)")
    return f"{_fmt(row['estimate'])}{unit}{ci}, n = {row['n']} {row['n_unit']}"


def _style() -> str:
    """Standalone files only: theme.py colours as CSS, light by default, dark when the viewer prefers it."""
    def rules(t: dict) -> str:
        out = [f"svg{{background:{t['surface']}}}"]
        for cls, (tok, _) in FIG_CLASSES.items():
            prop = "stroke" if cls in ("fig-axis", "fig-ci", "fig-zero") else "fill"
            out.append(f".{cls}{{{prop}:{t[tok]}}}")
        return "".join(out)
    return (f"<style>{rules(theme.TOKENS['light'])}"
            f"@media (prefers-color-scheme: dark){{{rules(theme.TOKENS['dark'])}}}</style>")


# V6: print palette. Black, greys and hatching only, so every figure reads the same in greyscale; the values are
# also written as text. Journey parts: completed dark grey, blocked black hatching, not found light grey, error dotted.
# Hatching and dots are drawn as lines and circles (texture()), not SVG patterns, which PDF printing turns into bitmaps.
PRINT_FILLS = {"fig-text": "#000", "fig-muted": "#444", "fig-mark": "#000", "fig-completed": "#555",
               "fig-blocked": "#fff", "fig-not_found": "#c8c8c8", "fig-error": "#fff"}
TEXTURES = {"blocked": "hatch", "error": "dots"}
PRINT_STROKES = {"fig-axis": "#000", "fig-ci": "#000", "fig-zero": "#555"}


def _print_style() -> str:
    rules = "".join(f".{c}{{fill:{v}}}" for c, v in PRINT_FILLS.items())
    rules += "".join(f".{c}{{stroke:{v}}}" for c, v in PRINT_STROKES.items())
    rules += "svg{background:#fff}rect[class^=fig-]{stroke:#000;stroke-width:0.8}"
    return f"<style>{rules}.fig-texture{{stroke:#000;fill:#000}}</style>"


def texture(kind: str, x: float, y: float, w: float, h: float) -> list[str]:
    """Vector hatching (diagonal lines) or dots inside a bar, computed to stay within it, for the print figures."""
    out = []
    if kind == "hatch":
        step = 5.0
        k = -h
        while k < w:                                       # line from (x+k, y+h) to (x+k+h, y), cut to the bar
            x1, y1, x2, y2 = x + k, y + h, x + k + h, y
            if x1 < x:
                y1, x1 = y1 - (x - x1), x
            if x2 > x + w:
                y2, x2 = y2 + (x2 - x - w), x + w
            if x2 > x1:
                out.append(f'<line class="fig-texture" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
                           'stroke-width="1.6"/>')
            k += step
    else:
        cy = y + 2.5
        while cy < y + h:
            cx = x + 2.5
            while cx < x + w:
                out.append(f'<circle class="fig-texture" cx="{cx:.1f}" cy="{cy:.1f}" r="1.1"/>')
                cx += 5
            cy += 5
    return out


def sized(svg: str, width_mm: float) -> str:
    """The same SVG with a physical size: width in mm, height kept in proportion to the viewBox."""
    import re
    w, h = (float(v) for v in re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    return svg.replace("<svg ", f'<svg width="{width_mm:g}mm" height="{width_mm * h / w:.1f}mm" ', 1)


def smallest_text_pt(svg: str, width_mm: float) -> float:
    """The smallest font size in the SVG, in points, once printed at width_mm."""
    import re
    w = float(re.search(r'viewBox="0 0 ([\d.]+)', svg).group(1))
    sizes = [float(v) for v in re.findall(r'font-size="([\d.]+)"', svg)]
    return min(sizes) * width_mm / w * 72 / 25.4


PRINT_SIZES = {"a4": (SCREEN, "FIGURE_A4_WIDTH_MM"), "column": (COLUMN, "FIGURE_COLUMN_WIDTH_MM")}


def write_print_figures(folder, makers: dict) -> list[str]:
    """V6: for each figure (name -> make(standalone, lay)), a greyscale print SVG at A4 text width and at a paper
    column's width, plus a .txt with its text alternative (title and description). Returns the files written."""
    import re
    from pathlib import Path

    from . import config
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, make in makers.items():
        for size, (lay, width_key) in PRINT_SIZES.items():
            svg = sized(make("print", lay), getattr(config, width_key))
            (out / f"{name}.{size}.svg").write_text(svg, encoding="utf-8")
            written.append(f"{name}.{size}.svg")
        title = re.search(r"<title[^>]*>(.*?)</title>", svg, flags=re.S).group(1)
        desc = re.search(r"<desc[^>]*>(.*?)</desc>", svg, flags=re.S).group(1)
        import html
        (out / f"{name}.txt").write_text(f"{html.unescape(title)}\n\n{html.unescape(desc)}\n", encoding="utf-8")
        written.append(f"{name}.txt")
    return written


def write_pdfs(folder, browser) -> list[str]:
    """V6: a vector PDF of every print SVG in folder, printed by Chromium from the SVG alone (system fonts, nothing
    fetched), tagged so the figure keeps its text alternative, and with only the title, the description and the tool's name
    as metadata (Chromium's dates and software names are removed, so the file carries no clock time)."""
    import io
    import re
    from html import unescape
    from pathlib import Path

    from pypdf import PdfReader, PdfWriter
    written = []
    for svg_path in sorted(Path(folder).glob("*.svg")):
        svg = svg_path.read_text(encoding="utf-8")
        w, h = re.search(r'width="([\d.]+)mm" height="([\d.]+)mm"', svg).groups()
        title = unescape(re.search(r"<title[^>]*>(.*?)</title>", svg, flags=re.S).group(1))
        desc = unescape(re.search(r"<desc[^>]*>(.*?)</desc>", svg, flags=re.S).group(1))
        ctx = browser.new_context()
        ctx.route("**/*", lambda route: route.abort())                 # nothing may be fetched
        page = ctx.new_page()
        page.set_content(f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title>'
                         f"<style>@page{{size:{w}mm {h}mm;margin:0}}html,body{{margin:0}}svg{{display:block}}</style>"
                         f"</head><body>{svg}</body></html>")
        raw = page.pdf(width=f"{w}mm", height=f"{h}mm", print_background=True, tagged=True)
        ctx.close()
        pdf = PdfWriter(clone_from=PdfReader(io.BytesIO(raw)))
        pdf.metadata = None
        pdf.add_metadata({"/Title": title, "/Subject": desc, "/Producer": "AccessAudit-IN"})
        target = svg_path.with_suffix(".pdf")
        with open(target, "wb") as fh:
            pdf.write(fh)
        written.append(target.name)
    return written


def _font(standalone) -> str:
    """The page's system font on screen; a standard non-variable font in print figures (config.FIGURE_PRINT_FONT)."""
    from . import config
    return config.FIGURE_PRINT_FONT.replace("'", "&apos;") if standalone == "print" else "system-ui, sans-serif"


def _svg(fid: str, title: str, desc: str, height: int, body: list[str], standalone, lay: dict = SCREEN) -> str:
    """standalone: False (inside analysis.html), True (a screen .svg file) or "print" (V6: greyscale print palette)."""
    style = _print_style() if standalone == "print" else _style() if standalone else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {lay["W"]} {height}" role="img" '
            f'aria-labelledby="{fid}-title {fid}-desc" class="fig" font-family="{_font(standalone)}" '
            f'font-size="{lay["FONT"]}">'
            f'<title id="{fid}-title">{escape(title)}</title><desc id="{fid}-desc">{escape(desc)}</desc>'
            + style + "".join(body) + "</svg>")


def _row(lay: dict, i: int, label: str, value: str) -> tuple[list[str], float]:
    """Row i's label and value text, and the y of its marks. Screen and A4: label left of the plot, value right of it.
    Column: label, then value, each on its own line, then the marks across the full width."""
    top = lay["TOP"] + lay["ROW"] * i
    if lay["stacked"]:
        f, x = lay["FONT"], lay["LEFT"]
        return [f'<text class="fig-text" x="{x}" y="{top + f:.1f}" font-weight="600">{escape(label)}</text>',
                f'<text class="fig-text" x="{x}" y="{top + 2 * f + 4:.1f}">{escape(value)}</text>'], top + 2 * f + 20
    y = top + lay["ROW"] / 2
    return [f'<text class="fig-text" x="{lay["LEFT"] - 10}" y="{y + 4:.1f}" text-anchor="end">{escape(label)}</text>',
            f'<text class="fig-text" x="{lay["W"] - lay["RIGHT"] + 12}" y="{y + 4:.1f}">{escape(value)}</text>'], y


def chart_value(row: dict, unit: str = "") -> str:
    """The value written on a chart: estimate and CI, or just "not computed" (the reason is in the description and
    the table; a long reason would run off the figure)."""
    return "not computed" if row.get("estimate") is None else ci_text(row, unit).split(", n =")[0]


def _describe(intro: str, items: list[str], limit: int = 12) -> str:
    shown = "; ".join(items[:limit])
    more = f"; and {len(items) - limit} more (see the table)" if len(items) > limit else ""
    return f"{intro} {shown}{more}." if items else f"{intro} No data."


def estimate_chart(fid: str, title: str, rows: list[dict], *, x_min: float = 0.0, x_max: float = 100.0,
                   unit: str = "", zero_line: bool = False, standalone=False, lay: dict = SCREEN) -> str:
    """One row per estimate: label, a dot at the estimate with its 95% CI as a line, and the numbers as text.
    rows: [{"label", "estimate", "ci_low", "ci_high", "n", "n_unit", "note"}]. Used for F1-F3, F5, F6."""
    if standalone == "html":
        return _html_estimates(fid, title, rows, x_min, x_max, unit, zero_line)
    W, LEFT, RIGHT, ROW, TOP = (lay[k] for k in ("W", "LEFT", "RIGHT", "ROW", "TOP"))
    plot = W - LEFT - RIGHT
    x = lambda v: LEFT + plot * (min(max(v, x_min), x_max) - x_min) / (x_max - x_min)  # noqa: E731
    h = TOP + ROW * len(rows) + 30
    body = [f'<line class="fig-axis" x1="{LEFT}" y1="{h - 26}" x2="{LEFT + plot}" y2="{h - 26}"/>',
            f'<text class="fig-muted" x="{LEFT}" y="{h - 8}">{_tick(x_min)}{unit}</text>',
            f'<text class="fig-muted" x="{LEFT + plot}" y="{h - 8}" text-anchor="end">{_tick(x_max)}{unit}</text>']
    if zero_line and x_min < 0 < x_max:
        body.append(f'<line class="fig-zero" x1="{x(0):.1f}" y1="{TOP - 6}" x2="{x(0):.1f}" y2="{h - 26}" '
                    'stroke-dasharray="4 3"/>')
    for i, r in enumerate(rows):
        texts, y = _row(lay, i, r["label"], chart_value(r, unit))
        body += texts
        if r.get("estimate") is not None:
            if r.get("ci_low") is not None:
                x1, x2 = x(r["ci_low"]), x(r["ci_high"])
                body += [f'<line class="fig-ci" x1="{x1:.1f}" y1="{y:.1f}" x2="{x2:.1f}" y2="{y:.1f}" stroke-width="2"/>',
                         f'<line class="fig-ci" x1="{x1:.1f}" y1="{y - 6:.1f}" x2="{x1:.1f}" y2="{y + 6:.1f}" stroke-width="2"/>',
                         f'<line class="fig-ci" x1="{x2:.1f}" y1="{y - 6:.1f}" x2="{x2:.1f}" y2="{y + 6:.1f}" stroke-width="2"/>']
            body.append(f'<circle class="fig-mark" cx="{x(r["estimate"]):.1f}" cy="{y:.1f}" r="6"/>')
    desc = _describe(f"{title}. Estimates with 95% confidence intervals:",
                     [f"{r['label']}: {ci_text(r, unit)}" for r in rows])
    return _svg(fid, title, desc, h, body, standalone, lay)


SCORE_TICKS = (0, 25, 50, 75, 100)


def dot_plot(fid: str, title: str, groups: list[tuple[str, list[float], dict]], standalone=False,
             lay: dict = SCREEN) -> str:
    """F1: every site's score as a small dot per sector, plus the median with its CI (from the T1 row)."""
    if standalone == "html":
        return _html_estimates(fid, title, [{**row, "label": label, "dots": scores} for label, scores, row in groups],
                               0.0, 100.0, "", False, prefix="median ")
    W, LEFT, RIGHT, ROW, TOP = (lay[k] for k in ("W", "LEFT", "RIGHT", "ROW", "TOP"))
    plot = W - LEFT - RIGHT
    x = lambda v: LEFT + plot * min(max(v, 0), 100) / 100  # noqa: E731
    h = TOP + ROW * len(groups) + 30
    body = [f'<line class="fig-axis" x1="{LEFT}" y1="{h - 26}" x2="{LEFT + plot}" y2="{h - 26}"/>']
    for tick in SCORE_TICKS:                    # review fix 9: ticks at 0, 25, 50, 75 and 100
        anchor = "start" if tick == SCORE_TICKS[0] else "end" if tick == SCORE_TICKS[-1] else "middle"
        body += [f'<line class="fig-axis" x1="{x(tick):.1f}" y1="{h - 26}" x2="{x(tick):.1f}" y2="{h - 21}"/>',
                 f'<text class="fig-muted" x="{x(tick):.1f}" y="{h - 8}" text-anchor="{anchor}">{tick}</text>']
    for i, (label, scores, row) in enumerate(groups):
        texts, y = _row(lay, i, label, f"median {chart_value(row)}")
        body += texts
        body += [f'<circle class="fig-muted" cx="{x(v):.1f}" cy="{y:.1f}" r="3"/>' for v in sorted(scores)]
        if row.get("ci_low") is not None:
            body.append(f'<line class="fig-ci" x1="{x(row["ci_low"]):.1f}" y1="{y + 9:.1f}" x2="{x(row["ci_high"]):.1f}" '
                        f'y2="{y + 9:.1f}" stroke-width="2"/>')
        if row.get("estimate") is not None:
            body.append(f'<rect class="fig-mark" x="{x(row["estimate"]) - 2:.1f}" y="{y - 10:.1f}" width="4" height="20"/>')
    desc = _describe(f"{title}. One dot per site; the bar marks the median, the line under it its 95% CI:",
                     [f"{label}: median {ci_text(row)}" for label, _, row in groups])
    return _svg(fid, title, desc, h, body, standalone, lay)


def stacked_counts(fid: str, title: str, rows: list[tuple[str, dict[str, int]]], parts: tuple[str, ...],
                   standalone=False, lay: dict = SCREEN) -> str:
    """F4: one bar per sector split into parts (journey statuses), with the counts written beside the bar."""
    if standalone == "html":
        return _html_counts(fid, title, rows, parts)
    W, LEFT, RIGHT, ROW, TOP = (lay[k] for k in ("W", "LEFT", "RIGHT", "ROW", "TOP"))
    if lay["stacked"]:           # column: label above, bar across the full width, the counts on a line below
        plot, ROW = W - 2 * LEFT, lay["FONT"] + lay["SMALL"] + 46
    else:
        plot = W - LEFT - RIGHT
    body, TOP = _key(parts, lay, standalone), TOP + lay["FONT"] + 18       # review fix 9: the key first
    h = TOP + ROW * len(rows) + 10
    for i, (label, counts) in enumerate(rows):
        y = TOP + ROW * i + (lay["FONT"] + 8 if lay["stacked"] else 6)
        total = sum(counts.get(p, 0) for p in parts)
        body.append(f'<text class="fig-text" x="{LEFT}" y="{y - 6:.1f}">{escape(label)}</text>' if lay["stacked"] else
                    f'<text class="fig-text" x="{LEFT - 10}" y="{y + 15:.1f}" text-anchor="end">{escape(label)}</text>')
        xx = float(LEFT)
        for p in parts:
            w = plot * counts.get(p, 0) / total if total else 0
            if w:
                body.append(f'<rect class="fig-{p}" x="{xx:.1f}" y="{y:.1f}" width="{w:.1f}" height="20"/>')
                if standalone == "print" and p in TEXTURES:
                    body += texture(TEXTURES[p], xx, y, w, 20)
            xx += w
        text = ", ".join(f"{p.replace('_', ' ')} {counts.get(p, 0)}" for p in parts)
        tx, ty = (LEFT, y + 22 + lay["SMALL"]) if lay["stacked"] else (LEFT + plot + 12, y + 15)
        body.append(f'<text class="fig-text" x="{tx}" y="{ty:.1f}" font-size="{lay["SMALL"]}">{escape(text)}</text>')
    desc = _describe(f"{title}. Counts per group, in the order {', '.join(p.replace('_', ' ') for p in parts)}:",
                     [f"{label}: " + ", ".join(f"{p.replace('_', ' ')} {c.get(p, 0)}" for p in parts)
                      for label, c in rows])
    return _svg(fid, title, desc, h, body, standalone, lay)


def _key(parts: tuple[str, ...], lay: dict, standalone) -> list[str]:
    """A key above the bars: one swatch per part, drawn like the bars (colour on screen, texture in print), and its
    name. The swatches are decorative: the counts are written as text beside every bar."""
    out, x, size, y = [], float(lay["LEFT"] if lay["stacked"] else lay["LEFT"]), 12, lay["TOP"]
    for p in parts:
        out.append(f'<rect class="fig-{p}" x="{x:.1f}" y="{y:.1f}" width="{size}" height="{size}"/>')
        if standalone == "print" and p in TEXTURES:
            out += texture(TEXTURES[p], x, y, size, size)
        name = p.replace("_", " ")
        out.append(f'<text class="fig-text" x="{x + size + 5:.1f}" y="{y + size - 1:.1f}" '
                   f'font-size="{lay["SMALL"]}">{escape(name)}</text>')
        x += size + 5 + 0.62 * lay["SMALL"] * len(name) + 16
    return out


# ---------------------------------------------------------------- narrow screens: the same chart as an HTML list
# Below the width where the SVG fits (analysis.css), analysis.html shows this list instead of a sideways-scrolling
# chart: one item per row, the label on its own line (it wraps, never cut off), the value and 95% CI as text (the
# same ci_text as the table), and a small decorative bar drawn as SVG without text, so it can stretch to any width.
# No style attributes: the page stays valid under a strict Content-Security-Policy.
def _bar(marks: list[str]) -> str:
    return ('<svg class="fig fig-bar" viewBox="0 0 100 16" preserveAspectRatio="none" aria-hidden="true" '
            f'focusable="false">{"".join(marks)}</svg>')


def _vline(cls: str, x: float, y1: float, y2: float, width: float) -> str:
    return (f'<line class="{cls}" x1="{x:.2f}" y1="{y1}" x2="{x:.2f}" y2="{y2}" stroke-width="{width}" '
            'vector-effect="non-scaling-stroke"/>')


def _html_estimates(fid: str, title: str, rows: list[dict], x_min: float, x_max: float, unit: str, zero_line: bool,
                    prefix: str = "") -> str:
    x = lambda v: 100 * (min(max(v, x_min), x_max) - x_min) / (x_max - x_min)  # noqa: E731
    items = []
    for r in rows:
        marks = [f'<line class="fig-axis" x1="0" y1="15" x2="100" y2="15" stroke-width="1" '
                 'vector-effect="non-scaling-stroke"/>']
        if zero_line and x_min < 0 < x_max:
            marks.append(_vline("fig-zero", x(0), 0, 16, 1))
        marks += [_vline("fig-muted", x(v), 5, 11, 1.5) for v in sorted(r.get("dots") or [])]
        if r.get("estimate") is not None:
            if r.get("ci_low") is not None:
                marks.append(f'<line class="fig-ci" x1="{x(r["ci_low"]):.2f}" y1="8" x2="{x(r["ci_high"]):.2f}" y2="8" '
                             'stroke-width="2" vector-effect="non-scaling-stroke"/>')
                marks += [_vline("fig-ci", x(r[k]), 3, 13, 2) for k in ("ci_low", "ci_high")]
            marks.append(_vline("fig-mark", x(r["estimate"]), 1, 15, 5))
        items.append(f'<li><span class="chart-label">{escape(r["label"])}</span>'
                     f'<span class="chart-value">{escape(prefix + ci_text(r, unit))}</span>{_bar(marks)}</li>')
    how = ("The thick mark is the estimate, the line with end ticks its 95% CI"
           + ("; the short grey ticks are single sites." if any(r.get("dots") for r in rows) else "."))
    scale = f"Scale {_tick(x_min)}{unit} to {_tick(x_max)}{unit}" + (", dashed line at 0" if zero_line and x_min < 0 < x_max else "")
    return (f'<div class="fig-narrow" id="{fid}-list"><p class="chart-title">{escape(title)}</p>'
            f'<p class="chart-scale">{escape(scale)}. {how}</p>'
            f'<ul class="chart-list">{"".join(items)}</ul></div>')


def _html_counts(fid: str, title: str, rows: list[tuple[str, dict[str, int]]], parts: tuple[str, ...]) -> str:
    items = []
    for label, counts in rows:
        total = sum(counts.get(p, 0) for p in parts)
        marks, xx = [], 0.0
        for p in parts:
            w = 100 * counts.get(p, 0) / total if total else 0
            if w:
                marks.append(f'<rect class="fig-{p}" x="{xx:.2f}" y="2" width="{w:.2f}" height="12"/>')
            xx += w
        text = ", ".join(f"{p.replace('_', ' ')} {counts.get(p, 0)}" for p in parts)
        items.append(f'<li><span class="chart-label">{escape(label)}</span>'
                     f'<span class="chart-value">{escape(text)}</span>{_bar(marks)}</li>')
    swatch = lambda p: _bar([f'<rect class="fig-{p}" x="0" y="2" width="100" height="12"/>'])  # noqa: E731
    key = "".join(f'<li>{swatch(p)}{escape(p.replace("_", " "))}</li>' for p in parts)
    return (f'<div class="fig-narrow" id="{fid}-list"><p class="chart-title">{escape(title)}</p>'
            f'<ul class="chart-key" aria-label="Key">{key}</ul><ul class="chart-list">{"".join(items)}</ul></div>')


# ---------------------------------------------------------------- one builder per figure, fed by the analysis tables
JOURNEY_PARTS = ("completed", "blocked", "not_found", "error")


def _sym_range(rows: list[dict]) -> tuple[float, float]:
    """Symmetric x range around 0 that holds every estimate and CI, rounded up to a multiple of 10."""
    vals = [abs(v) for r in rows for v in (r.get("estimate"), r.get("ci_low"), r.get("ci_high")) if v is not None]
    top = max([10.0, *vals])
    top = 10.0 * -(-top // 10)
    return -top, top


def f1_site_scores(t1: list[dict], scores_by_sector: dict[str, list[float]], standalone=False, lay: dict = SCREEN) -> str:
    med = {r["sector"]: r for r in t1 if r["metric"] == "median site score (0-100)"}
    groups = [(plain(sector), scores_by_sector.get(sector, []), med[sector]) for sector in med]
    return dot_plot("f1", "F1. Site scores per sector (0-100)", groups, standalone, lay)


def f2_sector_comparison(t2: list[dict], standalone=False, lay: dict = SCREEN) -> str:
    rows = [{"label": plain(r["comparison"]), "estimate": r["median_diff"],
             "ci_low": r["ci_low"], "ci_high": r["ci_high"], "n": f"{r['n_a']} + {r['n_b']}", "n_unit": "sites",
             "note": r["note"]} for r in t2]
    lo, hi = _sym_range(rows)
    return estimate_chart("f2", "F2. Difference in median site score (regulated finance minus the other group)", rows,
                          x_min=lo, x_max=hi, zero_line=True, standalone=standalone, lay=lay)


def f3_india_rules(t3: list[dict], standalone=False, lay: dict = SCREEN) -> str:
    rows = [{**r, "label": f"{r['rule_id']} ({plain(r['outcome']).lower()})"} for r in t3
            if r["sector"] == "all" and r["metric"] == "sites with at least one finding (%)"]
    return estimate_chart("f3", "F3. Sites with at least one India-specific finding (%, all sectors)", rows,
                          unit="%", standalone=standalone, lay=lay)


def f4_journeys(t4: list[dict], standalone=False, lay: dict = SCREEN) -> str:
    counts: dict[str, dict[str, int]] = {}
    for r in t4:
        for p in JOURNEY_PARTS:
            if r["metric"] == f"journeys {p.replace('_', ' ')} (count)":
                counts.setdefault(r["sector"], {})[p] = r["estimate"]
    return stacked_counts("f4", "F4. Keyboard journey outcomes per sector",
                          [(plain(sector), c) for sector, c in counts.items()], JOURNEY_PARTS,
                          standalone, lay)


def f5_fix_verification(t5: list[dict], standalone=False, lay: dict = SCREEN) -> str:
    # Only rules with a computed value; the others are listed, with the reason, in table T5.
    rows = [{**r, "label": r["rule_id"]} for r in t5 if r["metric"] == "verified / fixes suggested (%)"
            and r.get("estimate") is not None]
    return estimate_chart("f5", "F5. Suggested fixes that were verified (%)", rows, unit="%", standalone=standalone,
                          lay=lay)


def f6_score_change(t7: list[dict], standalone=False, lay: dict = SCREEN) -> str:
    rows = [{**r, "label": "all sites in both waves"} for r in t7 if r["metric"].startswith("median change in site score")]
    lo, hi = _sym_range(rows)
    return estimate_chart("f6", "F6. Median change in site score, wave 2 minus wave 1", rows, x_min=lo, x_max=hi,
                          zero_line=True, standalone=standalone, lay=lay)


def page_css() -> str:
    """CSS for figures inline in analysis.html: each class takes the page theme's colour (so the reader's light or
    dark choice applies), and in forced-colours mode the system colours."""
    out = [".fig{display:block;width:100%;height:auto;background:var(--surface)}",
           ".fig.fig-bar{height:16px;background:transparent}",
           ".fig-bar .fig-mark{stroke:var(--accent)}.fig-bar .fig-muted{stroke:var(--muted)}"]
    for cls, (tok, _) in FIG_CLASSES.items():
        prop = "stroke" if cls in ("fig-axis", "fig-ci", "fig-zero") else "fill"
        out.append(f".fig .{cls}{{{prop}:var(--{tok})}}")
    out.append("@media (forced-colors: active){.fig{background:Canvas}.fig text{fill:CanvasText}"
               ".fig line{stroke:CanvasText}.fig circle,.fig rect{fill:Highlight}}")
    return "\n".join(out)


# ---------------------------------------------------------------- V4: a keyboard journey as a path of Tab stops
JOURNEY_OUTCOMES = {
    "goal": "goal reached",
    "stuck": "stuck here (keyboard trap)",
    "mislabelled": "shows the goal but is announced differently",
    "not_reached": "goal not reached by Tab",
    "not_found": "goal not found on this page",
    "error": "the journey could not run",
}
PER_ROW, STEP_X, ROW_H = 8, 84, 74


def journey_markers(j: dict) -> dict:
    """Where a journey ended: {"kind": one of JOURNEY_OUTCOMES, "stop": 1-based stop it ended on, or None}.
    Read from the stored status and journey findings (JRN-TRAP, JRN-LABEL, JRN-REACH), never guessed."""
    n = len(j.get("steps") or [])
    rules = {f["rule_id"] if isinstance(f, dict) else f.rule_id for f in j.get("findings") or []}
    status = j.get("status")
    if status == "completed":
        return {"kind": "goal", "stop": n or None}
    if status == "blocked":
        if "JRN-TRAP" in rules:
            return {"kind": "stuck", "stop": n or None}
        if "JRN-LABEL" in rules:
            return {"kind": "mislabelled", "stop": n or None}
        return {"kind": "not_reached", "stop": None}
    if status == "not_found":
        return {"kind": "not_found", "stop": None}
    return {"kind": "error", "stop": None}


def _short(text: str, n: int = 11) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else text[: n - 1] + "…"


def journey_path(j: dict, fid: str, max_stops: int | None = None) -> str:
    """An inline SVG of the Tab stops in order: numbered circles joined by a line, wrapping into rows, each with the
    role a screen reader announced. The end is marked with a shape AND a word (double ring + "goal", square +
    "stuck" ...), never by colour alone. Long journeys draw the first stops and the last one, with the number left
    out. Returns "" for a journey without steps (its reason is shown as text)."""
    from . import config
    steps = j.get("steps") or []
    if not steps:
        return ""
    cap = max_stops or config.JOURNEY_SVG_MAX_STOPS
    marks = journey_markers(j)
    shown = list(range(len(steps))) if len(steps) <= cap else list(range(cap - 1)) + [len(steps) - 1]
    gap_after = cap - 2 if len(steps) > cap else None
    rows = (len(shown) + PER_ROW - 1) // PER_ROW
    end_text = marks["kind"] in ("not_reached", "not_found")
    h = rows * ROW_H + (34 if end_text else 10)
    pos = [(40 + (k % PER_ROW) * STEP_X, 26 + (k // PER_ROW) * ROW_H) for k in range(len(shown))]
    body = []
    for k in range(1, len(pos)):
        (x1, y1), (x2, y2) = pos[k - 1], pos[k]
        dash = ' stroke-dasharray="4 4"' if gap_after is not None and k - 1 == gap_after else ""
        body.append(f'<line class="jpath-line" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}"{dash}/>')
    for k, idx in enumerate(shown):
        x, y = pos[k]
        st = steps[idx]
        role = st["role"] if isinstance(st, dict) else st.role
        stop_no = idx + 1
        kind = marks["kind"] if marks["stop"] == stop_no else ""
        if kind == "goal":
            body.append(f'<circle class="jpath-goal" cx="{x}" cy="{y}" r="19"/>')
        if kind in ("stuck", "mislabelled"):
            body.append(f'<rect class="jpath-stuck" x="{x - 16}" y="{y - 16}" width="32" height="32"/>')
        else:
            body.append(f'<circle class="jpath-stop" cx="{x}" cy="{y}" r="14"/>')
        body.append(f'<text class="jpath-num" x="{x}" y="{y + 4}" text-anchor="middle">{stop_no}</text>')
        body.append(f'<text class="jpath-role" x="{x}" y="{y + 32}" text-anchor="middle">{escape(_short(role or "?"))}</text>')
        if kind:
            word = {"goal": "goal", "stuck": "stuck", "mislabelled": "wrong name"}[kind]
            body.append(f'<text class="jpath-mark" x="{x}" y="{y + 46}" text-anchor="middle">{word}</text>')
        if gap_after is not None and k == gap_after:
            body.append(f'<text class="jpath-role" x="{x + STEP_X // 2}" y="{y - 20}" text-anchor="middle">'
                        f'+{len(steps) - cap} more</text>')
    if end_text:
        body.append(f'<text class="jpath-mark" x="24" y="{h - 10}">{escape(JOURNEY_OUTCOMES[marks["kind"]])}</text>')
    goal = j.get("goal", "")
    outcome = JOURNEY_OUTCOMES[marks["kind"]] + (f" at stop {marks['stop']}" if marks["stop"] else "")
    title = f"Keyboard path for {goal}: {len(steps)} Tab {'stop' if len(steps) == 1 else 'stops'}, {outcome}"
    desc = _describe("Stops in the order a keyboard user reaches them:",
                     [f"{i + 1} {(s['role'] if isinstance(s, dict) else s.role) or 'unknown role'} "
                      f"{(s['name'] if isinstance(s, dict) else s.name) or '(no name)'}" for i, s in enumerate(steps)])
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {40 + PER_ROW * STEP_X} {h}" role="img" '
            f'aria-labelledby="{fid}-title {fid}-desc" class="jpath" font-family="system-ui, sans-serif" font-size="12">'
            f'<title id="{fid}-title">{escape(title)}</title><desc id="{fid}-desc">{escape(desc + " " + outcome + ".")}</desc>'
            + "".join(body) + "</svg>")
