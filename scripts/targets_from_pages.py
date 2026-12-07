"""Targets YAML for `accessaudit batch` from the confirmed websites and the confirmed template pages.

    python scripts/targets_from_pages.py --pages data/targets/pages_confirmed.csv --out data/targets/pilot.yaml \
        [--websites data/targets/websites_todo.csv] [--ids id1,id2,id3] [--force]

Reads websites_todo.csv (only rows with confirmed = yes) and a pages file in the find-pages layout (only rows with
confirmed = yes, at most one per role and site), and writes the targets file in the examples/targets.example.yaml
layout: home page, confirmed pages, the three journeys with English and Hindi phrases. No network access: it reads two files and
writes one, inside data/ by default (git-ignored). The logic lives in accessaudit/targets.py.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from accessaudit import targets

DATA = Path(__file__).resolve().parents[1] / "data" / "targets"   # git-ignored: real lists stay local


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Targets YAML from the confirmed websites and template pages.")
    p.add_argument("--websites", type=Path, default=DATA / "websites_todo.csv")
    p.add_argument("--pages", type=Path, required=True, help="find-pages file with the confirmed column filled in")
    p.add_argument("--out", type=Path, required=True, help="targets YAML to write")
    p.add_argument("--ids", help="comma-separated site ids to include (e.g. the pilot); default: every confirmed site")
    p.add_argument("--force", action="store_true", help="replace an existing targets file")
    a = p.parse_args(argv)
    ids = [i.strip() for i in a.ids.split(",") if i.strip()] if a.ids else None
    try:
        spec, notes = targets.spec_from_pages(targets._read_csv(a.websites, targets.WEBSITES_COLUMNS),
                                              targets._read_csv(a.pages, targets.PAGES_COLUMNS), ids)
        out = targets.write_targets(spec, a.out, overwrite=a.force)
    except (OSError, targets.RegisterError, targets.TargetURLError) as e:
        print(e, file=sys.stderr)
        return 2
    for n in notes:
        print(f"Note: {n}", file=sys.stderr)
    print(f"{len(spec['targets'])} target(s) written to {out}. Check it before running batch.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
