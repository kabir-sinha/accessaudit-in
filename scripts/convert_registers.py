"""Convert the official register files in data/registers/ into plain CSVs and one register CSV per group.

    python scripts/convert_registers.py [--dir data/registers] [--amfi FILE] [--rbi-assets FILE] [--rbi-scb FILE]
        [--mutual-funds FILE ...] [--miis FILE] [--brokers FILE] [--nse FILE ...] [--nesda FILE]
        [--manual-matches FILE] [--manual-exclusions FILE]

File names are relative to --dir. Each file's format is read from its first bytes. Writes, in --dir: one CSV per
source, regulated_finance.csv / government.csv / commercial.csv (each with <group>.sources.json: file names and
SHA-256), registers_todo.csv (rows for the owner) and registers_excluded.csv (rows left out by a protocol rule).
No network access; websites are never filled in (build_targets.py lists them as TODO).
The owner's decisions, each with its reason, are read from two optional git-ignored files in --dir:
manual_matches.csv (source_name, register_name, status, reason; only status "confirmed" counts) and
manual_exclusions.csv (group, name, reason: leaves out a government or commercial row or any TODO row). Both are
recorded with their SHA-256 like the sources.
The logic lives in accessaudit/registers.py; the rules are the sampling plan in docs/STUDY_PROTOCOL.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from accessaudit import registers as R

DEFAULT_DIR = Path(__file__).resolve().parents[1] / "data" / "registers"   # git-ignored


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Official register files -> CSVs for build_targets.py.")
    p.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    p.add_argument("--amfi", default="average-aum.xlsx")
    p.add_argument("--rbi-assets", default="rbi_strbi_table1_assets.xlsx")
    p.add_argument("--rbi-scb", default="rbi_scb_list.pdf")
    p.add_argument("--mutual-funds", nargs="+",
                   default=["sebi_mutual_funds_p1.html", "sebi_mutual_funds_p2.mhtml", "sebi_mutual_funds_p3.mhtml"])
    p.add_argument("--miis", default="sebi_miis.mhtml")
    p.add_argument("--brokers", default="sebi_brokers.csv")
    p.add_argument("--nse", nargs="+", default=["ind_niftyCapitalMarkets_list.csv", "ind_niftyIndiaInternet_list.csv"],
                   help="NSE Indices constituent lists; the last one is the commercial frame (Nifty India Internet)")
    p.add_argument("--nesda", default="nesda_2021_report.pdf")
    p.add_argument("--manual-matches", default="manual_matches.csv")
    p.add_argument("--manual-exclusions", default="manual_exclusions.csv")
    a = p.parse_args(argv)
    d = a.dir
    inputs = {"amfi": a.amfi, "rbi_assets": a.rbi_assets, "rbi_scb": a.rbi_scb, "miis": a.miis, "brokers": a.brokers,
              "nesda": a.nesda}
    used = [*inputs.values(), *a.mutual_funds, *a.nse]
    try:
        amcs, banks = R.amfi_aum(d / a.amfi), R.rbi_assets(d / a.rbi_assets)
        scb, miis = R.rbi_scb_list(d / a.rbi_scb), R.sebi_miis(d / a.miis)
        mfs = R.sebi_cards([d / f for f in a.mutual_funds])
        nse = {f: R.nse_constituents(d / f) for f in a.nse}
        portals = R.nesda_portals(d / a.nesda)
        manual, exclusions = R.manual_matches(d / a.manual_matches), R.manual_exclusions(d / a.manual_exclusions)
    except (R.RegisterFormatError, OSError) as e:
        print(e, file=sys.stderr)
        return 2
    try:
        brokers = R.sebi_brokers(d / a.brokers)
    except (R.RegisterFormatError, OSError) as e:
        print(f"Brokers: {e}", file=sys.stderr)
        brokers, used = None, [u for u in used if u != a.brokers]
    outputs = {"amc_aum.csv": amcs, "sebi_mutual_funds.csv": mfs, "banks_assets.csv": banks, "rbi_scb_list.csv": scb,
               "mii.csv": miis, "nse_constituents.csv": [c for rows in nse.values() for c in rows],
               "nesda_portals.csv": portals}
    if brokers is not None:
        outputs["sebi_brokers.csv"] = brokers
    clash = sorted(set(outputs) & set(used))
    if clash:
        print(f"Refusing to overwrite input file(s) {', '.join(clash)}; rename them first.", file=sys.stderr)
        return 2

    all_constituents = [c for rows in nse.values() for c in rows]
    regulated, todo = R.select_regulated(amcs, mfs, banks, scb, miis, all_constituents, brokers, inputs, manual)
    government, gov_excluded = R.select_government(portals, a.nesda, exclusions.get("government"))
    taken = {R.normalise(r["name"]) for r in regulated + government}
    commercial, com_todo, com_excluded = R.select_commercial(nse[a.nse[-1]], taken, exclusions.get("commercial"))
    groups = {"regulated_finance": regulated, "government": government, "commercial": commercial}

    for name, rows in outputs.items():
        R.write_csv(d / name, rows)
    sources = {"regulated_finance": [a.amfi, *a.mutual_funds, a.rbi_assets, a.rbi_scb, a.miis, *a.nse]
                                    + ([a.brokers] if brokers is not None else []),
               "government": [a.nesda], "commercial": [a.nse[-1]]}
    if manual:
        sources["regulated_finance"].append(a.manual_matches)
    for group in groups:
        if exclusions.get(group):
            sources[group].append(a.manual_exclusions)
    for group, rows in groups.items():
        R.write_csv(d / f"{group}.csv", rows, R.GROUP_COLUMNS)
        (d / f"{group}.sources.json").write_text(json.dumps(
            [{"file": f, "sha256": R.sha256(d / f)} for f in sources[group]], indent=1), encoding="utf-8")
    todo_rows, todo_excluded = R.resolve_todo(todo + com_todo, exclusions)
    excluded = gov_excluded + com_excluded + todo_excluded
    R.write_csv(d / "registers_todo.csv", todo_rows, ("group", "name", "reason", "near_misses"))
    R.write_csv(d / "registers_excluded.csv", excluded, ("group", "name", "reason", "near_misses"))
    for name, rows in outputs.items():
        print(f"{name}: {len(rows)} rows")
    for group, rows in groups.items():
        print(f"{group}.csv: {len(rows)} entities")
    print(f"registers_todo.csv: {len(todo_rows)} rows; registers_excluded.csv: {len(excluded)} rows")
    used_manual = {R.normalise(r["name"]) for r in regulated} & set(manual)
    used_excl = {(e["group"], R.normalise(e["name"])) for e in excluded if R.is_manual_exclusion(e["reason"])}
    wanted = {(g, n) for g, names in exclusions.items() for n in names}
    print(f"manual matches used: {len(used_manual)} of {len(manual)}; "
          f"manual exclusions used: {len(used_excl)} of {len(wanted)}")
    for g, n in sorted(wanted - used_excl):
        print(f"{a.manual_exclusions}: not used, no {g} row or TODO row is named {n!r}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
