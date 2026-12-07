"""Keyboard journey agent: "can a keyboard / screen-reader user reach X?"

It behaves like a blind user who navigates with Tab and listens to what the
screen reader announces. At every Tab press we ask Chromium's accessibility
tree (via the DevTools protocol) for the focused element's ROLE and NAME -
exactly what NVDA/JAWS/TalkBack would announce - instead of looking at pixels.

Inspired by AXNav (Taeb et al., CHI 2024), which replays accessibility tests
on iOS with an LLM planner. Ours is deterministic (no LLM): a goal is a list
of names the target may be announced as, so results are reproducible and
explainable in a viva.

Safety: the agent only presses Tab (and Shift+Tab is never needed). It never
types, never presses Enter, never submits a form.

Findings produced
  JRN-REACH   target visible to mouse users but never reached by Tab (WCAG 2.1.1)
  JRN-TRAP    focus stuck on one element (WCAG 2.1.2)
  JRN-NAME    focus stop announced with no name (WCAG 4.1.2)
  JRN-LABEL   visible label not contained in announced name (WCAG 2.5.3)
  JRN-FOCUS   focused element shows no visible focus indicator (needs review, WCAG 2.4.7)
              1.0: the focused element has neither an outline nor a box-shadow.
              1.1: nothing visible changes between focused and unfocused: outline, box-shadow, border, background,
                   colour or text decoration of the element, its parent or its grandparent (an indicator drawn on a
                   container, :focus-within, counts). Read after transitions end; same Tab stops as 1.0.
"""
from __future__ import annotations

import re
import unicodedata

from . import config, pagejs, ruleset
from .models import Finding, JourneyResult, JourneyStep

# Deepest focused element: through shadow roots and same-origin iframes.
_DEEP_ACTIVE = """
  const deepActive = () => {
    let a = document.activeElement, crossOrigin = false, framePath = [];
    for (let guard = 0; guard < 20 && a; guard++) {
      if (a.shadowRoot && a.shadowRoot.activeElement) { a = a.shadowRoot.activeElement; continue; }
      if (a.nodeName === 'IFRAME' || a.nodeName === 'FRAME') {
        let doc = null;
        try { doc = a.contentDocument; } catch (e) { doc = null; }
        if (!doc) { crossOrigin = true; break; }
        if (!doc.activeElement || doc.activeElement === doc.body) break;
        framePath.push(a); a = doc.activeElement; continue;
      }
      break;
    }
    return {a, crossOrigin, framePath};
  };
"""
_ACTIVE_EXPR = "(() => {" + _DEEP_ACTIVE + " return deepActive().a; })()"

_INFO_JS = r"""
() => {""" + _DEEP_ACTIVE + r"""
  const {a, crossOrigin, framePath} = deepActive();
  if (!a || a === document.body || a === document.documentElement) return {body: true};
  const cssPath = (el) => {
    if (el.id && /^[A-Za-z][\w-]*$/.test(el.id)) return '#' + el.id;
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 6) {
      let p = el.nodeName.toLowerCase();
      if (el.id && /^[A-Za-z][\w-]*$/.test(el.id)) { parts.unshift('#' + el.id); break; }
      const sib = el.parentElement ? Array.from(el.parentElement.children).filter(c => c.nodeName === el.nodeName) : [];
      if (sib.length > 1) p += ':nth-of-type(' + (sib.indexOf(el) + 1) + ')';
      parts.unshift(p); el = el.parentElement;
    }
    return parts.join(' > ');
  };
  const win = (a.ownerDocument && a.ownerDocument.defaultView) || window;
  const s = win.getComputedStyle(a);
  const outline = s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0;
  const shadow = s.boxShadow && s.boxShadow !== 'none';
  const sel = framePath.map(cssPath).concat([cssPath(a)]).join(' >>> ');
  return {body: false, selector: sel, html: a.outerHTML.slice(0, 300), crossOrigin: crossOrigin,
          inFrame: framePath.length > 0 || crossOrigin,
          visibleText: crossOrigin ? '' : (a.innerText || a.value || '').trim().slice(0, 120),
          focusStyle: crossOrigin ? true : (outline || shadow), tag: a.nodeName.toLowerCase()};
}
"""

# JRN-FOCUS 1.1: the focused element's style while focused, and the previous stop's style after focus left it. The
# previous stop is kept in the page (window.__accessauditFocusPrev) between two Tab presses: no extra focus change and
# no request. A stop that is gone, hidden or still focused afterwards cannot be judged.
_FOCUS_PROPS = ["outlineStyle", "outlineWidth", "outlineColor", "outlineOffset", "boxShadow",
                *[f"border{side}{p}" for side in ("Top", "Right", "Bottom", "Left") for p in ("Width", "Style", "Color")],
                "backgroundColor", "backgroundImage", "color", "textDecorationLine", "textDecorationStyle",
                "textDecorationColor", "textDecorationThickness"]
_FOCUS11_JS = r"""
async ({props, waitMs, finish}) => {""" + _DEEP_ACTIVE + r"""
  const KEY = '__accessauditFocusPrev';
  const styleOf = (el) => {
    if (!el || el.nodeType !== 1) return null;
    const s = ((el.ownerDocument && el.ownerDocument.defaultView) || window).getComputedStyle(el);
    const o = {}; for (const p of props) o[p] = s[p]; return o;
  };
  const snap = (el) => ({self: styleOf(el), parent: styleOf(el.parentElement),
                         grandparent: styleOf(el.parentElement && el.parentElement.parentElement)});
  const family = (el) => el ? [el, el.parentElement, el.parentElement && el.parentElement.parentElement] : [];
  const settle = async (els) => {
    const anims = els.filter(Boolean).flatMap(e => e.getAnimations ? e.getAnimations() : []);
    if (!anims.length) return;
    await Promise.race([Promise.all(anims.map(x => x.finished.catch(() => null))),
                        new Promise(r => setTimeout(r, waitMs))]);
  };
  const shown = (el) => el.isConnected && (el.checkVisibility ? el.checkVisibility() : true) &&
                        el.getBoundingClientRect().width + el.getBoundingClientRect().height > 0;
  const prev = window[KEY] || null;
  let cur = null, cross = false;
  if (finish) {
    const {a} = deepActive();
    if (a && a !== document.body && a.blur) a.blur();
  } else {
    const d = deepActive();
    cross = d.crossOrigin;
    if (d.a && d.a !== document.body && d.a !== document.documentElement && !d.crossOrigin) cur = d.a;
  }
  await settle([...family(cur), ...family(prev && prev.el)]);
  const out = {prev: null, current: !!cur, cross: cross};
  if (prev) {
    if (prev.el === cur) { out.prev = {judged: false, why: 'still focused'}; }
    else if (!shown(prev.el)) { out.prev = {judged: false, why: 'gone or hidden after focus left'}; }
    else { out.prev = {judged: true, focused: prev.focused, unfocused: snap(prev.el)}; }
  }
  if (finish) { delete window[KEY]; }
  else if (cur && !(prev && prev.el === cur)) { window[KEY] = {el: cur, focused: snap(cur)}; }
  else if (!cur) { delete window[KEY]; }
  return out;
}
"""

_CANDIDATES_JS = r"""
(patterns) => {
  const res = [];
  const re = new RegExp(patterns.join('|'), 'i');
  const els = Array.from(document.querySelectorAll('a, button, [role], [onclick], div, span, li, input[type=submit], input[type=button]'));
  for (const el of els) {
    const txt = ((el.innerText || el.value || '') + ' ' + (el.getAttribute('aria-label') || '') + ' ' + (el.getAttribute('title') || '')).trim();
    if (!txt || txt.length > 60 || !re.test(txt)) continue;
    // only the innermost matching element
    if (Array.from(el.children).some(c => re.test((c.innerText || '') + (c.getAttribute('aria-label') || '')))) continue;
    const s = getComputedStyle(el); const r = el.getBoundingClientRect();
    if (s.display === 'none' || s.visibility === 'hidden' || (r.width === 0 && r.height === 0)) continue;
    const clickable = el.matches('a[href], button, input, [role=button], [role=link], [onclick]') || s.cursor === 'pointer';
    if (!clickable) continue;
    res.push({html: el.outerHTML.slice(0, 300), text: txt.slice(0, 60), focusable: el.tabIndex >= 0,
              tag: el.nodeName.toLowerCase()});
    if (res.length >= 10) break;
  }
  return res;
}
"""


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").lower()
    return re.sub(r"\s+", " ", s).strip()


def _matches(name: str, synonyms: list[str]) -> bool:
    n = _norm(name)
    return any(_norm(x) in n for x in synonyms if x)


def _seen(style: dict) -> dict:
    """The properties of one state that can be seen: an outline, border side or text decoration whose style is none
    draws nothing, so its width, colour and offset are dropped (Chromium's focus style sets outline-offset even under
    outline: none)."""
    out = dict(style)
    hidden = {"outlineStyle": ("outlineWidth", "outlineColor", "outlineOffset"),
              "textDecorationLine": ("textDecorationStyle", "textDecorationColor", "textDecorationThickness"),
              **{f"border{side}Style": (f"border{side}Width", f"border{side}Color")
                 for side in ("Top", "Right", "Bottom", "Left")}}
    for key, deps in hidden.items():
        if out.get(key) in ("none", "hidden"):
            for d in deps:
                out.pop(d, None)
    return out


def focus_changed(focused: dict, unfocused: dict) -> bool:
    """Pure (JRN-FOCUS 1.1): True when anything visible of the focus indicator (_seen) differs between the focused and
    the unfocused state of the element, its parent or its grandparent. A part missing in either state is skipped."""
    for part in ("self", "parent", "grandparent"):
        a, b = (focused or {}).get(part), (unfocused or {}).get(part)
        if a is None or b is None:
            continue
        a, b = _seen(a), _seen(b)
        if any(a.get(k) != b.get(k) for k in set(a) | set(b)):
            return True
    return False


class _FocusTracker:
    """JRN-FOCUS 1.1 over the stops of one walk: each stop is judged when focus leaves it (the next Tab press, or a
    blur at the end of the walk). Counts stops with no visible change (flagged) and stops that could not be judged."""

    def __init__(self, page):
        self.page, self.pending, self.flagged, self.not_judged, self.judged = page, None, [], 0, 0
        self.broken = False

    def _run(self, finish: bool) -> dict:
        """One read in the page. If it fails (a page script broke it), the walk goes on unchanged: the stop waiting to
        be judged and every later one count as not judged."""
        if self.broken:
            return {"prev": {"judged": False}, "current": False}
        try:
            return pagejs.evaluate(self.page, _FOCUS11_JS, {"props": _FOCUS_PROPS, "finish": finish,
                                                            "waitMs": config.FOCUS_TRANSITION_WAIT_MS})
        except Exception:
            self.broken = True
            return {"prev": {"judged": False}, "current": False}

    def _judge(self, p: dict | None):
        if p is None or self.pending is None:
            return
        if not p.get("judged"):
            self.not_judged += 1
            return
        self.judged += 1
        if not focus_changed(p["focused"], p["unfocused"]):
            self.flagged.append(self.pending)

    def step(self, info: dict):
        """After a Tab press: judge the previous stop and remember this one. The same element again (a possible trap)
        is judged when focus finally leaves it; a stop inside a cross-origin frame cannot be judged."""
        r = self._run(False)
        p = r.get("prev")
        if p is not None and p.get("why") == "still focused":
            return
        self._judge(p)
        self.pending = None
        if info.get("crossOrigin"):
            self.not_judged += 1
        elif r.get("current"):
            self.pending = info

    def finish(self):
        """End of the walk: blur the last stop (a script blur, no key press) and judge it."""
        self._judge(self._run(True).get("prev"))
        self.pending = None


def is_goal(role: str, name: str, synonyms: list[str]) -> bool:
    """Pure: the focused element reaches the goal only if its role is one a user activates (config.JOURNEY_GOAL_ROLES),
    its accessible name is short (config.JOURNEY_GOAL_NAME_MAX_CHARS) and the name contains one of the phrases."""
    return (role in config.JOURNEY_GOAL_ROLES and len(name.strip()) <= config.JOURNEY_GOAL_NAME_MAX_CHARS
            and _matches(name, synonyms))


class _AX:
    """Tiny wrapper around a CDP session for focused-element role/name."""

    def __init__(self, page):
        self.cdp = page.context.new_cdp_session(page)
        self.cdp.send("Accessibility.enable")

    def focused(self) -> tuple[str, str]:
        r = self.cdp.send("Runtime.evaluate", {"expression": _ACTIVE_EXPR})
        oid = r.get("result", {}).get("objectId")
        if not oid:
            return "", ""
        try:
            tree = self.cdp.send("Accessibility.getPartialAXTree", {"objectId": oid, "fetchRelatives": False})
        except Exception:
            return "", ""
        finally:
            try:
                self.cdp.send("Runtime.releaseObject", {"objectId": oid})
            except Exception:
                pass
        nodes = tree.get("nodes", [])
        if not nodes:
            return "", ""
        node = nodes[0]
        role = (node.get("role") or {}).get("value", "")
        name = (node.get("name") or {}).get("value", "")
        return str(role), str(name)

    def close(self):
        try:
            self.cdp.detach()
        except Exception:
            pass


def run_journey(page, goal: dict, url: str, rules: str | None = None) -> JourneyResult:
    """goal = {"goal": "Login", "match": ["login", "log in", "sign in", "लॉग इन"], "max_tabs": 60}
    rules: the rules version (default config.RULES_VERSION)."""
    rules = rules or config.RULES_VERSION
    return run_journey_versions(page, goal, url, (rules,))[rules]


def run_journey_versions(page, goal: dict, url: str, versions: tuple[str, ...]) -> dict[str, JourneyResult]:
    """One Tab walk, evaluated with each rules version (R1 paired runs): {version: JourneyResult}. The walk, its steps
    and status are the same for every version; only rules whose version differs (JRN-FOCUS) can differ."""
    import copy
    for v in versions:
        ruleset.check(v)
    synonyms = goal.get("match") or [goal["goal"]]
    max_tabs = int(goal.get("max_tabs", config.JOURNEY_MAX_TABS))
    patterns = [re.escape(s) for s in synonyms]
    candidates = pagejs.evaluate(page, _CANDIDATES_JS, patterns)

    ax = _AX(page)
    tracker = _FocusTracker(page) if any(ruleset.rule_version("JRN-FOCUS", v) != ruleset.V1 for v in versions) else None
    steps: list[JourneyStep] = []
    findings: list[Finding] = []
    unnamed_reported: set[str] = set()
    no_focus_style: list[dict] = []
    last_sel, repeat = None, 0
    cross_origin_tabs = 0
    status, reason = "not_found", ""

    try:
        pagejs.evaluate(page, "() => { if (document.activeElement) document.activeElement.blur(); window.scrollTo(0,0); }")
        for i in range(1, max_tabs + 1):
            page.keyboard.press("Tab")
            info = pagejs.evaluate(page, _INFO_JS)
            if info.get("body"):
                if tracker:
                    tracker.step(info)
                if i > 1:
                    # focus left the page: we cycled through every stop
                    reason = f"Cycled through all {i - 1} keyboard stops without reaching the target."
                    break
                continue
            role, name = ax.focused()
            if tracker:            # JRN-FOCUS 1.1, after the 1.0 reads above so those stay exactly as they were
                tracker.step(info)
            steps.append(JourneyStep(index=i, role=role, name=name, selector=info["selector"]))

            if info.get("crossOrigin"):
                # Focus is inside a cross-origin iframe: we cannot see where, so the
                # repeated <iframe> is NOT evidence of a trap. Note it and keep going.
                steps[-1].note = "inside cross-origin frame (not inspectable)"
                repeat, last_sel = 0, None
                cross_origin_tabs += 1
                if cross_origin_tabs > max_tabs // 2:
                    status, reason = "error", "Focus stayed inside a cross-origin frame; journey could not be evaluated."
                    break
                continue
            if info["selector"] == last_sel:
                repeat += 1
                if repeat + 1 >= config.TRAP_REPEAT_LIMIT:
                    status, reason = "blocked", f"Keyboard focus is stuck on {info['selector']} (keyboard trap)."
                    findings.append(Finding("JRN-TRAP", "journey", "violation", "critical", url, info["selector"],
                                            info["html"], "Keyboard focus cannot move past this element.",
                                            ["2.1.2"], "https://www.w3.org/WAI/WCAG21/Understanding/no-keyboard-trap.html"))
                    break
            else:
                repeat = 0
            last_sel = info["selector"]

            if not name.strip() and info["selector"] not in unnamed_reported and role not in ("RootWebArea", "none", "generic", "Iframe"):
                unnamed_reported.add(info["selector"])
                findings.append(Finding("JRN-NAME", "journey", "violation", "serious", url, info["selector"], info["html"],
                                        f"Focus stop #{i} is announced as '{role}' with no name; a screen-reader user hears nothing useful.",
                                        ["4.1.2"], "https://www.w3.org/WAI/WCAG21/Understanding/name-role-value.html"))
            if not info.get("focusStyle"):
                no_focus_style.append(info)

            if is_goal(role, name, synonyms):
                status = "completed"
                reason = f"Reached '{name}' ({role}) after {i} Tab presses."
                break
            if _matches(info.get("visibleText", ""), synonyms) and not _matches(name, synonyms):
                status = "blocked"
                reason = (f"Reached the element showing '{info['visibleText']}' but it is announced as "
                          f"'{name or '(no name)'}' — a screen-reader user would not recognise it.")
                findings.append(Finding("JRN-LABEL", "journey", "violation", "serious", url, info["selector"], info["html"],
                                        reason, ["2.5.3", "4.1.2"],
                                        "https://www.w3.org/WAI/WCAG21/Understanding/label-in-name.html"))
                break
        else:
            reason = f"Target not reached within {max_tabs} Tab presses."

        if status == "not_found" and candidates:
            status = "blocked"
            c = candidates[0]
            why = "is not keyboard-focusable" if not c["focusable"] else "was not reached by keyboard"
            reason = f"'{c['text']}' is visible and clickable with a mouse but {why}. " + reason
            findings.append(Finding("JRN-REACH", "journey", "violation", "critical", url, "", c["html"],
                                    f"Mouse users can use '{c['text']}' but keyboard and screen-reader users cannot reach it.",
                                    ["2.1.1"], "https://www.w3.org/WAI/WCAG21/Understanding/keyboard.html"))
        elif status == "not_found":
            reason = reason or "Target not present on this page."

        if tracker:
            tracker.finish()
        focus = {v: _focus_finding_v1(no_focus_style, url) if ruleset.rule_version("JRN-FOCUS", v) == ruleset.V1
                 else _focus_finding_v11(tracker, url) for v in versions}
    except Exception as e:  # never crash a whole audit because of one journey
        status, reason = "error", f"{type(e).__name__}: {e}"
        focus = {}
    finally:
        ax.close()

    return {v: JourneyResult(goal=goal["goal"], url=url, status=status, reason=reason, tabs_used=len(steps),
                             steps=copy.deepcopy(steps), findings=copy.deepcopy(findings) + focus.get(v, []))
            for v in versions}


def _focus_finding_v11(t: _FocusTracker, url: str) -> list[Finding]:
    """JRN-FOCUS 1.1: one finding per journey when a judged stop showed no visible change between focused and unfocused.
    Stops that could not be judged are counted in the message, never passed or flagged."""
    if not t.flagged:
        return []
    ex = t.flagged[0]
    msg = (f"{len(t.flagged)} focus stop(s) showed no visible change when focused (outline, shadow, border, background, "
           "colour or underline of the element, its parent or grandparent).")
    if t.not_judged:
        msg += f" {t.not_judged} other stop(s) could not be judged (gone, hidden or in a cross-origin frame)."
    return [Finding("JRN-FOCUS", "journey", "needs_review", "moderate", url, ex["selector"], ex["html"],
                    msg + " Check that sighted keyboard users can see where focus is.",
                    ["2.4.7"], "https://www.w3.org/WAI/WCAG21/Understanding/focus-visible.html")]


def _focus_finding_v1(no_focus_style: list[dict], url: str) -> list[Finding]:
    """JRN-FOCUS 1.0: one finding per journey when a stop showed neither an outline nor a shadow while focused."""
    if not no_focus_style:
        return []
    ex = no_focus_style[0]
    return [Finding("JRN-FOCUS", "journey", "needs_review", "moderate", url, ex["selector"], ex["html"],
                    f"{len(no_focus_style)} focus stop(s) showed no outline or shadow when focused. "
                    "Check that sighted keyboard users can see where focus is.",
                    ["2.4.7"], "https://www.w3.org/WAI/WCAG21/Understanding/focus-visible.html")]
