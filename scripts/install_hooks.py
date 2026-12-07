"""Install the repository's git hooks: pre-commit runs the privacy scan on the staged changes; commit-msg refuses
co-author, session or "generated with" lines in the message; pre-push scans every line of every tracked file.

    python scripts/install_hooks.py [--force]

Writes three files, the repository's own .git/hooks/pre-commit, commit-msg and pre-push, and nothing else: no global
git setting, no shell setting. It refuses to replace a hook it did not write unless --force is given (and then
writes neither). Standard library only.
"""
from __future__ import annotations

import argparse
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = "# Installed by scripts/install_hooks.py"
HOOK = f"""#!/bin/sh
{MARKER}: privacy scan of the staged changes.
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" scripts/privacy_scan.py --staged
"""
COMMIT_MSG_HOOK = f"""#!/bin/sh
{MARKER}: no attribution lines in the commit message.
[ -f scripts/check_commit_messages.py ] || exit 0   # a branch from before the check: nothing to run
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" scripts/check_commit_messages.py --message-file "$1"
"""
PRE_PUSH_HOOK = f"""#!/bin/sh
{MARKER}: privacy scan of every tracked file before a push.
[ -f scripts/privacy_scan.py ] || exit 0
PY=.venv/bin/python
[ -x "$PY" ] || PY=python3
exec "$PY" scripts/privacy_scan.py --all
"""
HOOKS = {"pre-commit": HOOK, "commit-msg": COMMIT_MSG_HOOK, "pre-push": PRE_PUSH_HOOK}


def hook_path(root: Path, name: str = "pre-commit") -> Path:
    rel = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=root, check=True, capture_output=True,
                         text=True).stdout.strip()
    return (root / rel / name).resolve()


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    p = argparse.ArgumentParser(description="Install the privacy-scan and commit-message hooks in this repository.")
    p.add_argument("--force", action="store_true", help="replace hooks this script did not write")
    a = p.parse_args(argv)
    paths = {name: hook_path(root, name) for name in HOOKS}
    for name, path in paths.items():
        if ".git" not in path.parts:
            print(f"Refusing: the hooks folder is not inside .git ({path.parent.name}).", file=sys.stderr)
            return 2
        if path.exists() and MARKER not in path.read_text(encoding="utf-8", errors="replace") and not a.force:
            print(f"Refusing: a {name} hook already exists and was not written by this script (use --force).",
                  file=sys.stderr)
            return 2
    for name, path in paths.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(HOOKS[name], encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print("hooks installed: pre-commit runs scripts/privacy_scan.py --staged; commit-msg runs "
          "scripts/check_commit_messages.py; pre-push runs scripts/privacy_scan.py --all.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
