"""Target lists from official registers (B4). Used by scripts/build_targets.py.

The study's sampling frame comes from official registers (SEBI / RBI / AMFI lists, saved as CSV by the project
lead). This module turns such a CSV into a targets file for `accessaudit batch`, recording where every entry came
from. It never invents a URL: a row without a usable website goes to a TODO list with the reason.

A bare domain such as `www.bank.example` becomes `https://www.bank.example/` (option A), marked
`url_check: scheme assumed` and `url_confirmed: false`; `batch` and the baseline script refuse to run until the
owner has checked the address and set `url_confirmed: true` (see `unconfirmed`).

No network access: this module only reads a file and builds data (a test enforces it).
"""
from __future__ import annotations

import csv
import datetime as dt
import random
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlparse

import yaml

from . import __version__, config
from .crawler import TargetURLError, check_target_url, is_local_or_test

NAME_COLUMNS = ("name", "entity name", "name of the entity", "company name", "bank name")
WEBSITE_COLUMNS = ("website", "url", "web site", "website url", "web address")
SCHEME_ASSUMED = "scheme assumed"
_BARE_DOMAIN = re.compile(r"^[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(:\d+)?(/\S*)?$")   # host.tld[:port][/path], no scheme


class RegisterError(ValueError):
    """The register file cannot be used as given (e.g. a column is missing)."""


class UnconfirmedTargetError(ValueError):
    """A targets file still has entries whose https:// was assumed and not yet confirmed by hand."""


def _find_column(headers: list[str], wanted: str | None, candidates: tuple[str, ...], what: str) -> str:
    by_lower = {h.strip().lower(): h for h in headers}
    if wanted:
        if wanted.strip().lower() in by_lower:
            return by_lower[wanted.strip().lower()]
        raise RegisterError(f"Column {wanted!r} not found. Columns in the file: {', '.join(headers)}")
    for c in candidates:
        if c in by_lower:
            return by_lower[c]
    raise RegisterError(f"No {what} column found (looked for: {', '.join(candidates)}). "
                        f"Columns in the file: {', '.join(headers)}. Name it with --{what}-col.")


def read_register(path: Path, name_col: str | None = None, website_col: str | None = None) -> dict:
    """Read a register CSV. Returns {"rows": [{"row", "name", "website", "fields"}], "name_col", "website_col"}.
    `row` is the data row number (1 = first row after the header), so every entry can be found in the source."""
    with open(path, encoding="utf-8-sig", newline="") as fh:   # utf-8-sig: spreadsheet exports often start with a BOM
        reader = csv.DictReader(fh)
        headers = reader.fieldnames or []
        if not headers:
            raise RegisterError(f"{path} is empty or has no header row.")
        nc = _find_column(headers, name_col, NAME_COLUMNS, "name")
        wc = _find_column(headers, website_col, WEBSITE_COLUMNS, "website")
        rows = [{"row": i, "name": (r.get(nc) or "").strip(), "website": (r.get(wc) or "").strip(), "fields": r}
                for i, r in enumerate(reader, start=1)]
    return {"rows": rows, "name_col": nc, "website_col": wc}


def normalise_website(value: str) -> tuple[str, bool]:
    """Register value -> (URL, scheme_assumed). Raises TargetURLError with the reason if it is not usable.
    A full http(s) address is kept (only a missing "/" path is added); a bare domain gets https:// (option A)."""
    v = (value or "").strip()
    if not v:
        raise TargetURLError("no website in the register")
    if "://" in v:
        url, assumed = v, False
    elif _BARE_DOMAIN.match(v) and "@" not in v:
        url, assumed = "https://" + v, True
    else:
        raise TargetURLError(f"not a usable web address: {v!r}")
    check_target_url(url)                                   # http(s) with a host, no credentials
    p = urlparse(url)
    if not p.path:
        url += "/"
    return url, assumed


def domain(url: str) -> str:
    """Host without a leading "www.", for spotting two entities that list the same site."""
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def slug(name: str, row: int) -> str:
    """Stable ASCII id from the entity name; names with no Latin letters (e.g. only Hindi) become site-<row>."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")[:config.TARGET_ID_MAX_CHARS].strip("-")
    return s or f"site-{row}"


def classify(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Selected register rows -> (entries, todo). Entries keep the given order; todo rows carry a reason.
    The first entity listing a domain keeps it; later rows with the same domain go to todo."""
    entries, todo = [], []
    used: set[str] = set()
    seen: dict[str, dict] = {}
    for r in rows:
        if not r["name"]:
            todo.append({**r, "reason": "no entity name in the register"})
            continue
        try:
            url, assumed = normalise_website(r["website"])
        except TargetURLError as e:
            todo.append({**r, "reason": str(e)})
            continue
        d = domain(url)
        if d in seen:
            first = seen[d]
            todo.append({**r, "reason": f"same website as {first['id']} (register row {first['row']})"})
            continue
        base = slug(r["name"], r["row"])
        tid, n = base, 1
        while tid in used:                      # "Bank", "Bank", "Bank 2" -> bank, bank-2, bank-2-2: always unique
            n += 1
            tid = f"{base}-{n}"
        used.add(tid)
        e = {"id": tid, "name": r["name"], "row": r["row"],
             "url": url, "register_value": r["website"], "scheme_assumed": assumed}
        seen[d] = e
        entries.append(e)
    return entries, todo


# ---------------------------------------------------------------- selection (docs/STUDY_PROTOCOL.md)
def parse_size(value) -> float | None:
    """A public size measure as written in a register: "1,25,000" (Indian grouping) or "48500.5"; else None."""
    v = str(value or "").replace(",", "").replace(" ", "").strip()
    try:
        return float(v)
    except ValueError:
        return None


def select(rows: list[dict], *, top: int | None = None, size_col: str | None = None,
           sample: int | None = None, seed: int | None = None) -> tuple[list[dict], list[dict], str]:
    """Pick register rows exactly as the protocol allows -> (selected, todo, method description).
    Selection runs on the register as it is: a picked row without a usable website stays picked and later goes
    to the TODO list (it is not silently replaced by the next one)."""
    if top is not None and sample is not None:
        raise RegisterError("Use either --top or --sample, not both.")
    if top is not None:
        if top < 1 or not size_col:
            raise RegisterError("--top needs a positive N and --size-col naming the public size measure.")
        headers = list(rows[0]["fields"]) if rows else []
        col = next((h for h in headers if h.strip().lower() == size_col.strip().lower()), None)
        if rows and col is None:
            raise RegisterError(f"Size column {size_col!r} not found. Columns in the file: {', '.join(headers)}")
        sized, todo = [], []
        for r in rows:
            size = parse_size(r["fields"].get(col))
            if size is None:
                todo.append({**r, "reason": f"no number in size column {col!r}, so it cannot be ranked"})
            else:
                sized.append((size, r))
        sized.sort(key=lambda x: (-x[0], x[1]["row"]))          # largest first; ties keep register order
        return [r for _, r in sized[:top]], todo, f"top {top} by {col} (largest first)"
    if sample is not None:
        if sample < 1 or seed is None:
            raise RegisterError("--sample needs a positive N and --seed (so the sample can be reproduced).")
        picked = random.Random(seed).sample(rows, min(sample, len(rows)))
        return sorted(picked, key=lambda r: r["row"]), [], f"random sample of {sample} (seed {seed})"
    return list(rows), [], "all rows of the register"


# ---------------------------------------------------------------- output
def check_date(value: str) -> str:
    """The register's download date must be a real YYYY-MM-DD date (it is recorded for every entry)."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value or ""):
        raise RegisterError(f"Download date {value!r} must be written as YYYY-MM-DD.")
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        raise RegisterError(f"Download date {value!r} is not a real date.")
    return value


def build_spec(entries: list[dict], todo: list[dict], *, group: str, source: str, source_url: str,
               downloaded_on: str, method: str, register_file: str, register_rows: int, register_sha256: str = "",
               source_files: list[dict] | None = None) -> dict:
    """Targets file for `accessaudit batch`: header with provenance, one target per entry, the TODO rows."""
    if group not in config.TARGET_GROUPS:
        raise RegisterError(f"Unknown group {group!r}; expected one of {', '.join(config.TARGET_GROUPS)}.")
    check_target_url(source_url)
    check_date(downloaded_on)
    out = []
    for e in entries:
        t = {"id": e["id"], "name": e["name"], "sector": group, "source": source, "source_url": source_url,
             "downloaded_on": downloaded_on, "register_row": e["row"], "register_value": e["register_value"]}
        if e["scheme_assumed"]:
            t["url_check"] = SCHEME_ASSUMED
            t["url_confirmed"] = False
        t["pages"] = [{"url": e["url"], "role": "home"}]
        t["pages_todo"] = [{"role": r, "url": ""} for r in config.PAGE_ROLES if r != "home"]
        t["journeys"] = [{"url": e["url"], "goal": j["goal"], "match": list(j["match"])} for j in config.TARGET_JOURNEYS]
        out.append(t)
    return {
        "title": f"{group} targets from {source}",
        "notes": "Built by scripts/build_targets.py. Check every entry before use; entries marked "
                 f"'url_check: {SCHEME_ASSUMED}' need url_confirmed: true. Fill pages_todo by hand.",
        "register": {"name": source, "url": source_url, "downloaded_on": downloaded_on, "file": register_file,
                     "rows": register_rows, **({"sha256": register_sha256} if register_sha256 else {}),
                     **({"source_files": source_files} if source_files else {})},
        "selection": method,
        "built_with": f"accessaudit {__version__} (scripts/build_targets.py)",
        "targets": out,
        "todo": [{"register_row": t["row"], "name": t["name"], "register_value": t["website"], "reason": t["reason"]}
                 for t in sorted(todo, key=lambda t: t["row"])],
    }


TODO_COLUMNS = ["register_row", "name", "register_value", "reason"]


def todo_path(out: Path) -> Path:
    """targets/regulated_finance.yaml -> targets/regulated_finance.todo.csv"""
    return out.with_name(out.stem + ".todo.csv")


def write_outputs(spec: dict, out: Path, overwrite: bool = False) -> tuple[Path, Path]:
    """Write the YAML and the TODO CSV. Refuses to overwrite (a targets file may hold the owner's
    confirmations and hand-filled pages) unless overwrite=True."""
    from .store import csv_safe
    todo_csv = todo_path(out)
    for p in (out, todo_csv):
        if p.exists() and not overwrite:
            raise RegisterError(f"{p} already exists; it may hold confirmations made by hand. Use --force to replace it.")
    out.parent.mkdir(parents=True, exist_ok=True)
    header = ("# Targets built from an official register by scripts/build_targets.py. Nothing here is audited\n"
              "# until the owner has checked it (docs/ETHICS.md, docs/STUDY_PROTOCOL.md).\n")
    out.write_text(header + yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    with open(todo_csv, "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(TODO_COLUMNS)
        for t in spec["todo"]:
            w.writerow([csv_safe(t[c]) if isinstance(t[c], str) else t[c] for c in TODO_COLUMNS])
    return out, todo_csv


# ---------------------------------------------------------------- safeguard (used by batch and the baseline script)
def unconfirmed(target_list: list[dict]) -> list[str]:
    """Ids of entries marked 'scheme assumed' whose url_confirmed is not exactly true (a quoted "true" or a
    missing field does not count: the owner must set the YAML boolean after checking the address)."""
    return [str(t.get("id", "?")) for t in target_list
            if t.get("url_check") == SCHEME_ASSUMED and t.get("url_confirmed") is not True]


def require_confirmed(target_list: list[dict]) -> None:
    ids = unconfirmed(target_list)
    if ids:
        raise UnconfirmedTargetError(
            f"Refusing to run: {len(ids)} target(s) have a website the register gave without https:// "
            f"(url_check: {SCHEME_ASSUMED}) and are not confirmed yet: {', '.join(ids)}. Check each address by "
            "hand, then set url_confirmed: true in the targets file.")


# ---------------------------------------------------------------- targets from the confirmed pages (find-pages)
WEBSITES_COLUMNS = ("id", "name", "group", "official_website", "confirmed")
PAGES_COLUMNS = ("id", "role", "suggested_url", "confirmed")


def _read_csv(path: Path, needed: tuple[str, ...]) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = set(needed) - set(reader.fieldnames or [])
        if missing:
            raise RegisterError(f"{path.name}: missing column(s) {', '.join(sorted(missing))}")
        return [{k: (v or "").strip() for k, v in r.items() if k} for r in reader]


def _yes(row: dict) -> bool:
    return row.get("confirmed", "").lower() == "yes"


def _web_address(url: str, what: str) -> str:
    """A confirmed address must be https://, except the local demo server and made-up .test sites."""
    check_target_url(url)
    if urlparse(url).scheme.lower() != "https" and not is_local_or_test(url):
        raise RegisterError(f"{what}: {url} is not an https:// address")
    return url


def target_journeys(home: str) -> list[dict]:
    """The protocol's three journeys, starting on the home page, with their English and Hindi phrases."""
    return [{"url": home, "goal": j["goal"], "match": list(j["match"])} for j in config.TARGET_JOURNEYS]


def spec_from_pages(websites: list[dict], pages: list[dict], ids: list[str] | None = None) -> tuple[dict, list[str]]:
    """Targets spec for `accessaudit batch` from websites_todo.csv rows and a pages file whose rows the owner
    marked confirmed = yes. Only websites with confirmed = yes become targets; `ids` (e.g. the pilot) narrows them.
    Each target gets its home page plus at most one confirmed page per role, in the template order. Returns the spec and
    plain-language notes (sites without a confirmed page for some roles). Never adds a page nobody confirmed."""
    sites = {w["id"]: w for w in websites if _yes(w)}
    wanted = ids if ids is not None else [w["id"] for w in websites if w["id"] in sites]
    unknown = [i for i in wanted if i not in sites]
    if unknown:
        raise RegisterError(f"Not a confirmed website: {', '.join(unknown)}")
    chosen: dict[str, dict[str, str]] = {i: {} for i in wanted}
    for p in pages:
        if not _yes(p) or p["id"] not in chosen:
            continue
        role = p["role"]
        if role not in config.PAGE_ROLES or role == "home":
            raise RegisterError(f"{p['id']}: confirmed row with role {role!r}; expected one of "
                                f"{', '.join(r for r in config.PAGE_ROLES if r != 'home')}")
        if role in chosen[p["id"]]:
            raise RegisterError(f"{p['id']}: more than one confirmed {role} page; keep one (the template has one "
                                "page per role)")
        chosen[p["id"]][role] = _web_address(p["suggested_url"], f"{p['id']} {role}")
    targets, notes = [], []
    for i in wanted:
        w = sites[i]
        if w["group"] not in config.TARGET_GROUPS:
            raise RegisterError(f"{i}: unknown group {w['group']!r}")
        home = _web_address(w["official_website"], f"{i} home")
        found = chosen[i]
        missing = [r for r in config.PAGE_ROLES if r != "home" and r not in found]
        if missing:
            notes.append(f"{i}: no confirmed {', '.join(missing)} page")
        targets.append({"id": i, "name": w["name"], "sector": w["group"],
                        **({"subgroup": w["subgroup"]} if w.get("subgroup") else {}),
                        **({"website_source": w["website_source"]} if w.get("website_source") else {}),
                        "pages": [{"url": home, "role": "home"}] +
                                 [{"url": found[r], "role": r} for r in config.PAGE_ROLES if r in found],
                        "journeys": target_journeys(home)})
    spec = {"title": "Targets from the confirmed websites and pages",
            "notes": "Built by scripts/targets_from_pages.py from rows marked confirmed = yes. Journey phrases are "
                     "English and Hindi (P5 approved).",
            "built_with": f"accessaudit {__version__} (scripts/targets_from_pages.py)",
            "targets": targets}
    return spec, notes


def write_targets(spec: dict, out: Path, overwrite: bool = False) -> Path:
    """Write a targets YAML; refuses to overwrite (it may hold changes made by hand) unless overwrite=True."""
    if out.exists() and not overwrite:
        raise RegisterError(f"{out} already exists; it may hold changes made by hand. Use --force to replace it.")
    out.parent.mkdir(parents=True, exist_ok=True)
    header = ("# Targets built by scripts/targets_from_pages.py from the owner's confirmed websites and pages.\n"
              "# Nothing here is audited until the owner runs it (docs/ETHICS.md, docs/STUDY_PROTOCOL.md).\n")
    out.write_text(header + yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")
    return out
