"""B3: wave comparison (fixed / new / persisting / persisting element moved)."""
import json
import re
import shutil
from collections import Counter

import pytest

from accessaudit import crawler, store
from accessaudit.auditor import audit_site
from accessaudit.bench import demo_target
from accessaudit.cli import main as cli
from accessaudit.demo_server import DemoServer, demo_site_dir
from accessaudit.diff import DiffError, diff_runs, latest_two, match_findings
from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult
from accessaudit.scoring import site_summary


def f(rule="image-alt", sel="#a", outcome="violation", impact="critical"):
    return {"rule_id": rule, "outcome": outcome, "impact": impact, "selector": sel, "source": "axe"}


def statuses(items):
    return Counter(i["status"] for i in items)


# ---------------------------------------------------------------- matching on one page
def test_partial_fix_five_before_two_after():
    """Required: 5 instances of a rule before, 2 after (same elements) -> 3 fixed, 2 persisting."""
    before = [f(sel=f"#img{i}") for i in range(5)]
    after = [f(sel="#img1"), f(sel="#img3")]
    assert statuses(match_findings(before, after)) == {"fixed": 3, "persisting": 2}


def test_partial_fix_after_a_redesign_counts_moved_separately():
    """Same 5 -> 2, but the HTML changed so selectors differ: 3 fixed, 2 persisting (element moved)."""
    before = [f(sel=f"#img{i}") for i in range(5)]
    after = [f(sel=".hero img"), f(sel=".card img")]
    assert statuses(match_findings(before, after)) == {"fixed": 3, "persisting_moved": 2}


def test_exact_matches_win_before_moved_pairing():
    before = [f(sel="#a"), f(sel="#b")]
    after = [f(sel="#b"), f(sel="#c")]
    items = match_findings(before, after)
    assert statuses(items) == {"persisting": 1, "persisting_moved": 1}
    moved = next(i for i in items if i["status"] == "persisting_moved")
    assert (moved["selector"], moved["selector_after"]) == ("#a", "#c")


def test_new_fixed_and_outcome_change():
    before = [f(rule="label", sel="#name"), f(rule="color-contrast", sel="#x", outcome="needs_review")]
    after = [f(rule="button-name", sel="#go"), f(rule="color-contrast", sel="#x", outcome="violation")]
    items = match_findings(before, after)
    by = {(i["rule_id"], i["outcome"]): i["status"] for i in items}
    assert by == {("label", "violation"): "fixed", ("color-contrast", "needs_review"): "fixed",
                  ("button-name", "violation"): "new", ("color-contrast", "violation"): "new"}


def test_duplicate_selectors_are_counted_as_a_multiset():
    assert statuses(match_findings([f(sel="#a")] * 3, [f(sel="#a")] * 2)) == {"persisting": 2, "fixed": 1}


def test_empty_pages():
    assert match_findings([], []) == []
    assert statuses(match_findings([], [f()])) == {"new": 1}


# ---------------------------------------------------------------- two runs in a database
def _site(findings_by_page, journeys=(), statuses_by_page=None, site_id="x"):
    pages = []
    for path, fs in findings_by_page.items():
        url = f"https://{site_id}.test{path}"
        st = (statuses_by_page or {}).get(path, "ok")
        pages.append(PageResult(url=url, final_url=url if st == "ok" else "", title="", status=st,
                                score=(100.0 if not fs else 80.1) if st == "ok" else None,
                                findings=[] if st != "ok" else [Finding(rule_id=r, source="axe", outcome="violation", impact="critical",
                                                  url=url, selector=s, snippet="", message="m") for r, s in fs]))
    js = [JourneyResult(goal=g, url=f"https://{site_id}.test{p}", status=st, reason=st, tabs_used=1) for g, p, st in journeys]
    s = SiteResult(site_id=site_id, name=site_id.upper(), sector="s", started_at="t", pages=pages, journeys=js)
    s.summary = site_summary(pages, js)
    return s


@pytest.fixture
def waves(tmp_path):
    con = store.connect(tmp_path / "w.db")
    w1, w2 = store.new_run(con, notes="wave 1"), store.new_run(con, notes="wave 2")
    store.save_site(con, w1, _site({"/": [("image-alt", f"#i{i}") for i in range(5)], "/login": [("label", "#u")],
                                    "/kyc": [("button-name", "#b")]},
                                   journeys=[("Login", "/", "blocked"), ("Open account", "/", "completed")]))
    store.save_site(con, w2, _site({"/": [("image-alt", "#i1"), ("image-alt", "#i3")], "/login": [],
                                    "/kyc": [("button-name", "#b")]},
                                   journeys=[("Login", "/", "completed"), ("Open account", "/", "blocked")],
                                   statuses_by_page={"/kyc": "blocked_by_protection"}))
    return con, w1, w2


def test_diff_runs_counts_per_site_and_totals(waves):
    con, w1, w2 = waves
    r = diff_runs(con, w1, w2)
    site = r["sites"][0]
    assert site["counts"]["violation"] == {"fixed": 4, "new": 0, "persisting": 2, "persisting_moved": 0}
    assert r["totals"] == {"violation": site["counts"]["violation"], "needs_review": dict.fromkeys(site["counts"]["violation"], 0)}
    assert site["score_change"] is not None


def test_pages_blocked_in_one_wave_are_excluded_not_fixed(waves):
    con, w1, w2 = waves
    r = diff_runs(con, w1, w2)
    assert {"site_id": "x", "page": "/kyc", "before": "ok", "after": "blocked_by_protection"} in r["excluded_pages"]
    assert not [i for i in r["sites"][0]["items"] if i["page"] == "/kyc"]


def test_journey_changes(waves):
    con, w1, w2 = waves
    js = {j["goal"]: j["change"] for j in diff_runs(con, w1, w2)["sites"][0]["journeys"]}
    assert js == {"Login": "fixed", "Open account": "new"}


def test_findings_without_a_page_url_are_never_put_on_the_home_page(tmp_path):
    from accessaudit.compare import pages_with_findings
    con = store.connect(tmp_path / "e.db")
    run = store.new_run(con)
    store.save_site(con, run, _site({"/": []}))
    con.execute("INSERT INTO findings (run_id, site_id, page_url, rule_id, source, outcome, impact) "
                "VALUES (?, 'x', '', 'image-alt', 'axe', 'violation', 'critical')", (run,))
    assert pages_with_findings(con, run)[("x", "/")]["findings"] == []


def test_latest_two_and_refusals(waves, tmp_path):
    con, w1, w2 = waves
    assert latest_two(con) == (w1, w2)
    base = store.new_run(con, tool="axe-plain")
    assert latest_two(con) == (w1, w2)                                   # baseline runs are not waves
    with pytest.raises(DiffError, match="axe-plain"):
        diff_runs(con, w1, base)
    with pytest.raises(DiffError, match="different runs"):
        diff_runs(con, w1, w1)
    with pytest.raises(DiffError, match="not in this database"):
        diff_runs(con, w1, "run-nope")


# ---------------------------------------------------------------- end to end: two waves of the demo site


@pytest.fixture(scope="module")
def demo_waves(demo_site, browser, tmp_path_factory):
    """Wave 1 = the demo site; wave 2 = a test-only copy where wronglang.html now declares lang="hi"."""
    root = tmp_path_factory.mktemp("waves")
    copy = root / "demo_site_wave2"
    shutil.copytree(demo_site_dir(), copy)
    page = copy / "wronglang.html"
    page.write_text(page.read_text(encoding="utf-8").replace('<html lang="en">', '<html lang="hi">', 1), encoding="utf-8")
    crawler.clear_cache()
    with DemoServer(directory=copy) as srv:
        wave2 = audit_site(browser, demo_target(srv.base), delay=0)
    db = root / "waves.db"
    con = store.connect(db)
    store.save_site(con, store.new_run(con, notes="wave 1"), demo_site)
    store.save_site(con, store.new_run(con, notes="wave 2"), wave2)
    con.close()
    return db


@pytest.mark.browser
def test_demo_fix_shows_up_as_fixed(demo_waves):
    con = store.connect_readonly(demo_waves)
    r = diff_runs(con, *latest_two(con))
    fixed = [(i["page"], i["rule_id"]) for i in r["sites"][0]["items"] if i["status"] == "fixed"]
    assert fixed == [("/wronglang.html", "IN-LANG-01")]
    assert r["totals"]["violation"]["new"] == 0
    assert r["sites"][0]["counts"]["violation"]["persisting"] > 0
    assert all(j["change"] in ("unchanged", "still blocked") for j in r["sites"][0]["journeys"])


@pytest.mark.browser
def test_diff_cli_writes_json_csv_and_report(demo_waves, tmp_path, capsys):
    out = tmp_path / "diff"
    assert cli(["diff", str(demo_waves), "--out", str(out), "--title", "Demo waves"]) == 0
    printed = capsys.readouterr().out
    assert "1 fixed" in printed and "persisting (element moved)" in printed
    data = json.loads((out / "diff.json").read_text(encoding="utf-8"))
    assert set(data["totals"]["violation"]) == {"fixed", "new", "persisting", "persisting_moved"}
    header = (out / "diff.csv").read_text(encoding="utf-8").splitlines()[0]
    assert header == "site_id,page,rule_id,outcome,impact,status,selector,selector_after"
    html = (out / "change_report.html").read_text(encoding="utf-8")
    assert "Persisting (element moved)" in html and "Demo waves" in html
    assert not re.search(r"<script[^>]+src=|<link[^>]+stylesheet", html)          # self-contained


@pytest.mark.browser
@pytest.mark.parametrize("scheme,width,forced,no_js", [("light", 1366, None, False), ("dark", 1366, None, False),
                                                       ("light", 320, None, False), ("light", 1366, "active", False),
                                                       ("dark", 1366, None, True)])
def test_change_report_is_accessible(demo_waves, browser, tmp_path, scheme, width, forced, no_js):
    from accessaudit import india_rules
    from accessaudit.axe_runner import run_axe
    out = tmp_path / "r"
    assert cli(["diff", str(demo_waves), "--out", str(out)]) == 0
    ctx = browser.new_context(viewport={"width": width, "height": 800}, color_scheme=scheme)
    pg = ctx.new_page()
    if forced:
        pg.emulate_media(forced_colors=forced)
    page_file = out / "change_report.html"
    if no_js:   # axe needs JavaScript, so audit a copy with the page's own scripts removed
        page_file = out / "change_report_nojs.html"
        page_file.write_text(re.sub(r"<script>.*?</script>", "", (out / "change_report.html").read_text(encoding="utf-8"),
                                    flags=re.S), encoding="utf-8")
    pg.goto(page_file.resolve().as_uri())
    f, _, _, _ = run_axe(pg, "change")
    f += india_rules.evaluate(india_rules.collect(pg), "change")
    assert [(x.outcome, x.rule_id, x.selector) for x in f if x.outcome in ("violation", "advisory")] == []
    assert pg.evaluate("document.documentElement.scrollWidth") <= width
    ctx.close()


def test_diff_cli_errors(tmp_path, capsys, waves):
    con, w1, _ = waves
    con.commit()
    assert cli(["diff", str(tmp_path / "w.db"), "--before", w1]) == 2
    assert "both --before and --after" in capsys.readouterr().err
    assert cli(["diff", str(tmp_path / "missing.db")]) == 2
    one = tmp_path / "one.db"
    c1 = store.connect(one)
    store.new_run(c1)
    c1.close()
    assert cli(["diff", str(one)]) == 2
    assert "Need two" in capsys.readouterr().err


def test_headline_grammar():
    from accessaudit.diff import headline
    one = {"totals": {"violation": {"fixed": 1, "new": 1, "persisting": 1, "persisting_moved": 0}}}
    assert headline(one) == "Between the two audits, 1 violation was fixed, 1 is new and 1 persists."
    many = {"totals": {"violation": {"fixed": 3, "new": 0, "persisting": 1, "persisting_moved": 2}}}
    assert headline(many) == ("Between the two audits, 3 violations were fixed, 0 are new and 3 persist "
                              "(2 on elements that changed).")
