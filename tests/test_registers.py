"""Register converters (accessaudit/registers.py, scripts/convert_registers.py) on made-up files only."""
import csv
import hashlib
import importlib.util
import json
import re
import zipfile
from email.message import EmailMessage
from pathlib import Path

import pytest
import yaml
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from accessaudit import config, registers as R

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- made-up files
def xlsx(path: Path, rows: list[list]) -> Path:
    """A minimal .xlsx: shared strings for text, numbers as values, one empty cell left out per row."""
    strings, xml_rows = [], []
    for i, row in enumerate(rows, start=1):
        cells = []
        for j, v in enumerate(row):
            if v == "":
                continue
            ref = f"{chr(65 + j)}{i}"
            if isinstance(v, (int, float)):
                cells.append(f'<c r="{ref}"><v>{v}</v></c>')
            else:
                strings.append(v)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{i}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f'<workbook {ns}><sheets><sheet name="S" sheetId="1"/></sheets></workbook>')
        z.writestr("xl/sharedStrings.xml", f'<sst {ns}>' + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml",
                   f'<worksheet {ns}><sheetData>{"".join(xml_rows)}</sheetData></worksheet>')
    return path


def pdf(path: Path, pages: list[list[str]]) -> Path:
    c = canvas.Canvas(str(path), pagesize=A4)
    for lines in pages:
        for k, line in enumerate(lines):
            c.drawString(50, 800 - 14 * k, line)
        c.showPage()
    c.save()
    return path


def mhtml(path: Path, html: str) -> Path:
    msg = EmailMessage()
    msg["From"] = "<Saved by Blink>"
    msg["Subject"] = "Made-up page"
    msg.set_content("text part")
    msg.add_alternative(html, subtype="html")
    msg.replace_header("Content-Type", msg["Content-Type"].replace("multipart/alternative", "multipart/related"))
    path.write_bytes(msg.as_bytes())
    return path


def card_page(records: list[tuple[str, str]]) -> str:
    def card(t, v):
        return (f'<div class="card-view"><div class="title"><span>{t}</span></div>'
                f'<div class="value x"><span>{v}</span></div></div>')
    body = "".join(card("Name", n) + card("Registration No.", r) + card("Address", "1 Made-up Road")
                   for n, r in records)
    return f"<!DOCTYPE html><html><body><script>var x = '<div class=\"title\">no</div>';</script>{body}</body></html>"


# ---------------------------------------------------------------- format from the first bytes
def test_sniff_reads_the_content_not_the_extension(tmp_path):
    assert R.sniff(b"PK\x03\x04rest") == "xlsx"
    assert R.sniff(b"%PDF-1.7\n") == "pdf"
    assert R.sniff(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 8) == "xls-binary"
    assert R.sniff(b"\r\n\r\n<!DOCTYPE html><html>") == "html"
    assert R.sniff(b"<table><tr><td>Name</td></tr></table>") == "html"        # what a ".xls" download often is
    page = mhtml(tmp_path / "p.mhtml", "<html><body>x</body></html>").read_bytes()
    assert page.startswith(b"From:") and R.sniff(page) == "mhtml"
    assert R.sniff("﻿Company Name,Industry\n".encode("utf-8")) == "csv"


def test_binary_xls_is_refused_with_a_way_forward(tmp_path):
    f = tmp_path / "brokers.xls"
    f.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 64)
    with pytest.raises(R.RegisterFormatError, match="save it as CSV"):
        R.sebi_brokers(f)


def test_html_table_saved_as_xls_is_read_as_a_table(tmp_path):
    f = tmp_path / "brokers.xls"
    f.write_text("<html><table><tr><th>Name</th><th>Registration No.</th></tr>"
                 "<tr><td>Alpha Broking Ltd</td><td>INZ000000001</td></tr></table></html>", encoding="utf-8")
    assert R.sebi_brokers(f) == [{"name": "Alpha Broking Ltd", "registration_no": "INZ000000001"}]


# ---------------------------------------------------------------- readers per source
def test_xlsx_reader_keeps_gaps_and_shared_strings(tmp_path):
    rows = R.read_xlsx(xlsx(tmp_path / "a.xlsx", [["a", "", "c"], [1, 2.5]]))
    assert rows == [["a", "", "c"], ["1", "2.5"]]


def test_amfi_aum_takes_the_first_aum_column_and_skips_the_total(tmp_path):
    f = xlsx(tmp_path / "aum.xlsx", [["Average AUM for a quarter (Rs in Lakhs)"],
                                      ["Sr No", "Mutual Fund Name", "Average AUM"],
                                      ["", "", "Excluding Fund of Funds - Domestic", "Fund of Funds - Domestic"],
                                      ["1", "Alpha Mutual Fund", 500.5, 9], ["2", "Beta Mutual Fund", 900, 0],
                                      ["", "Grand Total", 1400.5, 9]])
    assert R.amfi_aum(f) == [{"name": "Alpha Mutual Fund", "average_aum_lakh": 500.5},
                             {"name": "Beta Mutual Fund", "average_aum_lakh": 900.0}]


def test_rbi_assets_fills_the_year_down_and_labels_banks_by_their_subtotal(tmp_path):
    f = xlsx(tmp_path / "assets.xlsx", [["", "Year", "Banks", "1. Cash", "Total Assets"],
                                         ["", "2025", "ALPHA BANK", 1, 300], ["", "", "BETA BANK", 1, 200],
                                         ["", "", "PUBLIC SECTOR BANKS", 2, 500], ["", "", "GAMMA BANK LTD.", 1, 900],
                                         ["", "", "PRIVATE SECTOR BANKS", 1, 900],
                                         ["", "", "ALL SCHEDULED COMMERCIAL BANKS", 3, 1400],
                                         ["", "2024", "ALPHA BANK", 1, 250]])
    got = R.rbi_assets(f, year="2025")
    assert [(b["name"], b["total_assets_crore"], b["rbi_group"]) for b in got] == [
        ("ALPHA BANK", 300.0, "public sector"), ("BETA BANK", 200.0, "public sector"),
        ("GAMMA BANK LTD.", 900.0, "private sector")]


def test_rbi_scb_list_joins_wrapped_names_and_skips_footnotes(tmp_path):
    f = pdf(tmp_path / "scb.pdf", [["List of Scheduled Commercial Banks (SCBs)", "SBI & Nationalised Banks",
                                    "Sr.No. Name of the Bank", "1. Alpha Bank", "Foreign banks in India",
                                    "Sl.No Name of bank", "1. Delta Cooperative Bank /", "Delta Raiffeisen B.A.",
                                    "2. Epsilon Bank Limited*", "*Wholly Owned Subsidiary"]])
    assert R.rbi_scb_list(f) == [{"name": "Alpha Bank", "bank_type": "public sector"},
                                 {"name": "Delta Cooperative Bank / Delta Raiffeisen B.A.", "bank_type": "foreign"},
                                 {"name": "Epsilon Bank Limited*", "bank_type": "foreign"}]


def test_sebi_cards_read_html_and_mhtml_pages_and_ignore_scripts(tmp_path):
    p1 = tmp_path / "p1.html"
    p1.write_text(card_page([("Alpha Mutual Fund", "MF/001/01/1")]), encoding="utf-8")
    p2 = mhtml(tmp_path / "p2.mhtml", card_page([("BETA MF", "MF/002/02/2"), ("Gamma MF (IDF)", "MF/003/03/3")]))
    got = R.sebi_cards([p1, p2])
    assert [(r["name"], r["registration_no"], r["file"]) for r in got] == [
        ("Alpha Mutual Fund", "MF/001/01/1", "p1.html"), ("BETA MF", "MF/002/02/2", "p2.mhtml"),
        ("Gamma MF (IDF)", "MF/003/03/3", "p2.mhtml")]


def test_sebi_miis_takes_only_the_named_abbreviations(tmp_path):
    f = mhtml(tmp_path / "miis.mhtml", "<html><body><strong>Alpha Stock Exchange (ASE)</strong><p>Know Your Customer "
                                       "(KYC)</p><strong>Beta Depository Limited (BDL)</strong></body></html>")
    assert R.sebi_miis(f, ("ASE", "BDL", "CXX")) == [{"abbreviation": "ASE", "name": "Alpha Stock Exchange"},
                                                      {"abbreviation": "BDL", "name": "Beta Depository Limited"}]


def test_nse_constituents_rejects_other_csv_files(tmp_path):
    good = tmp_path / "ind_x.csv"
    good.write_text("Company Name,Industry,Symbol,Series,ISIN Code\n"
                    "Alpha Ltd.,Consumer Services,ALPHA,EQ,INE000A01011\n", encoding="utf-8")
    assert R.nse_constituents(good)[0] == {"name": "Alpha Ltd.", "industry": "Consumer Services", "symbol": "ALPHA",
                                           "isin": "INE000A01011", "index_file": "ind_x.csv"}
    bad = tmp_path / "other.csv"
    bad.write_text("name,website\nAlpha,https://alpha.test/\n", encoding="utf-8")
    with pytest.raises(R.RegisterFormatError):
        R.nse_constituents(bad)


NESDA_PAGES = [
    ["53", "Some other table", "2.6 Progress across Central Ministry Services Portals", "In the following sub-section",
     "S.", "No. Ministry Name", "Services Portals", "Overall Score Improved Assessment Parameters", "2019 2021",
     "1 Alpha Affairs 0.58 0.56", "• Accessibility"],
    ["54", "National e-Governance Service Delivery Assessment 2021", "2", "Beta & Industry", "– Gamma e-",
     "Marketplace (GM)", "- 0.68 • No baseline data of 2019 for comparison", "3 Delta Welfare 0.37 -",
     "• Adequate data not provided", "Key Observations for Central Ministry Services Portals"],
]


def test_nesda_portals_skips_page_numbers_bullets_and_joins_wrapped_names(tmp_path):
    got = R.nesda_portals(pdf(tmp_path / "nesda.pdf", NESDA_PAGES))
    assert got == [{"s_no": 1, "portal": "Alpha Affairs", "score_2019": "0.58", "score_2021": "0.56"},
                   {"s_no": 2, "portal": "Beta & Industry – Gamma e-Marketplace (GM)", "score_2019": "-",
                    "score_2021": "0.68"},
                   {"s_no": 3, "portal": "Delta Welfare", "score_2019": "0.37", "score_2021": "-"}]


def test_nesda_portals_refuses_a_table_with_missing_rows(tmp_path):
    row_2 = ("2", "Beta", "– Gamma", "Marketplace", "-")
    pages = [NESDA_PAGES[0], [line for line in NESDA_PAGES[1] if not line.startswith(row_2)]]
    with pytest.raises(R.RegisterFormatError, match="numbered"):
        R.nesda_portals(pdf(tmp_path / "nesda.pdf", pages))


# ---------------------------------------------------------------- names
def test_normalise_ignores_case_punctuation_legal_suffixes_and_mf():
    assert R.normalise("Alpha & Beta Bank Ltd.") == R.normalise("ALPHA AND BETA BANK LIMITED") == "ALPHA AND BETA BANK"
    assert R.normalise("Gamma MF (IDF)") == R.normalise("Gamma Mutual Fund") == "GAMMA MUTUAL FUND"


def test_match_is_exact_and_lists_near_misses_without_choosing_one():
    cands = {R.normalise(n): {"name": n} for n in ("Kappa Mutual Fund", "Alpha Broking Limited")}
    assert R.match("ALPHA BROKING LTD", cands) == ({"name": "Alpha Broking Limited"}, [])
    assert R.match("Kappa Holdings Mutual Fund", cands) == (None, ["Kappa Mutual Fund"])   # words of one in the other
    assert R.match("Alpha Brokng Ltd", cands) == (None, ["Alpha Broking Limited"])          # one letter off
    assert R.match("Omega Holdings", cands) == (None, [])


def test_broker_header_is_found_below_a_title_and_column_groups_and_only_two_columns_are_read(tmp_path):
    f = tmp_path / "brokers.csv"
    f.write_text('"Registered Stock Brokers in equity segment as on Jan 1, 2026",,,,,\r\n'
                 ',,Address,,,\r\n'
                 'Name,Registration No.,Contact Person,Email-Id,Exchange Name,Trade Name\r\n'
                 'ALPHA BROKING LIMITED,INZ1,Made-up Contact,made-up-mail,Made-up Exchange,ALPHA\r\n'
                 'ALPHA BROKING LIMITED,INB2,,,Other Exchange,ALPHA\r\n'
                 'BETA BROKING LIMITED,,,,Made-up Exchange,BETA\r\n', encoding="utf-8")   # no number: skipped
    assert R.sebi_brokers(f) == [{"name": "ALPHA BROKING LIMITED", "registration_no": "INZ1"},
                                 {"name": "ALPHA BROKING LIMITED", "registration_no": "INB2"}]


def test_broker_file_without_the_exact_columns_near_the_top_is_refused(tmp_path):
    f = tmp_path / "brokers.csv"
    f.write_text("Broker Name,Registration Date\nAlpha,2020\n", encoding="utf-8")       # "name" alone is not enough
    with pytest.raises(R.RegisterFormatError, match="'Name' and 'Registration No.'"):
        R.sebi_brokers(f)
    f.write_text("title\n" * config.REGISTER_HEADER_ROWS + "Name,Registration No.\nAlpha,INZ1\n", encoding="utf-8")
    with pytest.raises(R.RegisterFormatError, match="first"):
        R.sebi_brokers(f)


# ---------------------------------------------------------------- the sampling plan
FILES = {"amfi": "aum.xlsx", "rbi_assets": "assets.xlsx", "miis": "miis.mhtml"}


def _amcs(n):
    return [{"name": f"Fund{i:02d} Mutual Fund", "average_aum_lakh": 1000 - i} for i in range(n)]


def test_regulated_takes_the_largest_confirms_each_and_never_fills_a_gap():
    amcs = _amcs(10)
    mfs = [{"name": f"FUND{i:02d} MF", "registration_no": f"MF/{i}"} for i in range(10) if i != 3]
    banks = [{"name": f"B{i} BANK LTD.", "total_assets_crore": 100 - i} for i in range(10)]
    scb = [{"name": f"B{i} Bank Limited", "bank_type": "private sector"} for i in range(10) if i != 0]
    miis = [{"abbreviation": a, "name": f"{a} Exchange"} for a in config.REGISTER_MIIS[:-1]]
    rows, todo = R.select_regulated(amcs, mfs, banks, scb, miis, [], None, FILES)
    cats = [r["category"] for r in rows]
    assert cats.count("asset management company") == config.REGISTER_TOP_AMCS - 1    # Fund03 unconfirmed, no stand-in
    assert cats.count("scheduled commercial bank") == config.REGISTER_TOP_BANKS - 1    # B0 not on the SCB list
    assert cats.count("market infrastructure institution") == len(config.REGISTER_MIIS) - 1
    assert {t["name"] for t in todo} == {"Fund03 Mutual Fund", "B0 BANK LTD.", config.REGISTER_MIIS[-1],
                                         "(stockbrokers)"}
    assert all(r["website"] == "" for r in rows)                                       # never guessed
    assert next(r for r in rows if r["name"] == "B1 BANK LTD.")["reference"] == "private sector"


def test_brokers_need_an_exact_name_match_and_are_counted_once_per_registration():
    constituents = [{"name": "Alpha Broking Ltd.", "index_file": "a.csv"},
                    {"name": "ALPHA BROKING LIMITED", "index_file": "b.csv"},           # same broker in both indices
                    {"name": "Alpha Brokng Ltd.", "index_file": "b.csv"},               # near miss: TODO only
                    {"name": "Beta Asset Management Ltd.", "index_file": "a.csv"}]      # not a broker: ignored
    brokers = [{"name": "ALPHA BROKING LIMITED", "registration_no": "INZ1"}]
    rows, todo = R.select_regulated([], [], [], [], [], constituents, brokers, FILES)
    assert [(r["name"], r["category"], r["reference"]) for r in rows if r["category"] == "stockbroker"] == [
        ("Alpha Broking Ltd.", "stockbroker", "INZ1")]
    broker_todo = [t for t in todo if t["near_misses"]]
    assert [(t["name"], t["near_misses"]) for t in broker_todo] == [("Alpha Brokng Ltd.", "ALPHA BROKING LIMITED")]


def test_a_broker_on_several_exchanges_is_one_entry_with_all_its_registration_numbers():
    brokers = [{"name": "ALPHA BROKING LIMITED", "registration_no": "INZ1"},
               {"name": "Alpha Broking Ltd", "registration_no": "INB2"}]
    rows, _ = R.select_regulated([], [], [], [], [], [{"name": "Alpha Broking Ltd.", "index_file": "a.csv"}],
                                 brokers, FILES)
    assert [(r["name"], r["reference"]) for r in rows if r["category"] == "stockbroker"] == [
        ("Alpha Broking Ltd.", "INB2; INZ1")]


def test_financial_services_constituents_without_an_exact_broker_match_go_to_todo_once():
    constituents = [{"name": "Delta Ventures Ltd.", "industry": "Financial Services", "index_file": "a.csv"},
                    {"name": "DELTA VENTURES LIMITED", "industry": "Financial Services", "index_file": "b.csv"},
                    {"name": "Epsilon Shop Ltd.", "industry": "Consumer Services", "index_file": "b.csv"}]
    brokers = [{"name": "DELTA INVEST TECH PRIVATE LIMITED", "registration_no": "INZ7"}]
    rows, todo = R.select_regulated([], [], [], [], [], constituents, brokers, FILES)
    assert [r for r in rows if r["category"] == "stockbroker"] == []
    broker_todo = [t for t in todo if "broker" in t["reason"]]
    assert [t["name"] for t in broker_todo] == ["Delta Ventures Ltd."]                 # once, and never Epsilon
    assert "manual match" in broker_todo[0]["reason"]
    manual = {"DELTA VENTURES": "DELTA INVEST TECH"}                                   # listed parent -> subsidiary
    rows, todo = R.select_regulated([], [], [], [], [], constituents, brokers, FILES, manual)
    assert [(r["name"], r["reference"]) for r in rows if r["category"] == "stockbroker"] == [
        ("Delta Ventures Ltd.", "INZ7")]
    assert [t for t in todo if "broker" in t["reason"]] == []


def _decision_file(path: Path, rows: list[list[str]]) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows(rows)
    return path


def test_manual_matches_use_only_confirmed_rows_and_need_a_reason(tmp_path):
    assert R.manual_matches(tmp_path / "missing.csv") == {}                         # no file: no decisions
    f = _decision_file(tmp_path / "manual_matches.csv", [
        list(R.MANUAL_MATCH_COLUMNS),
        ["Kappa Holdings Mutual Fund", "Kappa Mutual Fund", "confirmed", "same AMC; the SEBI list uses the short name"],
        ["Kappa Two Mutual Fund", "Kappa Mutual Fund", "rejected", "a different AMC"]])
    assert R.manual_matches(f) == {"KAPPA HOLDINGS MUTUAL FUND": "KAPPA MUTUAL FUND"}
    _decision_file(f, [list(R.MANUAL_MATCH_COLUMNS),
                       ["Kappa Holdings Mutual Fund", "Kappa Mutual Fund", "confirmed", ""]])
    with pytest.raises(R.RegisterFormatError, match="reason"):
        R.manual_matches(f)
    _decision_file(f, [["source_name", "register_name"], ["a", "b"]])
    with pytest.raises(R.RegisterFormatError, match="expected the columns"):
        R.manual_matches(f)


def test_a_confirmed_manual_match_turns_a_near_miss_into_a_selected_row():
    amcs = [{"name": "Kappa Holdings Mutual Fund", "average_aum_lakh": 10}]
    mfs = [{"name": "Kappa Mutual Fund", "registration_no": "MF/9"}]
    rows, todo = R.select_regulated(amcs, mfs, [], [], [], [], [], FILES)
    assert rows == [] and [(t["name"], t["near_misses"]) for t in todo if t["near_misses"]] == [
        ("Kappa Holdings Mutual Fund", "Kappa Mutual Fund")]
    manual = {"KAPPA HOLDINGS MUTUAL FUND": "KAPPA MUTUAL FUND"}
    rows, todo = R.select_regulated(amcs, mfs, [], [], [], [], [], FILES, manual)
    assert [(r["name"], r["reference"]) for r in rows] == [("Kappa Holdings Mutual Fund", "MF/9")]
    assert [t["name"] for t in todo if t["near_misses"]] == []
    rows, _ = R.select_regulated(amcs, [], [], [], [], [], [], FILES, manual)    # target not on the list: no match
    assert rows == []


def test_todo_rows_the_project_lead_excluded_move_to_the_excluded_list_with_the_reason():
    todo = [R._todo("regulated_finance", "Delta Registrars Ltd.", "not a broker by exact name"),
            R._todo("regulated_finance", "Zeta Ventures Ltd.", "not a broker by exact name"),
            R._todo("commercial", "Delta Registrars Ltd.", "name suggests a PSU")]       # other group: untouched
    left, excluded = R.resolve_todo(todo, {"regulated_finance": {"DELTA REGISTRARS": "registrar, not sampled"}})
    assert [(t["group"], t["name"]) for t in left] == [("regulated_finance", "Zeta Ventures Ltd."),
                                                       ("commercial", "Delta Registrars Ltd.")]
    assert excluded == [{"group": "regulated_finance", "name": "Delta Registrars Ltd.",
                         "reason": "excluded by hand: registrar, not sampled", "near_misses": ""}]


def test_manual_exclusions_need_a_known_group_and_a_reason(tmp_path):
    f = _decision_file(tmp_path / "manual_exclusions.csv", [
        list(R.MANUAL_EXCLUSION_COLUMNS),
        ["commercial", "Indian Railway Made-up Corporation Ltd.", "government-owned"]])
    assert R.manual_exclusions(f) == {"commercial": {"INDIAN RAILWAY MADE UP CORPORATION": "government-owned"}}
    _decision_file(f, [list(R.MANUAL_EXCLUSION_COLUMNS), ["shops", "Alpha Shop Ltd.", "not a group"]])
    with pytest.raises(R.RegisterFormatError, match="unknown group"):
        R.manual_exclusions(f)


def test_government_takes_all_assessed_portals_up_to_the_cap_else_a_seeded_sample():
    few = [{"s_no": i, "portal": f"P{i}", "score_2019": "-", "score_2021": "-" if i == 2 else "0.5"} for i in (1, 2, 3)]
    rows, excluded = R.select_government(few, "nesda.pdf")
    assert [r["name"] for r in rows] == ["P1", "P3"] and [e["name"] for e in excluded] == ["P2"]
    many = [{"s_no": i, "portal": f"P{i}", "score_2019": "-", "score_2021": "0.5"}
            for i in range(1, config.REGISTER_GOV_MAX + 6)]
    a, _ = R.select_government(many, "nesda.pdf")
    b, _ = R.select_government(list(reversed(many)), "nesda.pdf")
    assert len(a) == config.REGISTER_GOV_MAX
    assert [r["reference"] for r in a] == sorted([r["reference"] for r in a], key=lambda s: int(s.rsplit(" ", 1)[1]))
    assert {r["name"] for r in a} == {r["name"] for r in R.select_government(many, "nesda.pdf")[0]}   # same seed
    assert len(b) == config.REGISTER_GOV_MAX
    c, ex = R.select_government(many, "nesda.pdf", {R.normalise(a[0]["name"]): "made-up reason"})
    assert [r["name"] for r in c] == [r["name"] for r in a[1:]]          # same sample, nothing drawn in its place
    assert ex[-1]["reason"] == "excluded by hand: made-up reason"


def test_manual_exclusions_are_recognised_in_the_current_wording():
    assert R.is_manual_exclusion(R.MANUAL_EXCLUSION + "made-up reason")
    assert R.is_manual_exclusion("excluded by hand: registrar, not sampled")
    assert not R.is_manual_exclusion("excluded: already in an earlier group")   # a protocol rule, not by hand


def test_manual_exclusions_are_recognised_in_the_older_wording_of_existing_register_files():
    older = R.OLDER_MANUAL_EXCLUSIONS[0] + "registrar, not sampled"
    assert R.is_manual_exclusion(older)
    assert not R.is_manual_exclusion("excluded: not named on the register")


def test_commercial_drops_financial_services_and_earlier_groups_and_flags_possible_psus():
    cons = [{"name": "Alpha Shop Ltd.", "industry": "Consumer Services", "symbol": "ALPHA", "index_file": "i.csv"},
            {"name": "Beta Pay Ltd.", "industry": "Financial Services", "symbol": "BETA", "index_file": "i.csv"},
            {"name": "Gamma Broking Ltd.", "industry": "Consumer Services", "symbol": "GAMMA", "index_file": "i.csv"},
            {"name": "Indian Railway Made-up Corporation Ltd.", "industry": "Consumer Services", "symbol": "IRMC",
             "index_file": "i.csv"}]
    rows, todo, excluded = R.select_commercial(cons, {R.normalise("Gamma Broking Limited")})
    assert [r["name"] for r in rows] == ["Alpha Shop Ltd.", "Indian Railway Made-up Corporation Ltd."]
    assert [(e["name"], e["reason"].split(":")[0]) for e in excluded] == [("Beta Pay Ltd.", "excluded"),
                                                                          ("Gamma Broking Ltd.", "excluded")]
    assert [t["name"] for t in todo] == ["Indian Railway Made-up Corporation Ltd."]
    rows, todo, excluded = R.select_commercial(cons, set(),
                                               {"INDIAN RAILWAY MADE UP CORPORATION": "government-owned"})
    assert [r["name"] for r in rows] == ["Alpha Shop Ltd.", "Gamma Broking Ltd."] and todo == []
    assert excluded[-1] == {"group": "commercial", "name": "Indian Railway Made-up Corporation Ltd.",
                            "reason": "excluded by hand: government-owned", "near_misses": ""}


# ---------------------------------------------------------------- the script, end to end
def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _made_up_registers(d: Path):
    xlsx(d / "average-aum.xlsx", [["Sr No", "Mutual Fund Name", "Average AUM"], ["1", "Alpha Mutual Fund", 900]])
    xlsx(d / "rbi_strbi_table1_assets.xlsx", [["", "Year", "Banks", "Total Assets"], ["", "2025", "ALPHA BANK", 300],
                                              ["", "", "PUBLIC SECTOR BANKS", 300]])
    pdf(d / "rbi_scb_list.pdf", [["SBI & Nationalised Banks", "1. Alpha Bank"]])
    (d / "sebi_mutual_funds_p1.html").write_text(card_page([("ALPHA MF", "MF/001")]), encoding="utf-8")
    mhtml(d / "sebi_mutual_funds_p2.mhtml", card_page([("Beta MF", "MF/002")]))
    mhtml(d / "sebi_mutual_funds_p3.mhtml", card_page([("Gamma MF", "MF/003")]))
    mhtml(d / "sebi_miis.mhtml", "<html><body>" + "".join(f"<b>{a} Made-up Institution ({a})</b>"
                                                          for a in config.REGISTER_MIIS) + "</body></html>")
    (d / "sebi_brokers_saved.csv").write_text("Name,Registration No.\nOmega Broking Limited,INZ9\n", encoding="utf-8")
    hdr = "Company Name,Industry,Symbol,Series,ISIN Code\n"
    (d / "ind_capital.csv").write_text(hdr + "Omega Broking Ltd.,Financial Services,OMEGA,EQ,INE0\n", encoding="utf-8")
    (d / "ind_internet.csv").write_text(hdr + "Sigma Shop Ltd.,Consumer Services,SIGMA,EQ,INE1\n"
                                        "Omega Broking Ltd.,Financial Services,OMEGA,EQ,INE0\n", encoding="utf-8")
    pdf(d / "nesda_2021_report.pdf", NESDA_PAGES)


def test_script_converts_made_up_registers_and_records_sha256(tmp_path, capsys):
    d = tmp_path / "registers"
    d.mkdir()
    _made_up_registers(d)
    args = ["--dir", str(d), "--brokers", "sebi_brokers_saved.csv", "--nse", "ind_capital.csv", "ind_internet.csv"]
    assert _script("convert_registers").main(args) == 0
    groups = {g: list(csv.DictReader(open(d / f"{g}.csv", encoding="utf-8")))
              for g in ("regulated_finance", "government", "commercial")}
    assert [r["category"] for r in groups["regulated_finance"]] == ["asset management company",
                                                                    "scheduled commercial bank",
                                                                    *["market infrastructure institution"] * 7,
                                                                    "stockbroker"]
    assert [r["name"] for r in groups["government"]] == ["Alpha Affairs",
                                                         "Beta & Industry – Gamma e-Marketplace (GM)"]
    assert [r["name"] for r in groups["commercial"]] == ["Sigma Shop Ltd."]
    sources = json.loads((d / "regulated_finance.sources.json").read_text(encoding="utf-8"))
    assert {s["file"] for s in sources} >= {"average-aum.xlsx", "sebi_brokers_saved.csv", "rbi_scb_list.pdf"}
    assert all(s["sha256"] == hashlib.sha256((d / s["file"]).read_bytes()).hexdigest() for s in sources)
    for name in ("amc_aum.csv", "sebi_mutual_funds.csv", "banks_assets.csv", "rbi_scb_list.csv", "mii.csv",
                 "sebi_brokers.csv", "nse_constituents.csv", "nesda_portals.csv", "registers_todo.csv",
                 "registers_excluded.csv"):
        assert (d / name).exists(), name

    out = tmp_path / "targets" / "government.yaml"
    assert _script("build_targets").main([str(d / "government.csv"), "--group", "government", "--source", "NeSDA 2021",
                                          "--source-url", "https://register.example/nesda", "--downloaded-on",
                                          "2026-10-26", "--out", str(out)]) == 0
    spec = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert spec["register"]["sha256"] == hashlib.sha256((d / "government.csv").read_bytes()).hexdigest()
    assert spec["register"]["source_files"] == [{"file": "nesda_2021_report.pdf",
                                                 "sha256": hashlib.sha256((d / "nesda_2021_report.pdf").read_bytes())
                                                 .hexdigest()}]
    assert spec["targets"] == [] and len(spec["todo"]) == 2            # no websites in NeSDA: all left for the lead


def test_script_applies_and_records_the_project_leads_decisions(tmp_path, capsys):
    d = tmp_path / "registers"
    d.mkdir()
    _made_up_registers(d)
    _decision_file(d / "manual_exclusions.csv", [list(R.MANUAL_EXCLUSION_COLUMNS),
                                                 ["commercial", "Sigma Shop Ltd.", "government-owned"]])
    args = ["--dir", str(d), "--brokers", "sebi_brokers_saved.csv", "--nse", "ind_capital.csv", "ind_internet.csv"]
    assert _script("convert_registers").main(args) == 0
    assert list(csv.DictReader(open(d / "commercial.csv", encoding="utf-8"))) == []
    excluded = list(csv.DictReader(open(d / "registers_excluded.csv", encoding="utf-8")))
    assert {"group": "commercial", "name": "Sigma Shop Ltd.", "reason": "excluded by hand: "
            "government-owned", "near_misses": ""} in excluded
    sources = json.loads((d / "commercial.sources.json").read_text(encoding="utf-8"))
    assert [s["file"] for s in sources] == ["ind_internet.csv", "manual_exclusions.csv"]
    assert "manual exclusions used: 1 of 1" in capsys.readouterr().out
    _decision_file(d / "manual_exclusions.csv", [list(R.MANUAL_EXCLUSION_COLUMNS),
                                                 ["government", "Alpha Affairs", "no specific portal named"]])
    assert _script("convert_registers").main(args) == 0
    captured = capsys.readouterr()
    assert [r["name"] for r in csv.DictReader(open(d / "government.csv", encoding="utf-8"))] == [
        "Beta & Industry – Gamma e-Marketplace (GM)"]
    assert {"group": "government", "name": "Alpha Affairs", "reason": "excluded by hand: no specific "
            "portal named", "near_misses": ""} in list(csv.DictReader(open(d / "registers_excluded.csv",
                                                                            encoding="utf-8")))
    assert "manual exclusions used: 1 of 1" in captured.out and "not used" not in captured.err
    assert [s["file"] for s in json.loads((d / "government.sources.json").read_text(encoding="utf-8"))] == [
        "nesda_2021_report.pdf", "manual_exclusions.csv"]
    _decision_file(d / "manual_exclusions.csv", [list(R.MANUAL_EXCLUSION_COLUMNS),
                                                 ["commercial", "Sigma Shop Ltd.", "government-owned"],
                                                 ["regulated_finance", "Unknown Ltd.", "a typo in the name"]])
    assert _script("convert_registers").main(args) == 0
    captured = capsys.readouterr()
    assert "manual exclusions used: 1 of 2" in captured.out and "not used" in captured.err   # a typo is reported


def test_no_broker_contact_details_reach_any_output(tmp_path):
    d = tmp_path / "registers"
    d.mkdir()
    _made_up_registers(d)
    contact = ("MADEUP-ADDRESS-LINE", "made-up-mail-box", "0000011111", "MADEUP-CONTACT-PERSON")
    (d / "sebi_brokers_saved.csv").write_text(
        '"Registered Stock Brokers (made up)",,,,,\n,,Address,,,\n'
        "Name,Registration No.,Contact Person,Address,Email-Id,Telephone\n"
        f"Omega Broking Limited,INZ9,{contact[3]},{contact[0]},{contact[1]},{contact[2]}\n", encoding="utf-8")
    args = ["--dir", str(d), "--brokers", "sebi_brokers_saved.csv", "--nse", "ind_capital.csv", "ind_internet.csv"]
    assert _script("convert_registers").main(args) == 0
    with open(d / "sebi_brokers.csv", encoding="utf-8") as fh:
        assert next(csv.reader(fh)) == ["name", "registration_no"]
    outputs = [f for f in d.iterdir() if f.name != "sebi_brokers_saved.csv" and f.suffix in (".csv", ".json")]
    assert len(outputs) >= 10
    for f in outputs:
        text = f.read_text(encoding="utf-8")
        assert not any(x in text for x in contact), f.name


def test_script_refuses_to_overwrite_an_input_file(tmp_path, capsys):
    d = tmp_path / "registers"
    d.mkdir()
    _made_up_registers(d)
    (d / "sebi_brokers.csv").write_text("Name,Registration No.\nOmega Broking Limited,INZ9\n", encoding="utf-8")
    before = (d / "sebi_brokers.csv").read_bytes()
    assert _script("convert_registers").main(["--dir", str(d), "--nse", "ind_capital.csv", "ind_internet.csv"]) == 2
    assert "Refusing to overwrite" in capsys.readouterr().err and (d / "sebi_brokers.csv").read_bytes() == before


def test_converter_code_imports_no_network_library_and_nothing_beyond_pypdf():
    for f in (ROOT / "accessaudit" / "registers.py", ROOT / "scripts" / "convert_registers.py"):
        imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", f.read_text(encoding="utf-8"), flags=re.M)
        bad = [m for m in imports if m.split(".")[0] in ("socket", "http", "requests", "httpx", "playwright", "ssl")
               or m.startswith("urllib.request")]
        assert bad == [], (f.name, bad)
        third_party = {m.split(".")[0] or "accessaudit" for m in imports} - {   # "from . import" = this package
            "__future__", "accessaudit", "csv", "difflib", "email",
            "hashlib", "io", "random", "re", "zipfile", "xml", "html", "pathlib", "argparse", "json", "sys"}
        assert third_party <= {"pypdf"}, (f.name, third_party)
