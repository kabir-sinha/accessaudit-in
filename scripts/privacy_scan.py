"""Privacy scan of what is about to leave this computer. Standard library only, no network.

    python scripts/privacy_scan.py --staged          # added lines of the files about to be committed
    python scripts/privacy_scan.py --branch [--base main]   # added lines of this branch against main; an all-zero
                                                    # base (a branch's first push) scans every tracked file
    python scripts/privacy_scan.py --text FILE       # every line of a file, e.g. the PR title and body
    python scripts/privacy_scan.py --all             # every line of every tracked file (pre-push hook)

Generic patterns (e-mail addresses, phone and ID numbers, home-folder paths, device names, clock times and time zones,
IP and MAC addresses, keys and tokens, real domains) live here. Personal words (names, user names) are read only from
data/private/scan_terms.txt, which is git-ignored, one term per line ('#' starts a comment); a matched term is reported
as "personal term matched" with file:line and never printed. Every hit is reported by category and file:line only, so
the output itself never repeats what it found. Exit status: 0 clean, 1 hits, 2 the scan could not run.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TERMS_FILE = ROOT / "data" / "private" / "scan_terms.txt"


def is_zero_commit(ref: str | None) -> bool:
    """True for the all-zero id sent as the 'before' commit of a branch's first push (nothing to diff against)."""
    return bool(re.fullmatch(r"0{40}|0{64}", ref or ""))

# Reserved names (RFC 2606, RFC 6761) are never real sites; the allow-list is the standards and tool sites the docs
# must cite. Add to it only with the owner's ok.
RESERVED_LABELS = {"test", "example", "invalid", "localhost"}
RESERVED_DOMAINS = {"example.com", "example.net", "example.org"}
ALLOWED_DOMAINS = {"w3.org", "www.w3.org", "dequeuniversity.com", "www.deque.com", "playwright.dev", "pypi.org",
                   "github.com", "python.org", "docs.python.org", "www.rfc-editor.org",
                   "datatracker.ietf.org", "arxiv.org", "schemas.openxmlformats.org",
                   "sebi.gov.in",   # the regulator, for citing its circulars (approved by the owner)
                   "apache.org", "www.apache.org", "creativecommons.org"}   # the licence texts (approved by the owner)
TLDS = {"com", "in", "org", "net", "co", "gov", "nic", "bank", "info", "biz", "edu", "uk", "us", "me"}
URL_ONLY_TLDS = {"app", "dev", "ai", "io"}      # also common in code (client.app), so only counted inside a URL
LOCAL_IPS = {"127.0.0.1", "0.0.0.0"}

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("e-mail address", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")),
    ("phone number", re.compile(r"(?<![\w+])(?:\+\d{1,3}[\s-]?)?[6-9]\d{9}(?!\d)|\+\d{1,3}[\s-]\d{3,5}[\s-]\d{4,8}")),
    ("ID number", re.compile(r"(?<![\w-])\d{4}[\s-]?\d{4}[\s-]?\d{4}(?![\w-])|\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("home-folder path", re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+")),
    # Words are written with one letter in brackets (Mac[B]ook) so this file never matches its own patterns.
    ("device or hardware name", re.compile(r"\b(?:Mac[B]ook(?: Air| Pro)?|i[M]ac|Mac [m]ini|Mac [S]tudio|Think[P]ad|"
                                           r"Apple [s]ilicon|Apple M[1-9]|M[1-9] (?:Pro|Max|Ultra)|Intel Core i[3579]|"
                                           r"Ryzen \d|\d+ ?GB (?:RAM|memory|unified memory)|lap[t]op)\b", re.I)),
    ("clock time or time zone", re.compile(r"(?<![\d:.])[0-2]\d:[0-5]\d(?![\d:])|\bI[S]T\b|Asia/Kolka[t]a")),
    ("MAC address", re.compile(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b")),
    ("key or token", re.compile(r"\bghp_[A-Za-z0-9]{8,}|\bgh[ousr]_[A-Za-z0-9]{8,}|\bgithub_pat_\w{8,}|"
                                r"\bsk-[A-Za-z0-9_-]{8,}|\bAKIA[0-9A-Z]{12,}|\bxox[abpr]-[A-Za-z0-9-]{8,}|"
                                r"-----BEGIN [A-Z ]*PRIVATE KEY-----|"
                                r"\b(?:postgres|mysql|mongodb)(?:\+srv)?://\S+|"
                                r"(?:PSEUDONYM_KEY|ACCESSAUDIT_CONTACT)=\S|"
                                r"(?i:\b(?:api[_-]?key|secret|token|passw(?:or)?d)\b\s*[:=]\s*"
                                r"['\"][^'\"\s]{8,}['\"])")),
]
IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
# IS 17802 clause numbers ("9.<WCAG criterion>", four numbers with dots) look like IP addresses. Only a number
# directly after "IS 17802 " is treated as a clause; any other four-part number on the line is still checked.
IS17802_CLAUSE = re.compile(r"\bIS 17802 9(?:\.\d{1,3}){3}(?![\d.])")
HOST = re.compile(r"(?<![\w.@-])((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![\w-])")


def load_terms(path: Path = TERMS_FILE) -> list[str] | None:
    """Personal terms, lower case; None (after a warning) if the file is missing."""
    if not path.is_file():
        print(f"warning: {path.relative_to(ROOT) if path.is_relative_to(ROOT) else path.name} not found; "
              "personal terms were not checked (create it, one term per line).", file=sys.stderr)
        return None
    lines = (t.strip() for t in path.read_text(encoding="utf-8").splitlines())
    return [t.lower() for t in lines if t and not t.startswith("#")]


def _domain_hits(line: str) -> bool:
    for m in HOST.finditer(line):
        host = m.group(1).lower()
        last = host.rsplit(".", 1)[1]
        if last in RESERVED_LABELS or host in RESERVED_DOMAINS or host in ALLOWED_DOMAINS:
            continue
        if host.endswith(tuple("." + d for d in RESERVED_DOMAINS | ALLOWED_DOMAINS)):
            continue
        in_url = line[max(0, m.start() - 3):m.start()] == "://" or host.startswith("www.")
        if last in TLDS or (last in URL_ONLY_TLDS and in_url):
            return True
    return False


def scan_line(line: str, terms: list[str] | None = None) -> list[str]:
    """Categories found in one line (each at most once)."""
    found = [name for name, pat in PATTERNS if pat.search(line)]
    if any(ip not in LOCAL_IPS for ip in IPV4.findall(IS17802_CLAUSE.sub(" ", line))):
        found.append("IP address")
    if _domain_hits(line):
        found.append("real domain")
    low = line.lower()
    if terms and any(t in low for t in terms):
        found.append("personal term matched")
    return found


def added_lines(diff: str) -> list[tuple[str, int, str]]:
    """(file, line number in the new file, text) for every added line of a unified diff made with -U0."""
    out, path, num = [], "", 0
    for raw in diff.splitlines():
        if raw.startswith("+++ "):
            path = raw[4:].removeprefix("b/")
        elif raw.startswith("@@"):
            m = re.search(r"\+(\d+)", raw)
            num = int(m.group(1)) if m else 0
        elif raw.startswith("+") and path != "/dev/null":
            out.append((path, num, raw[1:]))
            num += 1
    return out


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout


# --all skips third-party files vendored unmodified (they are not written here and never change in a diff).
VENDORED = ("accessaudit/vendor/",)
# --all only: reviewed lines that match a category but hold no personal data (citations, section numbers, planted demo
# content, fixture timestamps, reserved .example addresses). Each entry is file, category, SHA-256 of the exact line
# and the reason, never the value; editing the line voids the entry, so the line is scanned again. Diff scans (commit,
# push, CI) never use this list.
ALLOW_FILE = ROOT / "scripts" / "privacy_scan_reviewed.tsv"


def load_reviewed(path: Path | None = None) -> set[tuple[str, str, str]]:
    path = path or ROOT / "scripts" / ALLOW_FILE.name
    if not path.is_file():
        return set()
    rows = (ln.split("\t") for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#"))
    return {(r[0], r[1], r[2]) for r in rows if len(r) >= 3}


def line_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def tracked_lines(root: Path | None = None) -> list[tuple[str, int, str]]:
    """(file, line number, text) for every line of every tracked text file; binary files are skipped."""
    root = root or ROOT
    out = []
    for name in _git("ls-files").splitlines():
        if not name or name.startswith(VENDORED):
            continue
        data = (root / name).read_bytes()
        if b"\0" in data:
            continue
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        out += [(name, i, t) for i, t in enumerate(text.splitlines(), start=1)]
    return out


def scan(lines: list[tuple[str, int, str]], terms: list[str] | None) -> list[str]:
    """Report lines 'file:line: category' (never the matched text)."""
    return [f"{f}:{n}: {cat}" for f, n, text in lines for cat in scan_line(text, terms)]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Privacy scan before a commit, a push or a PR.")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--staged", action="store_true", help="added lines of the staged changes")
    mode.add_argument("--branch", action="store_true", help="added lines of this branch against --base")
    mode.add_argument("--text", type=Path, metavar="FILE", help="every line of FILE (e.g. the PR title and body)")
    mode.add_argument("--all", action="store_true", help="every line of every tracked text file (before a push)")
    p.add_argument("--base", default="main")
    p.add_argument("--terms", type=Path, default=TERMS_FILE, help=argparse.SUPPRESS)   # tests use a made-up file
    a = p.parse_args(argv)
    terms = load_terms(a.terms)
    first_push = a.branch and is_zero_commit(a.base)
    if first_push:
        print("privacy scan: first push of a new branch (no earlier commit): every tracked file is scanned")
    try:
        if a.all or first_push:
            lines = tracked_lines()
            reviewed = load_reviewed()
        elif a.text:
            lines = [(a.text.name, i, t) for i, t in
                     enumerate(a.text.read_text(encoding="utf-8").splitlines(), start=1)]
        else:
            diff = _git("diff", "--cached", "-U0", "--no-color") if a.staged else \
                _git("diff", f"{a.base}...HEAD", "-U0", "--no-color")
            lines = added_lines(diff)
    except (OSError, subprocess.CalledProcessError) as e:
        print(f"privacy scan could not run: {e}", file=sys.stderr)
        return 2
    reviewed = locals().get("reviewed") or set()
    if reviewed:
        kept, exempt = [], 0
        for f, n, t in lines:
            cats = [c for c in scan_line(t, terms) if (f, c, line_sha256(t)) not in reviewed]
            exempt += len(scan_line(t, terms)) - len(cats)
            kept += [f"{f}:{n}: {c}" for c in cats]
        hits = kept
        print(f"privacy scan --all: {exempt} reviewed line match(es) skipped ({ALLOW_FILE.name})")
    else:
        hits = scan(lines, terms)
    for h in hits:
        print(h)
    print(f"privacy scan: {len(lines)} lines checked, {len(hits)} hit(s)"
          + ("" if terms is not None else " (personal terms not checked)"))
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
