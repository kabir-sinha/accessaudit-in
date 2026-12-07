# Rule catalogue (AccessAudit-IN rules; axe-core rules are documented by Deque)

Outcome levels: **violation** = fails the WCAG 2.1 AA target · **needs_review** = human decides · **advisory** = beyond target.

| ID | Version | What it detects | Outcome / impact | WCAG | Why it matters in India | Known limits |
|---|---|---|---|---|---|---|
| IN-LANG-01 | 1.0 | Indic-script text (9 scripts) inside an element whose effective `lang` does not match the script | violation / serious | 3.1.1 if the script is >50% of text under the page language and the page `lang` is wrong (reported once, on `<html>`); else 3.1.2 | Hindi/Tamil text read by an English voice is unintelligible; bilingual pages are the norm | Script ≠ language (Devanagari is also Marathi, Nepali…); fix needs human confirmation |
| IN-CAPTCHA-01 | 1.1 (1.0 kept) | Visible image CAPTCHA (img/canvas/svg named "captcha") with no audio/alternative control in the same form | violation / critical | 1.1.1 | Image CAPTCHAs are common on bank/government forms and block blind users completely | Alternatives offered elsewhere (e.g. by phone) are not detected |
| IN-CAPTCHA-02 | 1.1 (1.0 kept) | Third-party CAPTCHA iframe (reCAPTCHA/hCaptcha/Turnstile) | needs_review / serious | 1.1.1 | Usually has an audio mode, but must be checked | — |
| IN-KYC-01 | 1.0 | Text asking the user to **blink**, on a page with liveness/KYC/camera context | needs_review / critical | — (regulatory: SC 2025, RBI 2025) | Blink-only liveness excluded people who cannot blink | Text heuristic; images/video instructions not read |
| IN-OTP-01 | 1.0 | OTP/session countdown text (English + Hindi, mm:ss or "N seconds/सेकंड") | needs_review / moderate | 2.2.1 | OTP steps are on almost every Indian financial flow | Essential-time exception may apply |
| IN-FORM-01 | 1.1 (1.0 kept) | Text input whose only label is a placeholder | needs_review / moderate | 3.3.2 | Common on PAN/Aadhaar/KYC forms; label disappears while typing | axe accepts placeholders as names, so this is not double-counted as a violation |
| IN-STMT-01 | 1.0 | No link to an accessibility statement/help on the first page of a site | advisory / minor | — | Users need to know how to report barriers / get assisted service | Text match only |
| DOC-TEXT | 1.0 | PDF with no extractable text (scanned) | violation / critical; **needs_review** / critical if text extraction raised errors ("Text could not be read from N of M checked pages; check whether this PDF is scanned.") | 1.1.1 | Forms/declarations often uploaded as scans | First `PDF_TEXT_PAGES` (5) pages checked; no OCR; a reader error is not counted as proof of a scan, so a human decides |
| DOC-TAGGED | 1.0 | PDF without structure tree + MarkInfo/Marked | violation / serious | 1.3.1 | SEBI circular expects tagged PDFs | Tag *quality* not judged |
| DOC-LANG | 1.0 | PDF without `/Lang` | violation / moderate | 3.1.1 | Wrong voice | — |
| DOC-TITLE | 1.0 | PDF without a real title ("untitled", "*.docx" count as none) | advisory / minor | 2.4.2 | File name announced instead | — |
| JRN-REACH | 1.0 | Goal visible & clickable with a mouse but never reached by Tab | violation / critical | 2.1.1 | `div onclick` "Login" buttons are common | Only checks the configured goal |
| JRN-TRAP | 1.0 | Focus stuck on one element for 3 Tab presses | violation / critical | 2.1.2 | Custom date pickers/OTP boxes | Cross-origin frames are skipped, not called traps |
| JRN-LABEL | 1.0 | Element showing the goal text is announced with a different name | violation / serious | 2.5.3, 4.1.2 | e.g. visible "Login", announced "btn_primary_1" | — |
| JRN-NAME | 1.0 | Focus stop announced with no name | violation / serious | 4.1.2 | Icon-only buttons | Overlaps axe `button-name`/`link-name` (reported separately as journey evidence) |
| JRN-FOCUS | 1.1 (1.0 kept) | 1.0: focus stop with no outline/box-shadow. 1.1: no visible change between focused and unfocused (element, parent, grandparent) | needs_review / moderate | 2.4.7 | Sighted keyboard users get lost | 1.0: other focus styles (background, border) not detected; 1.1: see below |

Adding a rule: planted example in `accessaudit/demo_site/`, entry in `ground_truth.yaml`, unit test, row here.

## Rules v1.1 (2026-11-15)

Runs record the rules version they used (`config.RULES_VERSION`; wave 1 = 1.0). Rules 1.0 stays selectable
(`--rules 1.0`), and `--rules paired` evaluates both from one crawl. Only the rules below changed; every other rule is
1.0 in both.

### JRN-FOCUS 1.1
- **1.0:** a stop is flagged when the focused element has neither an outline nor a box-shadow. Focus shown by a border,
  background, colour or underline was reported (false alarm); an outline that never changes passed (missed).
- **1.1:** each stop is compared with itself before and after focus: outline, box-shadow, border (4 sides),
  background colour and image, colour and text decoration of the element, its parent and its grandparent (an
  indicator drawn on a container, `:focus-within`, counts). An outline, border or underline whose style is none draws
  nothing, so its width, colour and offset are ignored. Styles are read once transitions end (at most
  `FOCUS_TRANSITION_WAIT_MS`). The unfocused state is read when the next Tab press moves focus away (no extra key
  press); the last stop is read after a script blur. A stop that is gone, hidden or inside a cross-origin frame once
  focus leaves is counted as not judged, never passed or flagged.
- **Unchanged:** one needs_review finding per journey (moderate, WCAG 2.4.7), the same Tab stops.
- **Known limits:** presence of a change only (WCAG 2.1 SC 2.4.7), not its contrast or size (WCAG 2.2 SC 2.4.11); a
  change drawn only by `::before`/`::after` or an SVG is not seen.

### IN-CAPTCHA-02 1.1
- **1.0:** every `<iframe>` whose `src` or `title` names reCAPTCHA, hCaptcha, Turnstile or "captcha" is needs_review,
  so a hidden challenge frame or a zero-size badge was reported like a visible checkbox widget.
- **1.1:** the same rule id, with the outcome set by visibility (decided 2026-11-15). A frame is
  invisible when its inner size is under `CAPTCHA_FRAME_MIN_PX` (2 px) either way, it lies entirely outside the page,
  or it or an ancestor has `display: none`, `visibility: hidden` or opacity 0. Visible: needs_review / serious, as
  before. Invisible: **advisory** / minor, "Invisible CAPTCHA frame present: it may show a challenge to some users;
  check that challenge with a screen reader if it appears."
- **Known limits:** an invisible reCAPTCHA can still show a visual challenge to a user it scores as suspicious; the
  advisory rows stay in T3 so this barrier remains visible. Hiding by `clip` or `clip-path` is not detected.

### IN-CAPTCHA-01 1.1
- **1.0:** a third-party CAPTCHA frame with an inline background style, or an image inside a CAPTCHA widget, could be
  reported twice: IN-CAPTCHA-02 (needs review) and IN-CAPTCHA-01 (critical violation), although the image-CAPTCHA test
  (an audio option in the same form) does not fit a third-party widget.
- **1.1:** a candidate IN-CAPTCHA-02 covers is skipped: a third-party CAPTCHA `<iframe>` itself, or anything inside
  `.g-recaptcha`, `.grecaptcha-badge`, `.h-captcha` or `.cf-turnstile`. A site's own image CAPTCHA is unchanged.
- **Known limits:** a site's own image CAPTCHA placed inside one of those containers would be missed (unlikely).

### IN-FORM-01 1.1
- **1.0:** a visible text field with a `placeholder` counts as labelled if a `label[for]`, a wrapping `<label>`, or a
  non-empty `aria-label`, `aria-labelledby` or `title` exists, without checking that the label has text, is visible
  or that `aria-labelledby` points at an element. A placeholder of only spaces was reported with an empty quote.
- **1.1:** a field is reported when **both** hold: no associated label (`label[for]`, a wrapping label, elements
  named by `aria-labelledby`) is visible with text, and its accessible name (axe-core's `accessibleText`, already in
  the page) is empty or only the placeholder. So an empty or hidden `label[for]` and a broken `aria-labelledby` are
  reported; a field named by `aria-label` or `title` is still not reported, as in 1.0. A placeholder of only spaces
  is never reported (a missing name is axe's `label` rule). Without axe-core in the page, the 1.0 attribute names
  decide. The message says why the label does not count. At most 10 per page, as before.
- **Known limits:** axe-core's name can differ slightly from Chromium's in edge cases; visibility depends on the CSS
  loaded at audit time.

### Demo fixtures and bench (rules 1.1)
`demo_site/focus.html`, `captcha3p.html` (+ `frames/captcha-widget.html`, local only) and `formlabels.html`, with a
`v1_1` section in `ground_truth.yaml`. `accessaudit bench` audits once with `--rules paired`: rules 1.0 must pass the
45 checks it always had, rules 1.1 those plus the `v1_1` checks (54 in all).
