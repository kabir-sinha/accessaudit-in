"""Fails if the number of tests drops: below the floor in tests/test_count_floor.txt, or the floor itself lowered
compared with the base branch.

    python scripts/check_test_count.py [--base origin/main]

Raise the floor in the same commit that adds tests; lowering it needs a reason in the PR (a removed test is a
decision, never a side effect). Standard library only; runs pytest --collect-only.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLOOR = "tests/test_count_floor.txt"


def collected(output: str) -> int:
    """'573 tests collected in 1.2s' (pytest -q --collect-only) -> 573."""
    m = re.search(r"(\d+) tests? collected", output)
    if not m:
        raise ValueError("pytest did not report a number of collected tests")
    return int(m.group(1))


def check(count: int, floor: int, base_floor: int | None) -> list[str]:
    out = []
    if count < floor:
        out.append(f"{count} tests collected, fewer than the floor of {floor}")
    if base_floor is not None and floor < base_floor:
        out.append(f"the floor was lowered from {base_floor} to {floor}")
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Fail if the test count drops.")
    p.add_argument("--base", help="git ref whose floor this one must not be below (e.g. origin/main)")
    a = p.parse_args(argv)
    floor = int((ROOT / FLOOR).read_text(encoding="utf-8").split()[0])
    base_floor = None
    if a.base:
        shown = subprocess.run(["git", "show", f"{a.base}:{FLOOR}"], cwd=ROOT, capture_output=True, text=True)
        base_floor = int(shown.stdout.split()[0]) if shown.returncode == 0 and shown.stdout.strip() else None
    run = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True,
                         text=True)
    count = collected(run.stdout)
    found = check(count, floor, base_floor)
    for line in found:
        print(line)
    print(f"test count: {count} collected, floor {floor}" + (f", base floor {base_floor}" if base_floor else ""))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
