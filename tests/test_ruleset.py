"""R1: every run records its rules version; a rule change cannot slip in without a version decision; runs made with
different rules versions are not compared unless asked for. Made-up .test sites only."""
import json

import pytest

from accessaudit import analysis, cli, config, environment, numbers, ruleset, store
from test_analysis import simple_sites


# ---------------------------------------------------------------- the version itself
def test_a_rule_file_cannot_change_without_a_version_decision():
    """Fails when a rule file changes: decide whether config.RULES_VERSION (and RULE_VERSIONS) must go up, then
    record the new hash in ruleset.RECORDED_SHA256 for that version."""
    assert config.RULES_VERSION in ruleset.RECORDED_SHA256, "no hash recorded for the current rules version"
    assert ruleset.rules_sha256() == ruleset.RECORDED_SHA256[config.RULES_VERSION], (
        "a rule file changed: bump config.RULES_VERSION / RULE_VERSIONS if a rule's behaviour changed, then record "
        "ruleset.rules_sha256() in ruleset.RECORDED_SHA256")


def test_versions_are_consistent():
    assert config.RULES_VERSION == config.RULES_VERSIONS[-1] and ruleset.V1 == config.RULES_VERSIONS[0]
    assert set(config.RULE_VERSIONS) <= set(ruleset.OWN_RULES)
    assert all(v in config.RULES_VERSIONS and v != ruleset.V1 for v in config.RULE_VERSIONS.values())
    assert max(config.RULE_VERSIONS.values(), key=ruleset._key) == config.RULES_VERSION


def test_per_rule_versions_follow_the_run_version():
    v1, v11 = ruleset.rule_versions("1.0"), ruleset.rule_versions("1.1")
    assert set(v1.values()) == {"1.0"} and set(v1) == set(ruleset.OWN_RULES)
    assert {r for r, v in v11.items() if v == "1.1"} == {"JRN-FOCUS", "IN-CAPTCHA-01", "IN-CAPTCHA-02", "IN-FORM-01"}
    assert v11["IN-LANG-01"] == "1.0"
    assert ruleset.changed_rules("1.0", "1.1") == ["IN-CAPTCHA-01", "IN-CAPTCHA-02", "IN-FORM-01", "JRN-FOCUS"]
    with pytest.raises(ValueError):
        ruleset.rule_versions("2.0")


def test_a_run_recorded_before_versions_used_1_0():
    assert ruleset.of_env(None) == ruleset.of_env({}) == "1.0" and ruleset.of_env({"rules_version": "1.1"}) == "1.1"


# ---------------------------------------------------------------- where it is recorded
def test_the_run_environment_records_the_rules_version():
    env = environment.run_environment("1.0.0")
    assert env["rules_version"] == config.RULES_VERSION and env["rule_versions"]["JRN-FOCUS"] == "1.1"
    assert environment.run_environment("1.0.0", rules="1.0")["rule_versions"]["JRN-FOCUS"] == "1.0"
    assert env["rules_sha256"] == ruleset.rules_sha256()


def test_environment_differences_name_the_rules_versions():
    a, b = environment.run_environment("1", rules="1.0"), environment.run_environment("1", rules="1.1")
    diff = environment.differences({"wave 1": a, "wave 2": b})
    assert any(d.startswith("rules_version: 1.0 (wave 1) vs 1.1 (wave 2)") for d in diff)
    assert any(d.startswith("rule_versions: all 1.0 (wave 1) vs IN-CAPTCHA-01 1.1") for d in diff)


def _db(tmp_path, versions):
    """One made-up database with one AccessAudit-IN run per rules version (None = recorded before versions existed)."""
    db = tmp_path / "r.db"
    con = store.connect(db)
    runs = []
    for v in versions:
        run = store.new_run(con, env=ruleset.record(v) if v else None)
        for s in simple_sites():
            store.save_site(con, run, s)
        runs.append(run)
    con.close()
    return db, runs


def test_numbers_and_manifest_record_the_runs_rules(tmp_path):
    db, (w1, w2) = _db(tmp_path, ["1.1", "1.1"])
    analysis.run_analysis(db, tmp_path / "a", run=w1, wave2=w2, no_baseline=True, site_ids=True)
    n = json.loads((tmp_path / "a" / "numbers.json").read_text(encoding="utf-8"))
    m = json.loads((tmp_path / "a" / "manifest.json").read_text(encoding="utf-8"))
    assert n["rules_version"]["rules_version"] == "1.1" and n["rules_version"]["rule_versions"]["IN-FORM-01"] == "1.1"
    assert m["rules_versions"] == {"wave 1": "1.1", "wave 2": "1.1"} and m["mixed_rules_allowed"] is False


def test_report_numbers_record_the_rules_version(tmp_path):
    from accessaudit.report import write_reports
    for rules in ("1.0", "1.1"):
        write_reports(simple_sites()[:1], tmp_path / rules, "Made up", delay=0, named=True, rules=rules)
        n = json.loads((tmp_path / rules / "numbers.json").read_text(encoding="utf-8"))
        assert n["rules_version"]["rules_version"] == rules


# ---------------------------------------------------------------- comparing runs
def test_analyse_refuses_waves_with_different_rules_unless_asked(tmp_path):
    db, (w1, w2) = _db(tmp_path, [None, "1.1"])          # wave 1 recorded no version: 1.0
    with pytest.raises(analysis.AnalysisError, match="different rules versions.*--allow-mixed-rules"):
        analysis.run_analysis(db, tmp_path / "a", run=w1, wave2=w2, no_baseline=True, site_ids=True)
    assert not (tmp_path / "a").exists()
    analysis.run_analysis(db, tmp_path / "b", run=w1, wave2=w2, no_baseline=True, site_ids=True, mixed_rules=True)
    m = json.loads((tmp_path / "b" / "manifest.json").read_text(encoding="utf-8"))
    assert m["rules_versions"] == {"wave 1": "1.0", "wave 2": "1.1"} and m["mixed_rules_allowed"] is True
    assert m["environment_differences"] == []      # wave 1 recorded no environment; rules_versions names its 1.0


def test_analyse_and_diff_commands_refuse_mixed_rules_without_the_flag(tmp_path, capsys):
    db, (w1, w2) = _db(tmp_path, ["1.0", "1.1"])
    args = ["analyse", str(db), "--run", w1, "--wave2", w2, "--no-baseline", "--named"]
    assert cli.main(args + ["--out", str(tmp_path / "a")]) == 2
    assert "--allow-mixed-rules" in capsys.readouterr().err
    assert cli.main(args + ["--out", str(tmp_path / "b"), "--allow-mixed-rules"]) == 0
    assert cli.main(["diff", str(db), "--before", w1, "--after", w2, "--out", str(tmp_path / "d")]) == 2
    assert "different rules versions" in capsys.readouterr().err and not (tmp_path / "d").exists()
    assert cli.main(["diff", str(db), "--before", w1, "--after", w2, "--out", str(tmp_path / "e"),
                     "--allow-mixed-rules"]) == 0


def test_same_rules_versions_compare_as_before(tmp_path):
    db, (w1, w2) = _db(tmp_path, [None, None])
    analysis.run_analysis(db, tmp_path / "a", run=w1, wave2=w2, no_baseline=True, site_ids=True)
    assert json.loads((tmp_path / "a" / "manifest.json").read_text())["rules_versions"] == {"wave 1": "1.0",
                                                                                            "wave 2": "1.0"}
