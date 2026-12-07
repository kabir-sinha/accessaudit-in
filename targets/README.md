Real target lists do **not** go here: they are written to `data/targets/` (git-ignored, never committed), built from
official registers saved in `data/registers/`, with `source` and `downloaded_on` per entry. This folder holds only
this README; a test fails if a tracked file here names a domain that is not `.test` or `.example`.
See docs/STUDY_PROTOCOL.md and docs/ETHICS.md before running any audit.

## Building a list (B4)
The owner downloads the official registers into `data/registers/`. `python scripts/convert_registers.py`
turns them into one register CSV per group (`data/registers/<group>.csv`, with `<group>.sources.json` holding
each source file's SHA-256) plus `registers_todo.csv` and `registers_excluded.csv`; a binary `.xls` must first be
saved as CSV (UTF-8). Decisions on TODO rows go in two optional files in the same folder, each row with its reason:
`manual_matches.csv` (`source_name,register_name,status,reason`; only `confirmed` rows are used) and
`manual_exclusions.csv` (`group,name,reason`). Then, per group:

```bash
python scripts/build_targets.py REGISTER.csv --group regulated_finance --source "Register name, as published" \
  --source-url https://register.example/list --downloaded-on YYYY-MM-DD \
  --top 25 --size-col "Total assets"        # or: --sample 25 --seed 7 (no size measure); default: all rows
```

This writes `data/targets/regulated_finance.yaml` and `data/targets/regulated_finance.todo.csv` (`--out` chooses
another path). The script makes no network
access and never invents a URL.

## Before any audit, check by hand
1. **`url_check: scheme assumed`**: the register gave a bare domain (e.g. `www.bank.example`) and the script added
   `https://`. Check the address, then set `url_confirmed: true`. `accessaudit batch` and `scripts/baseline_axe.py`
   refuse to run while any such entry is unconfirmed.
2. **`pages_todo`**: fill in the signup, login, contact and document pages from the site itself (the script does not
   guess them) and move them into `pages` with their role. `accessaudit find-pages` (owner only) can suggest
   them: it reads `data/targets/websites_todo.csv` (rows with `confirmed = yes`), loads each home page once and writes
   up to 3 suggestions per role to `data/targets/pages_suggested.csv`, with each home page's final address, https
   (yes/no) and title; check each one on the site before using it.
3. **`todo` / `.todo.csv`**: rows that did not become a target (no website, unusable address, same website as another
   entity, no size value for `--top`), each with the reason. Find the official address or leave the row out, and
   record the decision.
4. **Journeys**: check that the English and Hindi synonyms fit the site.

The script refuses to overwrite an existing file (it may hold these hand-made changes) unless `--force` is given.
