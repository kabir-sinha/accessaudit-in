"""accessaudit/release_scan.py and the released outputs (export, analysis): made-up values only, assembled at run
time where the privacy scan would otherwise flag this file."""
import csv
import sqlite3

import pytest

from accessaudit import cli, release_scan as R, store
from accessaudit.models import Finding, PageResult, SiteResult

AT = "@"
FAKE = {
    "Indian place name": "the branch in Pune",
    "PIN code": "pin 4" + "11001",
    "IP address": "server " + ".".join(["10", "0", "0", "7"]),
    "map coordinates": "at 18." + "5204, 73." + "8567",
    "e-mail address": "write to alice" + AT + "example.test",
}


@pytest.mark.parametrize("category", sorted(FAKE))
def test_each_category_is_caught(category):
    assert R.scan_line(FAKE[category]) == [category]


@pytest.mark.parametrize("line", [
    "S-123456abcd,home,ok,87.5,3", "estimate,0.5123,0.6234", "color: #595959; rgb(255 255 255 / .25)",
    "axe-core 4.13.0 on 127.0.0.1", "regulated_finance,government,commercial", "H-0a1b2c3d4e5f",
    "bootstrap_n 5000, seed 7", "Salesforce, agrarian and Goanna: a place name only as a whole word"])
def test_derived_values_are_not_flagged(line):
    assert R.scan_line(line) == []


def test_html_is_scanned_as_text_and_hits_are_reported_without_the_text(tmp_path):
    (tmp_path / "a.html").write_text("<style>\n.x{color:#411001}\n</style>\n<p data-x='Pune'>Score 87</p>\n"
                                     "<p>Visited from Kolkata</p>\n", encoding="utf-8")
    (tmp_path / "t.csv").write_text("site,sector\nS-1,zyxw\n", encoding="utf-8")
    hits = R.scan_dir(tmp_path, terms=["zyxw"])
    assert hits == ["a.html:5: Indian place name", "t.csv:2: personal term matched"]
    assert not any("Kolkata" in h or "zyxw" in h for h in hits)


def test_release_moves_only_a_clean_set_and_keeps_a_blocked_one_out(tmp_path):
    out = tmp_path / "out"

    def clean(d):
        (d / "sub").mkdir()
        (d / "sub" / "a.csv").write_text("site\nS-1\n", encoding="utf-8")
        return "built"
    assert R.release(out, clean, terms=[]) == "built"
    assert (out / "sub" / "a.csv").exists() and not (tmp_path / ".out.unreleased").exists()

    def leaky(d):
        (d / "b.csv").write_text("site\nS-2 in Chennai\n", encoding="utf-8")
    with pytest.raises(R.ReleaseBlocked) as e:
        R.release(tmp_path / "out2", leaky, terms=[])
    assert e.value.hits == ["b.csv:2: Indian place name"] and not (tmp_path / "out2").exists()
    assert (tmp_path / ".out2.unreleased" / "b.csv").exists()          # kept for the owner to check
    with pytest.raises(R.ReleaseBlocked):                                # not overwritten by a second attempt
        R.release(tmp_path / "out2", clean, terms=[])


def _db(tmp_path, sector):
    db = tmp_path / "r.db"
    con = store.connect(db)
    run = store.new_run(con)
    f = Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical", url="https://bank.test/",
                selector="#logo", snippet="<img src='logo.png'>", message="Image has no alt text", wcag=["1.1.1"])
    store.save_site(con, run, SiteResult(site_id="bank", name="Made-up Bank", sector=sector, started_at="",
                                         pages=[PageResult(url="https://bank.test/", final_url="https://bank.test/",
                                                           title="", status="ok", role="home", findings=[f])]))
    con.close()
    return db


def test_export_carries_only_derived_fields_and_is_scanned(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ACCESSAUDIT_PSEUDONYM_KEY", "k" * 32)
    out = tmp_path / "ds"
    assert cli.main(["export", str(_db(tmp_path, "commercial")), "--out", str(out)]) == 0
    rows = list(csv.DictReader(open(out / "findings.csv", encoding="utf-8")))
    assert list(rows[0]) == store.EXPORT_COLUMNS["findings.csv"]
    assert rows[0]["selector_hash"].startswith("H-") and rows[0]["page"].endswith("/home")
    text = "".join(p.read_text(encoding="utf-8") for p in out.iterdir())
    assert not any(raw in text for raw in ("#logo", "<img", "logo.png", "bank.test", "Made-up Bank", "no alt"))
    leaky = tmp_path / "leak"
    leaky.mkdir()
    assert cli.main(["export", str(_db(leaky, "Mumbai office")), "--out", str(leaky / "ds")]) == 2
    err = capsys.readouterr().err
    assert "sites.csv:2: Indian place name" in err and "Mumbai" not in err and not (leaky / "ds").exists()
