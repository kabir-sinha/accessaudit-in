"""Checks commit messages and pull-request text for credit trailers, credit lines and links to external conversation pages.

    python scripts/check_commit_messages.py --base REF [--head REF]   # every commit in BASE..HEAD (CI); an all-zero
                                                                     # BASE (first push) checks every commit
    python scripts/check_commit_messages.py --message-file F  # one message (the local commit-msg hook)
    python scripts/check_commit_messages.py --text F          # a PR's title, body and branch name (CI)

Hits are shown as location and kind only, never the line itself. Standard library only; exits 1 on any hit.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRAILER = re.compile(r"^\s*([A-Za-z][\w-]*)\s*:\s*\S")
# Co-Authored-By, or a hyphenated key naming a session or a credit (X-Session-Id, Assisted-by, Generated-by); a plain
# word such as "Session:" or "Details:" is ordinary text.
TRAILER_KEYS = re.compile(r"^co-authored-by$|^(?=[\w]+-)(?:[\w]+-)*(?:session|assisted|generated|written|created)"
                          r"(?:-[\w]+)*$", re.I)
STARTS_WITH_CREDIT = re.compile(r"^\W*(?:generated|written|created)\s+(?:with|by)\b(?!\s+AccessAudit-IN\b)", re.I)
SESSION_LINK = re.compile(r"https?://\S+?/(?:code/)?(?:sessions?|chats?|share)(?:[/_-]|\b)", re.I)


def _trailer_block(lines: list[str]) -> set[int]:
    """Indexes of the last paragraph's lines when every line in it is trailer-shaped (git's trailer block)."""
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    start = end
    while start and lines[start - 1].strip():
        start -= 1
    block = range(start, end)
    return set(block) if block and start > 0 and all(TRAILER.match(lines[i]) for i in block) else set()


def check_text(text: str, commit: bool = False) -> list[tuple[int, str]]:
    """(line number, kind) for every attribution line; a line counts once. In a commit message only the trailer
    block is checked for trailers; in a PR text every line is."""
    lines = text.splitlines()
    trailers = _trailer_block(lines) if commit else set(range(len(lines)))
    hits = []
    for i, line in enumerate(lines):
        m = TRAILER.match(line)
        if m and (m.group(1).lower() == "co-authored-by" or (i in trailers and TRAILER_KEYS.search(m.group(1)))):
            hits.append((i + 1, "attribution trailer"))
        elif STARTS_WITH_CREDIT.match(line):
            hits.append((i + 1, "generated-with line"))
        elif SESSION_LINK.search(line):
            hits.append((i + 1, "session link"))
    return hits


def is_zero_commit(ref: str | None) -> bool:
    """True for the all-zero id sent as the 'before' commit of a branch's first push (nothing to diff against)."""
    return bool(re.fullmatch(r"0{40}|0{64}", ref or ""))


def commit_messages(base: str, head: str = "HEAD", root: Path = ROOT) -> list[tuple[str, str]]:
    """(short hash, full message) of every commit in base..head; with an all-zero base, of every commit reachable
    from head."""
    span = head if is_zero_commit(base) else f"{base}..{head}"
    out = subprocess.run(["git", "log", "--format=%h%x00%B%x1e", span], cwd=root, check=True,
                         capture_output=True, text=True).stdout
    return [tuple(rec.strip("\n").split("\x00", 1)) for rec in out.split("\x1e") if "\x00" in rec]


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--base", help="check every commit message in BASE..HEAD")
    p.add_argument("--head", default="HEAD", help="last commit of the range checked with --base (default HEAD)")
    g.add_argument("--message-file", type=Path, help="check one commit message (commit-msg hook)")
    g.add_argument("--text", type=Path, help="check a pull request's title, body and branch name")
    a = p.parse_args(argv)
    if a.base:
        items = commit_messages(a.base, a.head, root)
        what = "commit message(s)"
    else:
        f = a.message_file or a.text
        text = f.read_text(encoding="utf-8", errors="replace")
        if a.message_file:                                   # git drops comment lines from the final message
            text = "\n".join(ln for ln in text.splitlines() if not ln.startswith("#"))
        items = [(f.name, text)]
        what = "text(s)"
    hits = [(name, line, kind) for name, text in items for line, kind in check_text(text, commit=not a.text)]
    for name, line, kind in hits:
        print(f"{name}:{line}: {kind}")
    print(f"commit-message check: {len(items)} {what} checked, {len(hits)} hit(s)")
    if hits:
        print("Remove the attribution lines (co-author, session or 'generated with' lines) and try again.",
              file=sys.stderr)
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
