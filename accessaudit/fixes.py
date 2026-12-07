"""Fix suggestions that are *structurally verified*.

For each supported violation the tool
  1. build a concrete code change (attribute/value),
  2. apply it to the live page in the browser,
  3. re-run the same check on the same element,
  4. undo the change,
and record `verified: true` only if the check now passes.

"Verified" means the automated rule passes, NOT that the content is good:
a placeholder alt text passes the rule but still needs a human to write the
real description. Such fixes carry `needs_human_content: true`.

Fixes are rule-based and deterministic.
"""
from __future__ import annotations

import re

from . import config, pagejs
from .models import Finding

# ---------------------------------------------------------------- colour maths
# WCAG 2.x relative luminance and contrast ratio (definitions in WCAG 2.1 §5).


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(rgb: tuple[int, int, int]) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(x) for x in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(fg: str, bg: str) -> float:
    l1, l2 = sorted((_lum(_hex_to_rgb(fg)), _lum(_hex_to_rgb(bg))), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def nearest_passing_fg(fg: str, bg: str, target: float = 4.5) -> str:
    """Smallest change to fg (towards black or white, whichever can reach target) giving >= target contrast."""
    r, g, b = _hex_to_rgb(fg)
    bg_l = _lum(_hex_to_rgb(bg))
    goal = (0, 0, 0) if bg_l > 0.18 else (255, 255, 255)
    best = None
    for step in range(0, 101):
        t = step / 100
        c = tuple(round(x + (y - x) * t) for x, y in zip((r, g, b), goal))
        hx = "#%02x%02x%02x" % c
        if contrast(hx, bg) >= target:
            best = hx
            break
    return best or ("#000000" if goal == (0, 0, 0) else "#ffffff")


# ---------------------------------------------------------------- label guesses
_ICON_HINTS = {
    "search": "Search", "menu": "Menu", "close": "Close", "login": "Log in", "user": "Account",
    "home": "Home", "cart": "Cart", "bell": "Notifications", "notif": "Notifications",
    "download": "Download", "print": "Print", "share": "Share", "next": "Next", "prev": "Previous",
    "facebook": "Facebook", "twitter": "X (Twitter)", "linkedin": "LinkedIn", "youtube": "YouTube",
    "instagram": "Instagram", "whatsapp": "WhatsApp",
}


def _humanize(token: str) -> str:
    token = re.sub(r"[_\-]+", " ", token or "").strip()
    token = re.sub(r"([a-z])([A-Z])", r"\1 \2", token)
    return token[:1].upper() + token[1:].lower() if token else ""


def guess_name(snippet: str) -> tuple[str, bool]:
    """Best-effort accessible name from the element's own HTML. Returns (name, needs_human)."""
    for attr in ("title", "placeholder", "data-title", "data-label", "value"):
        m = re.search(attr + r'\s*=\s*"([^"]{2,60})"', snippet, re.IGNORECASE)
        if m and m.group(1).strip():
            return m.group(1).strip(), False
    low = snippet.lower()
    for k, v in _ICON_HINTS.items():
        if k in low:
            return v, True
    for attr in ("name", "id"):
        m = re.search(attr + r'\s*=\s*"([^"]{2,40})"', snippet, re.IGNORECASE)
        if m:
            return _humanize(m.group(1)), True
    return "[describe purpose]", True


# ---------------------------------------------------------------- suggestions
def suggest(f: Finding, page_lang_hint: str = "en") -> dict | None:
    """Pure: finding -> proposed change (no browser)."""
    r = f.rule_id
    if r in ("image-alt", "input-image-alt", "role-img-alt", "svg-img-alt", "area-alt"):
        attr = "aria-label" if r in ("role-img-alt", "svg-img-alt") else "alt"
        return {"kind": "attr", "attr": attr, "value": "[describe the image, or use empty alt if decorative]",
                "needs_human_content": True,
                "explain": "Give the image a text alternative that says what it shows or does."}
    if r in ("button-name", "link-name", "aria-command-name", "aria-toggle-field-name", "input-button-name"):
        name, human = guess_name(f.snippet)
        return {"kind": "attr", "attr": "aria-label", "value": name, "needs_human_content": human,
                "explain": "Give the control a name that a screen reader can announce."}
    if r in ("label", "select-name", "aria-input-field-name"):
        name, human = guess_name(f.snippet)
        return {"kind": "attr", "attr": "aria-label", "value": name, "needs_human_content": human,
                "explain": "Associate a visible <label for=…> with the field (preferred); aria-label shown as a minimal fix."}
    if r == "frame-title":
        return {"kind": "attr", "attr": "title", "value": "[describe frame content]", "needs_human_content": True,
                "explain": "Give the iframe a title describing its content."}
    if r in ("html-has-lang", "html-lang-valid"):
        return {"kind": "attr", "attr": "lang", "value": page_lang_hint, "needs_human_content": False,
                "selector_override": "html", "explain": "Declare the page language on <html>."}
    if r == "document-title":
        return {"kind": "title", "value": "[page purpose] – [organisation]", "needs_human_content": True,
                "selector_override": "html", "explain": "Add a descriptive <title>."}
    if r == "color-contrast" and f.fix and f.fix.get("axe_data"):
        d = f.fix["axe_data"]
        fg, bg = d.get("fgColor"), d.get("bgColor")
        want = float(str(d.get("expectedContrastRatio", "4.5:1")).split(":")[0])
        if fg and bg and re.fullmatch(r"#[0-9a-fA-F]{6}", fg) and re.fullmatch(r"#[0-9a-fA-F]{6}", bg):
            new = nearest_passing_fg(fg, bg, want)
            return {"kind": "style", "prop": "color", "value": new, "needs_human_content": False,
                    "old": fg, "background": bg, "ratio_before": round(contrast(fg, bg), 2),
                    "ratio_after": round(contrast(new, bg), 2), "ratio_needed": want,
                    "explain": f"Change text colour {fg} → {new} (contrast {contrast(fg, bg):.2f}:1 → "
                               f"{contrast(new, bg):.2f}:1, needs {want}:1)."}
    if r == "IN-LANG-01":
        script = f.message.split(" text", 1)[0]
        lang = config.SCRIPT_DEFAULT_LANG.get(script, "hi")
        # Devanagari is also Marathi/Nepali/Sanskrit, Bengali script also Assamese:
        # the suggestion is the most common language; a human must confirm.
        return {"kind": "attr", "attr": "lang", "value": lang, "needs_human_content": True,
                "human_note": "confirm the actual language with the content owner",
                "explain": f'Mark this element with lang="{lang}" (confirm the actual language).'}
    return None


_APPLY_JS = """
({sel, kind, attr, prop, value}) => {
  const el = document.querySelector(sel);
  if (!el) return {missing: true};
  if (kind === 'attr') { const old = el.getAttribute(attr); el.setAttribute(attr, value);
                         return {old: old, had: old !== null}; }
  if (kind === 'style') { const old = el.style.getPropertyValue(prop); el.style.setProperty(prop, value, 'important');
                          return {old: old}; }
  if (kind === 'title') { let t = document.querySelector('title'); const had = !!t;
                          const old = t ? t.textContent : null;
                          if (!t) { t = document.createElement('title'); document.head.appendChild(t); }
                          t.textContent = value; return {old: old, had: had}; }
  return {missing: true};
}"""

_UNDO_JS = """
({sel, kind, attr, prop, old, had}) => {
  const el = document.querySelector(sel);
  if (!el) return;
  if (kind === 'attr') { if (had) el.setAttribute(attr, old); else el.removeAttribute(attr); }
  if (kind === 'style') { if (old) el.style.setProperty(prop, old); else el.style.removeProperty(prop); }
  if (kind === 'title') { const t = document.querySelector('title');
                          if (!had && t) t.remove(); else if (t) t.textContent = old; }
}"""


def _simple_selector(sel: str) -> str | None:
    """Only plain selectors can be patched (not inside iframes/shadow roots)."""
    if not sel or " >>> " in sel or " | " in sel:
        return None
    return sel


def verify(page, f: Finding, s: dict) -> tuple[bool, bool]:
    """Apply the fix on the live page, re-run the check, undo the fix.
    Returns (check passed, page restored). If the undo fails, the page still carries the
    test fix, so any later check on this page would no longer be honest."""
    from .axe_runner import recheck_rule
    from . import india_rules
    sel = _simple_selector(s.get("selector_override") or f.selector)
    if not sel:
        return False, True
    try:
        applied = pagejs.evaluate(page, _APPLY_JS, {"sel": sel, "kind": s["kind"], "attr": s.get("attr"),
                                            "prop": s.get("prop"), "value": s["value"]})
    except Exception:
        return False, True        # the apply script failed before changing anything that could be undone
    if applied.get("missing"):
        return False, True
    restored = True
    try:
        if f.source == "axe":
            ok = recheck_rule(page, f.rule_id, sel)
        elif f.rule_id == "IN-LANG-01":
            data = india_rules.collect(page, ("1.0",))   # only the Indic text is needed: no 1.1 field check
            still = [i for i in data.get("indic", []) if (sel == "html" or i["selector"] == f.selector)
                     and i["lang"] and not india_rules.lang_matches(i["script"], i["lang"])]
            ok = not still
        else:
            ok = False
    finally:
        try:
            pagejs.evaluate(page, _UNDO_JS, {"sel": sel, "kind": s["kind"], "attr": s.get("attr"), "prop": s.get("prop"),
                                     "old": applied.get("old"), "had": applied.get("had", False)})
        except Exception:
            restored = False
    return bool(ok), restored


NOTE_NOT_RESTORED = "Page could not be restored after this check"
NOTE_DIRTY_PAGE = "Not verified: the page could not be restored after an earlier test fix."
PAGE_NOTE_DIRTY = ("A test fix could not be undone on this page; fixes listed after it were not verified "
                   "(results from that point were not checked on the original page).")


def attach_fixes(page, findings: list[Finding], page_lang_hint: str = "en", max_verify: int = 40) -> list[str]:
    """Add a `fix` dict to each supported violation, verifying up to `max_verify` of them.
    Returns page-level notes (e.g. when a test fix could not be undone)."""
    verified_count = 0
    dirty = False                 # True once an undo failed: the page no longer matches what was audited
    notes: list[str] = []
    for f in findings:
        if f.outcome != "violation":
            continue
        s = suggest(f, page_lang_hint)
        if not s:
            f.fix = None
            continue
        s["verified"] = False
        if dirty:
            s["verify_note"] = NOTE_DIRTY_PAGE
        elif not _simple_selector(s.get("selector_override") or f.selector):
            s["verify_note"] = "Element is inside an iframe or shadow DOM; fix not auto-verified."
        elif verified_count < max_verify:
            s["verified"], restored = verify(page, f, s)
            verified_count += 1
            if not s["verified"]:
                s["verify_note"] = "Applying this change did not make the check pass; a different fix is needed."
            if not restored:      # this fix's own check ran before the undo, so its result stands
                s["verify_note"] = (s.get("verify_note", "") + " " + NOTE_NOT_RESTORED + ".").strip()
                dirty = True
                notes.append(PAGE_NOTE_DIRTY)
        else:
            s["verify_note"] = "Verification budget for this page used up."
        f.fix = s
    return notes


# ---------------------------------------------------------------- V5: before and after of a fix, as text
_OPEN_TAG = re.compile(r"<([a-zA-Z][\w:-]*)(\s[^<>]*?)?\s*(/?)>")


def fix_diff(f) -> dict | None:
    """Before / change / after of a suggested fix, as text built from the stored HTML snippet - an illustration of
    the change, not a copy of the live page. Returns {"before", "parts": [(text, "" | "ins" | "del")], "change"} or
    None when there is no fix, no snippet or no opening tag that can be read (then only the change is shown)."""
    fx = getattr(f, "fix", None) or {}
    if "kind" not in fx:
        return None
    if fx["kind"] == "attr":
        change = f'add {fx["attr"]}="{fx["value"]}"'
    elif fx["kind"] == "style":
        change = f'set {fx["prop"]}: {fx["value"]}' + (f' (was {fx["old"]})' if fx.get("old") else "")
    else:
        return {"before": None, "parts": None, "change": f'set the page title to "{fx.get("value", "")}"'}
    m = _OPEN_TAG.search(getattr(f, "snippet", "") or "")
    if not m:
        return {"before": None, "parts": None, "change": change}
    tag = m.group(0)
    end = len(tag) - (2 if tag.endswith("/>") else 1)
    if fx["kind"] == "attr":
        name, value = fx["attr"], fx["value"]
        new = f'{name}="{value}"'
        old = re.search(rf'\s({re.escape(name)}(?:\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+))?)(?=[\s/>])', tag)
        if old:
            change = f'replace {old.group(1)} with {new}'
            parts = [(tag[:old.start(1)], ""), (old.group(1), "del"), (new, "ins"), (tag[old.end(1):], "")]
        else:
            parts = [(tag[:end].rstrip(), ""), (" " + new, "ins"), (tag[end:], "")]
    else:
        prop, value = fx["prop"], fx["value"]
        style = re.search(r'\sstyle\s*=\s*"([^"]*)"', tag)
        if style:
            decl = re.search(rf"(?<![-\w]){re.escape(prop)}\s*:\s*[^;]+", style.group(1))
            base = style.start(1)
            if decl:
                parts = [(tag[:base + decl.start()], ""), (decl.group(0), "del"), (f"{prop}: {value}", "ins"),
                         (tag[base + decl.end():], "")]
            else:
                sep = "; " if style.group(1).strip() and not style.group(1).rstrip().endswith(";") else " " if style.group(1).strip() else ""
                parts = [(tag[:style.end(1)], ""), (f"{sep}{prop}: {value}", "ins"), (tag[style.end(1):], "")]
        else:
            parts = [(tag[:end].rstrip(), ""), (f' style="{prop}: {value}"', "ins"), (tag[end:], "")]
    return {"before": tag, "parts": [(t, k) for t, k in parts if t], "change": change}
