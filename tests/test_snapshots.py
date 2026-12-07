"""E3: internal HTML snapshots of audited pages - saved safely, never exported, shown or committed."""
import contextlib
import gzip
import re
import sqlite3
import subprocess
from pathlib import Path

import pytest
from conftest import pre_wave1
from fastapi.testclient import TestClient

from accessaudit import analysis, auditor, cli, config, crawler, store
from accessaudit.dashboard import create_app
from accessaudit.models import PageResult, SiteResult
from accessaudit.scoring import site_summary
from test_analysis import save, study_sites

ROOT = Path(__file__).resolve().parents[1]
NAME = re.compile(r"^\d{2}-(home|signup|login|contact|document|page)\.html\.gz$")


@pytest.fixture(scope="module")
def snap(browser, server, tmp_path_factory):
    from accessaudit.bench import demo_target
    out = tmp_path_factory.mktemp("snap") / "out"
    target = demo_target(server.base)
    crawler.clear_cache()
    site = auditor.audit_site(browser, target, out_dir=out, delay=0, verify_fixes=False, check_pdfs=False,
                              snapshot_dir=out / "snapshots" / "run-test" / target["id"])
    return out, site


# 1 ---------------------------------------------------------------- saved as audited, never named after the URL
@pytest.mark.browser
def test_audited_pages_are_saved_as_gzip_named_without_the_url(snap):
    out, site = snap
    ok = [p for p in site.pages if p.status == "ok"]
    assert ok and all(p.snapshot for p in ok)
    for p in ok:
        path = out / p.snapshot
        assert p.snapshot.startswith("snapshots/run-test/") and path.is_file()
        assert NAME.match(path.name), path.name
        stem = Path(p.url.split("?")[0]).stem                          # e.g. "captcha" from .../captcha.html
        assert stem not in path.name and "127.0.0.1" not in p.snapshot
        html = gzip.decompress(path.read_bytes()).decode("utf-8")
        assert html.lstrip().lower().startswith(("<!doctype html", "<html")) and p.title in html


# 3 (part) ---------------------------------------------------------------- excluded pages are not kept
@pytest.mark.browser
def test_skipped_blocked_and_failed_pages_have_no_snapshot(snap):
    out, site = snap
    not_ok = [p for p in site.pages if p.status != "ok"]
    assert not_ok and all(p.snapshot == "" for p in not_ok)        # the demo has a bot-protection page
    files = list((out / "snapshots").rglob("*.html.gz"))
    assert len(files) == sum(1 for p in site.pages if p.status == "ok")


# 2 ---------------------------------------------------------------- size limit
def test_snapshot_over_the_limit_is_not_written(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SNAPSHOT_MAX_BYTES", 100)
    path = tmp_path / "s" / "01-home.html.gz"
    notes = auditor.save_snapshot("<html>" + "x" * 200 + "</html>", path)
    assert not path.exists() and notes and notes[0].startswith("Snapshot skipped:")
    assert auditor.save_snapshot("<html>small</html>", path) == [] and gzip.decompress(path.read_bytes()) == b"<html>small</html>"


def test_snapshot_names_use_position_and_role_only():
    assert auditor.snapshot_name(0, "home") == "01-home.html.gz"
    assert auditor.snapshot_name(11, "") == "12-page.html.gz"


def _db_with_snapshots(tmp_path):
    sites = study_sites()
    for s in sites:
        for i, p in enumerate(s.pages):
            p.snapshot = f"snapshots/run-x/{s.site_id}/{auditor.snapshot_name(i, p.role)}"
        s.summary = site_summary(s.pages, s.journeys)
    db = tmp_path / "r.db"
    return db, save(db, sites)


# 4 ---------------------------------------------------------------- never exported
def test_export_never_contains_snapshots(tmp_path):
    db, run = _db_with_snapshots(tmp_path)
    con = store.connect(db)
    assert con.execute("SELECT COUNT(*) FROM pages WHERE snapshot != ''").fetchone()[0] > 0
    store.export_dataset(con, run, tmp_path / "export", key="test-key-only")
    text = "".join(p.read_text(encoding="utf-8") for p in (tmp_path / "export").glob("*.csv"))
    assert text and "snapshot" not in text and ".html.gz" not in text
    assert all("snapshot" not in cols for cols in store.EXPORT_COLUMNS.values())


# 5 ---------------------------------------------------------------- never shown or served by the dashboard
def test_dashboard_never_shows_or_serves_snapshots(tmp_path):
    db, run = _db_with_snapshots(tmp_path)
    client = TestClient(create_app(db), base_url="http://127.0.0.1")
    for path in ("/", f"/runs/{run}", f"/runs/{run}/sites/fin1", f"/runs/{run}/findings"):
        r = client.get(path)
        assert r.status_code == 200 and "snapshots/" not in r.text and ".html.gz" not in r.text, path
    for path in ("/snapshots/run-x/fin1/01-page.html.gz", "/static/../snapshots/run-x/fin1/01-page.html.gz"):
        assert client.get(path).status_code == 404, path


# 6 ---------------------------------------------------------------- never in the analysis
def test_analysis_outputs_never_mention_snapshots(tmp_path):
    db, run = _db_with_snapshots(tmp_path)
    analysis.run_analysis(db, tmp_path / "a", key="test-key-only")
    for f in (tmp_path / "a").rglob("*"):
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            assert "snapshots/" not in text and ".html.gz" not in text, f.name


# 7 ---------------------------------------------------------------- never committed
def test_snapshots_are_git_ignored_and_none_is_tracked():
    for path in ("out/run1/snapshots/run-x/site/01-home.html.gz", "docs/snapshots/x.html", "anything.html.gz"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0, path
    tracked = subprocess.run(["git", "ls-files", "*.html.gz", "**/snapshots/**"], cwd=ROOT, capture_output=True,
                             text=True).stdout
    assert tracked == ""


# 8 ---------------------------------------------------------------- old databases
def test_old_database_without_snapshot_column_loads_and_is_upgraded(tmp_path):
    path = tmp_path / "old.db"
    o = sqlite3.connect(path)
    o.executescript(pre_wave1(store.SCHEMA).replace(", snapshot TEXT DEFAULT ''", ""))
    o.execute("INSERT INTO runs (run_id, started_at) VALUES ('run-old', '2026-10-01')")
    o.execute("INSERT INTO sites VALUES ('run-old', 'x', 'X', 's', 't', '{}')")
    o.execute("INSERT INTO pages (run_id, site_id, url, final_url, status) VALUES "
              "('run-old', 'x', 'https://x.test/a', 'https://x.test/a', 'ok')")
    o.commit()
    o.close()
    assert store.load_site(store.connect_readonly(path), "run-old", "x").pages[0].snapshot == ""
    con = store.connect(path)
    assert any(r[1] == "snapshot" for r in con.execute("PRAGMA table_info(pages)"))


def test_snapshot_path_survives_save_and_load(tmp_path):
    db, run = _db_with_snapshots(tmp_path)
    s = store.load_site(store.connect_readonly(db), run, "fin1")
    assert s.pages[0].snapshot == "snapshots/run-x/fin1/01-page.html.gz"


# CLI ---------------------------------------------------------------- batch and audit pass the right folder
class _Browser:
    version = "test"


@contextlib.contextmanager
def _fake_browser(*a, **k):
    yield _Browser()


@pytest.mark.parametrize("flag", [[], ["--no-snapshots"]])
def test_batch_keeps_snapshots_by_run_and_site_unless_told_not_to(tmp_path, monkeypatch, flag):
    seen = []

    def fake_audit_site(browser, target, **kw):
        seen.append(kw.get("snapshot_dir"))
        s = SiteResult(site_id=target["id"], name="A", sector="s", started_at="2026-10-01",
                       pages=[PageResult(url="https://a.test/", final_url="https://a.test/", title="A", status="ok",
                                         score=90.0)])
        s.summary = site_summary(s.pages, [])
        return s
    monkeypatch.setattr(auditor, "open_browser", _fake_browser)
    monkeypatch.setattr(auditor, "audit_site", fake_audit_site)
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: alpha\n    pages: ['https://a.test/']\n", encoding="utf-8")
    assert cli.main(["batch", str(targets), "--out", str(tmp_path / "run"), *flag]) == 0
    if flag:
        assert seen == [None]
    else:
        run = store.list_runs(store.connect_readonly(tmp_path / "run" / "results.db"))[0]["run_id"]
        assert seen == [tmp_path / "run" / "snapshots" / run / "alpha"]


def test_audit_never_names_the_snapshot_folder_after_the_host(tmp_path, monkeypatch):
    seen = []

    def fake_audit_site(browser, target, **kw):
        seen.append(kw.get("snapshot_dir"))
        s = SiteResult(site_id=target["id"], name="A", sector="s", started_at="2026-10-01", pages=[])
        s.summary = site_summary([], [])
        return s
    monkeypatch.setattr(auditor, "open_browser", _fake_browser)
    monkeypatch.setattr(auditor, "audit_site", fake_audit_site)
    assert cli.main(["audit", "https://bank.test/", "--out", str(tmp_path / "a")]) == 0
    assert seen == [tmp_path / "a" / "snapshots" / "audit" / "site"] and "bank" not in str(seen[0])
