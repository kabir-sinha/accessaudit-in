"""U3: report.html and analysis.html checked like any audited page, from the local file: axe-core and the AccessAudit-IN
rules, Tab only, 200% zoom and 320 px. Demo site and made-up data only."""
from pathlib import Path

import pytest

from accessaudit import analysis, cli, selfcheck
from accessaudit.report import write_reports
from test_analysis import save, study_sites
from test_analysis_output import KEY, _db_with_everything

pytestmark = pytest.mark.browser

BAD = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Bad</title>
<style>.nofocus:focus { outline: none; } .wide { width: 2000px; height: 10px; }</style></head>
<body><main><h1>Bad page</h1><img src="https://example.invalid/x.png">
<button class="nofocus">Go</button><div class="wide"></div></main></body></html>"""


@pytest.fixture(scope="module")
def outputs(demo_site, tmp_path_factory):
    root = tmp_path_factory.mktemp("selfcheck")
    report = Path(write_reports([demo_site], root / "r", "Self-check", delay=0, key=KEY)["html"])
    db = root / "a.db"
    save(db, [demo_site] + study_sites())
    analysis.run_analysis(db, root / "a", key=KEY)
    full_db, w1, base, w2 = _db_with_everything(root)
    analysis.run_analysis(full_db, root / "f", run=w1, baseline=base, wave2=w2, key=KEY)
    return [report, root / "a" / "analysis.html", root / "f" / "analysis.html"]


def test_our_pages_meet_the_target_in_every_condition(browser, outputs):
    for path in outputs:
        result = selfcheck.check_page(browser, path)
        assert selfcheck.problems(result) == [], path.name
        assert set(result["conditions"]) == {"100% light", "100% dark", "200% zoom", "320 px"}
        for r in result["conditions"].values():
            assert r["tab"]["controls"] > 5 and r["tab"]["reached"] == r["tab"]["controls"]
            assert r["tab_details_open"]["controls"] > r["tab"]["controls"]       # folded controls counted when open
        assert result["blocked_requests"] == 0                                     # self-contained: nothing fetched


def test_the_check_finds_each_kind_of_problem(browser, tmp_path):
    bad = tmp_path / "bad.html"
    bad.write_text(BAD, encoding="utf-8")
    left = selfcheck.problems(selfcheck.check_page(browser, bad))
    text = "\n".join(left)
    assert "violation: image-alt" in text
    assert "no visible focus: button" in text
    assert "horizontal scrolling" in text
    assert "outside resource(s) (blocked)" in text


def test_cli_check_output_exit_codes(browser, outputs, tmp_path, capsys, monkeypatch):
    import contextlib

    from accessaudit import auditor

    @contextlib.contextmanager
    def shared_browser(headless=True):          # Playwright allows one browser per process: use the session's
        yield browser
    monkeypatch.setattr(auditor, "open_browser", shared_browser)
    assert cli.main(["check-output", str(outputs[0])]) == 0
    assert "no problems left" in capsys.readouterr().out
    bad = tmp_path / "bad.html"
    bad.write_text(BAD, encoding="utf-8")
    assert cli.main(["check-output", str(bad)]) == 1
    assert cli.main(["check-output", str(tmp_path / "none.html")]) == 2
