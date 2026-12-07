"""Build a targets file for `accessaudit batch` from an official register saved as CSV (B4).

    python scripts/build_targets.py REGISTER.csv --group regulated_finance --source "Register name" \
        --source-url https://register.example/list --downloaded-on 2026-10-01 \
        [--out data/targets/regulated_finance.yaml] [--name-col COL] [--website-col COL]
        [--top N --size-col COL | --sample N --seed S] [--force]

Writes the YAML and <out>.todo.csv (rows that could not become a target, with the reason), by default to
data/targets/<group>.yaml: data/ is git-ignored, so real target lists are never committed. Never invents a URL;
bare domains become https:// and must be confirmed by hand (url_confirmed: true) before `batch` will run them.
No network access: it only reads the CSV and writes two files. The logic lives in accessaudit/targets.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from accessaudit import config, targets
from accessaudit.crawler import TargetURLError

DEFAULT_OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "targets"   # git-ignored: real lists stay local


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source_files(register: Path) -> list[dict] | None:
    """The official files a converted register was built from (written by convert_registers.py), if any."""
    side = register.with_suffix(".sources.json")
    return json.loads(side.read_text(encoding="utf-8")) if side.exists() else None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Targets YAML from an official register (CSV).")
    p.add_argument("register", help="register saved as CSV (UTF-8)")
    p.add_argument("--group", required=True, choices=config.TARGET_GROUPS)
    p.add_argument("--source", required=True, help="register name, as published")
    p.add_argument("--source-url", required=True, help="official page the register was downloaded from")
    p.add_argument("--downloaded-on", required=True, help="download date, YYYY-MM-DD")
    p.add_argument("--out", help="targets YAML to write (default: data/targets/<group>.yaml)")
    p.add_argument("--name-col")
    p.add_argument("--website-col")
    p.add_argument("--top", type=int, help="largest N by --size-col")
    p.add_argument("--size-col", help="public size measure used for --top (written into the file)")
    p.add_argument("--sample", type=int, help="random sample of N (needs --seed)")
    p.add_argument("--seed", type=int)
    p.add_argument("--force", action="store_true", help="replace existing output files")
    a = p.parse_args(argv)
    try:
        reg = targets.read_register(Path(a.register), a.name_col, a.website_col)
        picked, todo_sel, method = targets.select(reg["rows"], top=a.top, size_col=a.size_col,
                                                  sample=a.sample, seed=a.seed)
        entries, todo = targets.classify(picked)
        spec = targets.build_spec(entries, todo_sel + todo, group=a.group, source=a.source, source_url=a.source_url,
                                  downloaded_on=a.downloaded_on, method=method, register_file=Path(a.register).name,
                                  register_rows=len(reg["rows"]), register_sha256=_sha256(Path(a.register)),
                                  source_files=_source_files(Path(a.register)))
        out = Path(a.out) if a.out else DEFAULT_OUT_DIR / f"{a.group}.yaml"
        yml, todo_csv = targets.write_outputs(spec, out, overwrite=a.force)
    except (targets.RegisterError, TargetURLError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    assumed = sum(1 for t in spec["targets"] if t.get("url_check") == targets.SCHEME_ASSUMED)
    print(f"{len(spec['targets'])} targets ({assumed} need url_confirmed: true), {len(spec['todo'])} TODO rows\n"
          f"Targets: {yml}\nTODO:    {todo_csv}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
