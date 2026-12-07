"""How ids and numbers are shown to readers. Pages, figures, alt text, headlines, verdict and tiles use these; CSV
tables, numbers.json and the database keep the ids and their stored precision.

Review fix 3: plain labels ("regulated_finance" -> "Regulated finance").
Review fix 4: one decimal for every measure (70.7, 1.1 points, 71.1%); whole counts stay whole; p-values keep three
decimals and Cliff's delta two, because one decimal would show most p-values as 0.0."""
from __future__ import annotations

import functools

LABELS = {
    "regulated_finance": "Regulated finance", "government": "Government", "commercial": "Commercial",
    "all": "All sectors", "demo": "Demo", "unspecified": "Unspecified",
    "site_score": "Site score",
    "violation": "Violation", "needs_review": "Needs review", "advisory": "Advisory",
}


def plain(value) -> str:
    """The reader's label for an id; "a vs b" comparisons label both sides; anything else is returned unchanged."""
    if not isinstance(value, str):
        return value
    if " vs " in value:
        return " vs ".join(plain(part) for part in value.split(" vs "))
    return LABELS.get(value, value).replace("our tool", "AccessAudit-IN")   # metric ids keep "our tool"; pages name it


DECIMALS = {"p_value": 3, "p_holm": 3, "cliffs_delta": 2}


def num(value, column: str = "") -> str:
    """A number as a reader sees it: "–" for none, an int as an int, a float with one decimal (or the column's
    precision in DECIMALS). Rounds half away from zero, like the tables' own rounding."""
    from decimal import ROUND_HALF_UP, Decimal
    if value is None:
        return "–"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, int):
        return str(value)
    places = DECIMALS.get(column, 1)
    text = str(Decimal(repr(value)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP))
    return "0." + "0" * places if text.lstrip("-") == "0." + "0" * places else text      # never "-0.0"


SMALL_WORDS = {"a", "an", "and", "at", "by", "for", "in", "of", "on", "or", "the", "to"}
SHORT_WORDS = {"LTD": "Ltd", "PVT": "Pvt"}      # shortened words (not initialisms), although they have no vowel


def local_abbreviations(path=None) -> frozenset[str]:
    """Initialisms a study lists in its own git-ignored file (config.NAME_ABBREVIATIONS_FILE): one per line, "#" starts
    a comment. A missing file gives none, so tracked code holds only the generic rules in display_name()."""
    from pathlib import Path

    from . import config
    p = Path(path) if path else Path(__file__).resolve().parents[1] / config.NAME_ABBREVIATIONS_FILE
    try:
        return _read_abbreviations(str(p), p.stat().st_mtime_ns)
    except OSError:
        return frozenset()


@functools.lru_cache(maxsize=8)
def _read_abbreviations(path: str, mtime_ns: int) -> frozenset[str]:
    """Read once per file version (the dashboard names many sites per page); mtime_ns is only the cache key."""
    from pathlib import Path
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    return frozenset(w for w in (ln.split("#", 1)[0].strip().upper() for ln in lines) if w)


def display_name(name: str, abbreviations: frozenset[str] | None = None) -> str:
    """A site name in consistent title case, for display only (the stored name is unchanged). Only names written all
    in capitals change: each word becomes Title case, joining words lower case (except the first). Generic rules: a
    word without a vowel stays in capitals ("XYZ BANK LTD." -> "XYZ Bank Ltd."; "Ltd" and "Pvt" are shortened words);
    so does any initialism listed locally (local_abbreviations(), read when not given)."""
    import re

    if not isinstance(name, str) or not name.isupper():
        return name
    keep = local_abbreviations() if abbreviations is None else abbreviations

    def word(m: re.Match) -> str:
        w = m.group(0)
        if w in SHORT_WORDS:
            return SHORT_WORDS[w]
        if w in keep or not re.search(r"[AEIOU]", w):
            return w
        if w.lower() in SMALL_WORDS and m.start() > 0:
            return w.lower()
        return w[:1] + w[1:].lower()
    return re.sub(r"[A-Z][A-Z']*", word, name)


def wcag_list(value) -> str:
    """WCAG success criteria as a reader sees them: "1.1.1, 2.5.8 (2.2)". Criteria added in WCAG 2.2 (advisory here,
    beyond the WCAG 2.1 AA target) carry their version, so they are never read as 2.1 failures. Accepts a list or the
    comma-separated text the database stores."""
    from .wcag import SC
    items = value.split(",") if isinstance(value, str) else list(value or [])
    out = []
    for sc in (s.strip() for s in items if s and s.strip()):
        version = (SC.get(sc) or ("", "", ""))[2]
        out.append(f"{sc} (2.2)" if version == "2.2" else sc)
    return ", ".join(out)


def count(n, one: str, many: str | None = None) -> str:
    """"1 site", "2 sites": a count with its unit in the right number."""
    return f"{n} {one if n == 1 else (many or one + 's')}"


__all__ = ["DECIMALS", "LABELS", "count", "display_name", "local_abbreviations", "num", "plain", "wcag_list"]
