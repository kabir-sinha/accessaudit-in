"""N1: numbers.json is the only source of the headline figures in report.html and analysis.html.
Made-up .test sites and synthetic databases only."""
import csv
import hashlib
import json
import re
from pathlib import Path

import pytest

from accessaudit import analysis, config, numbers, store
from accessaudit.report import render_html, report_numbers, write_reports
from test_analysis_output import KEY, _db_with_everything
from test_report import _site

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "accessaudit" / "templates"


@pytest.fixture(scope="module")
def analysed(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("numbers")
    db, w1, base, w2 = _db_with_everything(tmp)
    analysis.run_analysis(db, tmp / "o", run=w1, baseline=base, wave2=w2, key=KEY, baseline_pages="all")
    return db, tmp / "o", w1


def _csv_rows(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _same(cell: str, value) -> bool:
    if value is None:
        return cell == ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return cell != "" and float(cell) == float(value)
    return cell == str(value)


# ---------------------------------------------------------------- provenance
def test_numbers_file_records_run_database_commit_and_rules(analysed):
    db, out, w1 = analysed
    n = json.loads((out / "numbers.json").read_text(encoding="utf-8"))
    assert n["schema"] == numbers.SCHEMA and n["kind"] == "analysis" and n["pseudonymised"]
    assert n["results_db_sha256"] == hashlib.sha256(db.read_bytes()).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{40}(\+modified)?|unknown", n["code_commit"])
    assert n["rules_version"]["axe_core"] and re.fullmatch(r"[0-9a-f]{12}", n["rules_version"]["rules_sha256"])
    assert n["rules_version"]["rules_version"] == "1.0"     # the run recorded no version (as wave 1): 1.0
    assert n["run"] == {"run_id": None, "run_ref": "R-" + store.pseudonym(w1, KEY)[2:]}      # keyed, no clock time
    assert w1 not in json.dumps(n)
    assert n["alpha"] == config.ALPHA


def test_private_analysis_records_the_run_id(tmp_path):
    db, w1, base, w2 = _db_with_everything(tmp_path)
    analysis.run_analysis(db, tmp_path / "p", run=w1, baseline=base, site_ids=True, baseline_pages="all")
    assert json.loads((tmp_path / "p" / "numbers.json").read_text())["run"]["run_id"] == w1


def test_rules_version_changes_with_a_rule_module(monkeypatch):
    from accessaudit import ruleset
    before = numbers.rules_version()["rules_sha256"]
    monkeypatch.setattr(ruleset, "RULE_FILES", ruleset.RULE_FILES[:-1])
    assert numbers.rules_version()["rules_sha256"] != before


# ---------------------------------------------------------------- the figures match the tables
def test_every_headline_figure_matches_its_table_row(analysed):
    _, out, _ = analysed
    figs = json.loads((out / "numbers.json").read_text(encoding="utf-8"))["figures"]
    sourced = {k: f for k, f in figs.items() if "source" in f}
    assert len(sourced) >= 15
    for fid, f in sourced.items():
        rows = _csv_rows(out / "tables" / f"{f['source']['table']}.csv")
        match = [r for r in rows if all(r[c] == str(v) for c, v in f["source"]["match"].items())]
        assert len(match) == 1, fid
        cols = {"estimate": "estimate", "ci_low": "ci_low", "ci_high": "ci_high", **f["source"].get("columns", {})}
        for field, col in cols.items():
            assert _same(match[0][col], f[field]), (fid, field, match[0][col], f[field])
        if "n" in match[0]:
            assert _same(match[0]["n"], f["n"]), fid
    for k in ("rq1.median_site_score.regulated_finance", "rq2.government", "rq4.blocked_on_clean_page",
              "rq5.fixes_verified", "baseline.plain_100_ours_finds", "waves.median_score_change"):
        assert k in figs, k
    for f in figs.values():
        assert set(numbers.FIGURE_KEYS) <= set(f)


def test_page_shows_the_headlines_written_from_numbers_json(analysed):
    import html as htmlmod
    _, out, _ = analysed
    figs = json.loads((out / "numbers.json").read_text(encoding="utf-8"))["figures"]
    page = htmlmod.unescape((out / "analysis.html").read_text(encoding="utf-8"))
    for h in analysis.headlines_from(figs):
        for line in h["lines"]:
            assert line in page


def test_headlines_follow_numbers_json_not_the_tables(analysed):
    _, out, _ = analysed
    figs = json.loads((out / "numbers.json").read_text(encoding="utf-8"))["figures"]
    figs["rq5.fixes_verified"]["estimate"] = 12.34
    assert analysis.headlines_from(figs)[-1]["lines"][0].startswith("12.3% of suggested fixes were verified")


# ---------------------------------------------------------------- report.html
def test_report_writes_numbers_json_and_the_page_shows_its_figures(tmp_path):
    paths = write_reports([_site()], tmp_path, "N1", delay=0, key="test-key-only")
    n = json.loads(Path(paths["numbers"]).read_text(encoding="utf-8"))
    assert n["kind"] == "report" and n["figures"]["violations"]["estimate"] == 1
    assert n["figures"]["median_site_score"]["estimate"] == 80.1
    assert "80.1<small> / 100</small>" in Path(paths["html"]).read_text(encoding="utf-8")


def test_report_page_uses_only_the_numbers_it_is_given():
    site = _site()
    n = numbers.round_trip(report_numbers([site]))
    n["figures"]["violations"]["estimate"] = 4321
    n["figures"]["median_site_score"]["estimate"] = 12.3
    html = render_html([site], "Given numbers", numbers=n)
    assert "4321" in html and "12.3<small> / 100</small>" in html


# ---------------------------------------------------------------- no hand-typed headline numbers
# Numbers a template may type: standard and licence versions, the score scale, the confidence level, a contrast
# ratio's ":1", an HTTP status, a wave number. Anything else in visible template text must come from data.
ALLOWED_IN_TEMPLATES = [
    r"WCAG 2\.[12]", r"IS 17802", r"EN 301 549", r"MPL-2\.0", r"GIGW 3\.0", r"\b95% (?:CI|confidence|bootstrap|interval)",
    r"Wilson 95%", r"/ ?100\b", r"\b100 ×", r"out of 100", r"0[–-]100", r"\b100 (?:means|=)", r"Error 404", r":1\b",
    r"Wave [12]\b", r"\b9\.(?=&lt;|<)", r"RQ[1-5]", r"\b200 ?%", r"\b320 ?px",
]
NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?:\s?%)?")


def visible_template_text(text: str) -> str:
    text = re.sub(r"\{#.*?#\}|\{\{.*?\}\}|\{%.*?%\}", " ", text, flags=re.S)       # template expressions
    text = re.sub(r"<(style|script)\b.*?</\1>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<[^>]*>", " ", text)                                         # tags and attributes
    for allowed in ALLOWED_IN_TEMPLATES:
        text = re.sub(allowed, " ", text)
    return text


def test_no_template_types_a_number_in_visible_text():
    for f in sorted(TEMPLATES.rglob("*.j2")):
        for n, line in enumerate(visible_template_text(f.read_text(encoding="utf-8")).splitlines(), start=1):
            assert not NUMBER.search(line), f"{f.relative_to(ROOT)}: hand-typed number in {line.strip()!r}"


def test_template_number_check_catches_a_typed_figure():
    assert NUMBER.search(visible_template_text("<p>Median site score 72.5 / 100</p>"))
    assert NUMBER.search(visible_template_text("<li>12 of 26 blocked journeys</li>"))
    assert not NUMBER.search(visible_template_text("<p>{{ fig.estimate }} / 100, WCAG 2.1 AA, 95% CI</p>"))


# Docs: a line that names a headline measure must not state a result for it, except in a worked example on the demo
# site (the question line says so). Study results live only in numbers.json and the tables, never in prose.
HEADLINE_PHRASES = ("median site score", "site score", "suggested fixes", "fixes were verified", "verified fix",
                    "blocked keyboard journey", "blocked journey", "plain axe-core scores 100", "only by our tool",
                    "only in ours", "india rules were found", "pages with a critical violation", "journeys completed",
                    "median difference", "cliff's delta", "holm-adjusted")
RESULT = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s?%(?! (?:CI|confidence|bootstrap|interval))|(?<![\w.])\d+\.\d+(?!\w|\.\d)"
                    r"|\b\d+ of \d+\b")


def docs_hits(text: str) -> list[str]:
    hits, question = [], ""
    for line in text.splitlines():
        if line.startswith(("**Q:", "#")):        # a worked example lasts until the next question or heading
            question = line.lower()
        if "worked example" in question:
            continue
        if any(p in line.lower() for p in HEADLINE_PHRASES) and RESULT.search(line):
            hits.append(line.strip())
    return hits


def _without_generated_results(text: str) -> str:
    """README's highlights and results blocks are exempt only because test_readme_results_are_generated_from_numbers_json
    proves they are the generator's output for the committed numbers files, not typed by hand."""
    for a, b in ((numbers.README_START, numbers.README_END), (numbers.HIGHLIGHTS_START, numbers.HIGHLIGHTS_END)):
        if a in text:
            start, end = text.index(a), text.index(b) + len(b)
            text = text[:start] + text[end:]
    return text


def test_docs_state_no_headline_result_by_hand():
    import subprocess
    tracked = subprocess.run(["git", "ls-files", "docs", "README.md"], cwd=ROOT, check=True, capture_output=True,
                             text=True).stdout.split()                     # published documents only
    files = [ROOT / f for f in tracked if f.endswith(".md")]
    for f in files:
        if f.is_file():
            assert docs_hits(_without_generated_results(f.read_text(encoding="utf-8"))) == [], f.relative_to(ROOT)


def _committed_results() -> dict:
    return {k: json.loads((ROOT / v).read_text(encoding="utf-8")) for k, v in numbers.README_RESULTS.items()}


def test_readme_results_are_generated_from_numbers_json():
    """The README's results are exactly readme_block() of the committed files in docs/results/ (pseudonymised: no
    run id, no site); regenerate with numbers.update_readme("README.md") after a new analysis."""
    files = _committed_results()
    for name, nums in files.items():
        assert nums["pseudonymised"] and nums["run"]["run_id"] is None and nums["kind"] == "analysis", name
        assert all((nums.get(k) or {}).get("run_id") is None for k in ("baseline_run", "wave2_run")), name
    assert files["rerun"]["results_db_sha256"] == files["rerun_rules11"]["results_db_sha256"]   # one paired run
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    block = numbers.readme_block(files["wave1"], files["rerun"], files["rerun_rules11"])
    assert block in readme
    assert numbers.highlights_block(files["wave1"]) in readme
    assert docs_hits(block)          # it does state results, so the exemption above matters
    for stale in ("working " + "name", "Proto" + "type 1", "31 Oct 2026", "academic " + "evaluation"):
        assert stale not in readme, stale


def test_readme_states_the_limitation_and_has_no_credits_or_origin_line():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert ("Automated rules cover a subset of WCAG 2.1 success criteria; scores reflect detectable barriers, not "
            "conformance (see the study protocol).") in readme
    assert readme.count("<!--") == 4 and "credits: pending" not in readme   # only the two generated regions' markers
    assert "## Credits" not in readme and "#credits" not in readme
    assert "Not accepting external contributions at this time." in readme
    assert "B.Tech" not in readme and "final-year" not in readme
    assert not re.search(r"\b\d+ tests\b", readme)            # the CI badge, never a test count that goes stale
    assert "non-compliant" not in readme.lower()
    for doc in ("SECURITY.md", "docs/privacy.md", "docs/README.md", "NOTICE", "CHANGELOG.md", "CITATION.cff"):
        assert f"]({doc})" in readme or f"`{doc}`" in readme, doc
        assert (ROOT / doc).is_file(), doc


def test_readme_rules_note_names_only_the_figures_that_change():
    files = _committed_results()
    assert numbers._readme_rules_note(files["rerun"], files["rerun_rules11"]) == (
        "With rules 1.1 on the same page loads, only the placeholder-label share changes (46.0% → 51.4%); every "
        "other figure in this table is identical.")
    assert numbers._readme_rules_note(files["rerun"], files["rerun"]) == (
        "With rules 1.1 on the same page loads, every figure in this table is identical.")
    assert set(numbers.README_SHORT) == {key for key, _, _ in numbers.README_ROWS}   # any row can be named


def test_readme_placeholder_row_fails_if_the_most_common_rule_is_not_in_form_01():
    files = _committed_results()
    assert all(numbers._most_common_rule(n) == "IN-FORM-01" for n in files.values())
    other = json.loads(json.dumps(files["wave1"]))
    other["figures"]["rq3.most_common"]["label"] = "sites with at least one IN-LANG-01 finding"
    with pytest.raises(ValueError, match="IN-LANG-01"):
        numbers.readme_block(other, files["rerun"], files["rerun_rules11"])


def test_readme_headline_names_the_journey_finding_only_when_there_is_one():
    files = _committed_results()
    head = numbers._readme_headline(files["wave1"])
    assert head == ("In wave 1, automated checks detected a critical violation on 47.4% of audited regulated-finance "
                    "pages, and keyboard-only journeys found barriers on pages a standard checker rated free of "
                    "critical problems.")
    none = json.loads(json.dumps(files["wave1"]))
    none["figures"]["rq4.blocked_on_clean_page"]["estimate"] = 0
    assert numbers._readme_headline(none).endswith("regulated-finance pages.")
    assert "confirm" not in head and "non-compliant" not in head


def test_readme_highlights_come_from_numbers_json_and_the_rule_list():
    from accessaudit import ruleset
    wave1 = _committed_results()["wave1"]
    block = numbers.highlights_block(wave1)
    assert f"**{len(ruleset.OWN_RULES)} checks beyond axe-core**" in block
    assert f"found {wave1['figures']['rq4.blocked_on_clean_page']['estimate']} blocked tasks" in block
    no_fixes = json.loads(json.dumps(wave1))
    del no_fixes["figures"]["rq5.fixes_verified"]
    assert "fixes verified" not in numbers.highlights_block(no_fixes)            # no source: the line is left out


def test_readme_block_without_a_rerun_shows_wave_1_only():
    block = numbers.readme_block(_committed_results()["wave1"])
    assert "| Measure | Wave 1 (primary) |\n" in block and "Re-run" not in block and "Rules 1.1" not in block


def test_docs_check_catches_a_typed_result():
    assert docs_hits("Regulated finance had a median site score of 61.5.")
    assert docs_hits("12.0% of pages plain axe-core scores 100 where ours finds violations")
    assert not docs_hits("The site score is the median page score (95% CI by bootstrap).")
    assert not docs_hits("**Q: How is it computed? (worked example on the demo site)**\nThe site score is 84.8.")


# ---------------------------------------------------------------- U1: the verdict box
JARGON = ("CI", "Cliff", "Holm", "Mann", "bootstrap", "Wilson", "delta", "p =", "p-value", "median")


def _verdict(html: str) -> list[str]:
    import html as htmlmod
    box = re.search(r'<section class="card verdict" aria-labelledby="verdict-h">(.*?)</section>', html, flags=re.S)
    assert box, "no verdict box"
    return [htmlmod.unescape(p) for p in re.findall(r"<p>(.*?)</p>", box.group(1), flags=re.S)]


def _plain(sentences: list[str]) -> None:
    assert len(sentences) == 4                       # review fix 7: the result is two short sentences
    for s in sentences:
        assert s.endswith(".") and ". " not in s.rstrip(".") and "(" not in s.replace("(likely range", ""), s
        for word in JARGON:
            assert word not in s, (word, s)


def test_report_verdict_is_first_and_written_from_numbers_json(tmp_path):
    paths = write_reports([_site()], tmp_path, "U1", delay=0, key="test-key-only")
    html = Path(paths["html"]).read_text(encoding="utf-8")
    nums = json.loads(Path(paths["numbers"]).read_text(encoding="utf-8"))
    assert _verdict(html) == numbers.report_verdict(nums)
    main = html[html.index('<main id="main"'):]
    assert main.index('class="card verdict"') < main.index('id="summary"')
    _plain(_verdict(html))
    assert _verdict(html)[1] == ("AccessAudit-IN found 1 problem that fails the WCAG 2.1 AA accessibility standard; it is "
                                 "critical, meaning it can stop someone finishing a task.")


def test_report_verdict_follows_the_numbers_it_is_given():
    n = numbers.round_trip(report_numbers([_site()]))
    n["figures"]["violations"]["estimate"], n["figures"]["violations_critical"]["estimate"] = 7, 0
    assert numbers.report_verdict(n)[1].startswith("AccessAudit-IN found 7 problems that fail") and \
        "none of them is critical" in numbers.report_verdict(n)[1]
    n["figures"]["pages_audited"]["estimate"] = 0
    assert numbers.report_verdict(n)[1] == "No page could be tested, so this report gives no result."


def test_analysis_verdict_is_first_and_written_from_numbers_json(analysed):
    _, out, _ = analysed
    html = (out / "analysis.html").read_text(encoding="utf-8")
    nums = json.loads((out / "numbers.json").read_text(encoding="utf-8"))
    assert _verdict(html) == numbers.analysis_verdict(nums)
    main = html[html.index('<main id="main"'):]
    assert main.index('class="card verdict"') < main.index('id="headlines"')
    _plain(_verdict(html))


def _comps(sig_gov, sig_com, est=(-27.5, -0.5)):
    return [{"group_b": "government", "estimate": est[0], "significant": sig_gov},
            {"group_b": "commercial", "estimate": est[1], "significant": sig_com}]


def test_not_significant_is_explained_in_words():
    text = "; ".join(numbers.comparison_clauses(_comps(False, False), 0.05))
    assert "27.5 points lower than government websites and 0.5 points lower than commercial websites" in text
    assert "neither difference is statistically significant: with this many websites, a gap this size could " \
           "easily appear by chance alone, so this study cannot yet confirm a real difference" in text
    mixed = "; ".join(numbers.comparison_clauses(_comps(True, False), 0.05))
    assert "the gap to government websites is statistically significant" in mixed and "1 time in 20" in mixed
    assert "the gap to commercial websites is not" in mixed
    few = numbers.comparison_clauses(_comps(None, None, (None, None)), 0.05)
    assert few == ["there were too few government and commercial websites to compare"]
    untested = numbers.comparison_clauses(_comps(None, None), 0.05)
    assert "could not be tested" in untested[-1]


# ---------------------------------------------------------------- U2: headline tiles
def _tiles(html: str) -> list[dict]:
    """label, value and meaning of every tile (tags inside a span, e.g. <small>, are dropped)."""
    import html as htmlmod
    box = re.search(r'<ul class="kpis tiles">(.*?)</ul>', html, flags=re.S)
    assert box, "no tiles"

    def text(li: str, cls: str) -> str:
        m = re.search(rf'<span class="{cls}">(.*?)</span>', li, flags=re.S)
        return htmlmod.unescape(re.sub(r"<[^>]+>", "", m.group(1))) if m else ""
    return [{"label": text(li, "k"), "value": text(li, "v"), "meaning": text(li, "meaning")}
            for li in re.findall(r'<li class="card kpi[^"]*">(.*?)</li>', box.group(1), flags=re.S)]


def test_report_has_four_tiles_each_with_a_plain_meaning(tmp_path):
    paths = write_reports([_site()], tmp_path, "U2", delay=0, key="test-key-only")
    tiles = _tiles(Path(paths["html"]).read_text(encoding="utf-8"))
    assert 3 <= len(tiles) <= 4
    assert [t["label"] for t in tiles] == ["Site score", "Critical problems",
                                           "Keyboard journeys completed, of 0 journeys where the goal was found",
                                           "Suggested fixes verified"]
    assert tiles[0]["value"] == "80.1 / 100" and tiles[1]["value"] == "1" and tiles[2]["value"] == "0"
    for t in tiles:
        assert t["meaning"].endswith(".") and len(t["meaning"]) < 120 and "\n" not in t["meaning"]


def test_analysis_tiles_come_from_numbers_json(analysed):
    _, out, _ = analysed
    nums = json.loads((out / "numbers.json").read_text(encoding="utf-8"))
    tiles = _tiles((out / "analysis.html").read_text(encoding="utf-8"))
    assert 3 <= len(tiles) <= 4
    expected = numbers.analysis_tiles(nums)
    assert [t["label"] for t in tiles] == [t["label"] for t in expected]
    assert [t["value"] for t in tiles] == [t["value"] + t["small"] for t in expected]
    fig = nums["figures"]["rq1.median_site_score.regulated_finance"]
    assert tiles[0]["value"] == f"{analysis.num(fig['estimate'])} / 100"
    for t in tiles:
        assert t["meaning"].endswith(".") and len(t["meaning"]) < 120


def test_a_tile_says_not_computed_instead_of_inventing():
    t = numbers.analysis_tiles({"figures": {"rq1.median_site_score.regulated_finance": numbers.figure(
        "median site score", {"estimate": None, "n": 1, "n_unit": "site", "ci_method": "bootstrap"}, " / 100")}})
    assert t[0]["value"] == "–" and "not computed" in t[0]["detail"]


def test_analysis_verdict_b8_wording():
    """B8: sites reached, not "38 of 39"; the strength first in sentence 4; the limitation kept."""
    f = json.loads((Path(__file__).resolve().parents[1] / "docs" / "results" / "wave1_numbers.json").read_text())
    tested, _, compared, meaning = numbers.analysis_verdict(f)
    k, pages = f["figures"]["coverage.sites_reached"]["estimate"], f["figures"]["coverage.pages_audited"]["estimate"]
    assert tested.startswith(f"AccessAudit-IN tested {pages} pages on {k} websites of ")
    assert "cannot yet confirm a real difference" in compared and "do not show" not in compared
    blocked = f["figures"]["rq4.blocked_on_clean_page"]["estimate"]
    assert meaning.startswith(f"Keyboard-only journeys found what page checks miss: {blocked} journeys were blocked "
                              "on pages where the standard checker found no critical problem; automated checks")
