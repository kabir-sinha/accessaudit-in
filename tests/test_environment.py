"""E1: locked versions, drift refusal and the software environment each run records (no browser, no network)."""
import importlib.util
import json
import platform
import sqlite3
from pathlib import Path

import pytest

from accessaudit import analysis, cli, environment, store
from accessaudit.diff import diff_runs
from test_analysis import save, study_sites

ROOT = Path(__file__).resolve().parents[1]


def _lock(tmp_path, text):
    p = tmp_path / "requirements-lock.txt"
    p.write_text(text, encoding="utf-8")
    return p


def test_installed_packages_match_the_lock_file():
    """The drift test: this .venv (and CI, which installs from the lock) must equal requirements-lock.txt."""
    pins = environment.read_lock()
    assert "playwright" in pins and "pypdf" in pins and len(pins) >= 30
    assert environment.drift() == [], environment.drift()


def test_lock_entries_with_hashes_are_read_by_name_and_version(tmp_path):
    text = ("# header\npyyaml==6.0.3 \\\n    --hash=sha256:" + "a" * 64 + " \\\n    --hash=sha256:" + "b" * 64
            + "\nclick==8.5.0 --hash=sha256:" + "c" * 64 + "\n")
    assert environment.read_lock(_lock(tmp_path, text)) == {"pyyaml": "6.0.3", "click": "8.5.0"}
    assert len(environment.read_lock()) == 39        # the real lock: every pin read, no hash line taken for a package


def test_lock_names_compare_like_pip(tmp_path):
    pins = environment.read_lock(_lock(tmp_path, "# comment\nPyYAML==6.0.3\ntyping_extensions==4.16.0  # x\n\n"))
    assert pins == {"pyyaml": "6.0.3", "typing-extensions": "4.16.0"}


def test_drift_lists_wrong_and_missing_packages(tmp_path):
    lock = _lock(tmp_path, "playwright==0.0.1\nno-such-package-here==1.0\npyyaml==6.0.3\n")
    assert environment.drift(lock) == [("playwright", "0.0.1", environment.version("playwright")),
                                       ("no-such-package-here", "1.0", None)]
    with pytest.raises(environment.EnvironmentDrift, match="playwright .* \\(lock: 0.0.1\\).*not installed"):
        environment.require_no_drift(lock)
    with pytest.raises(environment.EnvironmentDrift, match="not found"):
        environment.require_no_drift(tmp_path / "missing.txt")


def test_the_python_release_is_locked_like_a_package(tmp_path, monkeypatch):
    assert environment.locked_python() == platform.python_version()        # the lock names the release the tests run on
    other = _lock(tmp_path, "# Python 3.13.6 (an older header)\n")
    assert environment.locked_python(other) == "3.13.6"
    monkeypatch.setattr(platform, "python_version", lambda: "3.13.18")
    assert environment.drift(other) == [("python", "3.13.6", "3.13.18")]
    with pytest.raises(environment.EnvironmentDrift, match=r"python 3\.13\.18 \(lock: 3\.13\.6\)"):
        environment.require_no_drift(other)
    assert environment.drift(_lock(tmp_path, "# Python 3.13.18 (current)\n")) == []
    assert environment.locked_python(_lock(tmp_path, "# Exact package versions\n")) is None   # no header: not checked


def test_batch_refuses_a_different_python_before_anything_starts(tmp_path, monkeypatch, capsys):
    from accessaudit import auditor
    monkeypatch.setattr(auditor, "open_browser", _no_browser)
    monkeypatch.setattr(environment, "LOCK_FILE", _lock(tmp_path, "# Python 3.12.0 (made up)\n"))
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: a\n    pages: ['https://a.test/']\n", encoding="utf-8")
    assert cli.main(["batch", str(targets), "--out", str(tmp_path / "run")]) == 2
    assert "python " + platform.python_version() + " (lock: 3.12.0)" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


def test_run_environment_records_software_versions_only():
    env = environment.run_environment("156.0.8078.4")
    assert set(env) == set(environment.ENV_KEYS)
    assert env["python"] == platform.python_version() and env["chromium"] == "156.0.8078.4"
    assert env["playwright"] == environment.version("playwright") and len(env["lock_sha256"]) == 64
    text = json.dumps(env)
    for device_detail in (platform.node(), platform.system(), platform.machine(), str(Path.home())):
        assert not device_detail or device_detail not in text, device_detail


def test_differences_explain_what_changed():
    a = {"python": "3.13.6", "playwright": "1.63.0", "chromium": "x", "axe_core": "4.13.0", "lock_sha256": "1"}
    b = {**a, "playwright": "1.64.0", "lock_sha256": "2"}
    assert environment.differences({"wave 1": a, "wave 2": b}) == [
        "playwright: 1.63.0 (wave 1) vs 1.64.0 (wave 2)", "lock_sha256: 1 (wave 1) vs 2 (wave 2)"]
    assert environment.differences({"wave 1": a, "wave 2": dict(a)}) == []
    assert environment.differences({"wave 1": a, "wave 2": None}) == []        # older run: nothing recorded


def _no_browser(*a, **k):
    raise AssertionError("a browser was started")


def test_batch_refuses_on_version_drift_before_anything_starts(tmp_path, monkeypatch, capsys):
    from accessaudit import auditor
    monkeypatch.setattr(auditor, "open_browser", _no_browser)
    monkeypatch.setattr(environment, "LOCK_FILE", _lock(tmp_path, "playwright==0.0.1\n"))
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: a\n    pages: ['https://a.test/']\n", encoding="utf-8")
    assert cli.main(["batch", str(targets), "--out", str(tmp_path / "run")]) == 2
    assert "differ from requirements-lock.txt: playwright" in capsys.readouterr().err
    assert not (tmp_path / "run").exists()


def test_baseline_script_refuses_on_version_drift(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("baseline_axe", ROOT / "scripts" / "baseline_axe.py")
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    monkeypatch.setattr(baseline, "open_browser", _no_browser)
    monkeypatch.setattr(environment, "LOCK_FILE", _lock(tmp_path, "pypdf==0.0.1\n"))
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: a\n    pages: ['https://a.test/']\n", encoding="utf-8")
    assert baseline.main([str(targets), "--db", str(tmp_path / "b" / "r.db")]) == 2
    assert "pypdf" in capsys.readouterr().err and not (tmp_path / "b").exists()


def test_run_environment_is_stored_and_old_databases_are_upgraded(tmp_path):
    con = store.connect(tmp_path / "r.db")
    env = environment.run_environment("156.0.8078.4")
    run = store.new_run(con, env=env)
    assert store.run_env(con, run) == env
    assert store.run_env(con, store.new_run(con)) is None                     # nothing recorded -> None, not {}
    old = tmp_path / "old.db"
    o = sqlite3.connect(old)
    o.executescript(store.SCHEMA.replace(", env_json TEXT DEFAULT '{}'", ""))
    o.execute("INSERT INTO runs (run_id, started_at) VALUES ('run-old', '2026-10-01')")
    o.commit()
    o.close()
    assert store.run_env(store.connect_readonly(old), "run-old") is None      # read-only: no column, no error
    assert store.run_env(store.connect(old), "run-old") is None               # writers add the column


def _two_waves(tmp_path, env1, env2):
    db = tmp_path / "w.db"
    con = store.connect(db)
    runs = []
    for env in (env1, env2):
        run = store.new_run(con, env=env)
        for s in study_sites():
            store.save_site(con, run, s)
        runs.append(run)
    con.close()
    return db, runs


def test_diff_and_analysis_note_differing_environments(tmp_path):
    e1 = environment.run_environment("155.0")
    e2 = {**e1, "playwright": "9.9.9", "chromium": "156.0"}
    db, (w1, w2) = _two_waves(tmp_path, e1, e2)
    r = diff_runs(store.connect_readonly(db), w1, w2)
    assert r["environment_differences"] == ["playwright: " + e1["playwright"] + " (wave 1) vs 9.9.9 (wave 2)",
                                            "chromium: 155.0 (wave 1) vs 156.0 (wave 2)"]
    analysis.run_analysis(db, tmp_path / "o", run=w1, wave2=w2, key="test-key-only")
    m = json.loads((tmp_path / "o" / "manifest.json").read_text())
    assert m["environments"]["wave 1"] == e1 and len(m["environment_differences"]) == 2
    assert "the runs used different software" in (tmp_path / "o" / "analysis.html").read_text()


def test_same_environment_gives_no_note(tmp_path):
    e = environment.run_environment("156.0")
    db, (w1, w2) = _two_waves(tmp_path, e, dict(e))
    assert diff_runs(store.connect_readonly(db), w1, w2)["environment_differences"] == []
    analysis.run_analysis(db, tmp_path / "o", run=w1, wave2=w2, key="test-key-only")
    assert "the runs used different software" not in (tmp_path / "o" / "analysis.html").read_text()
