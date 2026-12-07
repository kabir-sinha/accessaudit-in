"""Validation tools (B2): kappa, Wilson interval, sampling, labelling sheets, agreement."""
import csv
import json

import pytest

from accessaudit import config, store
from accessaudit.cli import main as cli
from accessaudit.models import Finding, PageResult, SiteResult
from accessaudit.scoring import site_summary
from accessaudit.validation import (KEY_COLUMNS, SHEET_BLIND, SHEET_UNBLIND, LabelError, agreement, build_sheet,
                                    cohen_kappa, kappa_bootstrap_ci, kappa_label, read_key, read_labels,
                                    stratified_page_sample, wilson_interval, write_csv)


def _table(both_yes, yes_no, no_yes, both_no):
    """Expand a 2x2 table into two raters' label lists."""
    a = ["yes"] * (both_yes + yes_no) + ["no"] * (no_yes + both_no)
    b = ["yes"] * both_yes + ["no"] * yes_no + ["yes"] * no_yes + ["no"] * both_no
    return a, b


# ---------------------------------------------------------------- kappa
def test_kappa_matches_cited_worked_example():
    """McGinn et al., CMAJ 2004;171(11):1369-73 (PMC527344): 100 patients, both clinicians agree on 40 'present'
    and 40 'absent' (80%); each called 50% positive, so chance agreement is 50% and kappa = 0.6."""
    r = cohen_kappa(*_table(40, 10, 10, 40))
    assert r["n"] == 100
    assert r["po"] == pytest.approx(0.80)
    assert r["pe"] == pytest.approx(0.50)
    assert r["kappa"] == pytest.approx(0.60)


def test_kappa_random_guessing_is_zero():
    """McGinn et al. Fig. 2 idea: agreement no better than chance gives kappa 0."""
    assert cohen_kappa(*_table(25, 25, 25, 25))["kappa"] == pytest.approx(0.0)


def test_kappa_perfect_and_symmetric():
    a = ["barrier", "not_barrier", "unsure", "barrier"]
    assert cohen_kappa(a, a)["kappa"] == pytest.approx(1.0)
    b = ["barrier", "barrier", "unsure", "not_barrier"]
    assert cohen_kappa(a, b)["kappa"] == pytest.approx(cohen_kappa(b, a)["kappa"])


def test_kappa_undefined_when_everyone_says_the_same():
    r = cohen_kappa(["barrier"] * 5, ["barrier"] * 5)
    assert r["kappa"] is None and "undefined" in r["note"]


def test_kappa_rejects_unequal_lists_and_handles_empty():
    with pytest.raises(ValueError):
        cohen_kappa(["barrier"], [])
    assert cohen_kappa([], [])["kappa"] is None


def test_kappa_bootstrap_ci_contains_estimate_and_is_reproducible():
    a, b = _table(40, 10, 10, 40)
    ci = kappa_bootstrap_ci(a, b, n=2000, seed=1)
    assert ci[0] < 0.6 < ci[1]
    assert ci == kappa_bootstrap_ci(a, b, n=2000, seed=1)
    assert kappa_bootstrap_ci(["barrier"], ["barrier"]) is None


@pytest.mark.parametrize("k,word", [(0.95, "almost perfect"), (0.91, "almost perfect"), (0.90, "strong"),
                                    (0.80, "strong"), (0.60, "moderate"), (0.45, "weak"), (0.21, "minimal"),
                                    (0.20, "none"), (-0.3, "none"), (None, "undefined")])
def test_kappa_label_follows_mchugh_table(k, word):
    assert kappa_label(k) == word


# ---------------------------------------------------------------- Wilson interval
def test_wilson_matches_nist_worked_example():
    """NIST/SEMATECH e-Handbook 7.2.4.1: p-hat = 0.13, N = 200, one-sided 95% (z = 1.645) -> p >= 0.09577.
    Reports use z = 1.96 (two-sided); the test passes 1.645 because that is what NIST's example uses."""
    low, _ = wilson_interval(26, 200, z=1.645)
    assert round(low, 5) == 0.09577


def test_wilson_reports_default_to_two_sided_95():
    assert config.Z_95 == pytest.approx(1.96, abs=1e-3)
    narrow = wilson_interval(26, 200)                 # default z = Z_95
    wider = wilson_interval(26, 200, z=2.576)        # 99%
    assert wider[0] < narrow[0] < 0.13 < narrow[1] < wider[1]


def test_wilson_edges():
    assert wilson_interval(0, 10)[0] == 0.0 and wilson_interval(10, 10)[1] == 1.0
    lo, hi = wilson_interval(1, 3)
    assert 0 <= lo < 1 / 3 < hi <= 1
    assert wilson_interval(0, 0) is None
    with pytest.raises(ValueError):
        wilson_interval(5, 3)


# ---------------------------------------------------------------- sampling + sheet


def _finding(url, rule="image-alt", outcome="violation", impact="critical", snippet='<img src="x.png">'):
    return Finding(rule_id=rule, source="axe", outcome=outcome, impact=impact, url=url, selector="img",
                   snippet=snippet, message="Images must have alternative text", wcag=["1.1.1"])


def _site(site_id, sector, n_pages):
    pages = []
    for i in range(n_pages):
        url = f"https://{site_id}.test/p{i}"
        pages.append(PageResult(url=url, final_url=url, title=f"p{i}", status="ok", score=80.0, findings=[
            _finding(url), _finding(url, rule="IN-OTP-01", outcome="needs_review", impact="moderate"),
            _finding(url, rule="region", outcome="advisory", impact="moderate")]))
    pages.append(PageResult(url=f"https://{site_id}.test/blocked", final_url="", title="", status="blocked_by_protection"))
    s = SiteResult(site_id=site_id, name=site_id, sector=sector, started_at="2026-10-10T10:00", pages=pages)
    s.summary = site_summary(pages, [])
    return s


@pytest.fixture
def db(tmp_path):
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con)
    for s in [_site("bank1", "regulated_finance", 8), _site("bank2", "regulated_finance", 8),
              _site("gov1", "government", 3), _site("shop1", "commercial", 12)]:
        store.save_site(con, run, s)
    return con, run


def test_sample_is_stratified_and_reproducible(db):
    con, run = db
    rows, m = build_sheet(con, run, per_sector=5, seed=7)
    assert m["pages_sampled"] == {"regulated_finance": 5, "government": 3, "commercial": 5}   # gov has only 3
    assert m["pages_available"] == {"regulated_finance": 16, "government": 3, "commercial": 12}
    again, _ = build_sheet(con, run, per_sector=5, seed=7)
    other, _ = build_sheet(con, run, per_sector=5, seed=8)
    assert [r["item_id"] for r in rows] == [r["item_id"] for r in again]
    assert [r["item_id"] for r in rows] != [r["item_id"] for r in other]
    assert all("blocked" not in p["url"] for p in m["pages"])                 # only audited pages


def test_sheet_contains_violations_and_reviews_not_advisories_by_default(db):
    con, run = db
    rows, m = build_sheet(con, run, per_sector=5, seed=7)
    assert {r["outcome"] for r in rows} == {"violation", "needs_review"}
    assert m["items"] == len(rows) == 2 * 13
    rows_adv, _ = build_sheet(con, run, per_sector=5, seed=7, include_advisory=True)
    assert len(rows_adv) == 3 * 13


def test_sampling_order_does_not_depend_on_input_order():
    pages = [{"sector": s, "site_id": f"{s}{i}", "url": f"u{i}"} for s in ("a", "b") for i in range(10)]
    assert stratified_page_sample(pages, 3, 1) == stratified_page_sample(list(reversed(pages)), 3, 1)


def test_blind_sheet_hides_severity_and_csv_is_guarded(db, tmp_path):
    con, run = db
    rows, _ = build_sheet(con, run, per_sector=2, seed=7)
    rows[0]["snippet"] = '=HYPERLINK("http://evil.test")'
    write_csv(tmp_path / "sheet.csv", rows, SHEET_BLIND)
    with open(tmp_path / "sheet.csv", newline="", encoding="utf-8") as fh:
        got = list(csv.DictReader(fh))
    assert "impact" not in got[0] and "outcome" not in got[0]
    assert got[0]["label"] == "" and got[0]["snippet"].startswith("'=")
    assert {"impact", "outcome"} <= set(SHEET_UNBLIND)


def test_long_snippets_are_trimmed(db):
    con, run = db
    con.execute("UPDATE findings SET snippet = ?", ("<div>" + "x" * 1000 + "</div>",))
    rows, _ = build_sheet(con, run, per_sector=1, seed=7)
    assert all(len(r["snippet"]) <= config.VALIDATION_SNIPPET_CHARS + 2 for r in rows)


# ---------------------------------------------------------------- agreement + precision
def _sheets(tmp_path, labels_a, labels_b, rules):
    """Write sheet A, sheet B and key.csv for items F1..Fn."""
    ids = [f"F{i + 1}" for i in range(len(labels_a))]
    write_csv(tmp_path / "a.csv", [{"item_id": i, "label": la} for i, la in zip(ids, labels_a)], SHEET_BLIND)
    write_csv(tmp_path / "b.csv", [{"item_id": i, "label": lb} for i, lb in zip(ids, labels_b)], SHEET_BLIND)
    write_csv(tmp_path / "key.csv", [{"item_id": i, "rule_id": r, "outcome": o, "impact": "serious"}
                                     for i, (r, o) in zip(ids, rules)], KEY_COLUMNS)
    return read_labels(tmp_path / "a.csv"), read_labels(tmp_path / "b.csv"), read_key(tmp_path / "key.csv")


def test_agreement_counts_unsure_exclusions_and_disagreements(tmp_path):
    A = ["barrier", "barrier", "not_barrier", "unsure", "barrier", "not_barrier", ""]
    B = ["barrier", "not_barrier", "not_barrier", "barrier", "unsure", "not_barrier", "barrier"]
    rules = [("image-alt", "violation")] * 3 + [("IN-OTP-01", "needs_review")] * 4
    a, b, key = _sheets(tmp_path, A, B, rules)
    r = agreement(a, b, key)
    assert (r["items"], r["labelled_by_both"], r["blank"]) == (7, 6, 1)
    assert r["kappa_decisive"]["n"] == 4 and r["kappa_decisive"]["excluded_unsure"] == 2
    assert r["kappa_all_labels"]["n"] == 6
    assert [d["item_id"] for d in r["disagreements"]] == ["F2", "F4", "F5"]


def test_precision_uses_agreed_decisive_labels_with_wilson(tmp_path):
    A = ["barrier", "barrier", "barrier", "not_barrier", "barrier"]
    B = ["barrier", "barrier", "barrier", "not_barrier", "not_barrier"]   # F5 disagreement: not counted
    a, b, key = _sheets(tmp_path, A, B, [("image-alt", "violation")] * 5)
    p = agreement(a, b, key)["precision"]
    assert len(p) == 1
    row = p[0]
    assert (row["confirmed"], row["rejected"], row["n"]) == (3, 1, 4) and row["precision"] == 0.75
    assert (row["ci95_low"], row["ci95_high"]) == pytest.approx(wilson_interval(3, 4, config.Z_95))


def test_resolved_file_overrides_for_precision(tmp_path):
    A = ["barrier", "not_barrier"]
    B = ["not_barrier", "barrier"]
    a, b, key = _sheets(tmp_path, A, B, [("button-name", "violation")] * 2)
    assert agreement(a, b, key)["precision"] == []                       # nothing agreed yet
    r = agreement(a, b, key, resolved={"F1": "barrier", "F2": "barrier"})
    assert r["precision"][0]["confirmed"] == 2 and r["precision_basis"] == "resolved labels"


def test_bad_sheets_are_rejected_with_clear_messages(tmp_path):
    a, b, key = _sheets(tmp_path, ["barrier", "barrier"], ["barrier", "barrier"], [("x", "violation")] * 2)
    with pytest.raises(LabelError, match="different items"):
        agreement(a, {"F1": "barrier"}, key)
    with pytest.raises(LabelError, match="key.csv"):
        agreement(a, b, {})
    write_csv(tmp_path / "bad.csv", [{"item_id": "F1", "label": "yes"}], SHEET_BLIND)
    with pytest.raises(LabelError, match="item F1 has label 'yes'"):
        read_labels(tmp_path / "bad.csv")
    (tmp_path / "nocol.csv").write_text("id,value\n1,2\n", encoding="utf-8")
    with pytest.raises(LabelError, match="item_id and label"):
        read_labels(tmp_path / "nocol.csv")


# ---------------------------------------------------------------- command line, end to end


def _fill(sheet, out, pick):
    """Simulate a labeller: copy the sheet and fill the label column with pick(row)."""
    with open(sheet, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        r["label"] = pick(r)
    write_csv(out, rows, list(rows[0].keys()))


def test_cli_sample_then_agreement(db, tmp_path, capsys):
    con, _ = db
    con.commit()
    dbfile = tmp_path / "r.db"
    labels = tmp_path / "labels"
    assert cli(["sample", str(dbfile), "--pages-per-sector", "3", "--out", str(labels)]) == 0
    with open(labels / "sheet.csv", newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    assert "impact" not in header and "outcome" not in header                        # blind by default
    assert cli(["sample", str(dbfile), "--out", str(labels)]) == 2                    # never overwrites labels
    assert "already exists" in capsys.readouterr().err
    _fill(labels / "sheet.csv", labels / "A.csv", lambda r: "barrier" if r["rule_id"] == "image-alt" else "unsure")
    _fill(labels / "sheet.csv", labels / "B.csv", lambda r: "barrier" if r["rule_id"] == "image-alt" else "not_barrier")
    assert cli(["agreement", str(labels / "A.csv"), str(labels / "B.csv")]) == 0
    out = capsys.readouterr().out
    assert "item(s) excluded for 'unsure'" in out and "image-alt" in out and "z = 1.959964" in out
    assert (labels / "precision.csv").exists() and (labels / "disagreements.csv").exists()


def test_cli_unblind_and_errors(db, tmp_path, capsys):
    con, _ = db
    con.commit()
    labels = tmp_path / "u"
    assert cli(["sample", str(tmp_path / "r.db"), "--out", str(labels), "--unblind"]) == 0
    with open(labels / "sheet.csv", newline="", encoding="utf-8") as fh:
        assert {"impact", "outcome"} <= set(next(csv.reader(fh)))
    assert cli(["sample", str(tmp_path / "missing.db")]) == 2
    _fill(labels / "sheet.csv", labels / "A.csv", lambda r: "maybe")
    assert cli(["agreement", str(labels / "A.csv"), str(labels / "A.csv")]) == 2
    assert "allowed: barrier, not_barrier, unsure" in capsys.readouterr().err


@pytest.mark.browser
def test_validation_workflow_on_the_demo_audit(demo_site, tmp_path, capsys):
    """Real findings from the demo audit go through sample -> two simulated labellers -> agreement."""
    con = store.connect(tmp_path / "demo.db")
    store.save_site(con, store.new_run(con), demo_site)
    con.close()
    labels = tmp_path / "labels"
    assert cli(["sample", str(tmp_path / "demo.db"), "--out", str(labels)]) == 0
    manifest = json.loads((labels / "manifest.json").read_text())
    assert manifest["pages_sampled"] == {"demo": min(10, demo_site.summary["pages_audited"])} and manifest["blind"]
    _fill(labels / "sheet.csv", labels / "A.csv", lambda r: "barrier")
    _fill(labels / "sheet.csv", labels / "B.csv", lambda r: "not_barrier" if r["rule_id"].startswith("IN-") else "barrier")
    assert cli(["agreement", str(labels / "A.csv"), str(labels / "B.csv")]) == 0
    assert "Kappa, all labels" in capsys.readouterr().out
