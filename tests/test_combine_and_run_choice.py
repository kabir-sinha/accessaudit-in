"""Before wave 2: `combine` builds a new analysis database from runs kept in different databases, read-only and
leaving every source byte-identical; `diff` and `analyse` never choose between runs silently; the request caps a run
was made with are in its software record and the analysis manifest. Made-up .test data and the demo site; the wave-1
check at the end uses local data only."""
import json
import sqlite3
from pathlib import Path

import pytest

from accessaudit import analysis, cli, store
from accessaudit.diff import DiffError, default_pair, latest_two
from test_analysis import _ours_and_plain

ROOT = Path(__file__).resolve().parents[1]
KEY = "test-key-only"
CAPS = {"request_cap_site": 40, "request_cap_run": 1000}


def _save(db: Path, sites, tool="accessaudit", suffix="", notes="", env=None) -> str:
    con = store.connect(db)
    run = store.new_run(con, tool=tool, suffix=suffix, notes=notes, env=env)
    for s in sites:
        store.save_site(con, run, s)
    con.close()
    return run


def _rows(db: Path, table: str, run: str) -> list[tuple]:
    con = sqlite3.connect(db)
    cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
    rows = con.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE run_id = ? ORDER BY rowid", (run,)).fetchall()
    con.close()
    return rows


def _two_sources(tmp_path):
    """Wave 1 and its baseline in one database, wave 2 in another (as on disk after a wave-2 run)."""
    ours, plain = _ours_and_plain()
    first, second = tmp_path / "wave1.db", tmp_path / "wave2.db"
    w1 = _save(first, ours, suffix="-w1")
    base = _save(first, plain, tool="axe-plain", suffix="-b1")
    w2 = _save(second, _ours_and_plain()[0], suffix="-w2")
    return first, second, w1, base, w2


# ---------------------------------------------------------------- combine


def test_combine_copies_every_row_of_the_named_runs_and_leaves_the_sources_unchanged(tmp_path):
    first, second, w1, base, w2 = _two_sources(tmp_path)
    before = {p: store.file_sha256(p) for p in (first, second)}
    out = tmp_path / "combined.db"
    counts = store.combine_runs(out, [(first, w1), (first, base), (second, w2)])
    assert {p: store.file_sha256(p) for p in (first, second)} == before          # sources byte-identical
    for src, run in ((first, w1), (first, base), (second, w2)):
        for table in store.RUN_TABLES:
            assert _rows(out, table, run) == _rows(src, table, run), (run, table)  # same rows, same order
        assert counts[run]["sites"] == len(_rows(src, "sites", run)) > 0 and counts[run]["pages"] > 0
    con = sqlite3.connect(out)
    assert con.execute("SELECT run_id, source_file, source_sha256 FROM combined_from ORDER BY rowid").fetchall() == [
        (w1, str(first), before[first]), (base, str(first), before[first]), (w2, str(second), before[second])]
    con.close()
    picked = analysis.pick_runs(store.connect_readonly(out), run=w1, wave2=w2, baseline=base)
    assert picked == {"run": w1, "baseline": base, "wave2": w2}


def test_combine_refuses_before_writing_anything(tmp_path):
    first, second, w1, base, w2 = _two_sources(tmp_path)
    out = tmp_path / "c.db"
    with pytest.raises(store.CombineError, match="is not in"):
        store.combine_runs(out, [(first, w1), (second, "run-nope")])
    assert not out.exists()                                                        # checked before anything is written
    with pytest.raises(store.CombineError, match="given twice"):
        store.combine_runs(out, [(first, w1), (first, w1)])
    with pytest.raises(store.CombineError, match="cannot be one of the sources"):
        store.combine_runs(first, [(first, w1)])
    store.combine_runs(out, [(first, w1)])
    with pytest.raises(store.CombineError, match="exists"):
        store.combine_runs(out, [(second, w2)])                                     # never added to or overwritten
    with pytest.raises(store.CombineError, match="No database"):
        store.combine_runs(tmp_path / "d.db", [(tmp_path / "missing.db", w1)])


def test_the_combine_command_and_an_analysis_of_its_output(tmp_path, capsys):
    first, second, w1, base, w2 = _two_sources(tmp_path)
    out = tmp_path / "c.db"
    assert cli.main(["combine", str(out), "--take", str(first), w1, "--take", str(first), base,
                     "--take", str(second), w2]) == 0
    assert "every source database is unchanged" in capsys.readouterr().out
    r = analysis.run_analysis(out, tmp_path / "a", run=w1, baseline=base, wave2=w2, key=KEY)
    assert "T7_waves" in r["tables"]
    assert cli.main(["combine", str(out), "--take", str(second), w2]) == 2       # the output exists: refused
    assert "exists" in capsys.readouterr().err


def test_combine_on_the_demo_site(demo_site, tmp_path):
    src = tmp_path / "demo.db"
    run = _save(src, [demo_site])
    sha = store.file_sha256(src)
    counts = store.combine_runs(tmp_path / "c.db", [(src, run)])
    assert store.file_sha256(src) == sha
    assert counts[run]["findings"] == len(_rows(src, "findings", run)) > 0
    for table in store.RUN_TABLES:
        assert _rows(tmp_path / "c.db", table, run) == _rows(src, table, run)


# ---------------------------------------------------------------- diff: no silent choice


def test_diff_refuses_an_ambiguous_default_and_skips_aborted_runs(tmp_path, capsys):
    db = tmp_path / "r.db"
    ours = _ours_and_plain()[0]
    w1 = _save(db, ours, suffix="-w1")
    con = store.connect(db)
    pair = store.new_paired_runs(con, {"1.0": {"rules_version": "1.0"}, "1.1": {"rules_version": "1.1"}})
    a, b = pair["1.0"], pair["1.1"]
    for run in (a, b):
        for s in ours:
            store.save_site(con, run, s)
    con.close()
    con = store.connect_readonly(db)
    assert latest_two(con) == (a, b)                                   # the two halves of one crawl
    with pytest.raises(DiffError, match="half of a paired run.*--before and --after"):
        default_pair(con)
    assert cli.main(["diff", str(db), "--out", str(tmp_path / "d")]) == 2
    assert "--before and --after" in capsys.readouterr().err
    assert cli.main(["diff", str(db), "--before", w1, "--after", a, "--out", str(tmp_path / "d")]) == 0
    other = tmp_path / "o.db"
    x = _save(other, ours, suffix="-x")
    y = _save(other, ours, suffix="-y")
    _save(other, ours, suffix="-z", notes="ABORTED DUPLICATE: stopped by hand")
    assert default_pair(store.connect_readonly(other)) == (x, y)       # the aborted run is skipped


# ---------------------------------------------------------------- analyse: no silent baseline


def test_analyse_requires_baseline_when_several_baselines_exist(tmp_path):
    db = tmp_path / "r.db"
    ours, plain = _ours_and_plain()
    w1 = _save(db, ours)
    b1 = _save(db, plain, tool="axe-plain", suffix="-1")
    b2 = _save(db, plain, tool="axe-plain", suffix="-2")
    con = store.connect_readonly(db)
    with pytest.raises(analysis.AnalysisError, match=f"2 baseline runs in this database: {b1}, {b2}. Pass --baseline"):
        analysis.pick_runs(con, run=w1)
    assert analysis.pick_runs(con, run=w1, baseline=b1)["baseline"] == b1
    assert analysis.pick_runs(con, run=w1, no_baseline=True)["baseline"] is None
    _save(db, plain, tool="axe-plain", suffix="-3", notes="ABORTED DUPLICATE")    # aborted: never a candidate
    con = store.connect(db)
    con.execute("UPDATE runs SET notes = 'ABORTED' WHERE run_id = ?", (b2,))
    con.commit()
    con.close()
    assert analysis.pick_runs(store.connect_readonly(db), run=w1)["baseline"] == b1


# ---------------------------------------------------------------- request caps in the record


def test_the_manifest_records_the_request_caps_of_each_run(tmp_path):
    db = tmp_path / "r.db"
    ours, plain = _ours_and_plain()
    w1 = _save(db, ours, suffix="-w1")                                  # before caps were recorded
    base = _save(db, plain, tool="axe-plain", env=CAPS)
    w2 = _save(db, ours, suffix="-w2", env=CAPS)
    analysis.run_analysis(db, tmp_path / "a", run=w1, baseline=base, wave2=w2, key=KEY)
    m = json.loads((tmp_path / "a" / "manifest.json").read_text(encoding="utf-8"))
    assert m["request_caps"] == {"wave 1": "not recorded (runs before 2026-12-07)",
                                 "baseline": {"per site": 40, "per run": 1000},
                                 "wave 2": {"per site": 40, "per run": 1000}}


def test_the_demo_run_records_its_request_cap(tmp_path, monkeypatch, browser):
    from contextlib import contextmanager
    from accessaudit import auditor

    @contextmanager
    def same(headless=True):
        yield browser
    monkeypatch.setattr(auditor, "open_browser", same)
    assert cli.main(["demo", "--out", str(tmp_path / "d")]) == 0
    con = store.connect_readonly(tmp_path / "d" / "results.db")
    env = store.run_env(con, store.latest_run(con))
    assert (env["request_cap_site"], env["request_cap_run"]) == (40, None)


# ---------------------------------------------------------------- wave 1 + the re-run (local data only)


WAVE1 = ROOT / "data" / "runs" / "wave1" / "results.db"
RERUN = ROOT / "data" / "runs" / "rerun_v11" / "results.db"


@pytest.mark.skipif(not (WAVE1.exists() and RERUN.exists()), reason="the wave-1 databases are local only")
def test_wave1_and_the_rerun_combine_read_only(tmp_path):
    w1 = "run-20261112T201521Z"
    base = "run-20261113T132000Z-axe-plain"
    rerun10 = "run-20261117T140642Z"
    before = {p: store.file_sha256(p) for p in (WAVE1, RERUN)}
    out = tmp_path / "combined.db"
    counts = store.combine_runs(out, [(WAVE1, w1), (WAVE1, base), (RERUN, rerun10)])
    assert {p: store.file_sha256(p) for p in (WAVE1, RERUN)} == before
    assert counts[w1]["sites"] == counts[rerun10]["sites"] == 40
    for src, run in ((WAVE1, w1), (WAVE1, base), (RERUN, rerun10)):
        for table in ("sites", "pages", "findings", "journeys"):
            assert _rows(out, table, run) == _rows(src, table, run)
    picked = analysis.pick_runs(store.connect_readonly(out), run=w1, wave2=rerun10, baseline=base)
    assert picked == {"run": w1, "baseline": base, "wave2": rerun10}
