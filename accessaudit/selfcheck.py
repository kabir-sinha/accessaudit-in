"""U3: the generated outputs checked like any audited page: report.html and analysis.html opened from the local file
(file://, every other request is blocked, so nothing leaves this computer), audited with axe-core and the AccessAudit-IN rules,
walked with the Tab key alone, and reflowed at 200% zoom and at 320 px width.

Target: zero violations and zero advisories, every control reachable by Tab with a visible focus, no horizontal
scrolling. check_page() returns what is left; `accessaudit check-output` prints it.
"""
from __future__ import annotations

from pathlib import Path

# (name, viewport, device scale, colour scheme). 200% zoom = half the CSS width at twice the pixel density.
CONDITIONS = (("100% light", {"width": 1366, "height": 800}, 1, "light"),
              ("100% dark", {"width": 1366, "height": 800}, 1, "dark"),
              ("200% zoom", {"width": 683, "height": 400}, 2, "light"),
              ("320 px", {"width": 320, "height": 640}, 1, "light"))

# Elements a keyboard user must be able to reach with Tab. A radio group and a tab list are one Tab stop each
# (arrow keys move inside them), and controls JavaScript keeps hidden are not on the page.
_CONTROLS_JS = """() => {
  const sel = 'a[href], button, input, select, textarea, summary, [tabindex]';
  const visible = e => e.checkVisibility({contentVisibilityAuto: true, visibilityProperty: true});  // closed <details> too
  const seen = new Set();
  return [...document.querySelectorAll(sel)].filter(e => {
    if (!visible(e) || e.disabled || e.tabIndex < 0 || e.closest('[inert]')) return false;
    if (e.type === 'radio') { if (seen.has(e.name)) return false; seen.add(e.name); }
    return true;
  }).map((e, i) => { e.dataset.aaCtl = i; return i; }).length;
}"""

_FOCUS_JS = """() => {
  const e = document.activeElement;
  if (!e || e === document.body) return null;
  const s = getComputedStyle(e);
  const ring = (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || s.boxShadow !== 'none';
  const radioGroup = e.type === 'radio'
    ? [...document.querySelectorAll('input[type=radio][name="' + e.name + '"]')].map(r => r.dataset.aaCtl).find(Boolean)
    : null;
  return {id: e.dataset.aaCtl ?? radioGroup ?? null, ring,
          what: (e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + ' ' + (e.textContent || '').trim()).slice(0, 80)};
}"""


def _violations(page) -> list[str]:
    """Violations and advisories of axe-core (WCAG 2.1 A/AA plus the advisory run) and the India rules, with every
    <details> opened so folded content is checked too."""
    from . import india_rules
    from .axe_runner import run_axe
    page.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    found, _, _, _ = run_axe(page, "self-check")
    found += india_rules.evaluate(india_rules.collect(page), "self-check")
    return sorted({f"{f.outcome}: {f.rule_id} at {f.selector or 'page'}" for f in found
                   if f.outcome in ("violation", "advisory")})


def tab_walk(page, open_details: bool = False) -> dict:
    """Press Tab from the top until focus leaves the page or comes back to the first stop. Returns the controls
    count, those never reached, those reached without a visible focus indicator, and whether focus got stuck."""
    if open_details:
        page.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
    total = page.evaluate(_CONTROLS_JS)
    reached, no_ring, first, stuck, last = set(), [], None, False, None
    for _ in range(total * 2 + 20):
        page.keyboard.press("Tab")
        f = page.evaluate(_FOCUS_JS)
        if f is None:                                    # focus left the document: the walk is complete
            break
        key = f["id"] if f["id"] is not None else f["what"]
        if key == first:
            break
        if key == last:                                  # Tab did not move: a trap
            stuck = True
            break
        first = key if first is None else first
        last = key
        if f["id"] is not None:
            reached.add(str(f["id"]))
        if not f["ring"]:
            no_ring.append(f["what"])
    missed = page.evaluate("ids => [...document.querySelectorAll('[data-aa-ctl]')].filter(e => !ids.includes("
                           "e.dataset.aaCtl)).map(e => (e.tagName.toLowerCase() + ' ' + (e.textContent || '')"
                           ".trim()).slice(0, 80))", sorted(reached))
    return {"controls": total, "reached": len(reached), "missed": missed, "no_visible_focus": no_ring, "stuck": stuck}


def check_page(browser, path: Path) -> dict:
    """Every condition for one local HTML file. Nothing but the file itself is loaded."""
    url = Path(path).resolve().as_uri()
    out = {"page": Path(path).name, "conditions": {}, "blocked_requests": 0}

    def only_files(route):                               # no network: only local files may load
        if route.request.url.startswith("file:"):
            route.continue_()
        else:
            out["blocked_requests"] += 1
            route.abort()
    for name, viewport, scale, scheme in CONDITIONS:
        ctx = browser.new_context(viewport=viewport, device_scale_factor=scale, color_scheme=scheme)
        ctx.route("**/*", only_files)
        page = ctx.new_page()
        page.goto(url)
        res = {"tab": tab_walk(page), "tab_details_open": None}
        page.goto(url)
        res["tab_details_open"] = tab_walk(page, open_details=True)
        page.goto(url)
        res["violations"] = _violations(page)
        res["scroll_width"] = page.evaluate("document.documentElement.scrollWidth")
        res["reflow_ok"] = res["scroll_width"] <= viewport["width"]
        out["conditions"][name] = res
        ctx.close()
    return out


def problems(result: dict) -> list[str]:
    """Everything left to fix, one line each; [] = the target is met."""
    left = [f"page asked for {result['blocked_requests']} outside resource(s) (blocked)"] \
        if result.get("blocked_requests") else []
    for name, r in result["conditions"].items():
        left += [f"{name}: {v}" for v in r["violations"]]
        if not r["reflow_ok"]:
            left.append(f"{name}: horizontal scrolling ({r['scroll_width']} px wide)")
        for label, t in (("Tab", r["tab"]), ("Tab, sections open", r["tab_details_open"])):
            left += [f"{name}, {label}: not reachable: {m}" for m in t["missed"]]
            left += [f"{name}, {label}: no visible focus: {m}" for m in t["no_visible_focus"]]
            if t["stuck"]:
                left.append(f"{name}, {label}: focus stuck")
    return left


def run(paths: list[Path], headless: bool = True) -> dict[str, list[str]]:
    """check_page() for each file in one browser: file name -> what is left."""
    from .auditor import open_browser
    with open_browser(headless=headless) as b:
        return {Path(p).name: problems(check_page(b, Path(p))) for p in paths}


__all__ = ["CONDITIONS", "check_page", "problems", "run", "tab_walk"]
