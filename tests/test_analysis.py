"""B6 analysis: statistics helpers and RQ tables on synthetic data only (no browser, no network)."""
import math
import statistics

import pytest

from accessaudit import analysis, config, store
from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult
from accessaudit.scoring import site_summary
from accessaudit.study import bootstrap_ci, holm

KEY = "test-key-only"


# ---------------------------------------------------------------- synthetic data (made-up .test sites only)
def _f(rule, outcome="violation", impact="serious", source=None, url="", fix=None):
    src = source or ("india" if rule.startswith("IN-") else "journey" if rule.startswith("JRN-")
                     else "document" if rule.startswith("DOC-") else "axe")
    return Finding(rule_id=rule, source=src, outcome=outcome, impact=impact, url=url, selector="#x", snippet="",
                   message="m", wcag=[], fix=fix)


def make_site(site_id, sector, pages, journeys=()):
    """pages: list of (path, status, score, findings, notes); journeys: list of (goal, path, status, findings)."""
    base = f"https://{site_id}.test"
    ps = []
    for path, status, score, findings, notes in pages:
        url = base + path
        for f in findings:
            f.url = url
        ps.append(PageResult(url=url, final_url=url if status == "ok" else "", title=path, status=status,
                             score=score if status == "ok" else None, findings=list(findings) if status == "ok" else [],
                             notes=list(notes)))
    js = []
    for goal, path, status, findings in journeys:
        for f in findings:
            f.url = base + path
        js.append(JourneyResult(goal=goal, url=base + path, status=status, reason="r", tabs_used=3,
                                findings=list(findings)))
    s = SiteResult(site_id=site_id, name=f"Site {site_id}", sector=sector, started_at="2026-10-05T10:00",
                   pages=ps, journeys=js)
    s.summary = site_summary(ps, js)
    return s


def save(path, sites, tool="accessaudit"):
    con = store.connect(path)
    run = store.new_run(con, tool=tool)
    for s in sites:
        store.save_site(con, run, s)
    con.close()
    return run


def simple_sites():
    """Two finance sites, one government site, one demo site; one excluded page, one page with a coverage note."""
    return [
        make_site("fin1", "regulated_finance", [("/", "ok", 80.0, [_f("image-alt", impact="critical")], []),
                                                ("/open", "blocked_by_protection", None, [], [])]),
        make_site("fin2", "regulated_finance", [("/", "ok", 60.0, [], ["Coverage: 1 frame could not be checked"])]),
        make_site("gov1", "government", [("/", "ok", 90.0, [], []), ("/x", "error", None, [], [])]),
        make_site("demo", "demo", [("/", "ok", 70.0, [], [])]),
    ]


# ---------------------------------------------------------------- step 1: statistics helpers
def test_holm_hand_worked_example():
    # p = .01, .04, .03 (m = 3): sorted .01*3 = .03, .03*2 = .06, .04*1 = .04 -> raised to .06 (never reverses)
    adj = holm([0.01, 0.04, 0.03])
    assert [round(x, 10) for x in adj] == [0.03, 0.06, 0.06]


def test_holm_caps_at_one_and_skips_tests_that_could_not_run():
    assert holm([0.5, 0.6]) == [1.0, 1.0]
    assert holm([0.02, None, float("nan")]) == [0.02, None, None]       # m counts only the valid p-values
    assert holm([]) == []


def test_holm_with_two_tests_matches_the_rule_for_two():
    p1, p2 = 0.012, 0.03
    assert holm([p1, p2]) == [pytest.approx(2 * p1), pytest.approx(max(2 * p1, p2))]


def test_bootstrap_ci_is_reproducible_and_contains_the_estimate():
    scores = [55.0, 61.0, 70.0, 72.5, 80.1, 89.5, 90.0]
    a = bootstrap_ci(scores, statistics.median)
    b = bootstrap_ci(scores, statistics.median)
    assert a == b and a[0] == 72.5 and a[1] <= a[0] <= a[2]


def test_bootstrap_ci_needs_two_units():
    assert bootstrap_ci([42.0], statistics.median) == (42.0, None, None)
    assert bootstrap_ci([], statistics.median) == (None, None, None)


def test_bootstrap_ci_skips_resamples_without_a_value():
    # rate = completed / attempted over sites; a resample of only zero-journey sites has no rate
    sites = [(2, 3), (0, 0), (1, 3)]
    rate = lambda us: (sum(c for c, _ in us) / sum(t for _, t in us)) if sum(t for _, t in us) else None  # noqa: E731
    est, lo, hi = bootstrap_ci(sites, rate)
    assert est == 0.5 and 0 <= lo <= est <= hi <= 1


def test_resampling_sites_gives_a_wider_interval_than_resampling_pages():
    # 6 sites x 5 pages; pages within a site are identical (strong clustering)
    site_rates = [0, 0, 0, 1, 1, 0]
    pages = [r for r in site_rates for _ in range(5)]
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    _, s_lo, s_hi = bootstrap_ci([[r] * 5 for r in site_rates], lambda us: mean([p for u in us for p in u]))
    _, p_lo, p_hi = bootstrap_ci(pages, mean)
    assert (s_hi - s_lo) > (p_hi - p_lo)                  # treating pages as independent would be overconfident


def test_wilson_row_reports_percent_n_and_interval():
    row = analysis.wilson_row("sites with IN-LANG-01", 3, 20)
    assert set(row) == set(analysis.ROW_COLUMNS)
    assert (row["estimate"], row["n"], row["n_unit"], row["ci_method"]) == (15.0, 20, "sites", "Wilson")
    assert row["ci_low"] < 15.0 < row["ci_high"] and row["note"] == ""


def test_wilson_row_small_and_empty_groups_say_why():
    assert "below the protocol's target" in analysis.wilson_row("x", 1, 4)["note"]
    one = analysis.wilson_row("x", 1, 1)
    assert one["estimate"] == 100.0 and one["ci_low"] is None and analysis.NO_CI in one["note"]
    none = analysis.wilson_row("x", 0, 0)
    assert none["estimate"] is None and none["note"] == "no sites to count"   # never shown as 0


def test_bootstrap_row_states_sites_and_items():
    units = [[1, 0], [1, 1, 1], [0], [1, 0, 0]] * 4      # 16 sites
    share = lambda us: 100 * sum(sum(u) for u in us) / sum(len(u) for u in us)  # noqa: E731
    row = analysis.bootstrap_row("pages with a critical violation (%)", units, share, n_items=36, item_unit="pages")
    assert row["n"] == 16 and row["n_unit"] == "sites (36 pages)" and row["note"] == ""
    assert row["ci_low"] <= row["estimate"] <= row["ci_high"]
    assert row["ci_method"] == "bootstrap"
    single = analysis.bootstrap_row("x", [[1]], share)
    assert single["ci_low"] is None and analysis.NO_CI in single["note"]
    assert not math.isnan(single["estimate"])


# ---------------------------------------------------------------- step 2: inputs and T0
def test_pick_runs_defaults_to_latest_of_each_tool(tmp_path):
    db = tmp_path / "r.db"
    save(db, simple_sites())
    ours = save(db, simple_sites())
    base = save(db, simple_sites(), tool="axe-plain")
    con = store.connect_readonly(db)
    assert analysis.pick_runs(con) == {"run": ours, "baseline": base, "wave2": None}


def test_pick_runs_without_baseline_and_with_a_second_wave(tmp_path):
    db = tmp_path / "r.db"
    w1 = save(db, simple_sites())
    w2 = save(db, simple_sites())
    con = store.connect_readonly(db)
    assert analysis.pick_runs(con, run=w1, wave2=w2) == {"run": w1, "baseline": None, "wave2": w2}
    with pytest.raises(analysis.AnalysisError, match="same run as wave 1"):
        analysis.pick_runs(con, run=w1, wave2=w1)


def test_pick_runs_refuses_unknown_or_wrong_tool_runs(tmp_path):
    db = tmp_path / "r.db"
    ours = save(db, simple_sites())
    base = save(db, simple_sites(), tool="axe-plain")
    con = store.connect_readonly(db)
    with pytest.raises(analysis.AnalysisError, match="not in this database"):
        analysis.pick_runs(con, run="run-nope")
    with pytest.raises(analysis.AnalysisError, match="made by 'axe-plain', expected 'accessaudit'"):
        analysis.pick_runs(con, run=base)
    with pytest.raises(analysis.AnalysisError, match="expected 'axe-plain'"):
        analysis.pick_runs(con, baseline=ours)
    empty = tmp_path / "e.db"
    store.connect(empty).close()
    with pytest.raises(analysis.AnalysisError, match="No AccessAudit-IN run"):
        analysis.pick_runs(store.connect_readonly(empty))


def test_baseline_with_different_pages_on_a_shared_site_is_refused_and_named(tmp_path):
    db = tmp_path / "r.db"
    save(db, simple_sites())
    other = simple_sites()
    other[2].pages = other[2].pages[:1]                            # baseline missed one page of gov1
    save(db, other, tool="axe-plain")
    with pytest.raises(analysis.AnalysisError, match=r"gov1/x \(ours only\).*same targets file"):
        analysis.pick_runs(store.connect_readonly(db))


def test_sites_not_covered_by_both_runs_are_left_out_of_t6_and_named(tmp_path):
    """Decision 2026-11-17: T6 compares only the sites both runs cover and names the others with the reason."""
    db = tmp_path / "r.db"
    ours = save(db, simple_sites())
    base = save(db, simple_sites()[:3], tool="axe-plain")         # the baseline stopped before the demo site
    con = store.connect_readonly(db)
    assert analysis.pick_runs(con)["baseline"] == base
    assert analysis.baseline_left_out(con, ours, base) == {"demo": "not in the baseline run"}
    rows = analysis.baseline_table(con, ours, base, site_label=lambda s: f"S-{s}")
    left = [r for r in rows if r["metric"].startswith("sites left out")]
    assert len(left) == 1 and left[0]["estimate"] == 1 and left[0]["n"] == 4
    assert left[0]["note"] == "S-demo: not in the baseline run"
    pages = [r for r in rows if r["part"] == "pages"][0]
    assert pages["n"] == 3                                           # fin1, fin2, gov1 home pages only
    intro = analysis.baseline_intro(rows, "refuse", False)
    assert intro[-1] == "1 site not covered by both runs is left out of this comparison and named in the table."
    full = save(db, simple_sites(), tool="axe-plain")              # a full baseline: no row, same as before
    assert not [r for r in analysis.baseline_table(store.connect_readonly(db), ours, full)
                if r["metric"].startswith("sites left out")]


def test_a_baseline_covering_no_site_is_refused(tmp_path):
    db = tmp_path / "r.db"
    save(db, simple_sites()[:2])
    save(db, simple_sites()[2:], tool="axe-plain")
    with pytest.raises(analysis.AnalysisError, match="covers none of the sites"):
        analysis.pick_runs(store.connect_readonly(db))


def test_load_sites_rebuilds_every_site_read_only(tmp_path):
    db = tmp_path / "r.db"
    run = save(db, simple_sites())
    sites = analysis.load_sites(store.connect_readonly(db), run)
    assert [s.site_id for s in sites] == ["fin1", "fin2", "gov1", "demo"]
    assert sites[1].pages[0].notes == ["Coverage: 1 frame could not be checked"]
    assert sites[0].summary["site_score"] == 80.0


def test_outputs_are_pseudonymised_by_default(monkeypatch):
    monkeypatch.delenv("ACCESSAUDIT_PSEUDONYM_KEY", raising=False)
    with pytest.raises(analysis.AnalysisError, match="Set ACCESSAUDIT_PSEUDONYM_KEY.*--named"):
        analysis.labeller()
    label = analysis.labeller(key=KEY)
    assert label("fin1") == store.pseudonym("fin1", KEY) and label("fin1").startswith("S-")
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", KEY)
    assert analysis.labeller()("fin1") == label("fin1")            # same key, same label as the export
    assert analysis.labeller(site_ids=True)("fin1") == "fin1"       # private use only


def test_sector_order_puts_protocol_groups_first():
    assert analysis.sector_order(["demo", "commercial", "regulated_finance", "zeta"]) == \
        ["regulated_finance", "commercial", "demo", "zeta"]


def test_coverage_table_counts_excluded_pages_and_notes():
    rows = {r["sector"]: r for r in analysis.coverage_table(simple_sites())}
    assert list(rows) == ["regulated_finance", "government", "demo", "all"]
    fin = rows["regulated_finance"]
    assert (fin["sites"], fin["pages"], fin["pages_ok"], fin["pages_blocked_by_protection"],
            fin["pages_with_coverage_notes"], fin["sites_without_audited_page"]) == (2, 3, 2, 1, 1, 0)
    assert rows["government"]["pages_error"] == 1
    assert rows["all"]["pages"] == 6 and rows["all"]["pages_ok"] == 4
    assert set(rows["all"]) == set(analysis.COVERAGE_COLUMNS)


# ---------------------------------------------------------------- step 3: RQ1 (T1) and RQ2 (T2)
def _page(path, score, crit=0, serious=0):
    return (path, "ok", score, [_f("image-alt", impact="critical") for _ in range(crit)]
            + [_f("label", impact="serious") for _ in range(serious)], [])


def study_sites():
    """Four finance, three government, three commercial sites with hand-checkable numbers."""
    fin = [make_site(f"fin{i}", "regulated_finance", [_page("/", sc, crit=c), _page("/b", sc, serious=1)],
                     [("Login", "/", "completed", []), ("Open account / Sign up", "/", st, [])])
           for i, (sc, c, st) in enumerate([(50.0, 1, "blocked"), (55.0, 0, "completed"), (60.0, 2, "blocked"),
                                            (65.0, 0, "not_found")], start=1)]
    gov = [make_site(f"gov{i}", "government", [_page("/", sc)]) for i, sc in enumerate([80.0, 85.0, 90.0], 1)]
    com = [make_site(f"com{i}", "commercial", [_page("/", sc)]) for i, sc in enumerate([52.0, 58.0, 62.0], 1)]
    return fin + gov + com


def _groups(sites):
    g = {}
    for s in sites:
        g.setdefault(s.sector, []).append(s.summary["site_score"])
    return g


def test_rq1_finance_numbers_match_hand_calculation():
    rows = {(r["sector"], r["metric"]): r for r in analysis.rq1_table(study_sites())}
    med = rows[("regulated_finance", "median site score (0-100)")]
    assert (med["estimate"], med["n"], med["n_unit"]) == (57.5, 4, "sites")
    assert med["ci_low"] <= 57.5 <= med["ci_high"] and "below the protocol's target of 15" in med["note"]
    crit = rows[("regulated_finance", "audited pages with a critical violation (%)")]
    assert (crit["estimate"], crit["n_unit"]) == (25.0, "sites (8 pages)")          # 2 of 8 pages
    per = rows[("regulated_finance", "critical page violations per audited page")]
    assert per["estimate"] == round(3 / 8, 2)                                        # 1 + 2 critical findings, 8 pages
    jr = rows[("regulated_finance", "keyboard journeys completed (%)")]
    # completed 5 (4 Login + 1 Sign up), blocked 2; "not_found" is not an attempt (as in scoring.site_summary)
    assert (jr["estimate"], jr["n_unit"]) == (round(100 * 5 / 7, 2), "sites (7 journeys)")


def _pdf(url, tagged=True, ok=True):
    return {"url": url, "ok": ok, "error": "" if ok else "encrypted", "pages": 2, "tagged": tagged, "marked": tagged,
            "has_text": True, "text_errors": 0, "lang_set": True, "title_set": False}


def pdf_sites():
    sites = study_sites()
    fin1, fin2, fin3 = sites[0], sites[1], sites[2]
    private_pdf = "https://fin1.test/docs/kyc-form-private.pdf"
    fin1.pages[0].documents = [_pdf(private_pdf, tagged=False), _pdf("https://fin1.test/b.pdf")]
    fin1.pages[1].documents = [_pdf(private_pdf, tagged=False)]             # same PDF linked again: counted once
    fin2.pages[0].documents = [_pdf("https://fin2.test/a.pdf"), _pdf("https://fin2.test/locked.pdf", ok=False)]
    fin3.pages[0].documents = [_pdf("https://fin3.test/a.pdf", tagged=False)]
    return sites


def test_rq1_pdf_tagging_rate_counts_each_pdf_once():
    pdf = {r["sector"]: r for r in analysis.rq1_table(pdf_sites()) if r["metric"] == "PDF tagging rate (%)"}
    fin = pdf["regulated_finance"]
    # readable PDFs: fin1 2 (1 tagged), fin2 1 (1 tagged), fin3 1 (0 tagged) -> 2 of 4 tagged
    assert (fin["estimate"], fin["n"], fin["n_unit"]) == (50.0, 3, "sites (4 PDFs)")
    assert "1 PDF could not be read and is not counted" in fin["note"]
    assert pdf["government"]["estimate"] is None and "no data" in pdf["government"]["note"]   # no PDFs there


def test_rq1_old_database_without_documents_says_so():
    pdf = [r for r in analysis.rq1_table(study_sites(), documents_stored=False) if r["metric"] == "PDF tagging rate (%)"]
    assert len(pdf) == 3 and all(r["estimate"] is None and "written before checked PDFs" in r["note"] for r in pdf)


def test_analysis_tables_never_contain_pdf_urls(tmp_path):
    run = save(tmp_path / "r.db", pdf_sites())
    sites = analysis.load_sites(store.connect_readonly(tmp_path / "r.db"), run)
    assert sum(len(p.documents) for s in sites for p in s.pages) == 6                  # every link stored and loaded back
    text = str(analysis.rq1_table(sites)) + str(analysis.rq3_table(sites)) + str(analysis.rq5_table(sites))
    assert ".pdf" not in text and "kyc-form-private" not in text


def test_rq1_sectors_without_journeys_say_no_data():
    gov = [r for r in analysis.rq1_table(study_sites())
           if r["sector"] == "government" and r["metric"] == "keyboard journeys completed (%)"][0]
    assert gov["estimate"] is None and gov["n"] == 0 and "no data" in gov["note"]


def test_rq2_exact_test_on_separated_groups():
    rows = analysis.rq2_table(_groups(study_sites()))
    assert [r["comparison"] for r in rows] == ["regulated_finance vs government", "regulated_finance vs commercial"]
    gov = rows[0]
    assert (gov["n_a"], gov["n_b"], gov["median_a"], gov["median_b"]) == (4, 3, 57.5, 85.0)
    assert (gov["U"], gov["cliffs_delta"], gov["effect"]) == (0.0, -1.0, "large")
    assert gov["p_value"] == round(2 / 35, 4)               # every finance score below every government score
    assert gov["ci_low"] <= gov["median_diff"] == -27.5 <= gov["ci_high"]


def test_rq2_holm_column_corrects_the_two_tests_together():
    rows = analysis.rq2_table(_groups(study_sites()))
    expected = holm([r["p_value"] for r in rows])
    assert [r["p_holm"] for r in rows] == [round(p, 4) for p in expected]
    assert rows[0]["p_holm"] >= rows[0]["p_value"]


def test_rq2_runs_only_the_protocol_tests():
    rows = analysis.rq2_table(_groups(study_sites()) | {"demo": [70.0, 71.0, 72.0]})
    assert len(rows) == 2 and all(r["metric"] == "site_score" for r in rows)    # no extra tests fished


def test_rq2_small_group_gives_a_note_not_a_test():
    rows = analysis.rq2_table({"regulated_finance": [50.0, 60.0], "government": [80.0]})
    assert rows[0]["p_value"] is None and rows[0]["p_holm"] is None and "at least 2 sites" in rows[0]["note"]
    assert rows[1]["n_b"] == 0 and "at least 2 sites" in rows[1]["note"]


def test_rq2_without_scipy_still_reports_delta_and_ci(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "scipy", None)           # behaves as if scipy were not installed
    monkeypatch.setitem(sys.modules, "scipy.stats", None)
    rows = analysis.rq2_table(_groups(study_sites()))
    assert all(r["U"] is None and r["p_value"] is None and r["p_holm"] is None for r in rows)
    assert rows[0]["cliffs_delta"] == -1.0 and rows[0]["ci_low"] is not None
    assert "scipy not installed" in rows[0]["note"]


def test_rq2_groups_come_from_the_database_unchanged(tmp_path):
    from accessaudit.study import groups_from_db
    run = save(tmp_path / "r.db", study_sites())
    assert groups_from_db(store.connect_readonly(tmp_path / "r.db"), run) == _groups(study_sites())


# ---------------------------------------------------------------- step 4: RQ3 (T3), RQ4 (T4, T4b), RQ5 (T5)
def test_india_rule_catalogue_matches_india_rules_py():
    import re
    from pathlib import Path
    src = (Path(analysis.__file__).parent / "india_rules.py").read_text(encoding="utf-8")
    found = dict(re.findall(r'rule_id="(IN-[A-Z]+-\d+)", source="india", outcome="(\w+)"', src))
    assert found == analysis.INDIA_RULES


def india_sites():
    return [
        make_site("fin1", "regulated_finance", [("/", "ok", 70.0, [_f("IN-LANG-01"), _f("IN-LANG-01")], []),
                                                ("/k", "ok", 70.0, [_f("IN-KYC-01", "needs_review")], [])]),
        make_site("fin2", "regulated_finance", [("/", "ok", 80.0, [], [])]),
        make_site("gov1", "government", [("/", "ok", 90.0, [_f("IN-LANG-01")], [])]),
        make_site("gov2", "government", [("/x", "error", None, [], [])]),          # no audited page: not counted
    ]


def test_rq3_prevalence_per_sector_and_overall():
    rows = {(r["sector"], r["rule_id"], r["outcome"], r["metric"]): r for r in analysis.rq3_table(india_sites())}
    site = rows[("regulated_finance", "IN-LANG-01", "violation", "sites with at least one finding (%)")]
    assert (site["estimate"], site["n"], site["ci_method"]) == (50.0, 2, "Wilson")
    per = rows[("regulated_finance", "IN-LANG-01", "violation", "findings per audited page")]
    assert (per["estimate"], per["n_unit"]) == (round(2 / 3, 2), "sites (3 pages)")
    gov = rows[("government", "IN-LANG-01", "violation", "sites with at least one finding (%)")]
    assert (gov["estimate"], gov["n"]) == (100.0, 1)                       # gov2 had no audited page
    allr = rows[("all", "IN-LANG-01", "violation", "sites with at least one finding (%)")]
    assert (allr["estimate"], allr["n"]) == (round(100 * 2 / 3, 2), 3)


def test_rq3_lists_rules_found_nowhere_and_keeps_outcomes_apart():
    rows = analysis.rq3_table(india_sites())
    captcha = [r for r in rows if r["rule_id"] == "IN-CAPTCHA-01" and r["sector"] == "all"
               and r["metric"].startswith("sites")][0]
    assert captcha["estimate"] == 0.0 and captcha["ci_high"] > 0                    # 0% is a result, with its CI
    kyc = {r["outcome"] for r in rows if r["rule_id"] == "IN-KYC-01"}
    assert kyc == {"needs_review"}                                                  # never added to violations


def journey_sites():
    crit = [_f("image-alt", impact="critical")]
    return [
        make_site("fin1", "regulated_finance", [("/", "ok", 70.0, [], []), ("/login", "ok", 60.0, crit, [])],
                  [("Login", "/", "blocked", [_f("JRN-TRAP", impact="critical")]),       # clean start page: counted
                   ("Open account / Sign up", "/login", "blocked", [_f("JRN-REACH", impact="critical")]),  # not clean
                   ("Contact / Grievance", "/", "completed", [])]),
        make_site("fin2", "regulated_finance", [("/", "ok", 80.0, [], [])],
                  [("Login", "/gone", "blocked", [_f("JRN-REACH")]),              # start page not audited
                   ("Contact / Grievance", "/", "not_found", [])]),
    ]


def test_rq4_counts_blocked_journeys_on_pages_axe_calls_clean():
    rows, listing = analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))
    r = {(x["sector"], x["metric"]): x for x in rows}
    count = r[("regulated_finance", "blocked journeys whose start page has zero axe critical violations (count)")]
    assert (count["estimate"], count["n"], count["ci_method"]) == (1, 2, "count")       # n = judgeable blocked
    assert r[("regulated_finance", "journeys blocked (count)")]["estimate"] == 3
    assert r[("regulated_finance", "journeys not found (count)")]["estimate"] == 1
    done = r[("regulated_finance", "keyboard journeys completed (%)")]
    assert (done["estimate"], done["n_unit"]) == (25.0, "sites (4 journeys)")       # 1 completed of 4 attempted
    assert listing == [{"site": "fin1", "sector": "regulated_finance", "goal": "Login",
                        "blocking_rules": "JRN-TRAP", "start_page": "/"}]


SHARE = "blocked journeys whose start page has zero axe critical violations (% of blocked journeys with an audited start page)"


def test_rq4_share_leaves_out_blocked_journeys_without_an_audited_start_page():
    # 3 blocked: 1 start page not audited, 1 clean, 1 with a critical axe violation -> 1 of 2 judgeable = 50%
    rows, _ = analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))
    r = {(x["sector"], x["metric"]): x for x in rows}
    for sector in ("regulated_finance", "all"):
        share = r[(sector, SHARE)]
        assert (share["estimate"], share["n_unit"]) == (50.0, "site (2 blocked journeys with an audited start page)")
        assert r[(sector, "blocked journeys whose start page has zero axe critical violations (count)")]["n"] == 2
        excluded = r[(sector, "blocked journeys whose start page was not audited (count)")]
        assert (excluded["estimate"], excluded["n"], excluded["ci_method"]) == (1, 3, "count")
        assert "left out of the share" in excluded["note"]


def test_rq4_share_is_not_computed_when_no_blocked_journey_can_be_judged():
    site = make_site("fin9", "regulated_finance", [("/", "ok", 70.0, [], [])],
                     [("Login", "/gone", "blocked", [_f("JRN-REACH")])])
    rows, _ = analysis.rq4_tables([site], lambda s: s, analysis.page_labeller(site_ids=True))
    r = {(x["sector"], x["metric"]): x for x in rows}
    share = r[("regulated_finance", SHARE)]
    assert share["estimate"] is None and share["n"] == 0 and "no data" in share["note"]       # never 0%
    assert r[("regulated_finance", "blocked journeys whose start page was not audited (count)")]["estimate"] == 1


def test_rq4_listing_is_pseudonymised_by_default():
    label = analysis.labeller(key=KEY)
    _, listing = analysis.rq4_tables(journey_sites(), label, analysis.page_labeller(key=KEY))
    assert listing[0]["site"] == store.pseudonym("fin1", KEY)
    assert listing[0]["start_page"] == store.page_pseudonym("fin1", "https://fin1.test/", KEY)
    assert "fin1" not in str(listing) and ".test" not in str(listing)


def _fix(state):
    base = {"kind": "attr", "attr": "alt", "value": "x", "verified": state == "verified"}
    notes = {"not_verified": "Applying this change did not make the check pass; a different fix is needed.",
             "iframe": "Element is inside an iframe or shadow DOM; fix not auto-verified.",
             "budget": "Verification budget for this page used up."}
    if state in notes:
        base["verify_note"] = notes[state]
    return base


def fix_sites():
    v = lambda st: _f("image-alt", fix=_fix(st))  # noqa: E731
    return [
        make_site("s1", "regulated_finance", [("/", "ok", 70.0, [v("verified"), v("verified"), v("not_verified"),
                                                                 _f("color-contrast")], [])]),
        make_site("s2", "government", [("/", "ok", 80.0, [v("iframe"), v("budget"), v("verified")], [])]),
    ]


def test_fix_state_separates_not_verified_from_not_attempted():
    assert analysis.fix_state(None) is None and analysis.fix_state({"axe_data": {}}) is None
    assert [analysis.fix_state(_fix(s)) for s in ("verified", "not_verified", "iframe", "budget")] == \
        ["verified", "not_verified", "not_attempted", "not_attempted"]
    dirty = {"kind": "attr", "verified": False, "verify_note": "Not verified: the page could not be restored after "
                                                               "an earlier test fix."}
    assert analysis.fix_state(dirty) == "not_attempted"
    assert analysis.fix_state({"kind": "attr", "value": "x"}) == "not_attempted"   # verification switched off


def test_rq5_shares_with_both_denominators():
    rows = {(r["rule_id"], r["metric"]): r for r in analysis.rq5_table(fix_sites())}
    allr = rows[("all rules", "verified / fixes suggested (%)")]
    assert (allr["page_violations"], allr["fix_suggested"], allr["verified"], allr["not_verified"],
            allr["not_attempted"]) == (7, 6, 3, 1, 2)
    assert allr["estimate"] == 50.0 and allr["n_unit"] == "sites (6 fixes suggested)"
    assert rows[("all rules", "verified / all page violations (%)")]["estimate"] == round(100 * 3 / 7, 2)
    cc = rows[("color-contrast", "verified / fixes suggested (%)")]
    assert cc["fix_suggested"] == 0 and cc["estimate"] is None and "no data" in cc["note"]


# ---------------------------------------------------------------- step 5: baseline (T6) and waves (T7)
def _ours_and_plain(extra_axe_in_plain=False):
    crit = lambda: _f("image-alt", impact="critical")  # noqa: E731
    ours = [make_site("fin1", "regulated_finance", [("/", "ok", 70.0, [crit(), _f("IN-LANG-01")], []),
                                                    ("/b", "ok", 80.0, [_f("IN-LANG-01")], [])],
                      [("Login", "/b", "blocked", [_f("JRN-TRAP", impact="critical")])]),
            make_site("gov1", "government", [("/", "ok", 90.0, [], [])])]
    plain = [make_site("fin1", "regulated_finance", [("/", "ok", 70.0, [crit()], []),
                                                     ("/b", "ok", 100.0, [crit()] if extra_axe_in_plain else [], [])]),
             make_site("gov1", "government", [("/", "ok", 100.0, [], [])])]
    return ours, plain


def test_baseline_table_reports_what_only_our_tool_finds(tmp_path):
    db = tmp_path / "r.db"
    ours_sites, plain_sites = _ours_and_plain()
    ours, base = save(db, ours_sites), save(db, plain_sites, tool="axe-plain")
    rows = analysis.baseline_table(store.connect_readonly(db), ours, base)
    r = {(x["part"], x["rule_id"], x["metric"]): x for x in rows}
    assert r[("validity", "", "shared axe rules give identical results (pages compared)")]["estimate"] == 3
    p100 = r[("pages", "", "pages plain axe-core scores 100 where our tool finds violations (%)")]
    assert (p100["estimate"], p100["n_unit"]) == (round(100 / 3, 2), "sites (3 pages)")      # fin1 /b
    assert r[("journeys", "", "blocked journeys on pages plain axe-core scores 100 (count)")]["estimate"] == 1
    assert r[("India-specific rules", "IN-LANG-01", "findings only our tool reports (count)")]["estimate"] == 2
    assert ".test" not in str(rows) and "fin1" not in str(rows)                     # aggregates only


def test_invalid_baseline_stops_the_analysis(tmp_path):
    db = tmp_path / "r.db"
    ours_sites, plain_sites = _ours_and_plain(extra_axe_in_plain=True)
    ours, base = save(db, ours_sites), save(db, plain_sites, tool="axe-plain")
    with pytest.raises(analysis.AnalysisError, match="not a valid comparison: shared axe rules differ on 1 pages"):
        analysis.baseline_table(store.connect_readonly(db), ours, base)


def test_baseline_pages_matching_leaves_out_the_pages_that_differ_and_all_keeps_them(tmp_path):
    db = tmp_path / "r.db"
    ours_sites, plain_sites = _ours_and_plain(extra_axe_in_plain=True)    # fin1 /b: shared axe rules differ
    ours, base = save(db, ours_sites), save(db, plain_sites, tool="axe-plain")
    con = store.connect_readonly(db)
    rows = {(x["part"], x["metric"]): x for x in analysis.baseline_table(con, ours, base, "matching")}
    ok = rows[("validity", "shared axe rules give identical results (pages compared)")]
    out = rows[("validity", "pages left out: shared axe rules differ between the runs")]
    assert (ok["estimate"], ok["n"], out["estimate"], out["n"]) == (2, 2, 1, 3)
    assert rows[("pages", "pages plain axe-core scores 100 where our tool finds violations (%)")]["n_unit"] == \
        "sites (2 pages)"                                                 # fin1 /b is not compared
    assert rows[("journeys", "blocked journeys on pages plain axe-core scores 100 (count)")]["estimate"] == 0
    rows = {(x["part"], x["metric"]): x for x in analysis.baseline_table(con, ours, base, "all")}
    ok = rows[("validity", "shared axe rules give identical results (pages compared)")]
    assert (ok["estimate"], ok["n"]) == (2, 3) and "including 1 page where" in ok["note"]
    assert rows[("pages", "pages plain axe-core scores 100 where our tool finds violations (%)")]["n_unit"] == \
        "sites (3 pages)"
    assert analysis.baseline_intro(analysis.baseline_table(con, ours, base, "matching"), "matching", False) == [
        "Primary comparison: the 2 pages where the shared axe rules gave identical results; 1 pages where they "
        "differed between the two runs are left out."]
    with pytest.raises(analysis.AnalysisError, match="use --baseline-pages matching"):
        analysis.baseline_table(con, ours, base)                          # the default still refuses
    with pytest.raises(analysis.AnalysisError, match="must be one of"):
        analysis.baseline_table(con, ours, base, "some")
    valid_ours, valid_plain = _ours_and_plain()                            # nothing differs: all three agree
    db2 = tmp_path / "v.db"
    o2, b2 = save(db2, valid_ours), save(db2, valid_plain, tool="axe-plain")
    con2 = store.connect_readonly(db2)
    assert analysis.baseline_table(con2, o2, b2, "matching") == analysis.baseline_table(con2, o2, b2, "all") == \
        analysis.baseline_table(con2, o2, b2)


def test_baseline_sensitivity_note_counts_pages_in_the_plural(tmp_path, monkeypatch):
    db = tmp_path / "r.db"
    ours_sites, plain_sites = _ours_and_plain(extra_axe_in_plain=True)
    ours, base = save(db, ours_sites), save(db, plain_sites, tool="axe-plain")
    real = analysis.compare_runs
    two = [{"site_id": "fin1", "page": "/b"}, {"site_id": "gov1", "page": "/"}]
    monkeypatch.setattr(analysis, "compare_runs", lambda *a, **k: {**real(*a, **k), "shared_axe_rule_mismatches": two})
    rows = analysis.baseline_table(store.connect_readonly(db), ours, base, "all")
    assert "including 2 pages where" in rows[0]["note"]


def test_matching_percentages_divide_by_the_matching_pages_only(tmp_path):
    """Regression (wave 1): in matching mode the per-site page counts included the left-out pages, so the
    percentages were divided by all compared pages (119) instead of the matching ones (100)."""
    db = tmp_path / "r.db"
    lang = lambda: _f("IN-LANG-01", impact="critical")  # noqa: E731  ours only: not a shared axe rule
    ours = [make_site("a1", "regulated_finance", [("/p1", "ok", 80.0, [lang()], []),      # plain 100, ours finds one
                                                  ("/p2", "ok", 90.0, [], [])]),          # shared axe rules differ
            make_site("b1", "government", [("/q", "ok", 100.0, [], [])])]
    plain = [make_site("a1", "regulated_finance", [("/p1", "ok", 100.0, [], []),
                                                   ("/p2", "ok", 90.0, [_f("image-alt")], [])]),
             make_site("b1", "government", [("/q", "ok", 100.0, [], [])])]
    o, b = save(db, ours), save(db, plain, tool="axe-plain")
    con = store.connect_readonly(db)

    def pct(mode):
        rows = {(x["part"], x["metric"]): x for x in analysis.baseline_table(con, o, b, mode)}
        return (rows[("pages", "pages plain axe-core scores 100 where our tool finds violations (%)")],
                rows[("pages", "pages with a critical violation found only by our tool (%)")])
    p100, crit = pct("matching")
    assert (p100["estimate"], crit["estimate"]) == (50.0, 50.0)          # 1 of the 2 matching pages, not 1 of 3
    assert p100["n_unit"] == "sites (2 pages)" and p100["n"] == 2
    p100, crit = pct("all")
    assert (p100["estimate"], crit["estimate"]) == (round(100 / 3, 2), round(100 / 3, 2))   # all 3 pages
    assert p100["n_unit"] == "sites (3 pages)"


def test_no_baseline_leaves_the_comparison_out(tmp_path):
    db = tmp_path / "r.db"
    ours_sites, plain_sites = _ours_and_plain(extra_axe_in_plain=True)
    ours, base = save(db, ours_sites), save(db, plain_sites, tool="axe-plain")
    con = store.connect_readonly(db)
    assert analysis.pick_runs(con, no_baseline=True) == {"run": ours, "baseline": None, "wave2": None}
    assert analysis.pick_runs(con)["baseline"] == base                    # default unchanged: the latest baseline
    with pytest.raises(analysis.AnalysisError, match="not both"):
        analysis.pick_runs(con, baseline=base, no_baseline=True)
    assert analysis.baseline_intro(None, "refuse", True) == [
        "The comparison with plain axe-core was left out of this analysis, so it is not shown."]


def test_waves_table_keeps_the_four_counts_apart(tmp_path):
    db = tmp_path / "r.db"
    w1 = save(db, [make_site("fin1", "regulated_finance", [("/", "ok", 60.0, [_f("image-alt"), _f("label")], [])],
                             [("Login", "/", "blocked", [_f("JRN-TRAP")])]),
                   make_site("gov1", "government", [("/", "ok", 80.0, [], []), ("/x", "ok", 80.0, [], [])])])
    w2 = save(db, [make_site("fin1", "regulated_finance", [("/", "ok", 75.0, [_f("label")], [])],
                             [("Login", "/", "completed", [])]),
                   make_site("gov1", "government", [("/", "ok", 84.0, [], []), ("/x", "error", None, [], [])])])
    rows = analysis.waves_table(store.connect_readonly(db), w1, w2)
    r = {(x["part"], x["outcome"], x["metric"]): x for x in rows}
    assert r[("findings", "violation", "fixed (count)")]["estimate"] == 1
    assert r[("findings", "violation", "persisting (count)")]["estimate"] == 1
    assert r[("findings", "violation", "new (count)")]["estimate"] == 0
    assert r[("findings", "violation", "persisting moved (count)")]["estimate"] == 0
    assert r[("journeys", "", "journeys fixed (count)")]["estimate"] == 1
    assert r[("pages", "", "pages not audited in both waves (count)")]["estimate"] == 1
    med = r[("site score", "", "median change in site score (wave 2 - wave 1)")]
    assert (med["estimate"], med["n"]) == (round(statistics.median([15.0, 4.0]), 2), 2)
    assert all(x["ci_method"] in ("count",) or x["ci_method"].startswith("bootstrap") for x in rows)
    assert not any("p" == k or "p_value" in k for x in rows for k in x)            # descriptive only (D5)



# ---------------------------------------------------------------- review fix 2: plurals
def test_one_unit_is_singular_everywhere():
    assert analysis.plural(1, "sites") == "site" and analysis.plural(1, "PDFs") == "PDF"
    assert analysis.plural(1, "journeys") == "journey" and analysis.plural(0, "sites") == "sites"
    one = analysis.bootstrap_row("x", [(1, 1)], analysis._ratio, n_items=1, item_unit="journeys")
    assert one["n_unit"] == "site (1 journey)" and "n = 1 site," in one["note"]
    assert analysis.wilson_row("x", 1, 1)["n_unit"] == "site"
    assert analysis._count_row("x", 1, 1, "blocked journeys")["n_unit"] == "blocked journey"
    two = analysis.bootstrap_row("x", [(1, 1), (0, 1)], analysis._ratio, n_items=2, item_unit="PDFs")
    assert two["n_unit"] == "sites (2 PDFs)"


def test_every_unit_the_tables_print_has_a_singular(tmp_path):
    import re
    path = tmp_path / "all.db"
    ours, plain = _ours_and_plain()
    w1 = save(path, ours)
    base = save(path, plain, tool="axe-plain")
    w2 = save(path, _ours_and_plain()[0])
    con = store.connect_readonly(path)
    sites = analysis.load_sites(con, w1)
    rows = (analysis.rq1_table(pdf_sites()) + analysis.rq3_table(india_sites())
            + analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))[0]
            + analysis.rq5_table(fix_sites()) + analysis.baseline_table(con, w1, base) + analysis.waves_table(con, w1, w2)
            + analysis.rq1_table(sites))
    for r in rows:
        unit = re.sub(r" \(\d+ (.+)\)$", "", r["n_unit"])
        inner = re.search(r"\(\d+ (.+)\)$", r["n_unit"])
        for u in [unit] + ([inner.group(1)] if inner else []):
            assert u in analysis.SINGULAR or u in analysis.SINGULAR.values(), u



# ---------------------------------------------------------------- review fix 3: zero-width intervals
def test_zero_width_interval_is_explained():
    same = analysis.bootstrap_row("x", [(1, 1), (2, 2), (3, 3)], lambda u: analysis._ratio(u, 100))
    assert (same["estimate"], same["ci_low"], same["ci_high"]) == (100.0, 100.0, 100.0)
    assert same["note"].endswith(analysis.ZERO_WIDTH)
    varied = analysis.bootstrap_row("x", [(0, 1), (1, 1), (1, 2)], lambda u: analysis._ratio(u, 100))
    assert varied["ci_low"] < varied["ci_high"] and analysis.ZERO_WIDTH not in varied["note"]
    single = analysis.bootstrap_row("x", [(1, 1)], lambda u: analysis._ratio(u, 100))
    assert analysis.ZERO_WIDTH not in single["note"] and analysis.NO_CI in single["note"]   # n < 2 says that instead


def test_zero_width_note_reaches_t1():
    rows = {(r["sector"], r["metric"]): r for r in analysis.rq1_table(study_sites())}
    serious = rows[("regulated_finance", "serious page violations per audited page")]   # every site: 1 of 2 pages
    assert (serious["ci_low"], serious["ci_high"]) == (0.5, 0.5) and analysis.ZERO_WIDTH in serious["note"]



# ---------------------------------------------------------------- review fix 4: interval method in captions
def test_interval_column_is_short_and_explained_once_per_caption():
    rows = (analysis.rq1_table(pdf_sites()) + analysis.rq3_table(india_sites()) + analysis.rq5_table(fix_sites())
            + analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))[0])
    assert {r["ci_method"] for r in rows} <= {"bootstrap", "Wilson", "count", ""}
    cap = analysis.interval_caption(analysis.rq3_table(india_sites()))
    assert cap == (f"Interval: bootstrap = {analysis.INTERVAL_METHODS['bootstrap']}; "
                   f"Wilson = {analysis.INTERVAL_METHODS['Wilson']}.")              # each method once, fixed order
    assert analysis.interval_caption([{"ci_method": "count"}]) == "Interval: count = a plain count, no interval."
    assert analysis.interval_caption([]) == ""



def test_zero_width_note_uses_the_exact_limits_not_the_rounded_ones(monkeypatch):
    monkeypatch.setattr(analysis, "bootstrap_ci", lambda units, stat: (4.002, 4.001, 4.004))
    close = analysis.bootstrap_row("x", [1, 2, 3], None)
    assert (close["ci_low"], close["ci_high"]) == (4.0, 4.0)              # display the same at 2 decimals ...
    assert analysis.ZERO_WIDTH not in close["note"]                       # ... but differ, so no note
    monkeypatch.setattr(analysis, "bootstrap_ci", lambda units, stat: (4.0, 4.0, 4.0))
    assert analysis.ZERO_WIDTH in analysis.bootstrap_row("x", [1, 2, 3], None)["note"]


# ---------------------------------------------------------------- V1: headline findings from the tables
def _heads(t1=None, t2=None, t3=None):
    t4, _ = analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))
    return analysis.headlines(t1 if t1 is not None else analysis.rq1_table(study_sites()),
                              t2 if t2 is not None else analysis.rq2_table(_groups(study_sites())),
                              t3 if t3 is not None else analysis.rq3_table(india_sites()), t4,
                              analysis.rq5_table(fix_sites()))


def test_headlines_use_the_table_values_exactly():
    t1, t2 = analysis.rq1_table(study_sites()), analysis.rq2_table(_groups(study_sites()))
    h = {x["rq"]: " ".join(x["lines"]) for x in _heads(t1, t2)}
    med = [r for r in t1 if r["sector"] == "regulated_finance" and r["metric"] == "median site score (0-100)"][0]
    num = analysis.num                                    # review fix 4: one decimal, p three
    assert f"median site score {num(med['estimate'])} (95% CI {num(med['ci_low'])} to {num(med['ci_high'])}), n = 4 sites" in h["RQ1"]
    for r in t2:
        assert f"median difference {num(r['median_diff'])}" in h["RQ2"] and f"Holm-adjusted p {num(r['p_holm'], 'p_holm')}" in h["RQ2"]
    assert "2 of 7 India rules were found" in h["RQ3"] and "IN-LANG-01 (violation): 66.7% of sites" in h["RQ3"]
    assert h["RQ4"].startswith("1 blocked keyboard journey started") and "1 blocked journey had no audited start page and is not counted" in h["RQ4"]
    assert h["RQ5"] == "50.0% of suggested fixes were verified (95% CI 33.3 to 66.7), n = 2 sites (6 fixes suggested)."


def test_headlines_change_when_the_table_changes():
    t1 = analysis.rq1_table(study_sites())
    for r in t1:
        if r["sector"] == "regulated_finance" and r["metric"] == "median site score (0-100)":
            r["estimate"] = 12.34
    assert "median site score 12.3" in _heads(t1=t1)[0]["lines"][0]          # nothing is typed in


def test_headlines_say_not_computed_instead_of_inventing():
    t1 = [r for r in analysis.rq1_table(study_sites()) if r["sector"] != "regulated_finance"]
    assert _heads(t1=t1)[0]["lines"] == ["Regulated finance, median site score: no data in this run."]
    t2 = analysis.rq2_table({"regulated_finance": [50.0], "government": [80.0]})
    assert all(line.endswith("not computed: needs at least 2 sites per group; the study protocol targets at least 15 "
                             "per group.") for line in _heads(t2=t2)[1]["lines"])
    assert all(not line.endswith(".).") for line in _heads(t2=t2)[1]["lines"])           # one full stop, not two
    none_found = analysis.rq3_table([s for s in india_sites() if s.site_id == "fin2"])
    assert _heads(t3=none_found)[2]["lines"][0].startswith("None of the 7 India rules was found")


def test_headlines_never_use_causal_wording():
    text = " ".join(line for h in _heads() for line in h["lines"]).lower()
    for word in ("caused", "because of", "due to", "leads to", "results in"):
        assert word not in text
    assert text.count("an association, not a cause") == 2



def _nested_brackets(text: str) -> bool:
    depth = 0
    for ch in text:
        depth += ch == "("
        if depth > 1:
            return True
        depth -= ch == ")"
    return False


def test_headlines_never_nest_brackets_or_use_ge_signs():
    t2_small = analysis.rq2_table({"regulated_finance": [50.0], "government": [80.0]})
    no_finance = [r for r in analysis.rq1_table(study_sites()) if r["sector"] != "regulated_finance"]
    t1_missing = [{**r, "estimate": None, "note": "n = 1 site (only one) >= nothing."} if
                  r["metric"] == "median site score (0-100)" and r["sector"] == "regulated_finance" else r
                  for r in analysis.rq1_table(study_sites())]
    for heads in (_heads(), _heads(t2=t2_small), _heads(t1=no_finance), _heads(t1=t1_missing)):
        for line in (line for h in heads for line in h["lines"]):
            assert not _nested_brackets(line) and ">=" not in line, line
    rq1 = _heads(t1=t1_missing)[0]["lines"][0]
    assert rq1 == "Regulated finance, median site score: not computed: n = 1 site; only one at least nothing."


def test_rq3_headline_leads_with_a_barrier_and_names_advisory_rules_apart():
    """Review fix 5: an advisory rule is never "the most common barrier"; it gets its own advisory sentence."""
    t3 = analysis.rq3_table(india_sites())
    for r in t3:
        if r["sector"] == "all" and r["rule_id"] == "IN-STMT-01" and r["metric"] == "sites with at least one finding (%)":
            r.update(estimate=90.0, ci_low=50.0, ci_high=99.0)
    lines = analysis.headlines_from(analysis.headline_figures([], [], t3, [], []))[2]["lines"]
    assert lines[0].startswith("The most common India-specific barrier is IN-LANG-01 (violation): 66.7% of sites")
    assert lines[-1].startswith("Advisory, beyond WCAG 2.1 AA: IN-STMT-01 (accessibility statement) was found on "
                                "90.0% of sites (95% CI 50.0 to 99.0)")
    assert not any("IN-STMT-01" in line for line in lines[:-1])
