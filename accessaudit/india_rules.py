"""India-specific checks that generic tools (axe, Lighthouse, WAVE) do not make.

Each rule states the WCAG criterion it relies on and *why* it matters in India.
Outcome levels are deliberately conservative:
  violation    - we are confident the WCAG 2.1 AA requirement is not met
  needs_review - a pattern that is often a barrier but needs a human to decide
  advisory     - good practice / regulatory expectation, not a WCAG failure

IN-LANG-01   Indic-script text announced in the wrong language (WCAG 3.1.1/3.1.2)
IN-CAPTCHA-01 Image CAPTCHA with no non-visual alternative (WCAG 1.1.1). 1.1: an element IN-CAPTCHA-02 already covers
             (a third-party CAPTCHA frame, or anything inside a known widget container) is not reported again
IN-CAPTCHA-02 Third-party CAPTCHA widget present (needs review; WCAG 1.1.1). 1.1: a frame that is hidden, smaller
             than 2x2 px, fully off the page or transparent is advisory (an invisible CAPTCHA may still show a
             challenge to some users); a visible one still needs review
IN-KYC-01    Liveness check that asks the user to blink (needs review; SC ruling
             in Pragya Prasun v. UoI (2025) and RBI KYC 2nd Amendment Directions 2025)
IN-OTP-01    OTP/session countdown timer (needs review; WCAG 2.2.1)
IN-FORM-01   Input whose only label is a placeholder (needs review; WCAG 3.3.2). 1.1: reported when no associated
             label (label[for], a wrapping label, aria-labelledby) is visible with text AND the accessible name is
             empty or only the placeholder; a placeholder of only spaces is never reported
IN-STMT-01   No discoverable accessibility statement / help link (advisory)
"""
from __future__ import annotations

import re

from . import config, pagejs, ruleset
from .models import Finding

# One JS pass collects everything; Python decides outcomes (easier to test).
_COLLECT_JS = r"""
(cfg) => {
  const MAX = 400;
  const out = {lang: document.documentElement.getAttribute('lang') || '',
               indic: [], captchas: [], thirdPartyCaptcha: [], texts: [], links: [],
               letters: 0, scriptLetters: {}, placeholderOnly: [], placeholderOnly11: []};

  const cssPath = (el) => {
    if (!(el instanceof Element)) return '';
    if (el.id && /^[A-Za-z][\w-]*$/.test(el.id)) return '#' + el.id;
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 6) {
      let p = el.nodeName.toLowerCase();
      if (el.id && /^[A-Za-z][\w-]*$/.test(el.id)) { parts.unshift('#' + el.id); break; }
      const sib = el.parentElement ? Array.from(el.parentElement.children).filter(c => c.nodeName === el.nodeName) : [];
      if (sib.length > 1) p += ':nth-of-type(' + (sib.indexOf(el) + 1) + ')';
      parts.unshift(p);
      el = el.parentElement;
    }
    return parts.join(' > ');
  };
  const isVisible = (el) => {
    const s = getComputedStyle(el);
    if (s.display === 'none' || s.visibility === 'hidden') return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 || r.height > 0;
  };
  const effLang = (el) => {
    const c = el.closest('[lang]');
    return c ? (c.getAttribute('lang') || '') : '';
  };

  // --- Indic text nodes ---------------------------------------------------
  const walker = document.createTreeWalker(document.body || document.documentElement, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  let n;
  while ((n = walker.nextNode())) {
    const t = n.nodeValue;
    if (!t || t.trim().length < cfg.minChars) continue;
    const el = n.parentElement;
    if (!el || ['SCRIPT','STYLE','NOSCRIPT','TEMPLATE'].includes(el.nodeName)) continue;
    if (!isVisible(el)) continue;
    const counts = {};
    // Only text that inherits the PAGE language decides what the page's main
    // language is (correctly marked parts do not count). Letters AND combining
    // marks are counted the same way for every script so shares are comparable.
    const underPageLang = effLang(el) === out.lang;
    for (const ch of t) {
      const cp = ch.codePointAt(0);
      const isLetter = /[\p{L}\p{M}]/u.test(ch);
      if (isLetter && underPageLang) out.letters++;
      for (const [name, [lo, hi]] of Object.entries(cfg.ranges)) {
        if (cp >= lo && cp <= hi) { counts[name] = (counts[name] || 0) + 1; }
      }
    }
    if (underPageLang) for (const [k, v] of Object.entries(counts)) out.scriptLetters[k] = (out.scriptLetters[k] || 0) + v;
    if (out.indic.length >= MAX) continue;
    const best = Object.entries(counts).sort((a, b) => b[1] - a[1])[0];
    if (!best || best[1] < cfg.minChars) continue;
    if (seen.has(el)) continue; seen.add(el);
    out.indic.push({script: best[0], chars: best[1], lang: effLang(el),
                    selector: cssPath(el), html: el.outerHTML.slice(0, 300),
                    text: t.trim().slice(0, 80)});
  }

  // --- CAPTCHA --------------------------------------------------------------
  const capRe = /captcha/i;
  const thirdPartyRe = /recaptcha|hcaptcha|turnstile|captcha/i;
  // 1.1: covered by IN-CAPTCHA-02 = a third-party CAPTCHA frame itself, or inside a known widget's container.
  const covered = (el) => (el.nodeName === 'IFRAME' &&
      thirdPartyRe.test((el.getAttribute('src') || '') + ' ' + (el.getAttribute('title') || '')))
    || !!el.closest('.g-recaptcha, .grecaptcha-badge, .h-captcha, .cf-turnstile');
  const cands = Array.from(document.querySelectorAll('img, canvas, svg, [style*="background"]'))
    .filter(el => capRe.test([el.id,
                               (typeof el.className === 'string' ? el.className : ((el.className && el.className.baseVal) || '')),
                               el.getAttribute('src'), el.getAttribute('alt'), el.getAttribute('name'),
                               el.getAttribute('aria-label')].join(' ')));
  for (const el of cands.slice(0, 20)) {
    if (!isVisible(el)) continue;
    const scope = el.closest('form') || el.parentElement?.parentElement || document.body;
    const altRe = /audio|listen|speak|play|सुन|ऑडियो/i;
    const alternatives = Array.from(scope.querySelectorAll('audio, button, a, [role=button], input[type=button], input[type=image]'))
      .filter(a => a !== el && (a.nodeName === 'AUDIO' || altRe.test([a.textContent, a.getAttribute('aria-label'),
                                a.getAttribute('title'), a.getAttribute('alt'), a.getAttribute('value')].join(' '))));
    out.captchas.push({selector: cssPath(el), html: el.outerHTML.slice(0, 300),
                       alt: el.getAttribute('alt'), hasAlternative: alternatives.length > 0, covered: covered(el)});
  }
  // 1.1: can a user see the frame? Hidden (display, visibility, opacity on it or an ancestor), smaller than the minimum
  // size, or entirely outside the page: no.
  const frameShown = (f) => {
    const r = f.getBoundingClientRect();
    // the frame's inner size: a width="0" frame still has its default 2px border
    if (f.clientWidth < cfg.minFramePx || f.clientHeight < cfg.minFramePx) return false;
    const left = r.left + window.scrollX, top = r.top + window.scrollY;
    const W = Math.max(document.documentElement.scrollWidth, window.innerWidth);
    const H = Math.max(document.documentElement.scrollHeight, window.innerHeight);
    if (left + r.width <= 0 || top + r.height <= 0 || left >= W || top >= H) return false;
    if (f.checkVisibility && !f.checkVisibility({opacityProperty: true, visibilityProperty: true})) return false;
    for (let e = f; e && e.nodeType === 1; e = e.parentElement) {
      const s = getComputedStyle(e);
      if (s.display === 'none' || s.visibility === 'hidden' || parseFloat(s.opacity) === 0) return false;
    }
    return true;
  };
  for (const f of Array.from(document.querySelectorAll('iframe'))) {
    const s = (f.getAttribute('src') || '') + ' ' + (f.getAttribute('title') || '');
    if (/recaptcha|hcaptcha|turnstile|captcha/i.test(s)) {
      out.thirdPartyCaptcha.push({selector: cssPath(f), html: f.outerHTML.slice(0, 300), shown: frameShown(f)});
    }
  }

  // --- Inputs whose only label is a placeholder -------------------------------
  const textish = 'input:not([type]), input[type=text], input[type=email], input[type=tel], input[type=number], input[type=password], input[type=search], input[type=url], textarea';
  const fields = Array.from(document.querySelectorAll(textish)).slice(0, 200);
  for (const el of fields) {
    if (!isVisible(el) || !el.getAttribute('placeholder')) continue;
    const labelled = (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) || el.closest('label')
      || el.getAttribute('aria-label') || el.getAttribute('aria-labelledby') || el.getAttribute('title');
    if (!labelled) out.placeholderOnly.push({selector: cssPath(el), html: el.outerHTML.slice(0, 300),
                                              placeholder: el.getAttribute('placeholder')});
  }
  // 1.1: the accessible name (axe-core's, already in the page) and any VISIBLE associated label with text. Only when
  // a 1.1 result is wanted, so a 1.0-only run does exactly what it always did.
  let axeReady = false;
  if (cfg.form11) {
    try { if (window.axe && axe.setup && axe.commons) { axe.setup(document); axeReady = true; } } catch (e) { axeReady = false; }
  }
  try {
    for (const el of (cfg.form11 ? fields : [])) {
      const ph = el.getAttribute('placeholder');
      if (!isVisible(el) || ph === null || !ph.trim()) continue;
      const labels = [];
      if (el.id) labels.push(...document.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]'));
      if (el.closest('label')) labels.push(el.closest('label'));
      const ids = (el.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean);
      const refs = ids.map(id => document.getElementById(id));
      labels.push(...refs.filter(Boolean));
      if (labels.some(l => isVisible(l) && (l.innerText || '').trim())) continue;
      let name;
      if (axeReady) { try { name = axe.commons.text.accessibleText(el); } catch (e) { name = null; } }
      if (name === null || name === undefined) {   // no axe-core: the attribute logic of 1.0
        name = (el.getAttribute('aria-label') || el.getAttribute('title') || '').trim() || '';
      }
      name = (name || '').replace(/\s+/g, ' ').trim();
      if (name && name !== ph.replace(/\s+/g, ' ').trim()) continue;
      const why = refs.some(r => !r) ? 'aria-labelledby points to an element that does not exist'
        : labels.length === 0 ? 'no label' : labels.some(l => (l.innerText || l.textContent || '').trim())
        ? 'its label is hidden' : 'its label is empty';
      out.placeholderOnly11.push({selector: cssPath(el), html: el.outerHTML.slice(0, 300), placeholder: ph.trim(),
                                  why: why});
    }
  } finally {
    if (axeReady) { try { axe.teardown(); } catch (e) { /* nothing to undo */ } }
  }

  // --- Visible text blocks for phrase checks ----------------------------------
  const blocks = Array.from(document.querySelectorAll('p, span, div, label, li, h1, h2, h3, h4, button, a, strong, small'))
    .filter(el => el.children.length === 0 && isVisible(el) && el.textContent.trim().length > 3)
    .slice(0, 3000);
  for (const el of blocks) {
    out.texts.push({selector: cssPath(el), text: el.textContent.trim().slice(0, 200), html: el.outerHTML.slice(0, 300)});
  }

  // --- Links (for accessibility statement / help) ------------------------------
  for (const a of Array.from(document.querySelectorAll('a[href]')).slice(0, 2000)) {
    out.links.push({text: (a.textContent || '').trim().slice(0, 100),
                     aria: a.getAttribute('aria-label') || '', href: a.getAttribute('href') || ''});
  }
  return out;
}
"""

_BLINK_RE = re.compile(r"\bblink(ing)?\b|पलक", re.IGNORECASE)
_LIVENESS_CTX_RE = re.compile(r"\b(liveness|selfie|face|camera|video\s*kyc|v-?cip|kyc)\b|चेहरा|सेल्फी", re.IGNORECASE)
_TIMER_KW = r"(resend|re-send|expires?|valid|session|time\s*left|remaining|otp|ओटीपी|दोबारा|पुनः|शेष|समाप्त)"
_TIMER_RE = re.compile(
    _TIMER_KW + r"[^.\n]{0,40}?\b\d{1,2}:\d{2}\b"
    r"|" + _TIMER_KW + r"[^.\n]{0,40}?\b\d{1,3}\s*(s|sec|secs|seconds|सेकंड)(?!\w)",
    re.IGNORECASE)
_STMT_RE = re.compile(r"accessib|screen\s*reader|सुगम्यता|पहुंच", re.IGNORECASE)


def collect(page, versions: tuple[str, ...] | None = None) -> dict:
    """Everything the India rules need from one page, in one script run. versions: the rules versions that will be
    evaluated (default config.RULES_VERSION); IN-FORM-01 1.1's field check runs only when one of them uses it."""
    versions = versions or (config.RULES_VERSION,)
    cfg = {"minChars": config.INDIC_MIN_CHARS, "minFramePx": config.CAPTCHA_FRAME_MIN_PX,
           "form11": any(_v("IN-FORM-01", v) != ruleset.V1 for v in versions),
           "ranges": {k: list(v["range"]) for k, v in config.INDIC_SCRIPTS.items()}}
    return pagejs.evaluate(page, _COLLECT_JS, cfg)


def _v(rule_id: str, rules: str) -> str:
    """The version of one rule in a run that uses `rules` (ruleset.rule_version)."""
    return ruleset.rule_version(rule_id, rules)


def lang_matches(script: str, lang: str) -> bool:
    primary = (lang or "").strip().lower().split("-")[0]
    return primary in config.INDIC_SCRIPTS[script]["langs"]


def evaluate(data: dict, url: str, *, is_homepage: bool = False, rules: str | None = None) -> list[Finding]:
    """Pure function: page data -> findings. Unit-tested without a browser. rules: the rules version (R1; default
    config.RULES_VERSION); the same collected data gives every version's findings, so a paired run loads a page once."""
    rules = ruleset.check(rules or config.RULES_VERSION)
    f: list[Finding] = []

    # IN-LANG-01 --------------------------------------------------------------
    # 3.1.1 (Language of Page) only if this script is the page's MAIN text and
    # the page-level lang is wrong; otherwise it is a 3.1.2 (Language of Parts) issue.
    letters = max(int(data.get("letters", 0)), 1)
    script_share = {k: v / letters for k, v in (data.get("scriptLetters") or {}).items()}
    page_level_done = False
    for item in data.get("indic", []):
        if not item["lang"]:
            continue  # page has no lang at all: axe 'html-has-lang' already reports it
        if not lang_matches(item["script"], item["lang"]):
            page_level = item["lang"] == data.get("lang") and script_share.get(item["script"], 0) > 0.5
            if page_level:
                if page_level_done:
                    continue  # one page-level finding is enough
                page_level_done = True
                item = {**item, "selector": "html", "html": f'<html lang="{data.get("lang")}">'}
            f.append(Finding(
                rule_id="IN-LANG-01", source="india", outcome="violation", impact="serious", url=url,
                selector=item["selector"], snippet=item["html"],
                message=(f'{item["script"]} text ("{item["text"]}") is marked as lang="{item["lang"]}". '
                         f'A screen reader will read it with the wrong voice/pronunciation. '
                         f'Mark the element with the correct language, e.g. lang="hi".'),
                wcag=["3.1.1"] if page_level else ["3.1.2"],
                help_url="https://www.w3.org/WAI/WCAG21/Understanding/language-of-parts.html"))

    # IN-CAPTCHA-01 / 02 ----------------------------------------------------------
    for c in data.get("captchas", []):
        if _v("IN-CAPTCHA-01", rules) != ruleset.V1 and c.get("covered"):
            continue                    # 1.1: reported by IN-CAPTCHA-02, whose test fits a third-party widget
        if not c["hasAlternative"]:
            f.append(Finding(
                rule_id="IN-CAPTCHA-01", source="india", outcome="violation", impact="critical", url=url,
                selector=c["selector"], snippet=c["html"],
                message=("Image CAPTCHA with no non-visual alternative (no audio or other option found in "
                         "the same form). Blind users cannot pass this step. WCAG 1.1.1 requires a text "
                         "alternative describing the purpose AND an alternative form of CAPTCHA."),
                wcag=["1.1.1"], help_url="https://www.w3.org/TR/turingtest/"))
    for c in data.get("thirdPartyCaptcha", []):
        if _v("IN-CAPTCHA-02", rules) != ruleset.V1 and c.get("shown") is False:
            f.append(Finding(
                rule_id="IN-CAPTCHA-02", source="india", outcome="advisory", impact="minor", url=url,
                selector=c["selector"], snippet=c["html"],
                message=("Invisible CAPTCHA frame present: it may show a challenge to some users; check that challenge "
                         "with a screen reader if it appears."),
                wcag=["1.1.1"], help_url="https://www.w3.org/TR/turingtest/"))
            continue
        f.append(Finding(
            rule_id="IN-CAPTCHA-02", source="india", outcome="needs_review", impact="serious", url=url,
            selector=c["selector"], snippet=c["html"],
            message="Third-party CAPTCHA widget present. Verify manually that its audio/alternative mode works with a screen reader.",
            wcag=["1.1.1"], help_url="https://www.w3.org/TR/turingtest/"))

    # IN-FORM-01 -------------------------------------------------------------------
    # axe accepts a placeholder as an accessible name, but the placeholder vanishes
    # once the user types, and low-vision / cognitive-disability users lose the label
    # (WCAG 3.3.2). Very common on Indian KYC/PAN/Aadhaar forms -> needs review.
    v11 = _v("IN-FORM-01", rules) != ruleset.V1
    for p in data.get("placeholderOnly11" if v11 else "placeholderOnly", [])[:10]:
        why = f' ({p["why"]})' if v11 and p.get("why") and p["why"] != "no label" else ""
        f.append(Finding(
            rule_id="IN-FORM-01", source="india", outcome="needs_review", impact="moderate", url=url,
            selector=p["selector"], snippet=p["html"],
            message=(f'Field labelled only by its placeholder ("{p["placeholder"]}"){why}. The hint disappears while '
                     'typing; add a persistent visible <label>.'),
            wcag=["3.3.2"], help_url="https://www.w3.org/WAI/WCAG21/Understanding/labels-or-instructions.html"))

    # IN-KYC-01 / IN-OTP-01 ------------------------------------------------------
    texts = data.get("texts", [])
    page_text = " ".join(t["text"] for t in texts)
    liveness_context = bool(_LIVENESS_CTX_RE.search(page_text))
    for t in texts:
        if _BLINK_RE.search(t["text"]) and liveness_context:
            f.append(Finding(
                rule_id="IN-KYC-01", source="india", outcome="needs_review", impact="critical", url=url,
                selector=t["selector"], snippet=t["html"],
                message=("Liveness step appears to require blinking. Persons who cannot blink (e.g. some "
                         "acid-attack survivors, some blind users) were excluded by this; the Supreme Court "
                         "(Pragya Prasun v. Union of India, 2025) and RBI's KYC (Second Amendment) Directions, "
                         "2025 require alternatives. Check that a non-blink alternative is offered."),
                wcag=[], help_url=""))
            break
    for t in texts:
        if _TIMER_RE.search(t["text"]):
            f.append(Finding(
                rule_id="IN-OTP-01", source="india", outcome="needs_review", impact="moderate", url=url,
                selector=t["selector"], snippet=t["html"],
                message=("Countdown timer detected (OTP/session). WCAG 2.2.1 requires that users can turn off, "
                         "adjust or extend time limits unless the limit is essential. Check that screen-reader "
                         "and switch users get a warning and can extend."),
                wcag=["2.2.1"], help_url="https://www.w3.org/WAI/WCAG21/Understanding/timing-adjustable.html"))
            break

    # IN-STMT-01 --------------------------------------------------------------
    if is_homepage:
        has_stmt = any(_STMT_RE.search(l["text"] + " " + l["aria"] + " " + l["href"]) for l in data.get("links", []))
        if not has_stmt:
            f.append(Finding(
                rule_id="IN-STMT-01", source="india", outcome="advisory", impact="minor", url=url,
                selector="", snippet="",
                message=("No link to an accessibility statement/help page found on the home page. Users with "
                         "disabilities need to know how to report barriers and get assisted service."),
                wcag=[], help_url=""))
    return f
