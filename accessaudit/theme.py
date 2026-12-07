"""Design tokens for every generated HTML page (report now, dashboard later).

One source of truth: the colours live here as data, `css_variables()` turns them
into CSS custom properties, and tests/test_units.py checks every text/background
pair against WCAG 2.x contrast (1.4.3: 4.5:1 for text, 1.4.11: 3:1 for UI parts).
An accessibility tool whose own colours fail contrast would not be credible.
"""
from __future__ import annotations

# Severity / outcome colours are used for text on their own tinted background
# ("*_bg"), for text on the page surfaces, and as bar segments (non-text, 3:1).
TOKENS: dict[str, dict[str, str]] = {
    "light": {
        "bg": "#f4f6f9",          # page background (cool grey, softer than white)
        "surface": "#ffffff",     # cards, tables
        "surface-2": "#eef1f5",   # code blocks, table headers, toolbars
        "text": "#101828",
        "muted": "#475467",
        "line": "#dde2e9",        # decorative separators (no contrast requirement)
        "line-strong": "#7c8696",  # borders of interactive controls (>= 3:1)
        "accent": "#1d4ed8",
        "accent-soft": "#e8eefc",
        "focus": "#1d4ed8",
        "masthead": "#0b1f3a",    # dark identity band at the top
        "masthead-text": "#ffffff",
        "masthead-muted": "#c3cede",
        "masthead-accent": "#9cc2ff",
        "critical": "#b42318", "critical-bg": "#fdecea",
        "serious": "#9a4600", "serious-bg": "#fff0de",
        "moderate": "#735600", "moderate-bg": "#fbf3d5",
        "minor": "#475467", "minor-bg": "#eef1f5",
        "ok": "#067647", "ok-bg": "#e3f5eb",
        "review": "#6b3fa0", "review-bg": "#f1ebfa",
        "advisory": "#1c5d8c", "advisory-bg": "#e4eff8",
    },
    "dark": {
        "bg": "#0d1117",
        "surface": "#151b23",
        "surface-2": "#1e2631",
        "text": "#e6edf3",
        "muted": "#a3afbd",
        "line": "#2a333f",
        "line-strong": "#6e7a8a",
        "accent": "#7fadff",
        "accent-soft": "#172540",
        "focus": "#7fadff",
        "masthead": "#0a1424",
        "masthead-text": "#f5f7fa",
        "masthead-muted": "#a9b6c8",
        "masthead-accent": "#8fb8ff",
        "critical": "#ff8f86", "critical-bg": "#3b1614",
        "serious": "#ffb46b", "serious-bg": "#3a230d",
        "moderate": "#ecd06a", "moderate-bg": "#30280c",
        "minor": "#b9c4d1", "minor-bg": "#222a34",
        "ok": "#6fd69a", "ok-bg": "#10301e",
        "review": "#c9a8ff", "review-bg": "#2a1e3f",
        "advisory": "#8cc6f0", "advisory-bg": "#132a3d",
    },
}

SEVERITIES = ("critical", "serious", "moderate", "minor")
STATUS_COLOURS = SEVERITIES + ("ok", "review", "advisory")

# (foreground, background, minimum ratio) pairs that must hold in BOTH themes.
TEXT_SURFACES = ("bg", "surface", "surface-2")
CONTRAST_PAIRS: list[tuple[str, str, float]] = (
    [(fg, bg, 4.5) for fg in ("text", "muted", "accent") for bg in TEXT_SURFACES]
    + [(c, bg, 4.5) for c in STATUS_COLOURS for bg in ("surface", f"{c}-bg")]
    + [(c, "accent-soft", 4.5) for c in ("text", "accent")]
    + [("text", "ok-bg", 4.5), ("text", "critical-bg", 4.5)]   # V5: added / removed text in a fix's before-after view
    + [(fg, "masthead", 4.5) for fg in ("masthead-text", "masthead-muted", "masthead-accent")]
    + [("masthead", "masthead-accent", 4.5)]                # masthead colour on the accent (kept as a design rule)
    + [("line-strong", bg, 3.0) for bg in ("bg", "surface")]
    + [("focus", bg, 3.0) for bg in TEXT_SURFACES]
    + [(c, "surface", 3.0) for c in SEVERITIES]            # bar segments are graphics
)


def css_variables() -> str:
    """CSS for both themes.

    Default = light. Dark applies when the OS asks for it (prefers-color-scheme)
    unless the reader forced light with the theme switch, or when they forced dark.
    """
    def block(sel: str, theme: str) -> str:
        body = " ".join(f"--{k}: {v};" for k, v in TOKENS[theme].items())
        return f"{sel} {{ {body} }}"
    return "\n".join([
        block(":root", "light"),
        "@media (prefers-color-scheme: dark) {",
        block(':root:not([data-theme="light"])', "dark"),
        "}",
        block(':root[data-theme="dark"]', "dark"),
        ':root { color-scheme: light dark; }',
        ':root[data-theme="light"] { color-scheme: light; }',
        ':root[data-theme="dark"] { color-scheme: dark; }',
    ])
