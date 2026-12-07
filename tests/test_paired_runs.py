"""R1 paired runs: one crawl evaluated with rules 1.0 and 1.1, stored as two runs; the validity check finds any
difference outside the changed rules. Made-up .test sites and the bundled demo site only."""
import json
import sqlite3
from contextlib import contextmanager

import pytest
import yaml

from accessaudit import auditor, cli, config, crawler, ruleset, rules_compare, store
from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult
from accessaudit.scoring import site_summary


def _f(rule, outcome="violation", impact="serious", selector="#x", source="india"):
    return Finding(rule_id=rule, source=source, outcome=outcome, impact=impact, url="https://a.test/",
                   selector=selector, snippet="<x>", message="m", wcag=["1.1.1"])


def _site(site_id, findings, journey_findings=(), version="1.0"):
    pages = [PageResult(url="https://a.test/", final_url="https://a.test/", title="A", status="ok", score=90.0,
                        findings=list(findings))]
    journeys = [JourneyResult(goal="Login", url="https://a.test/", status="completed", reason="r", tabs_used=2,
                              findings=list(journey_findings))]
    s = SiteResult(site_id=site_id, name=site_id, sector="commercial", started_at="2026-01-01", pages=pages,
                   journeys=journeys, rules_version=version)
    s.summary = site_summary(pages, journeys)
    return s


def _pair_db(tmp_path, old_findings, new_findings, old_journey=(), new_journey=()):
    db = tmp_path / "p.db"
    con = store.connect(db)
    runs = store.new_paired_runs(con, {"1.0": ruleset.record("1.0"), "1.1": ruleset.record("1.1")})
    store.save_site(con, runs["1.0"], _site("alpha", old_findings, old_journey), commit=False)
    store.save_site(con, runs["1.1"], _site("alpha", new_findings, new_journey, "1.1"))
    con.close()
    return db, runs


# ---------------------------------------------------------------- versions and runs
def test_rules_argument_names_the_versions_evaluated():
    assert auditor.rule_versions_for("1.0") == ("1.0",)
    assert auditor.rule_versions_for(None) == (config.RULES_VERSION,)
    assert auditor.rule_versions_for("paired") == ("1.0", config.RULES_VERSION)
    with pytest.raises(ValueError):
        auditor.rule_versions_for("0.9")


def test_paired_runs_point_at_each_other_and_record_their_versions(tmp_path):
    con = store.connect(tmp_path / "r.db")
    runs = store.new_paired_runs(con, {"1.0": ruleset.record("1.0"), "1.1": ruleset.record("1.1")})
    assert runs["1.1"] == runs["1.0"] + "-rules1.1"
    assert store.run_pair(con, runs["1.0"]) == runs["1.1"] and store.run_pair(con, runs["1.1"]) == runs["1.0"]
    assert ruleset.of_env(store.run_env(con, runs["1.1"])) == "1.1"
    assert store.run_pair(con, store.new_run(con)) is None


def test_a_site_result_does_not_serialise_its_pair():
    s = _site("alpha", [])
    s.paired = _site("alpha", [], version="1.1")
    assert "paired" not in s.to_dict() and s.to_dict()["rules_version"] == "1.0"


# ---------------------------------------------------------------- the comparison
def test_changed_rules_are_compared_and_unchanged_rules_must_match(tmp_path):
    shared = [_f("image-alt", source="axe"), _f("IN-LANG-01")]
    old = shared + [_f("IN-CAPTCHA-01", selector="#frame"), _f("IN-CAPTCHA-02", "needs_review", selector="#frame")]
    new = shared + [_f("IN-CAPTCHA-02", "advisory", "minor", selector="#frame")]
    db, runs = _pair_db(tmp_path, old, new, [_f("JRN-FOCUS", "needs_review", source="journey")])
    con = store.connect_readonly(db)
    assert rules_compare.pair_of(con) == (runs["1.0"], runs["1.1"])
    assert rules_compare.pair_of(con, runs["1.1"]) == (runs["1.0"], runs["1.1"])
    r = rules_compare.compare(con, runs["1.0"], runs["1.1"])
    assert r["valid"] and r["problems"] == {} and r["runs"] is None
    rows = {row["rule_id"]: row for row in r["rows"]}
    assert set(rows) == {"IN-CAPTCHA-01", "IN-CAPTCHA-02", "IN-FORM-01", "JRN-FOCUS"}
    assert (rows["IN-CAPTCHA-01"]["violation_old"], rows["IN-CAPTCHA-01"]["violation_new"]) == (1, 0)
    assert (rows["IN-CAPTCHA-02"]["needs_review_old"], rows["IN-CAPTCHA-02"]["advisory_new"]) == (1, 1)
    assert rows["IN-CAPTCHA-02"]["only_old"] == rows["IN-CAPTCHA-02"]["only_new"] == 0     # same element, both
    assert (rows["JRN-FOCUS"]["findings_old"], rows["JRN-FOCUS"]["only_old"]) == (1, 1)
    assert rows["IN-CAPTCHA-01"]["version_old"] == "1.0" and rows["IN-CAPTCHA-01"]["version_new"] == "1.1"


def test_a_difference_in_an_unchanged_rule_fails_the_validity_check(tmp_path):
    db, runs = _pair_db(tmp_path, [_f("IN-LANG-01"), _f("color-contrast", source="axe")], [_f("IN-LANG-01")])
    con = store.connect_readonly(db)
    r = rules_compare.compare(con, runs["1.0"], runs["1.1"])
    assert not r["valid"] and r["problems"] == {"unchanged rule differs": 1} and "problem_details" not in r
    named = rules_compare.compare(con, runs["1.0"], runs["1.1"], named=True)
    assert named["problem_details"] == ["unchanged rule differs: color-contrast alpha https://a.test/ #x"]


def test_two_unpaired_runs_are_refused(tmp_path):
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con, env=ruleset.record("1.0"))
    with pytest.raises(rules_compare.PairError, match="no pair"):
        rules_compare.pair_of(con, run)
    with pytest.raises(rules_compare.PairError, match="No paired run"):
        rules_compare.pair_of(con)


def test_compare_rules_command_writes_counts_only_and_fails_on_a_mismatch(tmp_path, capsys):
    db, runs = _pair_db(tmp_path, [_f("IN-CAPTCHA-01")], [])
    assert cli.main(["compare-rules", str(db), "--out", str(tmp_path / "c")]) == 0
    text = (tmp_path / "c" / "rules_comparison.json").read_text(encoding="utf-8")
    assert "alpha" not in text and "a.test" not in text and runs["1.0"] not in text
    assert "IN-CAPTCHA-01" in (tmp_path / "c" / "rules_comparison.csv").read_text(encoding="utf-8")
    (tmp_path / "x").mkdir()
    db2, _ = _pair_db(tmp_path / "x", [_f("IN-OTP-01")], [])
    assert cli.main(["compare-rules", str(db2), "--out", str(tmp_path / "d")]) == 1
    assert "Validity check FAILED: unchanged rule differs x1" in capsys.readouterr().err


# ---------------------------------------------------------------- batch with --rules paired
def _fake_audit(calls):
    def audit(browser, target, *, rules=None, progress=None, **kw):
        calls.append(rules)
        old = _site(target["id"], [_f("IN-CAPTCHA-01")])
        if rules == "paired":
            old.paired = _site(target["id"], [], version="1.1")
        return old
    return audit


@pytest.fixture()
def no_browser(monkeypatch):
    class B:
        version = "1.0.0"

    @contextmanager
    def fake(headless=True):
        yield B()
    monkeypatch.setattr(auditor, "open_browser", fake)
    monkeypatch.setattr(crawler.time, "sleep", lambda s: None)


def _targets(tmp_path, ids):
    f = tmp_path / "t.yaml"
    f.write_text(yaml.safe_dump({"title": "T", "targets": [{"id": i, "name": i, "sector": "commercial",
                                                            "pages": ["http://127.0.0.1:9/"]} for i in ids]}),
                 encoding="utf-8")
    return f


def test_batch_paired_saves_each_site_to_both_runs(tmp_path, monkeypatch, no_browser):
    calls = []
    monkeypatch.setattr(auditor, "audit_site", _fake_audit(calls))
    out = tmp_path / "out"
    assert cli.main(["batch", str(_targets(tmp_path, ["a", "b"])), "--out", str(out), "--rules", "paired"]) == 0
    assert calls == ["paired", "paired"]
    con = sqlite3.connect(out / "results.db")
    runs = [r[0] for r in con.execute("SELECT run_id FROM runs ORDER BY rowid")]
    envs = [json.loads(r[0]) for r in con.execute("SELECT env_json FROM runs ORDER BY rowid")]
    assert [e["rules_version"] for e in envs] == ["1.0", "1.1"] and envs[0]["paired_with"] == runs[1]
    assert envs[0]["targets_sha256"] == envs[1]["targets_sha256"]
    per_run = dict(con.execute("SELECT run_id, COUNT(*) FROM sites GROUP BY run_id").fetchall())
    assert per_run == {runs[0]: 2, runs[1]: 2}
    rules = dict(con.execute("SELECT run_id, COUNT(*) FROM findings WHERE rule_id = 'IN-CAPTCHA-01' GROUP BY run_id"))
    assert rules == {runs[0]: 2}
    assert (out / "report.html").is_file() and (out / "rules-1.1" / "report.html").is_file()
    assert json.loads((out / "rules-1.1" / "numbers.json").read_text())["rules_version"]["rules_version"] == "1.1"


def test_batch_resume_continues_both_runs_and_refuses_other_rules(tmp_path, monkeypatch, no_browser, capsys):
    calls = []
    monkeypatch.setattr(auditor, "audit_site", _fake_audit(calls))
    out = tmp_path / "out"
    targets = _targets(tmp_path, ["a", "b"])
    assert cli.main(["batch", str(targets), "--out", str(out), "--rules", "paired"]) == 0
    con = sqlite3.connect(out / "results.db")
    con.execute("DELETE FROM sites WHERE site_id = 'b'")           # as if the run stopped before site b was saved
    con.commit()
    assert cli.main(["batch", str(targets), "--out", str(out), "--resume"]) == 2       # default rules: not this pair
    assert "resume with the same --rules" in capsys.readouterr().err
    assert cli.main(["batch", str(targets), "--out", str(out), "--resume", "--rules", "paired"]) == 0
    assert calls == ["paired"] * 3
    assert con.execute("SELECT COUNT(DISTINCT run_id) FROM runs").fetchone()[0] == 2


def test_batch_single_version_makes_one_run(tmp_path, monkeypatch, no_browser):
    monkeypatch.setattr(auditor, "audit_site", _fake_audit([]))
    out = tmp_path / "out"
    assert cli.main(["batch", str(_targets(tmp_path, ["a"])), "--out", str(out), "--rules", "1.0"]) == 0
    con = sqlite3.connect(out / "results.db")
    assert [json.loads(r[0])["rules_version"] for r in con.execute("SELECT env_json FROM runs")] == ["1.0"]
    assert not (out / "rules-1.1").exists()


# ---------------------------------------------------------------- one crawl, both versions (browser)
def test_paired_audit_gives_the_v1_result_exactly_and_passes_the_validity_check(server, browser, tmp_path):
    """v1.0 alone and the 1.0 half of a paired run see the same page loads' findings: v1 is kept as it was."""
    from accessaudit.bench import demo_target
    target = demo_target(server.base)
    target["pages"] = [p for p in target["pages"] if str(p if isinstance(p, str) else p["url"]).endswith(
        ("index.html", "captcha.html", "clean.html"))]
    target["journeys"] = target["journeys"][:2]
    crawler.clear_cache()
    alone = auditor.audit_site(browser, target, delay=0, rules="1.0")
    crawler.clear_cache()
    paired = auditor.audit_site(browser, target, delay=0, rules="paired")
    assert paired.rules_version == "1.0" and paired.paired.rules_version == config.RULES_VERSION

    def key(s):
        return sorted((f.rule_id, f.outcome, f.selector, f.snippet) for p in s.pages for f in p.findings) + \
            sorted((f.rule_id, f.outcome, f.selector) for j in s.journeys for f in j.findings)
    assert key(paired) == key(alone)
    db = tmp_path / "p.db"
    con = store.connect(db)
    runs = store.new_paired_runs(con, {"1.0": ruleset.record("1.0"), config.RULES_VERSION: ruleset.record()})
    store.save_site(con, runs["1.0"], paired, commit=False)
    store.save_site(con, runs[config.RULES_VERSION], paired.paired)
    con.close()
    r = rules_compare.compare(store.connect_readonly(db), *runs.values(), named=True)
    assert r["valid"], r["problem_details"]
    assert r["pages"] == 3 and r["journeys"] == 2


def test_analyse_does_not_pick_half_of_a_paired_run_by_itself(tmp_path, capsys):
    from accessaudit import analysis
    db, runs = _pair_db(tmp_path, [_f("IN-CAPTCHA-01")], [])
    with pytest.raises(analysis.AnalysisError, match="half of a paired run.*Pass --run"):
        analysis.run_analysis(db, tmp_path / "a", no_baseline=True, site_ids=True)
    assert not (tmp_path / "a").exists()
    assert cli.main(["analyse", str(db), "--out", str(tmp_path / "b"), "--no-baseline", "--named"]) == 2
    err = capsys.readouterr().err
    assert runs["1.0"] in err and runs["1.1"] in err and "--run" in err
    for v, run in runs.items():               # either half, named explicitly, is analysed as before
        assert cli.main(["analyse", str(db), "--run", run, "--out", str(tmp_path / v), "--no-baseline",
                         "--named"]) == 0
