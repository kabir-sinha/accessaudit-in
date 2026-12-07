"""Geo and personal-data scan of anything exported or released (the anonymised dataset, the pseudonymised analysis).

A released file must not place a site or a person: Indian state and city names, PIN codes, IP addresses, map
coordinates, e-mail addresses and the project's personal terms (read only from the git-ignored
data/private/scan_terms.txt, never printed). Every hit is reported as category and file:line only, so the report
never repeats what it found. HTML and SVG are scanned as text with their tags removed (figure coordinates and markup
are not prose; style and script blocks are code). Standard library only, no network.
"""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMS_FILE = ROOT / "data" / "private" / "scan_terms.txt"

# States and union territories (with common older names), and the larger cities with their older names.
PLACES = (
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa", "Gujarat", "Haryana",
    "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya",
    "Mizoram", "Nagaland", "Odisha", "Orissa", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal", "Andaman and Nicobar", "Chandigarh", "Dadra and Nagar Haveli",
    "Daman and Diu", "Delhi", "Jammu and Kashmir", "Kashmir", "Ladakh", "Lakshadweep", "Puducherry", "Pondicherry",
    "Mumbai", "Bombay", "Kolkata", "Calcutta", "Chennai", "Madras", "Bengaluru", "Bangalore", "Hyderabad",
    "Ahmedabad", "Pune", "Poona", "Surat", "Jaipur", "Lucknow", "Kanpur", "Nagpur", "Indore", "Thane", "Bhopal",
    "Visakhapatnam", "Patna", "Vadodara", "Baroda", "Ghaziabad", "Ludhiana", "Agra", "Nashik", "Faridabad", "Meerut",
    "Rajkot", "Varanasi", "Srinagar", "Amritsar", "Noida", "Gurugram", "Gurgaon", "Bhubaneswar", "Coimbatore",
    "Kochi", "Cochin", "Thiruvananthapuram", "Trivandrum", "Guwahati", "Dehradun", "Ranchi", "Raipur", "Shimla",
    "Panaji", "Gangtok", "Imphal", "Shillong", "Aizawl", "Kohima", "Itanagar", "Agartala", "Dispur", "Mysuru",
    "Mysore", "Madurai", "Jodhpur", "Udaipur", "Gwalior", "Jabalpur", "Vijayawada", "Mangaluru", "Mangalore",
    "Navi Mumbai", "Howrah", "Allahabad", "Prayagraj", "Aurangabad", "Jamshedpur", "Dhanbad", "Kota", "Ajmer",
    "Jalandhar", "Mohali", "Panchkula", "Tiruchirappalli", "Salem", "Tirupati", "Warangal", "Nellore", "Hubli",
    "Belagavi", "Belgaum", "Kozhikode", "Calicut", "Thrissur", "Cuttack", "Siliguri", "Durgapur", "Asansol",
)
_PLACE = re.compile(r"\b(?:" + "|".join(re.escape(p) for p in sorted(PLACES, key=len, reverse=True)) + r")\b", re.I)
_PIN = re.compile(r"(?<![\w.#-])[1-8]\d{5}(?![\w.])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{1,4}:){2,7}[0-9A-Fa-f]{1,4}(?![\w:])")
_COORD = re.compile(r"(?<![\d.])(\d{1,2}\.\d{4,})\s*[,;/ ]\s*(\d{2}\.\d{4,})(?![\d.])")
_TAG = re.compile(r"<[^>]*>")
_CODE = re.compile(r"<(style|script)\b.*?</\1>", re.S | re.I)    # styles and scripts are code, not released text
LOCAL_IPS = {"127.0.0.1", "0.0.0.0"}
TEXT_SUFFIXES = {".csv", ".json", ".html", ".svg", ".txt", ".md"}


def load_terms(path: Path = TERMS_FILE) -> list[str]:
    if not path.is_file():
        return []
    lines = (t.strip() for t in path.read_text(encoding="utf-8").splitlines())
    return [t.lower() for t in lines if t and not t.startswith("#")]


def _is_ip(text: str) -> bool:
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def scan_line(line: str, terms: list[str] | None = None) -> list[str]:
    """Categories found in one line (each at most once)."""
    found = []
    if _PLACE.search(line):
        found.append("Indian place name")
    if _PIN.search(line):
        found.append("PIN code")
    if any(ip not in LOCAL_IPS and _is_ip(ip) for ip in _IPV4.findall(line)) or \
            any(_is_ip(m) for m in _IPV6.findall(line)):
        found.append("IP address")
    if any(6 <= float(a) <= 37 and 68 <= float(b) <= 98 for a, b in _COORD.findall(line)):   # India's extent
        found.append("map coordinates")
    if _EMAIL.search(line):
        found.append("e-mail address")
    low = line.lower()
    if terms and any(t in low for t in terms):
        found.append("personal term matched")
    return found


def scan_dir(folder: Path, terms: list[str] | None = None) -> list[str]:
    """'relative/file:line: category' for every hit in the text files under folder (never the text itself)."""
    terms = load_terms() if terms is None else terms
    hits = []
    for f in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES):
        text = f.read_text(encoding="utf-8", errors="replace")
        if f.suffix.lower() in (".html", ".svg"):        # blanked, keeping line numbers
            text = _CODE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
        for n, line in enumerate(text.splitlines(), start=1):
            if f.suffix.lower() in (".html", ".svg"):
                line = _TAG.sub(" ", line)
            hits += [f"{f.relative_to(folder)}:{n}: {cat}" for cat in scan_line(line, terms)]
    return hits


class ReleaseBlocked(RuntimeError):
    """The release scan found something; the files stay in the staging folder, out of the release folder."""

    def __init__(self, hits: list[str], staging: Path):
        self.hits, self.staging = hits, staging
        super().__init__(f"Release scan: {len(hits)} hit(s); nothing was released. The files are in {staging.name}/ "
                         "next to the output folder: check them, fix the cause and remove that folder by hand.")


def release(out: Path, build, terms: list[str] | None = None):
    """Write a release through a staging folder: build(staging) writes the files, the scan reads them, and only a
    clean set is moved into `out`. On any hit, ReleaseBlocked is raised and `out` is not touched."""
    out = Path(out)
    staging = out.with_name(f".{out.name}.unreleased")
    if staging.exists():
        raise ReleaseBlocked(["an earlier release of this folder failed the scan"], staging)
    staging.mkdir(parents=True)
    try:
        result = build(staging)
    except Exception:
        if not any(staging.iterdir()):     # refused before writing anything (e.g. no key): leave no trace
            staging.rmdir()
        raise
    hits = scan_dir(staging, terms)
    if hits:
        raise ReleaseBlocked(hits, staging)
    for f in sorted(p for p in staging.rglob("*") if p.is_file()):
        dest = out / f.relative_to(staging)
        dest.parent.mkdir(parents=True, exist_ok=True)
        f.replace(dest)
    for d in sorted((p for p in staging.rglob("*") if p.is_dir()), key=lambda p: len(p.parts), reverse=True):
        d.rmdir()                       # only the empty folders this function created
    staging.rmdir()
    return result


__all__ = ["PLACES", "ReleaseBlocked", "release", "scan_dir", "scan_line"]
