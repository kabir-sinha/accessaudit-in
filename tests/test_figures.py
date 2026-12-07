"""B6 figures: accessible SVG built from the analysis tables (synthetic data only, no browser)."""
import re
import xml.etree.ElementTree as ET

import pytest

from accessaudit import analysis, figures, theme
from accessaudit.fixes import contrast
from test_analysis import _groups, fix_sites, india_sites, journey_sites, study_sites

SVG = "{http://www.w3.org/2000/svg}"


def _all_figures(standalone=False):
    sites = study_sites()
    t1 = analysis.rq1_table(sites)
    scores = {}
    for s in sites:
        scores.setdefault(s.sector, []).append(s.summary["site_score"])
    t4, _ = analysis.rq4_tables(journey_sites(), lambda s: s, analysis.page_labeller(site_ids=True))
    t7 = [{"part": "site score", "outcome": "", "metric": "median change in site score (wave 2 - wave 1)",
           "estimate": 9.5, "ci_low": 4.0, "ci_high": 15.0, "n": 2, "n_unit": "sites", "ci_method": "bootstrap", "note": ""}]
    return {"f1": (figures.f1_site_scores(t1, scores, standalone), t1),
            "f2": (figures.f2_sector_comparison(analysis.rq2_table(_groups(sites)), standalone), None),
            "f3": (figures.f3_india_rules(analysis.rq3_table(india_sites()), standalone), None),
            "f4": (figures.f4_journeys(t4, standalone), t4),
            "f5": (figures.f5_fix_verification(analysis.rq5_table(fix_sites()), standalone), None),
            "f6": (figures.f6_score_change(t7, standalone), t7)}


@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("cls", list(figures.FIG_CLASSES))
def test_figure_colours_meet_contrast_in_both_themes(scheme, cls):
    tok, need = figures.FIG_CLASSES[cls]
    t = theme.TOKENS[scheme]
    for bg in ("surface", "bg"):
        assert contrast(t[tok], t[bg]) >= need, (cls, scheme, bg)


@pytest.mark.parametrize("fid", ["f1", "f2", "f3", "f4", "f5", "f6"])
def test_every_figure_is_well_formed_and_labelled(fid):
    svg, _ = _all_figures()[fid]
    root = ET.fromstring(svg)
    assert root.get("role") == "img" and root.get("aria-labelledby") == f"{fid}-title {fid}-desc"
    assert root.find(f"{SVG}title").get("id") == f"{fid}-title" and root.find(f"{SVG}title").text
    desc = root.find(f"{SVG}desc")
    assert desc.get("id") == f"{fid}-desc" and len(desc.text) > 40
    used = set(re.findall(r'class="(fig-[\w-]+)"', svg))
    assert used <= set(figures.FIG_CLASSES)                      # every colour comes from a tested class
    assert "fill=\"#" not in svg and "stroke=\"#" not in svg      # no hard-coded colour


def test_inline_figures_carry_no_style_and_standalone_ones_carry_both_themes():
    inline, standalone = _all_figures()["f1"][0], _all_figures(standalone=True)["f1"][0]
    assert "<style>" not in inline
    assert "@media (prefers-color-scheme: dark)" in standalone
    assert theme.TOKENS["light"]["accent"] in standalone and theme.TOKENS["dark"]["accent"] in standalone
    ET.fromstring(standalone)


def test_figure_text_matches_its_table():
    svg, t1 = _all_figures()["f1"]
    for r in t1:
        if r["metric"] == "median site score (0-100)":
            assert f"median {figures.ci_text(r).split(', n =')[0]}" in svg       # same words as the table
            assert f"n = {r['n']} {r['n_unit']}" in svg                           # n stated in the description
    svg4, t4 = _all_figures()["f4"]
    blocked = [r for r in t4 if r["sector"] == "regulated_finance" and r["metric"] == "journeys blocked (count)"][0]
    assert f"blocked {blocked['estimate']}" in svg4


def test_missing_estimates_say_not_computed_never_zero():
    rows = [{"label": "IN-KYC-01", "estimate": None, "ci_low": None, "ci_high": None, "n": 0, "n_unit": "sites",
             "note": "no data"}]
    svg = figures.estimate_chart("fx", "Test", rows)
    assert "not computed: no data" in svg and "<circle" not in svg


def test_untrusted_labels_are_escaped():
    rows = [{"label": "<script>x</script>", "estimate": 5.0, "ci_low": 1.0, "ci_high": 9.0, "n": 3, "n_unit": "sites"}]
    svg = figures.estimate_chart("fx", "T & <b>", rows)
    assert "<script>" not in svg and "&lt;script&gt;" in svg
    ET.fromstring(svg)


def test_ci_text_wording():
    row = {"estimate": 57.5, "ci_low": 50.0, "ci_high": 65.0, "n": 4, "n_unit": "sites"}
    assert figures.ci_text(row) == "57.5 (95% CI 50.0 to 65.0), n = 4 sites"          # one decimal (review fix 4)
    assert figures.ci_text({**row, "ci_low": None, "ci_high": None}) == "57.5 (no CI: n < 2), n = 4 sites"


# ---------------------------------------------------------------- V4: keyboard journey paths
def _journey(status, n, rules=(), goal="Login"):
    return {"goal": goal, "status": status, "steps": [{"index": i + 1, "role": "link", "name": f"Item {i + 1}",
                                                       "selector": f"#s{i}", "note": ""} for i in range(n)],
            "findings": [{"rule_id": r} for r in rules]}


@pytest.mark.parametrize("status,rules,kind,stop", [
    ("completed", (), "goal", 3), ("blocked", ("JRN-TRAP",), "stuck", 3), ("blocked", ("JRN-LABEL",), "mislabelled", 3),
    ("blocked", ("JRN-NAME", "JRN-REACH"), "not_reached", None), ("not_found", (), "not_found", None),
    ("error", (), "error", None)])
def test_journey_markers_read_the_stored_outcome(status, rules, kind, stop):
    assert figures.journey_markers(_journey(status, 3, rules)) == {"kind": kind, "stop": stop}


def test_journey_path_draws_every_stop_with_a_word_for_the_end():
    svg = figures.journey_path(_journey("blocked", 3, ("JRN-TRAP",)), "jp-t")
    root = ET.fromstring(svg)
    assert root.get("role") == "img" and root.get("aria-labelledby") == "jp-t-title jp-t-desc"
    assert root.find(f"{SVG}title").text == "Keyboard path for Login: 3 Tab stops, stuck here (keyboard trap) at stop 3"
    assert "1 link Item 1" in root.find(f"{SVG}desc").text
    assert len(root.findall(f"{SVG}circle")) == 2 and len(root.findall(f"{SVG}rect")) == 1    # the stuck stop is a square
    assert ">stuck<" in svg and "fill=\"#" not in svg and "stroke=\"#" not in svg
    goal = figures.journey_path(_journey("completed", 2), "jp-g")
    assert ">goal<" in goal and 'class="jpath-goal"' in goal
    missing = figures.journey_path(_journey("blocked", 4, ("JRN-REACH",)), "jp-r")
    assert "goal not reached by Tab" in missing


def test_long_journeys_draw_the_first_stops_and_the_last(monkeypatch):
    svg = figures.journey_path(_journey("blocked", 45, ("JRN-TRAP",)), "jp-l", max_stops=30)
    root = ET.fromstring(svg)
    numbers = [t.text for t in root.findall(f"{SVG}text") if t.get("class") == "jpath-num"]
    assert len(numbers) == 30 and numbers[-1] == "45" and numbers[-2] == "29" and "+15 more" in svg
    assert "45 Tab stops" in root.find(f"{SVG}title").text


def test_journey_path_is_empty_without_steps_and_escapes_names():
    assert figures.journey_path(_journey("error", 0), "jp-e") == ""
    j = _journey("completed", 1, goal="<b>Login</b>")
    j["steps"][0]["role"] = "<script>"
    svg = figures.journey_path(j, "jp-x")
    assert "<script>" not in svg and "&lt;b&gt;Login" in svg
    ET.fromstring(svg)
