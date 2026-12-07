"""Attrition table (T8) and primary vs sensitivity analysis (T2 vs T9) on a made-up database."""
import csv
import json

from accessaudit import analysis, store
from accessaudit.models import PageResult, SiteResult

KEY = "test-key-only"


def _site(sid, sector, subgroup, status, score=None, replaces="", retried=False):
    return SiteResult(site_id=sid, name=sid, sector=sector, started_at="", subgroup=subgroup, replaces=replaces,
                      retried=retried, summary={"site_score": score} if score is not None else {},
                      pages=[PageResult(url=f"https://{sid}.test/", final_url=f"https://{sid}.test/", title="",
                                        status=status, role="home")])


SITES = [
    _site("bank1", "regulated_finance", "bank", "ok", 80),
    _site("bank2", "regulated_finance", "bank", "blocked_by_protection", retried=True),
    _site("bank3", "regulated_finance", "bank", "ok", 40, replaces="bank2"),
    _site("broker1", "regulated_finance", "broker", "skipped_robots", retried=True),
    _site("mii1", "regulated_finance", "MII", "error", retried=True),            # exchanges are not replaced
    _site("gov1", "government", "portal", "ok", 60),
    _site("gov2", "government", "portal", "ok", 70),
    _site("shop1", "commercial", "commercial", "ok", 90),
    _site("shop2", "commercial", "commercial", "error", retried=True),
    _site("shop3", "commercial", "commercial", "blocked_by_protection", replaces="shop2"),
]


def _db(tmp_path):
    db = tmp_path / "r.db"
    con = store.connect(db)
    run = store.new_run(con)
    for s in SITES:
        store.save_site(con, run, s)
    con.close()
    return db, run


def test_site_fields_survive_the_database(tmp_path):
    db, run = _db(tmp_path)
    con = store.connect_readonly(db)
    back = store.load_site(con, run, "bank3")
    assert (back.subgroup, back.replaces, back.retried) == ("bank", "bank2", False)
    assert store.load_site(con, run, "bank2").retried is True


def test_attrition_counts_per_subgroup_sector_and_overall(tmp_path):
    db, run = _db(tmp_path)
    rows = {(r["sector"], r["subgroup"]): r for r in analysis.attrition_table(
        analysis.load_sites(store.connect_readonly(db), run))}
    bank = rows[("regulated_finance", "bank")]
    assert (bank["intended"], bank["reached"], bank["failed_blocked"], bank["retried"], bank["replaced"],
            bank["replacements"], bank["replacements_reached"], bank["final"]) == (2, 1, 1, 1, 1, 1, 1, 2)
    assert rows[("regulated_finance", "broker")]["failed_robots"] == 1
    mii = rows[("regulated_finance", "MII")]
    assert (mii["failed_error"], mii["replaced"], mii["final"]) == (1, 0, 0)        # reported reduced
    fin = rows[("regulated_finance", "all")]
    assert (fin["intended"], fin["reached"], fin["final"]) == (4, 1, 2)
    shop = rows[("commercial", "commercial")]
    assert (shop["intended"], shop["replaced"], shop["replacements_reached"], shop["final"]) == (2, 1, 0, 1)
    total = rows[("all", "all")]
    assert (total["intended"], total["replacements"], total["final"]) == (8, 2, 5)
    assert [r["subgroup"] for r in analysis.attrition_table(SITES)][:4] == ["MII", "bank", "broker", "all"]


def test_primary_analysis_uses_original_sites_and_t9_adds_the_replacements(tmp_path):
    db, run = _db(tmp_path)
    r = analysis.run_analysis(db, tmp_path / "o", run=run, key=KEY)
    assert {"T8_attrition", "T9_sensitivity_with_replacements"} <= set(r["tables"])

    def finance_n(name):
        with open(tmp_path / "o" / "tables" / f"{name}.csv", encoding="utf-8") as fh:
            row = next(x for x in csv.DictReader(fh) if x["group_b"] == "government")
        return int(row["n_a"])
    assert finance_n("T2_rq2_sector_tests") == 1          # bank1 only: the replacement bank3 is not in the primary
    assert finance_n("T9_sensitivity_with_replacements") == 2
    m = json.loads((tmp_path / "o" / "manifest.json").read_text(encoding="utf-8"))
    assert (m["primary_sites"], m["replacement_sites"]) == (8, 2)
    with open(tmp_path / "o" / "tables" / "T0_coverage.csv", encoding="utf-8") as fh:
        assert next(x for x in csv.DictReader(fh) if x["sector"] == "all")["sites"] == "8"
