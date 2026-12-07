"""Plain-language guidance shown with every finding (U6) and the glossary of terms (U7).

who(rule_id, wcag): who the barrier affects, from the rule (AccessAudit-IN rules) or its WCAG success criterion (axe-core rules).
how(rule_id): what to change, from the rule's definition (docs/RULES.md; axe-core's rule help for axe-core rules).
Both are one plain sentence with no jargon; the evidence and the WCAG reference stay next to them on the page.
"""
from __future__ import annotations

# Who is affected, by WCAG 2.1 success criterion (the first criterion a finding lists decides).
WHO_BY_SC = {
    "1.1.1": "Blind people using screen readers, who hear nothing useful for this content.",
    "1.2.1": "Deaf and blind people, who need a text or audio alternative to the recording.",
    "1.2.2": "Deaf and hard-of-hearing people, who need captions to follow the video.",
    "1.2.3": "Blind people, who miss what is only shown in the video.",
    "1.2.5": "Blind people, who miss what is only shown in the video.",
    "1.3.1": "Screen-reader users, who cannot tell how the content is structured or grouped.",
    "1.3.2": "Screen-reader users, who hear the content in a confusing order.",
    "1.3.5": "People with memory or motor disabilities who rely on autofill to complete forms.",
    "1.4.1": "People with colour blindness or low vision, who cannot see a difference shown by colour alone.",
    "1.4.3": "People with low vision or colour blindness, and anyone reading in bright light.",
    "1.4.4": "People with low vision, who need to zoom or enlarge text.",
    "1.4.10": "People with low vision who zoom in, on small screens.",
    "1.4.11": "People with low vision, who cannot see the control or its state.",
    "1.4.12": "People with dyslexia or low vision who change text spacing.",
    "1.4.13": "People with low vision or motor disabilities, for whom pop-up content gets in the way.",
    "2.1.1": "People who use only a keyboard or switch device, including many blind people.",
    "2.1.2": "Keyboard users, who get stuck and cannot leave this part of the page.",
    "2.2.1": "People who need more time: screen-reader users, people with motor or cognitive disabilities.",
    "2.2.2": "People with attention or reading disabilities, who are distracted by content that moves.",
    "2.4.1": "Keyboard and screen-reader users, who must go through every link to reach the content.",
    "2.4.2": "Screen-reader users, who hear the title first to know which page or document this is.",
    "2.4.3": "Keyboard and screen-reader users, who meet controls in a confusing order.",
    "2.4.4": "Screen-reader users, who hear a list of links without knowing where each goes.",
    "2.4.6": "Screen-reader users and people with cognitive disabilities, who rely on headings and labels.",
    "2.4.7": "Sighted keyboard users, who cannot see where they are on the page.",
    "2.5.3": "People using voice control, who say the visible label to activate the control.",
    "3.1.1": "Screen-reader users, whose software reads the page in the wrong language and voice.",
    "3.1.2": "Screen-reader users, whose software reads this passage in the wrong language and voice.",
    "3.2.2": "Screen-reader and keyboard users, for whom the page changes without warning.",
    "3.3.1": "Screen-reader users and people with cognitive disabilities, who are not told what went wrong.",
    "3.3.2": "People with low vision, memory or cognitive disabilities, who lose the instruction while typing.",
    "4.1.1": "Screen-reader users, whose software may misread the page's structure.",
    "4.1.2": "Screen-reader and voice-control users, who are not told what this control is or does.",
    "4.1.3": "Screen-reader users, who are not told about a message that appears.",
}

# The AccessAudit-IN rules: more specific than their criterion.
WHO_BY_RULE = {
    "IN-LANG-01": "Screen-reader users, whose software reads Hindi, Tamil or other Indian-language text with the "
                  "wrong voice, so it is hard or impossible to understand.",
    "IN-CAPTCHA-01": "Blind people, who cannot read the image and are given no audio or other way through.",
    "IN-CAPTCHA-02": "Blind people and people with low vision, if the CAPTCHA's challenge has no usable alternative.",
    "IN-KYC-01": "People who cannot blink on request, such as some acid-attack survivors and some blind people.",
    "IN-OTP-01": "Screen-reader users and people with motor or cognitive disabilities, who need more time.",
    "IN-FORM-01": "People with low vision, memory or cognitive disabilities, who lose the hint once they start typing.",
    "IN-STMT-01": "Disabled people who need to report a barrier or ask for assisted service.",
    "DOC-TEXT": "Blind people, whose screen reader finds no text in a scanned document.",
    "DOC-TAGGED": "Screen-reader users, who cannot tell headings, lists and tables apart in the document.",
    "DOC-LANG": "Screen-reader users, whose software may read the document in the wrong language.",
    "DOC-TITLE": "Screen-reader users, who hear a file name instead of a title.",
    "JRN-REACH": "People who use only a keyboard or a screen reader: they cannot reach this control at all.",
    "JRN-TRAP": "Keyboard users, who get stuck and cannot move past this element.",
    "JRN-LABEL": "Screen-reader and voice-control users, who hear or must say a different name than the one shown.",
    "JRN-NAME": "Screen-reader users, who hear no name for this control.",
    "JRN-FOCUS": "Sighted keyboard users, who cannot see where they are on the page.",
}

# How to fix, by rule. AccessAudit-IN rules: from docs/RULES.md. axe-core rules: axe-core 4.13.0's rule help, as an action.
HOW_BY_RULE = {
    "IN-LANG-01": "Mark the passage with its language, for example lang=\"hi\" for Hindi, on the element around it.",
    "IN-CAPTCHA-01": "Offer an audio CAPTCHA or another non-visual way to pass, in the same form.",
    "IN-CAPTCHA-02": "Check that the CAPTCHA's audio or accessible mode works with a screen reader, or use one that does.",
    "IN-KYC-01": "Offer a liveness check that does not need blinking, as the Supreme Court and RBI require.",
    "IN-OTP-01": "Let users extend or turn off the time limit, and warn screen-reader users before it ends.",
    "IN-FORM-01": "Add a visible label that stays in place while typing; keep the placeholder only as an example.",
    "IN-STMT-01": "Link an accessibility statement from the home page, with a way to report barriers.",
    "DOC-TEXT": "Publish the document with real text (not a scan), or run OCR and check the result.",
    "DOC-TAGGED": "Export the PDF with tags (structure) turned on.",
    "DOC-LANG": "Set the document language in its properties before exporting.",
    "DOC-TITLE": "Give the document a descriptive title in its properties.",
    "JRN-REACH": "Use a real link or button (or add tabindex=\"0\" and keyboard handling) so Tab reaches it.",
    "JRN-TRAP": "Let Tab and Shift+Tab move focus out of the element.",
    "JRN-LABEL": "Make the accessible name start with the visible text.",
    "JRN-NAME": "Give the control a name: visible text, or aria-label for an icon.",
    "JRN-FOCUS": "Show a clear focus style, for example an outline, on every focusable element.",
    "aria-allowed-attr": "Use only ARIA attributes that the element's role supports.",
    "aria-hidden-focus": "Remove focusable elements from aria-hidden content, or stop hiding it.",
    "aria-progressbar-name": "Give every progress bar an accessible name.",
    "aria-prohibited-attr": "Remove ARIA attributes the element's role does not allow, such as aria-label on a plain div.",
    "aria-required-attr": "Add the ARIA attributes the role requires.",
    "aria-required-children": "Put the required child roles inside this element.",
    "aria-required-parent": "Place this element inside the parent role it requires.",
    "aria-roles": "Use a valid ARIA role value.",
    "aria-valid-attr": "Correct the misspelt ARIA attribute name.",
    "aria-valid-attr-value": "Give the ARIA attribute a valid value.",
    "button-name": "Give the button text, or an aria-label if it shows only an icon.",
    "color-contrast": "Darken the text or lighten the background until the contrast reaches 4.5:1 (3:1 for large text).",
    "duplicate-id-aria": "Make every id used by ARIA or a label unique.",
    "frame-title": "Give the frame a title that says what it contains.",
    "html-has-lang": "Add the page language to the html element, for example lang=\"en\".",
    "image-alt": "Add alt text that says what the image shows, or alt=\"\" if it is decoration.",
    "label": "Give the form field a visible label linked to it.",
    "link-in-text-block": "Underline links in running text, or mark them some other way than colour.",
    "link-name": "Give the link text that says where it goes.",
    "list": "Put only li elements directly inside ul and ol.",
    "listitem": "Put every li inside a ul or ol.",
    "marquee": "Replace the moving marquee with static text.",
    "meta-viewport": "Allow zooming: remove user-scalable=no and any maximum-scale below 2.",
    "nested-interactive": "Do not put a link or button inside another link or button.",
    "scrollable-region-focusable": "Make the scrolling area reachable by keyboard, for example with tabindex=\"0\".",
    "select-name": "Give the drop-down a visible label linked to it.",
    "video-caption": "Add captions to the video.",
    "document-title": "Give the page a title that says what it is.",
}

GENERIC_WHO = "People who rely on assistive technology or a keyboard."
GENERIC_HOW = "Change the element so it meets the WCAG criterion listed; the rule guidance link explains how."

# U7: plain definitions, shown where the terms first appear and in the glossary at the end of each page.
GLOSSARY = (
    ("WCAG 2.1 AA", "The international accessibility standard (Web Content Accessibility Guidelines, levels A and AA) "
                    "that Indian rules for websites refer to."),
    ("Violation", "A barrier that fails the WCAG 2.1 AA standard."),
    ("Needs review", "Something that is often a barrier, but a person must check it: the tool cannot decide alone."),
    ("Advisory", "Good practice beyond the standard; not counted as a failure."),
    ("Critical", "A barrier that can stop someone finishing a task, such as logging in."),
    ("Pages audited", "Pages that loaded and were checked. Pages that failed to load, were disallowed by robots.txt "
                      "or showed bot protection are not counted; study figures count the original sites only."),
    ("Site score", "From 0 to 100: the middle (median) page score of a site; 100 means no WCAG 2.1 AA rule failed on "
                   "the page."),
    ("Keyboard journey", "Reaching a goal such as Login using only the Tab key, as a blind or keyboard-only user would."),
    ("Verified fix", "A suggested change the tool applied in the page, re-checked and undone; verified only if the "
                     "check then passed."),
    ("axe-core", "A widely used, free automated accessibility checker; AccessAudit-IN runs it and adds its own checks."),
    ("IS 17802", "India's accessibility standard for ICT products and services. The clause numbers shown are mapped "
                 "from WCAG via EN 301 549 and are pending verification against the standard's text."),
    ("95% CI", "Confidence interval: the range the true value most likely lies in, given the sample."),
    ("Pseudonym", "A code (such as S-…) used instead of a site's name, so results can be shared without naming it."),
)


def who(rule_id: str, wcag=None) -> str:
    """Who the barrier affects, in one plain sentence."""
    if rule_id in WHO_BY_RULE:
        return WHO_BY_RULE[rule_id]
    codes = wcag if isinstance(wcag, (list, tuple)) else [c for c in str(wcag or "").split(",") if c]
    for c in codes:
        if c.strip() in WHO_BY_SC:
            return WHO_BY_SC[c.strip()]
    return GENERIC_WHO


def how(rule_id: str) -> str:
    """What to change, in one plain sentence."""
    return HOW_BY_RULE.get(rule_id, GENERIC_HOW)
