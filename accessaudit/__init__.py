"""AccessAudit-IN.

Independent accessibility audits of Indian digital services:
axe-core (WCAG 2.1 A/AA) + India-specific checks + keyboard journey testing
+ document (PDF) checks + structurally verified fix suggestions.

Every finding keeps its evidence (URL, selector, HTML snippet, rule, WCAG
success criterion) so any number in a report can be traced back to the page.
"""
__version__ = "0.1.0"

# Shown in every generated page: the tool's name only.
PROJECT = {"name": "AccessAudit-IN"}


def project_view() -> dict:
    """PROJECT as a page shows it (a copy, so a template can never change the shared value)."""
    return dict(PROJECT)
