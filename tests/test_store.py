"""SQLite store: read-only access and save -> load round trip."""
import json
import sqlite3

import pytest
from conftest import pre_wave1

from accessaudit import store
from accessaudit.models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult
from accessaudit.scoring import site_summary


def _synthetic_site() -> SiteResult:
    f_page = Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical",
                     url="https://x.test/a", selector="img", snippet='<img src="a.png">', message="m",
                     wcag=["1.1.1"], fix={"kind": "attr", "attr": "alt", "value": "x", "verified": True})
    f_doc = Finding(rule_id="DOC-TAGGED", source="document", outcome="violation", impact="serious",
                    url="https://x.test/a", selector="", snippet="", message="d", wcag=["1.3.1", "4.1.2"])
    f_jrn = Finding(rule_id="JRN-TRAP", source="journey", outcome="violation", impact="critical",
                    url="https://x.test/start", selector="#dob", snippet="", message="trap", wcag=["2.1.2"])
    pages = [
        PageResult(url="https://x.test/a", final_url="https://x.test/a", title="A", status="ok", lang="en",
                   score=71.7, findings=[f_page, f_doc], rules_failed={"image-alt": "critical"}),
        PageResult(url="https://x.test/b", final_url="", title="", status="blocked_by_protection"),
    ]
    journeys = [JourneyResult(goal="Login", url="https://x.test/start", status="blocked", reason="trap", tabs_used=3,
                              steps=[JourneyStep(index=1, role="textbox", name="Date of birth", selector="#dob")],
                              findings=[f_jrn])]
    s = SiteResult(site_id="x", name="X Bank", sector="regulated_finance", started_at="2026-10-05T10:00",
                   pages=pages, journeys=journeys)
    s.summary = site_summary(pages, journeys)
    return s


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "r.db"
    con = store.connect(path)
    run = store.new_run(con, notes="synthetic")
    store.save_site(con, run, _synthetic_site())
    con.close()
    return path, run


def test_round_trip_keeps_pages_findings_journeys_and_summary(db):
    path, run = db
    original = _synthetic_site()
    loaded = store.load_site(store.connect_readonly(path), run, "x")
    # stored numbers, never recomputed (compare in JSON form: JSON turns tuples into lists)
    assert loaded.summary == json.loads(json.dumps(original.summary))
    assert [p.status for p in loaded.pages] == ["ok", "blocked_by_protection"]
    assert [(f.rule_id, f.source, f.wcag) for f in loaded.pages[0].findings] == \
           [("image-alt", "axe", ["1.1.1"]), ("DOC-TAGGED", "document", ["1.3.1", "4.1.2"])]
    assert loaded.pages[0].findings[0].fix["verified"] is True
    assert loaded.pages[1].findings == []
    j = loaded.journeys[0]
    assert (j.goal, j.status, j.tabs_used) == ("Login", "blocked", 3)
    assert j.steps[0].name == "Date of birth" and [f.rule_id for f in j.findings] == ["JRN-TRAP"]


def test_unknown_site_returns_none(db):
    path, run = db
    assert store.load_site(store.connect_readonly(path), run, "nope") is None


def test_readonly_connection_cannot_write(db):
    path, _ = db
    con = store.connect_readonly(path)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM findings")


def test_readonly_refuses_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        store.connect_readonly(tmp_path / "missing.db")


def test_list_runs_counts(db):
    path, run = db
    runs = store.list_runs(store.connect_readonly(path))
    assert len(runs) == 1
    r = runs[0]
    assert (r["run_id"], r["n_sites"], r["n_pages"], r["n_violations"]) == (run, 1, 1, 3)


@pytest.mark.browser
def test_round_trip_on_demo_audit(demo_site, tmp_path):
    """The real demo audit survives save -> load with the same evidence counts."""
    con = store.connect(tmp_path / "d.db")
    run = store.new_run(con)
    store.save_site(con, run, demo_site)
    loaded = store.load_site(store.connect_readonly(tmp_path / "d.db"), run, demo_site.site_id)
    assert loaded.summary == json.loads(json.dumps(demo_site.summary))
    assert sum(len(p.findings) for p in loaded.pages) == sum(len(p.findings) for p in demo_site.pages)
    assert [j.status for j in loaded.journeys] == [j.status for j in demo_site.journeys]
    assert sum(len(j.findings) for j in loaded.journeys) == sum(len(j.findings) for j in demo_site.journeys)


# ---------------------------------------------------------------- B5: which tool produced a run
def test_old_database_without_tool_column_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)   # the full schema as written before B5: runs had no tool column
    # a database from before B5 also predates the recorded run environment (E1)
    old.executescript(store.SCHEMA.replace(",\n                                 tool TEXT DEFAULT 'accessaudit', env_json TEXT DEFAULT '{}'", "")
                      + "INSERT INTO runs VALUES ('run-old', '2026-10-01T00:00:00+00:00', '0.1.0', '4.13.0', '', '');")
    assert not any(r[1] == "tool" for r in old.execute("PRAGMA table_info(runs)"))
    old.commit()
    old.close()
    assert store.list_runs(store.connect_readonly(path))[0]["tool"] == "accessaudit"      # viewers cope read-only
    con = store.connect(path)                                                             # writers add the column
    assert store.run_tool(con, "run-old") == "accessaudit"
    assert store.run_tool(con, store.new_run(con, tool="axe-plain")) == "axe-plain"


def test_runs_in_the_same_second_never_overwrite_each_other(tmp_path):
    con = store.connect(tmp_path / "r.db")
    ids = [store.new_run(con), store.new_run(con), store.new_run(con, tool="axe-plain"), store.new_run(con, tool="axe-plain")]
    assert len(set(ids)) == 4
    assert ids[2].endswith("-axe-plain") or "-axe-plain-" in ids[2]
    assert con.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 4
    with pytest.raises(ValueError):
        store.new_run(con, tool="satya")


def test_export_records_the_tool(tmp_path):
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con, tool="axe-plain")
    store.save_site(con, run, _synthetic_site())
    files = store.export_dataset(con, run, tmp_path / "ds", key="k")
    sites_csv = next(f for f in files if f.name == "sites.csv").read_text(encoding="utf-8").splitlines()
    assert sites_csv[0].endswith(",tool") and sites_csv[1].endswith(",axe-plain")


# ---------------------------------------------------------------- page roles + anonymous page labels
def _roled_site(site_id="x", pages=(("/", "home"), ("/open", "signup"), ("/help", ""), ("/open2", "signup"))):
    ps = [PageResult(url=f"https://{site_id}.test{path}", final_url=f"https://{site_id}.test{path}", title="",
                     status="ok", score=100.0, role=role) for path, role in pages]
    s = SiteResult(site_id=site_id, name=site_id, sector="s", started_at="t", pages=ps)
    s.summary = site_summary(ps, [])
    return s


def test_page_labels_use_roles_then_keyed_pseudonyms(tmp_path):
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con)
    store.save_site(con, run, _roled_site())
    labels = store.page_labels(con, run, key="k")
    assert labels[("x", "https://x.test/")] == "home"
    assert labels[("x", "https://x.test/open")] == "signup"
    assert labels[("x", "https://x.test/open2")] == "signup-2"                  # a repeated role stays distinguishable
    anon = labels[("x", "https://x.test/help")]
    assert anon.startswith("P-") and "help" not in anon
    assert store.load_site(con, run, "x").pages[0].role == "home"              # role survives save -> load


def test_page_pseudonyms_are_stable_across_waves_and_keyed():
    a = store.page_pseudonym("x", "https://x.test/help?tab=1", key="k")
    assert a == store.page_pseudonym("x", "http://other-host.test:8080/help?tab=1", key="k")   # host/port ignored
    assert a != store.page_pseudonym("x", "https://x.test/help?tab=2", key="k")
    assert a != store.page_pseudonym("y", "https://x.test/help?tab=1", key="k")                 # per site
    assert a != store.page_pseudonym("x", "https://x.test/help?tab=1", key="other-key")         # keyed
    with pytest.raises(RuntimeError):
        store.page_pseudonym("x", "https://x.test/", key="")


def test_old_database_without_role_column_still_loads_and_exports(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    # a database from before page roles also predates page notes
    old.executescript(pre_wave1(store.SCHEMA).replace(",\n                                  role TEXT DEFAULT '', notes TEXT DEFAULT '[]', "
                                           "snapshot TEXT DEFAULT ''", ""))   # predates roles, notes and snapshots
    assert not any(r[1] == "role" for r in old.execute("PRAGMA table_info(pages)"))
    old.execute("INSERT INTO runs (run_id, started_at) VALUES ('run-old', '2026-10-01T00:00:00+00:00')")
    old.execute("INSERT INTO sites VALUES ('run-old', 'x', 'X', 's', 't', '{}')")
    old.execute("INSERT INTO pages VALUES ('run-old', 'x', 'https://x.test/a', 'https://x.test/a', 'ok', '', '', 'en', 90.0, 1, 0)")
    old.commit()
    old.close()
    ro = store.connect_readonly(path)
    assert store.load_site(ro, "run-old", "x").pages[0].role == ""
    assert store.page_labels(ro, "run-old", key="k")[("x", "https://x.test/a")].startswith("P-")
    assert any(r[1] == "role" for r in store.connect(path).execute("PRAGMA table_info(pages)"))   # writers upgrade


def test_unknown_page_role_is_rejected():
    from accessaudit.auditor import page_entries
    assert page_entries({"pages": ["https://x.test/", {"url": "https://x.test/l", "role": "login"}]}) == \
        [("https://x.test/", ""), ("https://x.test/l", "login")]
    with pytest.raises(ValueError, match="Unknown page role"):
        page_entries({"pages": [{"url": "https://x.test/", "role": "pricing"}]})


NOTE = "Coverage: 1 frame could not be checked by axe-core (cross-origin or detached); barriers inside it are not counted."


def _noted_site():
    s = _synthetic_site()
    s.pages[0].notes = [NOTE]
    return s


def test_page_notes_survive_save_and_load(tmp_path):
    con = store.connect(tmp_path / "n.db")
    run = store.new_run(con)
    store.save_site(con, run, _noted_site())
    loaded = store.load_site(store.connect_readonly(tmp_path / "n.db"), run, "x")
    assert loaded.pages[0].notes == [NOTE] and loaded.pages[1].notes == []


def test_old_database_without_notes_column_loads_and_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(pre_wave1(store.SCHEMA).replace(", notes TEXT DEFAULT '[]', snapshot TEXT DEFAULT ''", ""))   # predates both
    assert not any(r[1] == "notes" for r in old.execute("PRAGMA table_info(pages)"))
    old.execute("INSERT INTO runs (run_id, started_at) VALUES ('run-old', '2026-10-01T00:00:00+00:00')")
    old.execute("INSERT INTO sites VALUES ('run-old', 'x', 'X', 's', 't', '{}')")
    old.execute("INSERT INTO pages VALUES ('run-old', 'x', 'https://x.test/a', 'https://x.test/a', 'ok', '', '', 'en', 90.0, 1, 0, '')")
    old.commit()
    old.close()
    assert store.load_site(store.connect_readonly(path), "run-old", "x").pages[0].notes == []   # read-only: no upgrade
    con = store.connect(path)                                                                    # writers upgrade
    assert any(r[1] == "notes" for r in con.execute("PRAGMA table_info(pages)"))
    assert store.load_site(con, "run-old", "x").pages[0].notes == []


def test_anonymised_export_leaves_page_notes_out(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", "test-key-only")
    con = store.connect(tmp_path / "e.db")
    run = store.new_run(con)
    store.save_site(con, run, _noted_site())
    store.export_dataset(con, run, tmp_path / "out")
    exported = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out").glob("*.csv"))
    assert exported and "Coverage" not in exported and "frame" not in exported
    assert all("notes" not in cols for cols in store.EXPORT_COLUMNS.values())


PDF_URL = "https://x.test/docs/statement-private.pdf"


def _site_with_pdf():
    s = _synthetic_site()
    s.pages[0].documents = [{"url": PDF_URL, "text": "Account statement", "ok": True, "error": "", "pages": 3,
                             "tagged": False, "marked": False, "has_text": True, "lang": "en-IN",
                             "title": "X Bank statement", "encrypted": False, "text_pages_checked": 3, "text_errors": 0}]
    return s


def test_documents_survive_save_and_load_without_title_or_link_text(tmp_path):
    con = store.connect(tmp_path / "d.db")
    run = store.new_run(con)
    store.save_site(con, run, _site_with_pdf())
    [d] = store.load_site(store.connect_readonly(tmp_path / "d.db"), run, "x").pages[0].documents
    assert (d["url"], d["ok"], d["tagged"], d["pages"], d["lang_set"], d["title_set"]) == (PDF_URL, True, False, 3, True, True)
    stored = str(con.execute("SELECT * FROM documents").fetchall())
    assert "X Bank statement" not in stored and "Account statement" not in stored and "en-IN" not in stored


def test_old_database_without_documents_table_loads_and_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(pre_wave1(store.SCHEMA).split("CREATE TABLE IF NOT EXISTS documents")[0])
    old.execute("INSERT INTO runs (run_id, started_at) VALUES ('run-old', '2026-10-01')")
    old.execute("INSERT INTO sites VALUES ('run-old', 'x', 'X', 's', 't', '{}')")
    old.execute("INSERT INTO pages (run_id, site_id, url, final_url, status) VALUES "
                "('run-old', 'x', 'https://x.test/a', 'https://x.test/a', 'ok')")
    old.commit()
    old.close()
    assert store.load_site(store.connect_readonly(path), "run-old", "x").pages[0].documents == []
    con = store.connect(path)                                                       # writers upgrade
    assert con.execute("SELECT name FROM sqlite_master WHERE name='documents'").fetchone()


def test_anonymised_export_never_contains_pdf_urls(tmp_path, monkeypatch):
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", "test-key-only")
    s = _site_with_pdf()
    s.pages[0].findings.append(Finding(rule_id="DOC-TAGGED", source="document", outcome="violation", impact="serious",
                                       url=PDF_URL, selector="", snippet=f'<a href="{PDF_URL}">PDF</a>', message="d",
                                       wcag=["1.3.1"]))
    con = store.connect(tmp_path / "e.db")
    run = store.new_run(con)
    store.save_site(con, run, s)
    store.export_dataset(con, run, tmp_path / "out")
    exported = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "out").glob("*.csv"))
    assert "DOC-TAGGED" in exported                                                  # the finding is exported ...
    assert ".pdf" not in exported and "statement-private" not in exported and "x.test" not in exported   # ... its URL is not
