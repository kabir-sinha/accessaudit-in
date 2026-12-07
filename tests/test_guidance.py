"""U6 / U7: every finding says who is affected and how to fix it, in one plain line each; terms are defined where they
first appear and in a glossary at the end. Made-up sites only."""
import re

from accessaudit import guidance, ruleset
from accessaudit.report import render_html
from test_report import _site

AXE_RULES_SEEN = ("aria-allowed-attr", "aria-hidden-focus", "aria-progressbar-name", "aria-prohibited-attr",
                  "aria-required-attr", "aria-required-children", "aria-required-parent", "aria-roles",
                  "aria-valid-attr", "aria-valid-attr-value", "button-name", "color-contrast", "duplicate-id-aria",
                  "frame-title", "html-has-lang", "image-alt", "label", "link-in-text-block", "link-name", "list",
                  "listitem", "marquee", "meta-viewport", "nested-interactive", "scrollable-region-focusable",
                  "select-name", "video-caption", "document-title")


def test_every_own_rule_and_every_axe_rule_seen_has_specific_guidance():
    for rule in (*ruleset.OWN_RULES, *AXE_RULES_SEEN):
        assert guidance.how(rule) != guidance.GENERIC_HOW, rule
    for rule in ruleset.OWN_RULES:
        assert guidance.who(rule) != guidance.GENERIC_WHO, rule
    assert guidance.who("image-alt", ["1.1.1"]).startswith("Blind people")
    assert guidance.who("link-name", "2.4.4,4.1.2") == guidance.WHO_BY_SC["2.4.4"]
    assert guidance.who("made-up-rule", []) == guidance.GENERIC_WHO


def test_guidance_is_plain_one_sentence_text():
    texts = [*guidance.WHO_BY_SC.values(), *guidance.WHO_BY_RULE.values(), *guidance.HOW_BY_RULE.values()]
    for t in texts:
        assert t.endswith(".") and "\n" not in t and len(t) <= 160, t
        assert not re.search(r"\b(SC|axe|WCAG)\b", t), t        # no jargon in the plain lines


def test_report_findings_show_who_and_how_and_the_page_defines_its_terms():
    html = render_html([_site()], "Guidance")
    findings = html.count('<details class="finding"')
    assert findings and html.count("<strong>Who is affected:</strong>") == findings
    assert html.count("<strong>How to fix:</strong>") == findings
    assert '<section class="section glossary" id="glossary"' in html and 'href="#glossary"' in html
    for term, _ in guidance.GLOSSARY:
        assert f"<dfn>{term}</dfn>" in html, term
    first_def = html.index("<dfn>Site score</dfn>")
    assert first_def < html.index('id="glossary"')                # defined where it first appears, before the end
    assert 'title="' not in html.split('id="glossary"')[1][:2000]  # no tooltips
