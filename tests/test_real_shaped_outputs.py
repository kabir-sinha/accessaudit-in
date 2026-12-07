"""The change report and the analysis page on real-shaped data.

The made-up data in the other tests has short ids, ASCII selectors and two runs on the same software, which hid three
problems the wave-1 rehearsal found on real data: a 64-character hash in the "different software" note that could not
wrap at 320 px, Hindi text in selectors shown without lang (IN-LANG-01 on our own page), and real site names in diff's
outputs. These tests use a made-up .test site shaped like the real ones: a long name, a host, the name in its markup,
Hindi and a state name in selectors, and two waves whose recorded software differs by full SHA-256 hashes."""
import hashlib
import json

import pytest

from accessaudit import analysis, release_scan, selfcheck, store
from accessaudit.cli import main as cli
from accessaudit.models import Finding, JourneyResult, PageResult, SiteResult
from accessaudit.scoring import site_summary

KEY = "test-key-only"                     # the made-up key every test gets (conftest)
SITE_ID = "examplebank"
NAME = "Examplebank Securities Ltd"
HOST = "www.examplebank.test"
HINDI = 'a[title="लॉग इन करें"]'          # a selector quoting the page's Hindi text
PLACE = 'select#state > option[value="Karnataka"]'   # a selector quoting a state name (release scan: place name)
NAMED = "#examplebank-logo > img"         # a selector naming the organisation


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _env(wave: int) -> dict:
    """Two waves on different software, recorded as full hashes (as real runs are)."""
    return {"python": "3.13.18", "lock_sha256": _hash(f"lock {wave}"), "git_sha": _hash(f"commit {wave}")[:40],
            "config_sha256": _hash(f"config {wave}"), "rules_sha256": _hash(f"rules {wave}"), "rules_version": "1.0"}


def _site(selectors: dict[str, list[str]], journey: str) -> SiteResult:
    pages = []
    for path, sels in selectors.items():
        url = f"https://{HOST}{path}"
        fs = [Finding(rule_id="link-name" if s == HINDI else "image-alt" if s == NAMED else "select-name",
                      source="axe", outcome="violation", impact="serious", url=url, selector=s, snippet="",
                      message="m", wcag=[]) for s in sels]
        pages.append(PageResult(url=url, final_url=url, title=f"{NAME} {path}", status="ok",
                                score=90.0 - 10 * len(fs), findings=fs))
    js = [JourneyResult(goal=f"Open an {NAME} account", url=f"https://{HOST}/", status=journey, reason=journey,
                        tabs_used=4)]
    s = SiteResult(site_id=SITE_ID, name=NAME, sector="regulated_finance", started_at="2026-11-12",
                   pages=pages, journeys=js)
    s.summary = site_summary(pages, js)
    return s


@pytest.fixture
def waves(tmp_path):
    """Wave 1 and wave 2 of the same made-up site: the Hindi link and the logo are fixed, the state list persists."""
    db = tmp_path / "waves.db"
    con = store.connect(db)
    w1, w2 = store.new_run(con, env=_env(1)), store.new_run(con, env=_env(2))
    store.save_site(con, w1, _site({"/": [HINDI, NAMED], "/open-account": [PLACE]}, "blocked"))
    store.save_site(con, w2, _site({"/": [], "/open-account": [PLACE, HINDI]}, "completed"))
    con.close()
    return db, w1, w2


def _site_words() -> list[str]:
    return [NAME, SITE_ID, HOST, HOST.removeprefix("www."), "Karnataka"]


def _diff(db, w1, w2, out, *extra) -> int:
    return cli(["diff", str(db), "--before", w1, "--after", w2, "--out", str(out), *extra])


def test_default_diff_outputs_and_summary_name_no_site(waves, tmp_path, capsys):
    db, w1, w2 = waves
    out = tmp_path / "diff"
    assert _diff(db, w1, w2, out) == 0
    printed = capsys.readouterr()
    texts = {p.name: p.read_text(encoding="utf-8") for p in out.iterdir()} | {"terminal": printed.out + printed.err}
    assert set(texts) == {"change_report.html", "diff.json", "diff.csv", "terminal"}
    for where, text in texts.items():
        for word in _site_words():
            assert word.lower() not in text.lower(), (where, word)
    label = analysis.labeller(key=KEY)(SITE_ID)                     # the same pseudonym as analyse
    assert label == store.pseudonym(SITE_ID, KEY) and label in texts["terminal"] and label in texts["change_report.html"]
    data = json.loads(texts["diff.json"])
    assert data["pseudonymised"] is True and data["sites"][0]["site_id"] == label
    codes = {i["selector"] or i["selector_after"] for i in data["sites"][0]["items"]}
    assert codes == {store.selector_hash(SITE_ID, s, KEY) for s in (HINDI, NAMED, PLACE)}   # as the dataset export
    assert {i["page"] for i in data["sites"][0]["items"]} <= {"/", "/open-account"} | {
        store.page_pseudonym(SITE_ID, f"https://{HOST}{p}", KEY) for p in ("/", "/open-account")}
    assert not any(i["page"].startswith("/") for i in data["sites"][0]["items"])
    assert release_scan.scan_dir(out, []) == []
    assert data["totals"]["violation"] == {"fixed": 2, "new": 1, "persisting": 1, "persisting_moved": 0}


def test_named_diff_keeps_names_and_marks_hindi_selectors(waves, tmp_path, capsys):
    db, w1, w2 = waves
    out = tmp_path / "named"
    assert _diff(db, w1, w2, out, "--named") == 0
    assert "real site names are shown" in capsys.readouterr().err
    html = (out / "change_report.html").read_text(encoding="utf-8")
    assert NAME in html and "Karnataka" in html
    assert '<code>a[title=&#34;<span lang="hi">लॉग इन करें</span>&#34;]</code>' in html


def test_diff_without_the_key_refuses_and_writes_nothing(waves, tmp_path, monkeypatch, capsys):
    db, w1, w2 = waves
    monkeypatch.delenv("ACCESSAUDIT_PSEUDONYM_KEY")
    out = tmp_path / "nokey"
    assert _diff(db, w1, w2, out) == 2
    assert "ACCESSAUDIT_PSEUDONYM_KEY" in capsys.readouterr().err
    assert not out.exists() and not (tmp_path / ".nokey.unreleased").exists()


@pytest.mark.browser
@pytest.mark.parametrize("page", ["change_report", "change_report_named", "analysis"])
def test_pages_pass_check_output_on_real_shaped_data(waves, tmp_path, browser, page):
    """The same check as `accessaudit check-output`: axe-core + our rules in light, dark, 200% zoom and 320 px, Tab
    only, no sideways scrolling."""
    db, w1, w2 = waves
    if page == "analysis":
        analysis.run_analysis(db, tmp_path / "a", run=w1, wave2=w2, key=KEY, no_baseline=True)
        html = tmp_path / "a" / "analysis.html"
    else:
        assert _diff(db, w1, w2, tmp_path / "d", *(["--named"] if page.endswith("named") else [])) == 0
        html = tmp_path / "d" / "change_report.html"
    text = html.read_text(encoding="utf-8")
    assert _hash("lock 1") in text and _hash("lock 2") in text      # the long unbroken strings are on the page
    assert selfcheck.problems(selfcheck.check_page(browser, html)) == []
