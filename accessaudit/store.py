"""SQLite evidence store + anonymised dataset export.

Every row keeps run_id and site_id so any number can be traced back.
The public dataset export replaces site names/URLs with keyed pseudonyms
(HMAC-SHA256) so results can be shared without naming companies before
responsible disclosure. Set ACCESSAUDIT_PSEUDONYM_KEY (never commit it).
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import hmac
import json
import os
import sqlite3
from pathlib import Path
from urllib.parse import urlparse

from . import __version__
from .axe_runner import AXE_VERSION
from .models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, started_at TEXT, tool_version TEXT, axe_version TEXT, notes TEXT, browser TEXT,
                                 tool TEXT DEFAULT 'accessaudit', env_json TEXT DEFAULT '{}');
CREATE TABLE IF NOT EXISTS sites (run_id TEXT, site_id TEXT, name TEXT, sector TEXT, started_at TEXT, summary_json TEXT,
                                  finished_at TEXT DEFAULT '', subgroup TEXT DEFAULT '', replaces TEXT DEFAULT '',
                                  retried INTEGER DEFAULT 0, PRIMARY KEY (run_id, site_id));
CREATE TABLE IF NOT EXISTS pages (run_id TEXT, site_id TEXT, url TEXT, final_url TEXT, status TEXT, error TEXT,
                                  title TEXT, lang TEXT, score REAL, n_rules_passed INTEGER, n_rules_failed INTEGER,
                                  role TEXT DEFAULT '', notes TEXT DEFAULT '[]', snapshot TEXT DEFAULT '',
                                  blocked_requests INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS findings (run_id TEXT, site_id TEXT, page_url TEXT, rule_id TEXT, source TEXT, outcome TEXT,
                                     impact TEXT, wcag TEXT, selector TEXT, snippet TEXT, message TEXT, fix_json TEXT);
CREATE TABLE IF NOT EXISTS journeys (run_id TEXT, site_id TEXT, goal TEXT, url TEXT, status TEXT, reason TEXT,
                                     tabs_used INTEGER, steps_json TEXT);
CREATE TABLE IF NOT EXISTS documents (run_id TEXT, site_id TEXT, page_url TEXT, url TEXT, ok INTEGER, error TEXT,
                                      pages INTEGER, tagged INTEGER, marked INTEGER, has_text INTEGER,
                                      text_errors INTEGER, lang_set INTEGER, title_set INTEGER);
CREATE INDEX IF NOT EXISTS ix_find ON findings(run_id, site_id, rule_id);
CREATE TABLE IF NOT EXISTS ledger (run_id TEXT, site_id TEXT, item INTEGER, kind TEXT, url TEXT, status TEXT,
                                   finished_at TEXT);
"""


TOOLS = ("accessaudit", "axe-plain")   # which tool produced a run (B5: AccessAudit-IN vs plain axe-core)


def _has_column(con: sqlite3.Connection, table: str, column: str) -> bool:
    return any(r[1] == column for r in con.execute(f"PRAGMA table_info({table})"))


def _has_table(con: sqlite3.Connection, table: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone() is not None


# One row per PDF checked from an audited page (B6 step 4b, for the protocol's PDF tagging rate). The PDF URL stays
# in this database only: the export and the analysis show page roles or keyed pseudonyms, never the URL. Language
# and title are stored only as set / not set (a title can name the organisation); the link text is not stored.
DOCUMENT_COLUMNS = ["url", "ok", "error", "pages", "tagged", "marked", "has_text", "text_errors", "lang_set",
                    "title_set"]


def document_row(d: dict) -> dict:
    """PageResult.documents entry (docs_check facts + url) -> documents row values."""
    return {"url": d.get("url", ""), "ok": int(bool(d.get("ok"))), "error": d.get("error", "") or "",
            "pages": int(d.get("pages") or 0), "tagged": int(bool(d.get("tagged"))),
            "marked": int(bool(d.get("marked"))), "has_text": int(bool(d.get("has_text"))),
            "text_errors": int(d.get("text_errors") or 0), "lang_set": int(bool(d.get("lang") or d.get("lang_set"))),
            "title_set": int(bool(d.get("title") or d.get("title_set")))}


def _has_tool_column(con: sqlite3.Connection) -> bool:
    return _has_column(con, "runs", "tool")


# Columns added for wave 1 (run safety, attrition): (table, column, type with default).
NEW_COLUMNS = (("pages", "blocked_requests", "INTEGER DEFAULT 0"), ("sites", "finished_at", "TEXT DEFAULT ''"),
               ("sites", "subgroup", "TEXT DEFAULT ''"), ("sites", "replaces", "TEXT DEFAULT ''"),
               ("sites", "retried", "INTEGER DEFAULT 0"))


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    if not _has_tool_column(con):   # database written before B5: add the column, old runs were ours
        con.execute("ALTER TABLE runs ADD COLUMN tool TEXT DEFAULT 'accessaudit'")
        con.commit()
    if not _has_column(con, "pages", "role"):   # database written before page roles existed
        con.execute("ALTER TABLE pages ADD COLUMN role TEXT DEFAULT ''")
        con.commit()
    if not _has_column(con, "runs", "env_json"):  # database written before run environments were recorded (E1)
        con.execute("ALTER TABLE runs ADD COLUMN env_json TEXT DEFAULT '{}'")
        con.commit()
    if not _has_column(con, "pages", "snapshot"):  # database written before HTML snapshots (E3)
        con.execute("ALTER TABLE pages ADD COLUMN snapshot TEXT DEFAULT ''")
        con.commit()
    if not _has_column(con, "pages", "notes"):  # database written before coverage notes existed
        con.execute("ALTER TABLE pages ADD COLUMN notes TEXT DEFAULT '[]'")
        con.commit()
    for table, column, kind in NEW_COLUMNS:     # databases written before wave-1 readiness
        if not _has_column(con, table, column):
            con.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            con.commit()
    return con


RUN_TABLES = ("runs", "sites", "pages", "findings", "journeys", "documents", "ledger")
COMBINED_FROM = ("CREATE TABLE IF NOT EXISTS combined_from (run_id TEXT PRIMARY KEY, source_file TEXT, "
                 "source_sha256 TEXT)")


class CombineError(ValueError):
    """The runs cannot be combined as asked."""


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def combine_runs(out: Path, picks: list[tuple[Path, str]]) -> dict[str, dict[str, int]]:
    """Copy the named runs ((source database, run id), ...) into a NEW database, for an analysis that needs runs kept
    in different databases (wave 1, the re-run, wave 2). Sources are opened read-only and their SHA-256 must be the
    same after the copy; every row of each run is copied in its stored order, with all of its columns (refused if the
    new schema lacks one); table combined_from records the source file and its SHA-256 for each run. Returns
    {run_id: {table: rows copied}}, checked against the new database."""
    out = Path(out)
    if not picks:
        raise CombineError("No runs given.")
    sources = {Path(p).resolve() for p, _ in picks}
    if out.resolve() in sources:
        raise CombineError("The new database cannot be one of the sources.")
    if out.exists():
        raise CombineError(f"{out} exists: combine only writes a new database.")
    ids = [run for _, run in picks]
    if len(set(ids)) != len(ids):
        raise CombineError("A run id is given twice; each run can be copied once.")
    for s in sources:
        if not s.is_file():
            raise CombineError(f"No database at {s}.")
    before = {s: file_sha256(s) for s in sources}
    for path, run in picks:                                  # every run must exist before anything is written
        src = connect_readonly(Path(path))
        try:
            if not src.execute("SELECT 1 FROM runs WHERE run_id = ?", (run,)).fetchone():
                raise CombineError(f"Run {run} is not in {path}.")
        finally:
            src.close()
    con = connect(out)
    con.execute(COMBINED_FROM)
    counts: dict[str, dict[str, int]] = {}
    try:
        for path, run in picks:
            src = connect_readonly(Path(path))
            try:
                counts[run] = {}
                for table in RUN_TABLES:
                    cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
                    if not cols:                             # an older database without this table (the ledger)
                        counts[run][table] = 0
                        continue
                    have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
                    if set(cols) - have:
                        raise CombineError(f"{path}: {table} has columns this version does not know: "
                                           f"{', '.join(sorted(set(cols) - have))}.")
                    rows = src.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE run_id = ? ORDER BY rowid",
                                       (run,)).fetchall()
                    con.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                    [tuple(r) for r in rows])
                    counts[run][table] = len(rows)
            finally:
                src.close()
            con.execute("INSERT INTO combined_from VALUES (?, ?, ?)", (run, str(path), before[Path(path).resolve()]))
        con.commit()
        for run, tables in counts.items():                   # what was written is what was read
            for table, n in tables.items():
                if con.execute(f"SELECT COUNT(*) FROM {table} WHERE run_id = ?", (run,)).fetchone()[0] != n:
                    raise CombineError(f"{table} of run {run}: the copy does not match the source.")
    finally:
        con.close()
    changed = [str(s) for s in sources if file_sha256(s) != before[s]]
    if changed:
        raise CombineError(f"A source database changed during the copy: {', '.join(changed)}.")
    return counts


def connect_readonly(path: Path) -> sqlite3.Connection:
    """Open an existing database read-only (SQLite URI mode=ro): viewers such as the
    dashboard can never change audit evidence. Raises if the file does not exist."""
    if not Path(path).is_file():
        raise FileNotFoundError(path)
    con = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def list_runs(con: sqlite3.Connection) -> list[dict]:
    """Runs newest first, with counts for an overview table."""
    rows = con.execute(
        "SELECT r.run_id, r.started_at, r.tool_version, r.axe_version, r.notes, r.browser,"
        + (" COALESCE(r.tool, 'accessaudit') AS tool," if _has_tool_column(con) else " 'accessaudit' AS tool,") +
        " (SELECT COUNT(*) FROM sites s WHERE s.run_id = r.run_id) AS n_sites,"
        " (SELECT COUNT(*) FROM pages p WHERE p.run_id = r.run_id AND p.status = 'ok') AS n_pages,"
        " (SELECT COUNT(*) FROM findings f WHERE f.run_id = r.run_id AND f.outcome = 'violation') AS n_violations"
        " FROM runs r ORDER BY r.started_at DESC, r.rowid DESC").fetchall()
    return [dict(r) for r in rows]


def run_tool(con: sqlite3.Connection, run_id: str) -> str:
    """Which tool produced a run ('accessaudit' for databases written before the column existed)."""
    if not _has_tool_column(con):
        return "accessaudit"
    row = con.execute("SELECT tool FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    return (row[0] if row and row[0] else "accessaudit")


def load_site(con: sqlite3.Connection, run_id: str, site_id: str) -> SiteResult | None:
    """Rebuild a SiteResult from the rows written by save_site (its inverse).

    The summary is the one stored at audit time, never recomputed, so every number shown later is the
    number the audit produced. Not stored, so not restored: rule pass/fail lists (only counts), axe
    help URLs, PDF link texts, languages and titles (only whether they are set). Findings and documents are
    matched to pages by final URL, findings to journeys by start URL.
    """
    extra = ", ".join(c if _has_column(con, "sites", c) else f"{d} AS {c}"
                      for c, d in (("finished_at", "''"), ("subgroup", "''"), ("replaces", "''"), ("retried", "0")))
    row = con.execute(f"SELECT site_id, name, sector, started_at, summary_json, {extra} FROM sites "
                      "WHERE run_id=? AND site_id=?", (run_id, site_id)).fetchone()
    if row is None:
        return None
    site = SiteResult(site_id=row[0], name=row[1], sector=row[2], started_at=row[3], summary=json.loads(row[4] or "{}"),
                      finished_at=row[5] or "", subgroup=row[6] or "", replaces=row[7] or "", retried=bool(row[8]))

    def finding(r) -> Finding:
        return Finding(rule_id=r[0], source=r[1], outcome=r[2], impact=r[3], url=r[4],
                       selector=r[5] or "", snippet=r[6] or "", message=r[7] or "",
                       wcag=[w for w in (r[8] or "").split(",") if w], fix=json.loads(r[9]) if r[9] else None)

    cols = "rule_id, source, outcome, impact, page_url, selector, snippet, message, wcag, fix_json"
    page_f: dict[str, list[Finding]] = {}
    journey_f: dict[str, list[Finding]] = {}
    for r in con.execute(f"SELECT {cols} FROM findings WHERE run_id=? AND site_id=? ORDER BY rowid", (run_id, site_id)):
        (journey_f if r[1] == "journey" else page_f).setdefault(r[4], []).append(finding(r))

    docs: dict[str, list[dict]] = {}
    if _has_table(con, "documents"):   # databases written before B6 step 4b have no documents table
        for r in con.execute(f"SELECT page_url, {', '.join(DOCUMENT_COLUMNS)} FROM documents "
                             "WHERE run_id=? AND site_id=? ORDER BY rowid", (run_id, site_id)):
            d = dict(zip(DOCUMENT_COLUMNS, r[1:]))
            for k in ("ok", "tagged", "marked", "has_text", "lang_set", "title_set"):
                d[k] = bool(d[k])
            docs.setdefault(r[0], []).append(d)

    role_col = "role" if _has_column(con, "pages", "role") else "''"
    notes_col = "notes" if _has_column(con, "pages", "notes") else "'[]'"   # read-only views of old databases
    snap_col = "snapshot" if _has_column(con, "pages", "snapshot") else "''"
    blocked_col = "blocked_requests" if _has_column(con, "pages", "blocked_requests") else "0"
    for r in con.execute(f"SELECT url, final_url, status, error, title, lang, score, {role_col}, {notes_col}, {snap_col}, "
                         f"{blocked_col} "
                         "FROM pages "
                         "WHERE run_id=? AND site_id=? ORDER BY rowid", (run_id, site_id)):
        site.pages.append(PageResult(url=r[0], final_url=r[1] or "", status=r[2], error=r[3] or "", title=r[4] or "",
                                     lang=r[5] or "", score=r[6], role=r[7] or "", notes=json.loads(r[8] or "[]"),
                                     snapshot=r[9] or "", blocked_requests=r[10] or 0,
                                     findings=page_f.pop(r[1], []) if r[1] else [],
                                     documents=docs.pop(r[1], []) if r[1] else []))
    for r in con.execute("SELECT goal, url, status, reason, tabs_used, steps_json FROM journeys "
                         "WHERE run_id=? AND site_id=? ORDER BY rowid", (run_id, site_id)):
        steps = [JourneyStep(**st) for st in json.loads(r[5] or "[]")]
        site.journeys.append(JourneyResult(goal=r[0], url=r[1], status=r[2], reason=r[3] or "", tabs_used=r[4] or 0,
                                           steps=steps, findings=journey_f.pop(r[1], [])))
    return site


def new_run(con: sqlite3.Connection, notes: str = "", browser: str = "", tool: str = "accessaudit",
            env: dict | None = None, suffix: str = "") -> str:
    """Register a run and return its id. Ids are unique even for two runs in the same second (e.g. the AccessAudit-IN run and the
    plain-axe baseline): baseline ids carry the tool name, and any clash gets -2, -3, ... (never overwritten).
    suffix is added to the id (the second run of a pair: "-rules1.1")."""
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; expected one of {TOOLS}")
    now = dt.datetime.now(dt.timezone.utc)
    base = now.strftime("run-%Y%m%dT%H%M%SZ") + ("" if tool == "accessaudit" else f"-{tool}") + suffix
    run_id, n = base, 1
    while con.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone():
        n += 1
        run_id = f"{base}-{n}"
    con.execute("INSERT INTO runs (run_id, started_at, tool_version, axe_version, notes, browser, tool, env_json)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (run_id, now.isoformat(timespec="seconds"), __version__, AXE_VERSION, notes, browser, tool,
                 json.dumps(env or {}, sort_keys=True)))
    con.commit()
    return run_id


def new_paired_runs(con: sqlite3.Connection, envs: dict[str, dict], notes: str = "", browser: str = "") -> dict[str, str]:
    """Two AccessAudit-IN runs made from one crawl with different rules versions (R1): {version: run id}, in the order of
    envs (the first is the primary). Each run's env records the other as paired_with; the second id is the first
    plus "-rules<version>", so the pair sorts together."""
    (v1, env1), (v2, env2) = envs.items()
    first = new_run(con, notes=notes, browser=browser, env=env1)
    second = new_run(con, notes=notes, browser=browser, env=env2 | {"paired_with": first}, suffix=f"-rules{v2}")
    con.execute("UPDATE runs SET env_json = ? WHERE run_id = ?",
                (json.dumps(env1 | {"paired_with": second}, sort_keys=True), first))
    con.commit()
    return {v1: first, v2: second}


def run_pair(con: sqlite3.Connection, run_id: str) -> str | None:
    """The other run of a paired run (new_paired_runs), or None."""
    return (run_env(con, run_id) or {}).get("paired_with") or None


def run_env(con: sqlite3.Connection, run_id: str) -> dict | None:
    """The software environment a run recorded (E1), or None for runs written before it was recorded."""
    if not _has_column(con, "runs", "env_json"):
        return None
    row = con.execute("SELECT env_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    env = json.loads(row[0] or "{}") if row else {}
    return env or None


def save_site(con: sqlite3.Connection, run_id: str, s: SiteResult, commit: bool = True) -> None:
    """Write one site's rows. commit=False leaves the transaction open, so a paired run can save a site to both runs
    in one transaction (a run that stops between the two leaves neither)."""
    con.execute("INSERT OR REPLACE INTO sites (run_id, site_id, name, sector, started_at, summary_json, finished_at,"
                " subgroup, replaces, retried) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (run_id, s.site_id, s.name, s.sector, s.started_at, json.dumps(s.summary), s.finished_at, s.subgroup,
                 s.replaces, int(s.retried)))
    for p in s.pages:
        con.execute("INSERT INTO pages (run_id, site_id, url, final_url, status, error, title, lang, score,"
                    " n_rules_passed, n_rules_failed, role, notes, snapshot, blocked_requests)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, s.site_id, p.url, p.final_url, p.status, p.error, p.title, p.lang, p.score,
                     len(p.rules_passed), len(p.rules_failed), p.role, json.dumps(p.notes, ensure_ascii=False),
                     p.snapshot, p.blocked_requests))
        for f in p.findings:
            con.execute("INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, s.site_id, p.final_url, f.rule_id, f.source, f.outcome, f.impact, ",".join(f.wcag),
                         f.selector, f.snippet, f.message, json.dumps(f.fix) if f.fix else None))
        for d in p.documents:
            row = document_row(d)
            con.execute(f"INSERT INTO documents (run_id, site_id, page_url, {', '.join(DOCUMENT_COLUMNS)}) "
                        f"VALUES ({', '.join('?' * (3 + len(DOCUMENT_COLUMNS)))})",
                        (run_id, s.site_id, p.final_url, *(row[c] for c in DOCUMENT_COLUMNS)))
    for j in s.journeys:
        con.execute("INSERT INTO journeys VALUES (?,?,?,?,?,?,?,?)",
                    (run_id, s.site_id, j.goal, j.url, j.status, j.reason, j.tabs_used,
                     json.dumps([st.__dict__ for st in j.steps])))
        for f in j.findings:
            con.execute("INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, s.site_id, j.url, f.rule_id, f.source, f.outcome, f.impact, ",".join(f.wcag),
                         f.selector, f.snippet, f.message, None))
    if commit:
        con.commit()


# ---------------------------------------------------------------- run ledger (resumable runs)
def ledger_add(con: sqlite3.Connection, run_id: str, site_id: str, item: int, kind: str, url: str, status: str) -> None:
    """One row per page or journey as soon as it is done, with its UTC time: shows how far a run got."""
    con.execute("INSERT INTO ledger VALUES (?,?,?,?,?,?,?)",
                (run_id, site_id, item, kind, url, status,
                 dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))
    con.commit()


def done_sites(con: sqlite3.Connection, run_id: str) -> set[str]:
    """Sites of a run that are saved in full (a site is saved in one transaction when it is finished)."""
    return {r[0] for r in con.execute("SELECT site_id FROM sites WHERE run_id = ?", (run_id,))}


def requests_used(con: sqlite3.Connection, run_id: str) -> int:
    """Requests made by a run's saved sites (their 'site:requests' ledger rows): a resumed run counts on from here."""
    return sum(int(r[0]) for r in con.execute("SELECT status FROM ledger WHERE run_id = ? AND kind = 'site:requests'",
                                              (run_id,)) if str(r[0]).isdigit())


def mark_unfinished(con: sqlite3.Connection, run_id: str) -> int:
    """Ledger rows of sites that were started but not saved (the run stopped mid-site) are kept and marked
    'abandoned': a resumed run audits that site again from its first page. Returns how many rows were marked."""
    n = con.execute("UPDATE ledger SET kind = kind || ':abandoned' WHERE run_id = ? AND kind NOT LIKE '%:abandoned' "
                    "AND site_id NOT IN (SELECT site_id FROM sites WHERE run_id = ?)", (run_id, run_id)).rowcount
    con.commit()
    return n


ABORTED = "ABORTED"     # a run whose notes start with this was stopped by hand and is never chosen by default


def runs_of(con: sqlite3.Connection, tool: str = "accessaudit") -> list[str]:
    """Every run of a tool, oldest first, skipping runs marked aborted in their notes."""
    not_aborted = "COALESCE(notes, '') NOT LIKE ?"
    if not _has_tool_column(con):        # a database from before B5 holds only AccessAudit-IN runs
        if tool != "accessaudit":
            return []
        return [r[0] for r in con.execute(f"SELECT run_id FROM runs WHERE {not_aborted} ORDER BY started_at, rowid",
                                          (ABORTED + "%",))]
    return [r[0] for r in con.execute(f"SELECT run_id FROM runs WHERE {not_aborted} AND COALESCE(tool, 'accessaudit') "
                                      "= ? ORDER BY started_at, rowid", (ABORTED + "%", tool))]


def latest_run(con: sqlite3.Connection, tool: str | None = "accessaudit") -> str | None:
    """The newest run of a tool (any tool when tool is None), skipping runs marked aborted in their notes. Databases
    written before the tool column existed hold only AccessAudit-IN runs."""
    has_tool = _has_tool_column(con)
    if tool is not None and not has_tool and tool != "accessaudit":
        return None
    where = ["COALESCE(notes, '') NOT LIKE ?"]
    args: list = [ABORTED + "%"]
    if tool is not None and has_tool:
        where.append("COALESCE(tool, 'accessaudit') = ?")
        args.append(tool)
    row = con.execute(f"SELECT run_id FROM runs WHERE {' AND '.join(where)} ORDER BY started_at DESC, rowid DESC "
                      "LIMIT 1", args).fetchone()
    return row[0] if row else None


def csv_safe(v):
    """Text scraped from websites must never run as a spreadsheet formula (CSV injection)."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


# --------------------------------------------------------------- anonymisation
def pseudonym(site_id: str, key: str | None = None) -> str:
    key = key if key is not None else os.environ.get("ACCESSAUDIT_PSEUDONYM_KEY", "")
    if not key:
        raise RuntimeError("Set ACCESSAUDIT_PSEUDONYM_KEY before exporting an anonymised dataset.")
    return "S-" + hmac.new(key.encode(), site_id.encode(), hashlib.sha256).hexdigest()[:10]


def page_pseudonym(site_id: str, url: str, key: str | None = None) -> str:
    """Keyed label for a page that has no template role: HMAC of site + path with the same key as site pseudonyms.
    Deterministic, so the same page gets the same label in every wave; the path itself is never exported."""
    key = key if key is not None else os.environ.get("ACCESSAUDIT_PSEUDONYM_KEY", "")
    if not key:
        raise RuntimeError("Set ACCESSAUDIT_PSEUDONYM_KEY before exporting an anonymised dataset.")
    u = urlparse(url)
    path = (u.path or "/") + (f"?{u.query}" if u.query else "")
    return "P-" + hmac.new(key.encode(), f"{site_id}\n{path}".encode(), hashlib.sha256).hexdigest()[:10]


def page_labels(con: sqlite3.Connection, run_id: str, key: str | None = None) -> dict[tuple[str, str], str]:
    """(site_id, url) -> anonymous page label for every audited page (requested and final URL both map to it).
    Label = the page's template role (home, signup, ...; a repeated role gets -2, -3) or, without a role, its
    keyed pseudonym."""
    role_col = "role" if _has_column(con, "pages", "role") else "''"
    labels: dict[tuple[str, str], str] = {}
    used: dict[str, dict[str, int]] = {}
    for site, url, final, role in con.execute(
            f"SELECT site_id, url, final_url, {role_col} FROM pages WHERE run_id = ? ORDER BY rowid", (run_id,)):
        if role:
            n = used.setdefault(site, {}).get(role, 0) + 1
            used[site][role] = n
            label = role if n == 1 else f"{role}-{n}"
        else:
            label = page_pseudonym(site, url, key)
        labels[(site, url)] = label
        if final:
            labels.setdefault((site, final), label)
    return labels


# Exact columns of the anonymised dataset (a test pins them: adding a column is a privacy decision).
EXPORT_COLUMNS = {
    "sites.csv": ["site", "sector", "site_score", "pct_pages_with_critical", "journeys_completed", "journeys_attempted", "tool"],
    "pages.csv": ["site", "page", "status", "score", "n_rules_failed"],
    "findings.csv": ["site", "page", "rule_id", "source", "outcome", "impact", "wcag", "selector_hash"],
}


def selector_hash(site_id: str, selector: str, key: str | None = None) -> str:
    """Keyed hash of a finding's CSS selector: findings on the same element can be matched across waves, while the
    selector itself (which can name the organisation's markup) is never released. '' when there is no selector."""
    if not selector:
        return ""
    key = key if key is not None else os.environ.get("ACCESSAUDIT_PSEUDONYM_KEY", "")
    if not key:
        raise RuntimeError("Set ACCESSAUDIT_PSEUDONYM_KEY before exporting an anonymised dataset.")
    return "H-" + hmac.new(key.encode(), f"{site_id}\n{selector}".encode(), hashlib.sha256).hexdigest()[:12]


def export_dataset(con: sqlite3.Connection, run_id: str, out_dir: Path, anonymise: bool = True,
                   key: str | None = None) -> list[Path]:
    """Write sites.csv, pages.csv, findings.csv for one run. When anonymising, the dataset contains only derived fields:
    no host, no URL path, no HTML snippet, no DOM, no screenshot, no selector and no message: sites become keyed
    pseudonyms (entity codes), pages their template role (or a keyed pseudonym), selectors a keyed hash, because any of
    those can reveal the organisation. The CLI releases it only through the geo/PII scan (release_scan)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pid = {}
    for (sid,) in con.execute("SELECT site_id FROM sites WHERE run_id=?", (run_id,)):
        pid[sid] = pseudonym(sid, key) if anonymise else sid
    written = []

    def w(name, header, rows):
        p = out_dir / name
        with p.open("w", newline="", encoding="utf-8") as fh:
            cw = csv.writer(fh)
            cw.writerow(header)
            cw.writerows([tuple(csv_safe(v) for v in r) for r in rows])
        written.append(p)

    tool = run_tool(con, run_id)
    w("sites.csv", EXPORT_COLUMNS["sites.csv"],
      [(pid[sid], sec, json.loads(sj).get("site_score"), json.loads(sj).get("pct_pages_with_critical"),
        json.loads(sj).get("journeys_completed"), json.loads(sj).get("journeys_attempted"), tool)
       for sid, sec, sj in con.execute("SELECT site_id, sector, summary_json FROM sites WHERE run_id=?", (run_id,))])
    labels = page_labels(con, run_id, key) if anonymise else {}

    def page(sid: str, url: str) -> str:
        """Anonymised: '<site pseudonym>/<role or page pseudonym>' - never a host or a path. Named: the URL."""
        if not anonymise:
            return url
        return f"{pid[sid]}/{labels.get((sid, url)) or page_pseudonym(sid, url, key)}"

    w("pages.csv", EXPORT_COLUMNS["pages.csv"],
      [(pid[sid], page(sid, u), st, sc, nf)
       for sid, u, st, sc, nf in con.execute(
           "SELECT site_id, url, status, score, n_rules_failed FROM pages WHERE run_id=?", (run_id,))])
    w("findings.csv", EXPORT_COLUMNS["findings.csv"] + ([] if anonymise else ["selector", "message"]),
      [((pid[r[0]], page(r[0], r[1])) + tuple(r[2:7]) + (selector_hash(r[0], r[7] or "", key) if anonymise else "",)
        + (() if anonymise else tuple(r[7:])))
       for r in con.execute("SELECT site_id, page_url, rule_id, source, outcome, impact, wcag, selector, message "
                            "FROM findings WHERE run_id=?", (run_id,))])
    return written
