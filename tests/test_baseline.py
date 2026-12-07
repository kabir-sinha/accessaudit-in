"""B5: plain axe-core baseline on the same pages (tool='axe-plain')."""
import importlib.util
from pathlib import Path
from urllib.parse import urlparse

import pytest

from accessaudit import crawler, store
from accessaudit.auditor import audit_site, all_findings
from accessaudit.bench import demo_target
from accessaudit.cli import main as cli
from accessaudit.compare import compare_runs, latest_run
from accessaudit.models import Finding, PageResult, SiteResult

ROOT = Path(__file__).resolve().parents[1]
OUR_ADDITIONS = ("india", "document", "journey")


def _script():
    spec = importlib.util.spec_from_file_location("baseline_axe", ROOT / "scripts" / "baseline_axe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _shared_axe(site):
    """axe conformance findings (violations + needs review) keyed by page path, rule, outcome, impact, element."""
    return sorted((urlparse(f.url).path, f.rule_id, f.outcome, f.impact, f.selector)
                  for f in all_findings(site) if f.source == "axe" and f.outcome in ("violation", "needs_review"))


@pytest.fixture(scope="module")
def plain(server, browser):
    crawler.clear_cache()
    return audit_site(browser, demo_target(server.base), delay=0, checks="axe-plain",
                      verify_fixes=False, check_pdfs=False)


# ---------------------------------------------------------------- required sanity check (option A)
@pytest.mark.browser
def test_shared_axe_rules_give_identical_results(demo_site, plain):
    """Identical loading, only the checks differ: every axe finding must be the same in both tools.
    If this fails, the 'AccessAudit-IN vs plain axe' comparison is not valid until the difference is explained."""
    ours, base = _shared_axe(demo_site), _shared_axe(plain)
    assert ours, "the demo site must produce axe findings"
    assert ours == base


@pytest.mark.browser
def test_baseline_has_only_axe_and_same_pages(demo_site, plain):
    assert [p.url for p in plain.pages] == [p.url for p in demo_site.pages]          # same pages, same order
    assert [p.status for p in plain.pages] == [p.status for p in demo_site.pages]    # robots + bot protection same
    assert {f.source for f in all_findings(plain)} == {"axe"}
    assert not [f for f in all_findings(plain) if f.outcome == "advisory"]           # conformance run only
    assert plain.journeys == [] and plain.summary["journeys_attempted"] == 0
    assert {f.source for f in all_findings(demo_site)} >= {"axe", *OUR_ADDITIONS}


@pytest.mark.browser
def test_plain_axe_misses_what_our_checks_find(demo_site, plain):
    """The point of B5: pages plain axe scores 100 although AccessAudit-IN finds WCAG 2.1 AA barriers there."""
    ours = {urlparse(p.url).path: p.score for p in demo_site.pages}
    base = {urlparse(p.url).path: p.score for p in plain.pages}
    for path in ("/captcha.html", "/multilang.html", "/wronglang.html"):              # India rules
        assert base[path] == 100.0 and ours[path] < 100.0, path
    blocked = {urlparse(j.url).path for j in demo_site.journeys if j.status == "blocked"}
    assert "/label.html" in blocked and base["/label.html"] == 100.0                 # journeys (RQ4)


@pytest.mark.browser
def test_plain_loading_option_b_runs_as_robustness_check(server, browser):
    crawler.clear_cache()
    b = audit_site(browser, demo_target(server.base), delay=0, checks="axe-plain", plain_loading=True,
                   verify_fixes=False, check_pdfs=False)
    assert {f.source for f in all_findings(b)} == {"axe"}
    assert any(p.status == "ok" for p in b.pages)


@pytest.mark.browser
def test_baseline_run_is_stored_with_tool_axe_plain(browser, server, tmp_path):
    crawler.clear_cache()
    run = _script().run_baseline(browser, [demo_target(server.base)], tmp_path / "r.db", delay=0)
    con = store.connect(tmp_path / "r.db")
    assert store.run_tool(con, run) == "axe-plain" and run.endswith("axe-plain")
    loaded = store.load_site(con, run, "demo-bank")
    assert loaded is not None and all(f.source == "axe" for p in loaded.pages for f in p.findings)


# ---------------------------------------------------------------- script safety (no browser)
def test_script_refuses_fast_requests_to_real_sites(tmp_path, capsys):
    t = tmp_path / "t.yaml"
    t.write_text("targets:\n  - id: x\n    pages: [https://example.org/]\n", encoding="utf-8")
    assert _script().main([str(t), "--db", str(tmp_path / "r.db"), "--delay", "1"]) == 2
    assert "politeness" in capsys.readouterr().err
    assert not (tmp_path / "r.db").exists()                                           # nothing was audited


def test_script_needs_exactly_one_input(tmp_path, capsys):
    assert _script().main(["--db", str(tmp_path / "r.db")]) == 2
    assert "either a targets file or --demo" in capsys.readouterr().err


def test_loopback_detection():
    s = _script()
    assert s._all_local([{"pages": ["http://127.0.0.1:8000/a", "http://localhost/b"]}])
    assert not s._all_local([{"pages": ["http://127.0.0.1/a", "https://bank.example/"]}])
    assert not s._all_local([{"pages": []}])


# ---------------------------------------------------------------- accessaudit compare


@pytest.mark.browser
def test_compare_on_the_demo_audit(demo_site, plain, tmp_path):
    con = store.connect(tmp_path / "c.db")
    ours, base = store.new_run(con), store.new_run(con, tool="axe-plain")
    store.save_site(con, ours, demo_site)
    store.save_site(con, base, plain)
    assert (latest_run(con, "accessaudit"), latest_run(con, "axe-plain")) == (ours, base)
    r = compare_runs(con, ours, base)
    assert r["shared_axe_rules_identical"] and r["shared_axe_rule_mismatches"] == []
    assert set(r["only_ours"]) == {"India-specific rules", "PDF document checks", "Keyboard journeys"}
    assert "JRN-TRAP" in r["only_ours"]["Keyboard journeys"]                      # journey outside the page list
    perfect = {p["page"] for p in r["plain_axe_100_but_ours_finds_violations"]}
    assert {"/captcha.html", "/multilang.html", "/wronglang.html"} <= perfect
    assert [j["page"] for j in r["journeys_blocked_where_plain_axe_scores_100"]] == ["/label.html"]


def _db_with(tmp_path, ours_selector, base_selector):
    def site(sel):
        f = Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical",
                    url="https://x.test/", selector=sel, snippet="<img>", message="m", wcag=["1.1.1"])
        return SiteResult(site_id="x", name="X", sector="s", started_at="t",
                          pages=[PageResult(url="https://x.test/", final_url="https://x.test/", title="", status="ok",
                                            score=80.1, findings=[f])], summary={})
    path = tmp_path / "m.db"
    con = store.connect(path)
    store.save_site(con, store.new_run(con), site(ours_selector))
    store.save_site(con, store.new_run(con, tool="axe-plain"), site(base_selector))
    con.close()
    return path


def test_compare_flags_a_shared_rule_mismatch(tmp_path, capsys):
    assert cli(["compare", str(_db_with(tmp_path, "#logo", "#banner")), "--out", str(tmp_path)]) == 1
    assert "not valid until this is explained" in capsys.readouterr().err
    assert cli(["compare", str(_db_with(tmp_path / "ok", "#logo", "#logo")), "--out", str(tmp_path)]) == 0


def test_compare_needs_both_tools(tmp_path, capsys):
    path = tmp_path / "one.db"
    con = store.connect(path)
    store.new_run(con)
    con.close()
    assert cli(["compare", str(path)]) == 2
    assert "baseline_axe.py" in capsys.readouterr().err
    assert cli(["compare", str(tmp_path / "missing.db")]) == 2
