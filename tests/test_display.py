"""Review fixes 3 and 4: readers see plain labels ("Regulated finance", "Site score") and one decimal; CSV tables and
numbers.json keep the ids and their stored precision. Made-up .test data and the demo site only."""
import html as htmlmod
import json
import re
from pathlib import Path

import pytest

from accessaudit import analysis
from accessaudit.labels import num, plain
from accessaudit.report import write_reports
from test_analysis import save, study_sites
from test_analysis_output import KEY, _db_with_everything

IDS = ("regulated_finance", "site_score", "needs_review")
TWO_DECIMALS = re.compile(r"(?<![\w.])-?\d+\.\d{2,}(?![\w.])")


def visible(page: str) -> str:
    page = re.sub(r"<(style|script)\b.*?</\1>", " ", page, flags=re.S | re.I)
    return htmlmod.unescape(re.sub(r"<[^>]+>", " ", page))


@pytest.fixture(scope="module")
def outputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("display")
    db, w1, base, w2 = _db_with_everything(root)
    analysis.run_analysis(db, root / "full", run=w1, baseline=base, wave2=w2, key=KEY, baseline_pages="all")
    db2 = root / "s.db"
    save(db2, study_sites())
    analysis.run_analysis(db2, root / "study", key=KEY)
    return root


def test_num_and_plain():
    assert [num(v) for v in (70.66, 1.05, 71.149, 12, 50.0, None, -0.04)] == \
        ["70.7", "1.1", "71.1", "12", "50.0", "–", "0.0"]
    assert num(0.11415, "p_holm") == "0.114" and num(0.333, "cliffs_delta") == "0.33"
    assert plain("regulated_finance vs government") == "Regulated finance vs Government"
    assert plain("site_score") == "Site score" and plain("IN-FORM-01") == "IN-FORM-01"


@pytest.mark.parametrize("variant", ["full", "study"])
def test_pages_figures_and_alt_text_show_no_ids(outputs, variant):
    out = outputs / variant
    text = visible((out / "analysis.html").read_text(encoding="utf-8"))
    for f in sorted((out / "figures").rglob("*.svg")) + sorted((out / "figures").rglob("*.txt")):
        text += visible(f.read_text(encoding="utf-8"))
    for ident in IDS:
        assert ident not in text, ident
    assert "Regulated finance" in text


def test_csv_and_numbers_json_keep_ids_and_precision(outputs):
    t1 = (outputs / "study" / "tables" / "T1_rq1_finance.csv").read_text(encoding="utf-8")
    assert "regulated_finance" in t1
    t2 = (outputs / "study" / "tables" / "T2_rq2_sector_tests.csv").read_text(encoding="utf-8")
    assert "regulated_finance vs government" in t2 and "site_score" in t2
    figs = json.loads((outputs / "study" / "numbers.json").read_text(encoding="utf-8"))["figures"]
    assert any(TWO_DECIMALS.fullmatch(str(f["estimate"])) for f in figs.values() if isinstance(f["estimate"], float))


@pytest.mark.parametrize("variant", ["full", "study"])
def test_one_decimal_on_the_analysis_page_and_figures(outputs, variant):
    out = outputs / variant
    page = (out / "analysis.html").read_text(encoding="utf-8")
    page = re.sub(r'<div class="table-wrap"[^>]*aria-label="T(?:2|9)\..*?</table>', " ", page, flags=re.S)  # p, delta
    text = visible(page)
    text = re.sub(r"Holm-adjusted p [\d.]+|Cliff's delta -?[\d.]+", " ", text)
    for f in sorted((out / "figures").rglob("*.svg")):
        text += " ".join(re.findall(r"<text[^>]*>([^<]*)</text>", f.read_text(encoding="utf-8")))
        text += visible(re.search(r"<desc[^>]*>.*?</desc>", f.read_text(encoding="utf-8"), flags=re.S).group(0))
    assert TWO_DECIMALS.findall(text) == []


def test_one_decimal_on_the_report(demo_site, tmp_path):
    page = Path(write_reports([demo_site], tmp_path, "Display", delay=0, key=KEY)["html"]).read_text(encoding="utf-8")
    page = re.sub(r"<(pre|code)\b.*?</\1>", " ", page, flags=re.S)        # evidence: the site's own code
    text = re.sub(r"[\d.]+:1\b", " ", visible(page))       # contrast ratios keep two decimals (4.48:1 is not 4.5:1)
    assert TWO_DECIMALS.findall(text) == []
    assert "regulated_finance" not in text and "needs_review" not in text


# ---------------------------------------------------------------- review fixes 6 to 10, plurals
def test_blocked_journeys_tile_says_of_how_many(outputs):
    from accessaudit import numbers
    nums = json.loads((outputs / "full" / "numbers.json").read_text(encoding="utf-8"))
    f = nums["figures"]
    tile = [t for t in numbers.analysis_tiles(nums) if t["label"].startswith("Blocked journeys a page scan misses")][0]
    n = f["rq4.blocked_on_clean_page"]["n"]
    assert tile["value"] == num(f["rq4.blocked_on_clean_page"]["estimate"]) and tile["small"] == ""   # bare count
    assert tile["label"] == (f"Blocked journeys a page scan misses, of {n} blocked journey{'' if n == 1 else 's'} "
                             f"({num(f['rq4.blocked_on_clean_page_share']['estimate'])}%)")       # from numbers.json
    page = visible((outputs / "full" / "analysis.html").read_text(encoding="utf-8"))
    assert f"of {n} blocked journey" in page


def test_verdict_result_is_two_short_sentences(outputs):
    from accessaudit import numbers
    v = numbers.analysis_verdict(json.loads((outputs / "study" / "numbers.json").read_text(encoding="utf-8")))
    assert len(v) == 4 and v[1].startswith("The typical") and v[1].count(";") == 0
    assert v[2].startswith("It scored") and "statistically significant: with this many websites" in v[2]


FLAGS_OR_FILES = re.compile(r"(?<![\w-])--[a-z]|\.(?:json|csv|md|db)\b|docs/|accessaudit [a-z]")


@pytest.mark.parametrize("variant", ["full", "study"])
def test_pages_name_no_flags_or_files(outputs, variant, demo_site, tmp_path):
    text = visible((outputs / variant / "analysis.html").read_text(encoding="utf-8"))
    assert FLAGS_OR_FILES.findall(text) == []
    assert "The tests planned before any data was collected; every number shows how many sites it is based on and a 95% " \
           "confidence interval" in text
    report = Path(write_reports([demo_site], tmp_path, "Flags", delay=0, key=KEY)["html"]).read_text(encoding="utf-8")
    assert FLAGS_OR_FILES.findall(visible(re.sub(r"<(pre|code)\b.*?</\1>", " ", report, flags=re.S))) == []


def test_two_waves_section_only_with_a_second_wave(outputs):
    assert 'id="waves"' in (outputs / "full" / "analysis.html").read_text(encoding="utf-8")
    study = (outputs / "study" / "analysis.html").read_text(encoding="utf-8")
    assert 'id="waves"' not in study and "Two waves" not in study


def test_f4_has_a_key_and_f1_has_ticks(outputs):
    for f4 in [outputs / "full" / "figures" / "F4_journey_outcomes.svg",
               *sorted((outputs / "full" / "figures" / "print").glob("F4_*.svg"))]:
        svg = f4.read_text(encoding="utf-8")
        for part in ("completed", "blocked", "not found", "error"):
            assert re.search(rf'<rect class="fig-{part.replace(" ", "_")}"[^>]*width="12" height="12"/>', svg), f4.name
            assert f">{part}</text>" in svg, (f4.name, part)
    for f1 in [outputs / "study" / "figures" / "F1_site_scores.svg",
               *sorted((outputs / "study" / "figures" / "print").glob("F1_*.svg"))]:
        ticks = re.findall(r'<text class="fig-muted"[^>]*>(\d+)</text>', f1.read_text(encoding="utf-8"))
        assert ticks == ["0", "25", "50", "75", "100"], (f1.name, ticks)


@pytest.mark.parametrize("variant", ["full", "study"])
def test_every_note_toggle_has_its_own_name(outputs, variant):
    page = (outputs / variant / "analysis.html").read_text(encoding="utf-8")
    names = [re.sub(r"<[^>]+>", "", m) for m in re.findall(r'<details class="note-more"><summary>(.*?)</summary>', page)]
    assert names and all(n.startswith("Note on ") for n in names)
    assert len(names) == len(set(names))


def test_one_of_everything_reads_in_the_singular(tmp_path):
    from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult
    from accessaudit.scoring import site_summary
    f = Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical", url="https://one.test/",
                selector="img", snippet="<img>", message="Images must have alternative text", wcag=["1.1.1"])
    pages = [PageResult(url="https://one.test/", final_url="https://one.test/", title="Home", status="ok",
                        findings=[f], score=80.1)]
    j = JourneyResult(goal="Login", url="https://one.test/", status="completed", reason="ok", tabs_used=1)
    s = SiteResult(site_id="one", name="One", sector="commercial", started_at="2026-10-05", pages=pages, journeys=[j])
    s.summary = site_summary(pages, [j])
    text = visible(Path(write_reports([s], tmp_path, "One", delay=0, key=KEY)["html"]).read_text(encoding="utf-8"))
    for phrase in ("1 site · 1 page audited", "1 page audited", "1 violation", "1 / 1 journey completed",
                   "1 Tab press", "AccessAudit-IN tested 1 page of 1 website", "1 of 1 keyboard-only journey where the goal was found was completed",
                   "1 instance"):
        assert phrase in re.sub(r"\s+", " ", text), phrase
    for wrong in ("1 sites", "1 pages", "1 violations", "1 findings", "1 journeys", "1 instances"):
        assert wrong not in re.sub(r"\s+", " ", text), wrong
