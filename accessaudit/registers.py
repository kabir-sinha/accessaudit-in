"""Offline converters: official register files the owner downloaded -> plain CSVs in data/registers/.

Standard library plus pypdf only; no network. A file's format is taken from its first bytes, never from its
extension (a ".xls" from a government site is often an HTML table). Every row that cannot be read with certainty
goes to a TODO list with the reason; nothing is guessed.
"""
from __future__ import annotations

import csv
import difflib
import email
import email.policy
import hashlib
import io
import random
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path

from pypdf import PdfReader

from . import config


class RegisterFormatError(ValueError):
    """The file is not in a readable format, or not the expected table."""


# ---------------------------------------------------------------- format from the first bytes
def sniff(data: bytes) -> str:
    """'xlsx', 'pdf', 'xls-binary', 'mhtml', 'html' or 'csv', decided from the content only."""
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if data[:4] == b"PK\x03\x04":
        return "xlsx"
    if data[:5] == b"%PDF-":
        return "pdf"
    if data[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
        return "xls-binary"
    low = head[:2048].lower()
    if re.match(rb"(from|mime-version|content-type|subject|date|snapshot-content-location):", low) \
            and b"multipart/related" in data[:8192].lower():
        return "mhtml"
    if low.startswith((b"<!doctype html", b"<html", b"<table", b"<?xml")) or b"<table" in low:
        return "html"
    return "csv"


# ---------------------------------------------------------------- xlsx (zipfile + XML)
_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_xlsx(path: Path, sheet: int = 1) -> list[list[str]]:
    """Rows of one worksheet as strings (empty cells as ''); numbers keep their stored text."""
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                shared.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        root = ET.fromstring(z.read(f"xl/worksheets/sheet{sheet}.xml"))
    rows = []
    for r in root.iter(f"{{{_NS['m']}}}row"):
        cells: dict[int, str] = {}
        for c in r.findall("m:c", _NS):
            kind, v = c.get("t"), c.find("m:v", _NS)
            if kind == "s" and v is not None:
                text = shared[int(v.text)]
            elif kind == "inlineStr":
                text = "".join(t.text or "" for t in c.iter(f"{{{_NS['m']}}}t"))
            else:
                text = v.text if v is not None and v.text is not None else ""
            cells[_col(c.get("r"))] = text.strip()
        rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    return rows


# ---------------------------------------------------------------- HTML, MHTML, CSV, PDF
def html_of(data: bytes) -> str:
    """The page HTML of an .html file or of the first text/html part of an .mhtml ("Save as single file")."""
    kind = sniff(data)
    if kind == "html":
        return data.decode("utf-8", "replace")
    if kind == "mhtml":
        msg = email.message_from_bytes(data, policy=email.policy.default)
        for part in msg.walk():
            if part.get_content_type() == "text/html":
                return part.get_content()
        raise RegisterFormatError("MHTML file has no text/html part.")
    raise RegisterFormatError(f"expected an HTML or MHTML page, found {kind}")


class _Parser(HTMLParser):
    """Collects table rows, SEBI 'card-view' title/value pairs and every visible text node."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self.pairs: list[tuple[str, str]] = []
        self.texts: list[str] = []
        self._divs: list[str] = []
        self._skip = 0
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._card: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "table":
            self.tables.append([])
        elif tag == "tr" and self.tables:
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag == "div":
            self._divs.append(((dict(attrs).get("class") or "").split() or [""])[0])

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("td", "th") and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.tables[-1].append(self._row)
            self._row = None
        elif tag == "div" and self._divs:
            cls = self._divs.pop()
            if cls in ("title", "value"):
                self.pairs.append((cls, " ".join("".join(self._card).split())))
                self._card = []

    def handle_data(self, d):
        if self._skip:
            return
        if self._cell is not None:
            self._cell.append(d)
        if self._divs and self._divs[-1] in ("title", "value"):
            self._card.append(d)
        if d.strip():
            self.texts.append(" ".join(d.split()))


def parse_html(text: str) -> _Parser:
    p = _Parser()
    p.feed(text)
    return p


def cards(text: str) -> list[dict[str, str]]:
    """SEBI intermediary listing pages: records of title/value cards, a new record at every 'Name' card."""
    records: list[dict[str, str]] = []
    title = None
    for cls, text_ in parse_html(text).pairs:
        if cls == "title":
            title = text_
            if title == "Name":
                records.append({})
        elif title is not None and records:
            records[-1][title] = text_
            title = None
    return records


def read_table(data: bytes) -> list[list[str]]:
    """Rows of a CSV or of the largest HTML table, whatever the file extension says."""
    kind = sniff(data)
    if kind == "csv":
        return [[c.strip() for c in r] for r in csv.reader(io.StringIO(data.decode("utf-8-sig")))]
    if kind in ("html", "mhtml"):
        tables = parse_html(html_of(data)).tables
        if not tables:
            raise RegisterFormatError("the page has no table")
        return max(tables, key=len)
    if kind == "xls-binary":
        raise RegisterFormatError("this is a binary Excel (.xls) file, which the standard library cannot read; open it "
                                  "and save it as CSV (UTF-8), then convert the CSV")
    raise RegisterFormatError(f"expected a table, found {kind}")


def pdf_text(path: Path, pages: range | None = None) -> str:
    reader = PdfReader(str(path))
    idx = pages if pages is not None else range(len(reader.pages))
    return "\n".join(reader.pages[i].extract_text() or "" for i in idx)


# ---------------------------------------------------------------- names
_SUFFIXES = ("LIMITED", "LTD", "PRIVATE", "PVT", "THE")


def normalise(name: str) -> str:
    """Comparable form of a name: upper case, '&' = AND, MF = MUTUAL FUND, no punctuation, brackets or legal suffix."""
    s = name.upper().replace("&", " AND ")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(r"[^A-Z0-9 ]+", " ", s)
    words = [w for w in s.split() if w not in _SUFFIXES]
    s = " ".join(words)
    return re.sub(r"\bMF\b", "MUTUAL FUND", s)


def match(name: str, candidates: dict[str, dict],
          manual: dict[str, str] | None = None) -> tuple[dict | None, list[str]]:
    """Exact normalised match in `candidates` (keyed by normalised name), else a match the owner confirmed by
    hand (`manual`: normalised name -> normalised register name), else (None, near-miss names for TODO)."""
    key = normalise(name)
    if key in candidates:
        return candidates[key], []
    if manual and manual.get(key) in candidates:
        return candidates[manual[key]], []
    words = set(key.split())
    near = [c["name"] for k, c in candidates.items()
            if difflib.SequenceMatcher(None, key, k).ratio() >= config.REGISTER_NEAR_MISS
            or (words and (words <= set(k.split()) or set(k.split()) <= words))]
    return None, sorted(near)


def _number(text: str) -> float | None:
    try:
        return float(text.replace(",", ""))
    except ValueError:
        return None


# ---------------------------------------------------------------- one converter per source
def amfi_aum(path: Path) -> list[dict]:
    """AMFI average AUM by fund house (.xlsx): name and the 'excluding Fund of Funds - Domestic' column (Rs lakh)."""
    rows = read_xlsx(path)
    head = next((i for i, r in enumerate(rows) if "Mutual Fund Name" in r), None)
    if head is None:
        raise RegisterFormatError(f"{path.name}: no 'Mutual Fund Name' header")
    name_col, aum_col = rows[head].index("Mutual Fund Name"), rows[head].index("Average AUM")
    out = []
    for r in rows[head + 1:]:
        name = r[name_col] if len(r) > name_col else ""
        aum = _number(r[aum_col]) if len(r) > aum_col else None
        if name and aum is not None and name.lower() != "grand total":
            out.append({"name": name, "average_aum_lakh": aum})
    return out


_RBI_GROUPS = {"PUBLIC SECTOR BANKS": "public sector", "PRIVATE SECTOR BANKS": "private sector",
               "FOREIGN BANKS": "foreign", "SMALL FINANCE BANKS": "small finance", "PAYMENTS BANKS": "payments"}


def rbi_assets(path: Path, year: str = config.REGISTER_RBI_YEAR) -> list[dict]:
    """RBI Statistical Tables, liabilities and assets of SCBs (.xlsx): total assets per bank for one year (Rs crore).
    The year is given only on a block's first row; each bank group ends with a subtotal row, which is dropped."""
    rows = read_xlsx(path)
    head = next((i for i, r in enumerate(rows) if "Banks" in r and "Total Assets" in r), None)
    if head is None:
        raise RegisterFormatError(f"{path.name}: no header with 'Banks' and 'Total Assets'")
    hdr = rows[head]
    year_col, bank_col, total_col = hdr.index("Year"), hdr.index("Banks"), hdr.index("Total Assets")
    out, pending, current = [], [], None
    for r in rows[head + 1:]:
        if len(r) > year_col and r[year_col]:
            current = r[year_col]
        name = r[bank_col] if len(r) > bank_col else ""
        if current != year or not name:
            continue
        if name in _RBI_GROUPS:
            out += [dict(b, rbi_group=_RBI_GROUPS[name]) for b in pending]
            pending = []
        elif name != "ALL SCHEDULED COMMERCIAL BANKS":
            total = _number(r[total_col]) if len(r) > total_col else None
            if total is not None:
                pending.append({"name": name, "total_assets_crore": total})
    if not out:
        raise RegisterFormatError(f"{path.name}: no banks for {year}")
    return out + [dict(b, rbi_group="") for b in pending]


_SCB_HEADINGS = {"SBI & Nationalised Banks": "public sector", "Domestic Private Sector Banks": "private sector",
                 "Small Finance Banks": "small finance", "Payments Banks": "payments",
                 "Regional Rural Banks": "regional rural", "Foreign banks in India": "foreign"}


def rbi_scb_list(path: Path) -> list[dict]:
    """RBI list of scheduled commercial banks (PDF): name and bank type from the section heading. A line that does
    not start with a number continues the previous name; footnotes start with '*'."""
    out, kind = [], None
    for line in (l.strip() for l in pdf_text(path).splitlines()):
        if line in _SCB_HEADINGS:
            kind = _SCB_HEADINGS[line]
        elif not line or line.startswith(("*", "Sr.No", "Sl.No", "List of")) or kind is None:
            continue
        elif m := re.match(r"(\d+)\.?\s+(.+)", line):
            out.append({"name": m.group(2).strip(), "bank_type": kind})
        elif out:
            out[-1]["name"] += " " + line
    if not out:
        raise RegisterFormatError(f"{path.name}: no bank list found")
    return out


def sebi_cards(paths: list[Path]) -> list[dict]:
    """SEBI recognised-intermediary pages (.html / .mhtml, one per result page): name and registration number."""
    out = []
    for p in paths:
        recs = cards(html_of(p.read_bytes()))
        if not recs:
            raise RegisterFormatError(f"{p.name}: no SEBI records found")
        out += [{"name": r.get("Name", ""), "registration_no": r.get("Registration No.", ""), "file": p.name}
                for r in recs]
    return out


def sebi_brokers(path: Path) -> list[dict]:
    """SEBI register of stock brokers (CSV or HTML table, whatever the extension): name and registration number.
    SEBI's export puts a title row and a row of column groups above the column names, so the header is the first row,
    within the first few, with cells exactly 'Name' and 'Registration No.'; other columns ('Trade Name', addresses,
    contacts) are never read. A broker registered on several exchanges has one row per registration."""
    rows = read_table(path.read_bytes())
    head = next((i for i, r in enumerate(rows[:config.REGISTER_HEADER_ROWS])
                 if {"name", "registration no."} <= {c.lower() for c in r}), None)
    if head is None:
        raise RegisterFormatError(f"{path.name}: no row with the columns 'Name' and 'Registration No.' in the first "
                                  f"{config.REGISTER_HEADER_ROWS} rows; not SEBI's register of stock brokers")
    hdr = [c.lower() for c in rows[head]]
    nc, rc = hdr.index("name"), hdr.index("registration no.")
    return [{"name": r[nc], "registration_no": r[rc]} for r in rows[head + 1:]
            if len(r) > max(nc, rc) and r[nc] and r[rc]]


def sebi_miis(path: Path, abbreviations: tuple[str, ...] = config.REGISTER_MIIS) -> list[dict]:
    """SEBI investor page on market infrastructure institutions: the 'Full name (ABBR)' text for each named MII."""
    found = {}
    for t in parse_html(html_of(path.read_bytes())).texts:
        m = re.fullmatch(r"(.+?)\s*\(([A-Z]+)\)", t)
        if m and m.group(2) in abbreviations:
            found.setdefault(m.group(2), m.group(1))
    return [{"abbreviation": a, "name": found[a]} for a in abbreviations if a in found]


def nse_constituents(path: Path) -> list[dict]:
    """NSE Indices constituent list (CSV): company, industry, symbol and ISIN."""
    rows = read_table(path.read_bytes())
    if not rows or rows[0][:2] != ["Company Name", "Industry"]:
        raise RegisterFormatError(f"{path.name}: not an NSE Indices constituent list")
    hdr = rows[0]
    return [dict(zip(("name", "industry", "symbol", "isin"),
                     (r[hdr.index("Company Name")], r[hdr.index("Industry")], r[hdr.index("Symbol")],
                      r[hdr.index("ISIN Code")]))) | {"index_file": path.name}
            for r in rows[1:] if r and r[0]]


_NESDA_START = "2.6 Progress across Central Ministry Services Portals"
_NESDA_END = "Key Observations for Central Ministry Services Portals"
_NESDA_ROW = re.compile(r"\b(\d{1,2})\s+(.+?)\s+(-|\d\.\d{2})\s+(-|\d\.\d{2})(?=\s|$)")
_NESDA_NOISE = ("National e-Governance", "2. e-Services Excellence", "from 2019 to 2021", "S.", "No.", "Ministry Name",
                "Services Portals", "Overall Score", "2019 2021", "In the following", "Central Ministries between",
                "scores, assessment")


def nesda_portals(path: Path) -> list[dict]:
    """NeSDA 2021 report (PDF), table 2.6: central ministry services portals with their 2019 and 2021 scores.
    A portal without a 2021 score was not assessed in 2021. Row numbers must run 1..N without gaps."""
    lines, inside = [], False
    for page in PdfReader(str(path)).pages:
        page_lines = [l.strip() for l in (page.extract_text() or "").splitlines()]
        if page_lines and page_lines[0].isdigit():
            page_lines = page_lines[1:]                    # the printed page number
        for line in page_lines:
            if _NESDA_START in line:
                inside = True
                continue
            if inside and _NESDA_END in line:
                inside = False
                break
            line = line.split("•")[0].strip()                # the "improved parameters" column is not needed
            if inside and line and not line.startswith(_NESDA_NOISE):
                lines.append(line)
        if lines and not inside:
            break
    joined = ""
    for line in lines:
        joined += line if joined.endswith("-") and not joined.endswith(" -") else " " + line
    rows = [{"s_no": int(m.group(1)), "portal": " ".join(m.group(2).split()), "score_2019": m.group(3),
             "score_2021": m.group(4)} for m in _NESDA_ROW.finditer(joined)]
    if not rows or [r["s_no"] for r in rows] != list(range(1, len(rows) + 1)):
        raise RegisterFormatError(f"{path.name}: table 2.6 not found or rows not numbered 1..N "
                                  f"({[r['s_no'] for r in rows]})")
    return rows


# ---------------------------------------------------------------- the owner's decisions (git-ignored files)
MANUAL_MATCH_COLUMNS = ("source_name", "register_name", "status", "reason")
MANUAL_EXCLUSION_COLUMNS = ("group", "name", "reason")
# Reason given to a row left out by hand. Files written by older versions used another wording; both are
# recognised, so register files made before the change still count as manual exclusions.
MANUAL_EXCLUSION = "excluded by hand: "
OLDER_MANUAL_EXCLUSIONS = ("excluded by the project lead: ",)


def is_manual_exclusion(reason: str) -> bool:
    """True for a reason written for a row left out by hand, in the current or an older wording."""
    return any(prefix in reason for prefix in (MANUAL_EXCLUSION, *OLDER_MANUAL_EXCLUSIONS))


def _decisions(path: Path, columns: tuple[str, ...]) -> list[dict]:
    """Rows of a decision file; a missing file means no decisions. Every row must give its reason."""
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not set(columns) <= set(reader.fieldnames or []):
            raise RegisterFormatError(f"{path.name}: expected the columns {', '.join(columns)}")
        rows = [{c: (r[c] or "").strip() for c in columns} for r in reader]
    for i, r in enumerate(rows, start=2):
        if not all(r.values()):
            raise RegisterFormatError(f"{path.name} line {i}: every column, the reason included, must be filled in")
    return rows


def manual_matches(path: Path) -> dict[str, str]:
    """Name pairs the owner confirmed by hand: normalised source name -> normalised register name.
    Only rows with status 'confirmed' count; any other status (e.g. 'rejected') is recorded but not used."""
    return {normalise(r["source_name"]): normalise(r["register_name"])
            for r in _decisions(path, MANUAL_MATCH_COLUMNS) if r["status"].lower() == "confirmed"}


def manual_exclusions(path: Path) -> dict[str, dict[str, str]]:
    """Entities the owner excluded from a group: group -> {normalised name: reason}."""
    out: dict[str, dict[str, str]] = {}
    for r in _decisions(path, MANUAL_EXCLUSION_COLUMNS):
        if r["group"] not in config.TARGET_GROUPS:
            raise RegisterFormatError(f"{path.name}: unknown group {r['group']!r}")
        out.setdefault(r["group"], {})[normalise(r["name"])] = r["reason"]
    return out


# ---------------------------------------------------------------- the sampling plan (STUDY_PROTOCOL.md, 2026-10-25)
GROUP_COLUMNS = ("name", "website", "category", "size", "size_measure", "reference", "source_file")


def _row(name: str, category: str, source_file: str, size: float | str = "", size_measure: str = "",
         reference: str = "") -> dict:
    return {"name": name, "website": "", "category": category, "size": size, "size_measure": size_measure,
            "reference": reference, "source_file": source_file}


def _todo(group: str, name: str, reason: str, near: list[str] | None = None) -> dict:
    return {"group": group, "name": name, "reason": reason, "near_misses": "; ".join(near or [])}


def select_regulated(amcs: list[dict], mutual_funds: list[dict], banks: list[dict], scb: list[dict], miis: list[dict],
                     constituents: list[dict], brokers: list[dict] | None, files: dict[str, str],
                     manual: dict[str, str] | None = None) -> tuple[list, list]:
    """regulated_finance rows and TODO rows. Websites are never filled in: they are left for the owner.
    `manual` holds the name matches the owner confirmed by hand (manual_matches)."""
    rows, todo = [], []
    mf = {normalise(m["name"]): m for m in mutual_funds}
    for a in sorted(amcs, key=lambda a: -a["average_aum_lakh"])[:config.REGISTER_TOP_AMCS]:
        hit, near = match(a["name"], mf, manual)
        if hit:
            rows.append(_row(a["name"], "asset management company", files["amfi"], a["average_aum_lakh"],
                             "AMFI average AUM Jul-Sep 2026 (Rs lakh, excl. domestic fund of funds)",
                             hit["registration_no"]))
        else:
            todo.append(_todo("regulated_finance", a["name"], "not found on SEBI's list of mutual funds", near))
    scb_by = {normalise(b["name"]): b for b in scb}
    for b in sorted(banks, key=lambda b: -b["total_assets_crore"])[:config.REGISTER_TOP_BANKS]:
        hit, near = match(b["name"], scb_by, manual)
        if hit:
            rows.append(_row(b["name"], "scheduled commercial bank", files["rbi_assets"], b["total_assets_crore"],
                             f"RBI total assets on 31 March {config.REGISTER_RBI_YEAR} (Rs crore)", hit["bank_type"]))
        else:
            todo.append(_todo("regulated_finance", b["name"], "not found on RBI's list of scheduled commercial banks",
                              near))
    named = {m["abbreviation"]: m for m in miis}
    for abbr in config.REGISTER_MIIS:
        if abbr in named:
            rows.append(_row(named[abbr]["name"], "market infrastructure institution", files["miis"],
                             reference=abbr))
        else:
            todo.append(_todo("regulated_finance", abbr,
                              "not named on SEBI's page of market infrastructure institutions"))
    if brokers is None:
        todo.append(_todo("regulated_finance", "(stockbrokers)", "SEBI broker register not converted, so no index "
                          "constituent could be confirmed as a broker; re-save it as CSV and run again"))
    else:
        reg: dict[str, dict] = {}                    # one entry per broker name, with all its registration numbers
        for b in brokers:
            reg.setdefault(normalise(b["name"]), {"name": b["name"], "numbers": set()})["numbers"].add(
                b["registration_no"])
        seen, flagged = set(), set()
        for c in constituents:
            hit, near = match(c["name"], reg, manual)
            if hit and not hit["numbers"] & seen:
                seen |= hit["numbers"]
                rows.append(_row(c["name"], "stockbroker", c["index_file"],
                                 reference="; ".join(sorted(hit["numbers"]))))
            elif hit or normalise(c["name"]) in flagged:
                continue
            elif near:
                flagged.add(normalise(c["name"]))
                todo.append(_todo("regulated_finance", c["name"], "name close to, but not the same as, a SEBI "
                                  "registered broker; confirm by hand", near))
            elif c.get("industry") == "Financial Services":   # may hold its broking licence through a subsidiary
                flagged.add(normalise(c["name"]))
                todo.append(_todo("regulated_finance", c["name"], "NSE industry 'Financial Services' but not on SEBI's "
                                  "broker register by exact name; if it is the listed parent of a registered broker, "
                                  "add a confirmed manual match, otherwise leave it out"))
    unique, keys = [], set()
    for r in rows:                                   # one entry per entity, first occurrence wins
        if normalise(r["name"]) not in keys:
            keys.add(normalise(r["name"]))
            unique.append(r)
    return unique, todo


def select_government(portals: list[dict], source_file: str,
                      exclusions: dict[str, str] | None = None) -> tuple[list, list]:
    """All NeSDA 2021 services portals with a 2021 score, up to the cap; above it a seeded random sample.
    Then the owner's exclusions (`exclusions`: normalised name -> reason) are removed, after the sample, so an
    exclusion never changes which other portals are drawn and no portal is drawn in its place."""
    assessed = [p for p in portals if p["score_2021"] != "-"]
    excluded = [_todo("government", p["portal"], "excluded: not assessed in NeSDA 2021 (no 2021 score)")
                for p in portals if p["score_2021"] == "-"]
    if len(assessed) > config.REGISTER_GOV_MAX:
        assessed = sorted(random.Random(config.REGISTER_SAMPLE_SEED).sample(assessed, config.REGISTER_GOV_MAX),
                          key=lambda p: p["s_no"])
    for p in [p for p in assessed if normalise(p["portal"]) in (exclusions or {})]:
        assessed.remove(p)
        excluded.append(_todo("government", p["portal"],
                              f"{MANUAL_EXCLUSION}{exclusions[normalise(p['portal'])]}"))
    return [_row(p["portal"], "central ministry services portal", source_file, p["score_2021"],
                 "NeSDA 2021 overall score", f"NeSDA 2021 table 2.6 row {p['s_no']}") for p in assessed], excluded


def select_commercial(constituents: list[dict], taken: set[str],
                      exclusions: dict[str, str] | None = None) -> tuple[list, list, list]:
    """Nifty India Internet minus NSE industry 'Financial Services' minus entities already in an earlier group minus
    the owner's exclusions (`exclusions`: normalised name -> reason, e.g. government-owned).
    Other names that suggest a public sector undertaking stay selected but are flagged in TODO for the owner."""
    rows, todo, excluded = [], [], []
    for c in constituents:
        if c["industry"] == "Financial Services":
            excluded.append(_todo("commercial", c["name"], "excluded: NSE industry 'Financial Services'"))
        elif normalise(c["name"]) in taken:
            excluded.append(_todo("commercial", c["name"], "excluded: already in an earlier group"))
        elif normalise(c["name"]) in (exclusions or {}):
            excluded.append(_todo("commercial", c["name"], MANUAL_EXCLUSION
                                  + f"{exclusions[normalise(c['name'])]}"))
        else:
            rows.append(_row(c["name"], c["industry"], c["index_file"], reference=c["symbol"]))
            hint = next((h for h in config.REGISTER_PSU_HINTS if h in c["name"].lower() + " "), None)
            if hint:
                todo.append(_todo("commercial", c["name"], "name suggests a public sector undertaking "
                                  f"('{hint.strip()}'); confirm it is not government-owned, or remove it"))
    return rows, todo, excluded


def resolve_todo(todo: list[dict], exclusions: dict[str, dict[str, str]]) -> tuple[list, list]:
    """TODO rows the owner decided to leave out (manual_exclusions, by group and name) move to the excluded
    list with the reason; all other rows stay on the TODO list."""
    left, excluded = [], []
    for t in todo:
        reason = exclusions.get(t["group"], {}).get(normalise(t["name"]))
        if reason:
            excluded.append(_todo(t["group"], t["name"], f"{MANUAL_EXCLUSION}{reason}"))
        else:
            left.append(t)
    return left, excluded


# ---------------------------------------------------------------- output
def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(path: Path, rows: list[dict], columns: tuple[str, ...] | None = None) -> Path:
    cols = list(columns or (rows[0].keys() if rows else ["name"]))
    with open(path, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path
