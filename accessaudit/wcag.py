"""WCAG success-criterion catalogue and the axe-tag -> SC parser.

Source: W3C WCAG 2.1 (Recommendation, 2018, updated 2023) and WCAG 2.2
(Recommendation, Oct 2023; ISO/IEC 40500:2025). Titles and levels are the
official ones.

IS 17802 traceability
---------------------
IS 17802 Part 1 (2021) is reported to be aligned with EN 301 549, whose
clause 9 restates every WCAG 2.1 A/AA success criterion for web pages as
"9.<SC>" (e.g. WCAG 1.1.1 -> 9.1.1.1). We therefore *derive* an IS 17802
reference as "9.<SC>" but mark it ``verified=False`` until the team checks
it against the actual text of IS 17802-1 (see docs/RESEARCH.md, open item R1).
Never present an unverified clause number as fact in a report.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# (title, level, introduced_in)
SC: dict[str, tuple[str, str, str]] = {
    "1.1.1": ("Non-text Content", "A", "2.0"),
    "1.2.1": ("Audio-only and Video-only (Prerecorded)", "A", "2.0"),
    "1.2.2": ("Captions (Prerecorded)", "A", "2.0"),
    "1.2.3": ("Audio Description or Media Alternative (Prerecorded)", "A", "2.0"),
    "1.2.4": ("Captions (Live)", "AA", "2.0"),
    "1.2.5": ("Audio Description (Prerecorded)", "AA", "2.0"),
    "1.2.6": ("Sign Language (Prerecorded)", "AAA", "2.0"),
    "1.2.7": ("Extended Audio Description (Prerecorded)", "AAA", "2.0"),
    "1.2.8": ("Media Alternative (Prerecorded)", "AAA", "2.0"),
    "1.2.9": ("Audio-only (Live)", "AAA", "2.0"),
    "1.3.1": ("Info and Relationships", "A", "2.0"),
    "1.3.2": ("Meaningful Sequence", "A", "2.0"),
    "1.3.3": ("Sensory Characteristics", "A", "2.0"),
    "1.3.4": ("Orientation", "AA", "2.1"),
    "1.3.5": ("Identify Input Purpose", "AA", "2.1"),
    "1.3.6": ("Identify Purpose", "AAA", "2.1"),
    "1.4.1": ("Use of Color", "A", "2.0"),
    "1.4.2": ("Audio Control", "A", "2.0"),
    "1.4.3": ("Contrast (Minimum)", "AA", "2.0"),
    "1.4.4": ("Resize Text", "AA", "2.0"),
    "1.4.5": ("Images of Text", "AA", "2.0"),
    "1.4.6": ("Contrast (Enhanced)", "AAA", "2.0"),
    "1.4.7": ("Low or No Background Audio", "AAA", "2.0"),
    "1.4.8": ("Visual Presentation", "AAA", "2.0"),
    "1.4.9": ("Images of Text (No Exception)", "AAA", "2.0"),
    "1.4.10": ("Reflow", "AA", "2.1"),
    "1.4.11": ("Non-text Contrast", "AA", "2.1"),
    "1.4.12": ("Text Spacing", "AA", "2.1"),
    "1.4.13": ("Content on Hover or Focus", "AA", "2.1"),
    "2.1.1": ("Keyboard", "A", "2.0"),
    "2.1.2": ("No Keyboard Trap", "A", "2.0"),
    "2.1.3": ("Keyboard (No Exception)", "AAA", "2.0"),
    "2.1.4": ("Character Key Shortcuts", "A", "2.1"),
    "2.2.1": ("Timing Adjustable", "A", "2.0"),
    "2.2.2": ("Pause, Stop, Hide", "A", "2.0"),
    "2.2.3": ("No Timing", "AAA", "2.0"),
    "2.2.4": ("Interruptions", "AAA", "2.0"),
    "2.2.5": ("Re-authenticating", "AAA", "2.0"),
    "2.2.6": ("Timeouts", "AAA", "2.1"),
    "2.3.1": ("Three Flashes or Below Threshold", "A", "2.0"),
    "2.3.2": ("Three Flashes", "AAA", "2.0"),
    "2.3.3": ("Animation from Interactions", "AAA", "2.1"),
    "2.4.1": ("Bypass Blocks", "A", "2.0"),
    "2.4.2": ("Page Titled", "A", "2.0"),
    "2.4.3": ("Focus Order", "A", "2.0"),
    "2.4.4": ("Link Purpose (In Context)", "A", "2.0"),
    "2.4.5": ("Multiple Ways", "AA", "2.0"),
    "2.4.6": ("Headings and Labels", "AA", "2.0"),
    "2.4.7": ("Focus Visible", "AA", "2.0"),
    "2.4.8": ("Location", "AAA", "2.0"),
    "2.4.9": ("Link Purpose (Link Only)", "AAA", "2.0"),
    "2.4.10": ("Section Headings", "AAA", "2.0"),
    "2.4.11": ("Focus Not Obscured (Minimum)", "AA", "2.2"),
    "2.4.12": ("Focus Not Obscured (Enhanced)", "AAA", "2.2"),
    "2.4.13": ("Focus Appearance", "AAA", "2.2"),
    "2.5.1": ("Pointer Gestures", "A", "2.1"),
    "2.5.2": ("Pointer Cancellation", "A", "2.1"),
    "2.5.3": ("Label in Name", "A", "2.1"),
    "2.5.4": ("Motion Actuation", "A", "2.1"),
    "2.5.5": ("Target Size (Enhanced)", "AAA", "2.1"),
    "2.5.6": ("Concurrent Input Mechanisms", "AAA", "2.1"),
    "2.5.7": ("Dragging Movements", "AA", "2.2"),
    "2.5.8": ("Target Size (Minimum)", "AA", "2.2"),
    "3.1.1": ("Language of Page", "A", "2.0"),
    "3.1.2": ("Language of Parts", "AA", "2.0"),
    "3.1.3": ("Unusual Words", "AAA", "2.0"),
    "3.1.4": ("Abbreviations", "AAA", "2.0"),
    "3.1.5": ("Reading Level", "AAA", "2.0"),
    "3.1.6": ("Pronunciation", "AAA", "2.0"),
    "3.2.1": ("On Focus", "A", "2.0"),
    "3.2.2": ("On Input", "A", "2.0"),
    "3.2.3": ("Consistent Navigation", "AA", "2.0"),
    "3.2.4": ("Consistent Identification", "AA", "2.0"),
    "3.2.5": ("Change on Request", "AAA", "2.0"),
    "3.2.6": ("Consistent Help", "A", "2.2"),
    "3.3.1": ("Error Identification", "A", "2.0"),
    "3.3.2": ("Labels or Instructions", "A", "2.0"),
    "3.3.3": ("Error Suggestion", "AA", "2.0"),
    "3.3.4": ("Error Prevention (Legal, Financial, Data)", "AA", "2.0"),
    "3.3.5": ("Help", "AAA", "2.0"),
    "3.3.6": ("Error Prevention (All)", "AAA", "2.0"),
    "3.3.7": ("Redundant Entry", "A", "2.2"),
    "3.3.8": ("Accessible Authentication (Minimum)", "AA", "2.2"),
    "3.3.9": ("Accessible Authentication (Enhanced)", "AAA", "2.2"),
    "4.1.1": ("Parsing", "A", "2.0"),  # obsolete and removed in WCAG 2.2
    "4.1.2": ("Name, Role, Value", "A", "2.0"),
    "4.1.3": ("Status Messages", "AA", "2.1"),
}

_TAG_RE = re.compile(r"^wcag(\d)(\d)(\d{1,2})$")


@dataclass(frozen=True)
class SCRef:
    sc: str
    title: str
    level: str
    version: str
    is17802_ref: str
    is17802_verified: bool = False

    def in_wcag21_aa(self) -> bool:
        """True if this SC is part of the WCAG 2.1 Level A/AA conformance target."""
        return self.level in ("A", "AA") and self.version in ("2.0", "2.1") and self.sc != "4.1.1"


def sc_ref(sc: str) -> SCRef | None:
    meta = SC.get(sc)
    if meta is None:
        return None
    title, level, version = meta
    return SCRef(sc=sc, title=title, level=level, version=version, is17802_ref=f"9.{sc}")


def sc_from_axe_tags(tags: list[str]) -> list[str]:
    """Turn axe tags like ['wcag2a', 'wcag111', 'wcag1410'] into ['1.1.1', '1.4.10'].

    Tags such as 'wcag2a' / 'wcag21aa' (levels, not criteria) are ignored because
    they contain letters after the digits.
    """
    out: list[str] = []
    for t in tags:
        m = _TAG_RE.match(t)
        if m:
            sc = f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
            if sc in SC and sc not in out:
                out.append(sc)
    return out
