"""Plain data classes. Everything the tool reports is one of these, so every
number in the dashboard can be traced to a Finding with evidence."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from typing import Literal

Outcome = Literal["violation", "needs_review", "advisory", "pass"]
Source = Literal["axe", "india", "journey", "document"]


@dataclass
class Finding:
    rule_id: str                 # e.g. "image-alt" (axe) or "IN-LANG-01" (ours)
    source: Source
    outcome: Outcome             # violation = fails the WCAG 2.1 AA target
    impact: str                  # critical / serious / moderate / minor
    url: str
    selector: str                # CSS selector of the element ("" for page-level)
    snippet: str                 # trimmed outerHTML, the evidence
    message: str                 # plain-language explanation
    wcag: list[str] = field(default_factory=list)   # ["1.1.1", ...]
    help_url: str = ""
    fix: dict | None = None      # filled by fixes.py

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class JourneyStep:
    index: int
    role: str
    name: str
    selector: str
    note: str = ""


@dataclass
class JourneyResult:
    goal: str
    url: str
    status: Literal["completed", "blocked", "not_found", "error"]
    reason: str
    tabs_used: int
    steps: list[JourneyStep] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PageResult:
    url: str
    final_url: str
    title: str
    status: Literal["ok", "error", "skipped_robots", "skipped_non_html", "blocked_by_protection"]
    error: str = ""
    lang: str = ""
    findings: list[Finding] = field(default_factory=list)
    rules_passed: dict[str, str] = field(default_factory=dict)    # rule_id -> impact
    rules_failed: dict[str, str] = field(default_factory=dict)    # rule_id -> impact
    score: float | None = None
    screenshot: str = ""
    documents: list[dict] = field(default_factory=list)
    role: str = ""               # template role from the targets file (config.PAGE_ROLES); "" if none
    notes: list[str] = field(default_factory=list)   # coverage/honesty notes (e.g. a test fix could not be undone)
    snapshot: str = ""           # internal HTML snapshot, path relative to the run's out folder (E3); "" if none
    blocked_requests: int = 0    # non-GET requests the page tried to send, aborted before they left the browser

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class SiteResult:
    site_id: str
    name: str
    sector: str                  # e.g. "regulated_finance", "government", "commercial"
    started_at: str
    pages: list[PageResult] = field(default_factory=list)
    journeys: list[JourneyResult] = field(default_factory=list)
    summary: dict = field(default_factory=dict)
    finished_at: str = ""        # UTC, when the site's last page or journey was done
    subgroup: str = ""           # from the targets file, e.g. bank, broker, AMC
    replaces: str = ""           # id of the original site this one replaces ("" = an original site)
    retried: bool = False        # the targets file marks the site as retried once (protocol replacement rule)
    rules_version: str = ""      # the rules version the site was audited with (R1); "" = not known (loaded from a database)
    # paired run (--rules paired): the same page loads evaluated with the next rules version; never stored in this row
    paired: SiteResult | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        d = asdict(replace(self, paired=None))
        d.pop("paired")
        return d
