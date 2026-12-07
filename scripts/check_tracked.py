"""Fails if git tracks anything that must stay local: data/, databases, screenshots outside the fixture folders, or
a local working file listed in the git-ignored data/private/local_files.txt (one path or folder prefix per line).

    python scripts/check_tracked.py        # exit 0 clean, 1 if any tracked path breaks the rule

Run in CI on every push and pull request (the generic checks; CI has no local list) and locally before each commit.
Standard library only, no network.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATABASES = (".db", ".sqlite", ".sqlite3")
IMAGES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# Images allowed in git: the demo site's planted pictures, test fixtures, and the documentation's screenshots of the
# demo report (made from the bundled demo site, never from a real site).
IMAGE_FOLDERS = ("accessaudit/demo_site/", "tests/", "docs/screenshots/")
# Local working files: their names are kept in a git-ignored list, so no tracked file names them.
LOCAL_FILES = ROOT / "data" / "private" / "local_files.txt"


def local_files(path: Path = LOCAL_FILES) -> tuple[str, ...]:
    """Paths and folder prefixes ("name/") from the local list; none without the file."""
    if not path.is_file():
        return ()
    lines = (ln.split("#", 1)[0].strip() for ln in path.read_text(encoding="utf-8").splitlines())
    return tuple(ln for ln in lines if ln)


def _is_local(p: str, local: tuple[str, ...]) -> bool:
    return any(p == x or (x.endswith("/") and p.startswith(x)) for x in local)


def problems(paths: list[str], local: tuple[str, ...] = ()) -> list[str]:
    """'path: reason' for every tracked path that breaks the rule."""
    out = []
    for p in paths:
        low = p.lower()
        if low.startswith("data/"):
            out.append(f"{p}: data/ is never committed")
        elif _is_local(p, local):
            out.append(f"{p}: local working files are never committed")
        elif low.endswith(DATABASES):
            out.append(f"{p}: databases are never committed")
        elif low.endswith(IMAGES) and not p.startswith(IMAGE_FOLDERS):
            out.append(f"{p}: screenshots and images only in {', '.join(IMAGE_FOLDERS)}")
    return out


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    paths = subprocess.run(["git", "ls-files"], cwd=root, check=True, capture_output=True, text=True).stdout.split("\n")
    found = problems([p for p in paths if p], local_files(root / "data" / "private" / "local_files.txt"))
    for line in found:
        print(line)
    print(f"tracked-files check: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
