"""B4 target-list builder: made-up register only (.test / .example domains), no network, no browser."""
import csv
import hashlib
import importlib.util
import re
import socket
import subprocess
from pathlib import Path

import pytest
import yaml

from accessaudit import config, targets
from accessaudit.auditor import page_entries
from accessaudit.crawler import TargetURLError, check_target_urls

ROOT = Path(__file__).resolve().parents[1]
REGISTER = ROOT / "tests" / "data" / "register_madeup.csv"


# ---------------------------------------------------------------- step 1: reading and classifying
def test_columns_are_found_by_name_case_insensitive():
    reg = targets.read_register(REGISTER)
    assert (reg["name_col"], reg["website_col"]) == ("Entity Name", "Website")
    assert [r["row"] for r in reg["rows"]] == list(range(1, 12))          # data rows, header not counted
    assert reg["rows"][0]["name"] == "Alpha Bank Ltd"


def test_columns_can_be_named_and_missing_ones_are_explained(tmp_path):
    f = tmp_path / "r.csv"
    f.write_text("Org,Site\nKappa Bank,https://kappa.test/\n", encoding="utf-8")
    with pytest.raises(targets.RegisterError, match="No name column found.*Org, Site"):
        targets.read_register(f)
    reg = targets.read_register(f, name_col="org", website_col="SITE")
    assert reg["rows"][0]["name"] == "Kappa Bank" and reg["rows"][0]["website"] == "https://kappa.test/"
    with pytest.raises(targets.RegisterError, match="Column 'Homepage' not found"):
        targets.read_register(f, name_col="Org", website_col="Homepage")


def test_byte_order_mark_from_spreadsheet_exports_is_ignored(tmp_path):
    f = tmp_path / "bom.csv"
    f.write_bytes("﻿Name,Website\nLambda Bank,lambda.test\n".encode("utf-8"))
    assert targets.read_register(f)["name_col"] == "Name"


def test_empty_file_is_refused(tmp_path):
    f = tmp_path / "empty.csv"
    f.write_text("", encoding="utf-8")
    with pytest.raises(targets.RegisterError, match="no header row"):
        targets.read_register(f)


def test_bare_domain_gets_https_and_is_marked_assumed():
    assert targets.normalise_website("www.bank.example") == ("https://www.bank.example/", True)
    assert targets.normalise_website("bank.test/open") == ("https://bank.test/open", True)


def test_full_addresses_are_kept_and_need_no_confirmation():
    assert targets.normalise_website("https://www.alpha-bank.test/") == ("https://www.alpha-bank.test/", False)
    assert targets.normalise_website("https://alpha.test") == ("https://alpha.test/", False)   # only "/" added
    assert targets.normalise_website("http://theta.test/") == ("http://theta.test/", False)    # never upgraded


@pytest.mark.parametrize("value,reason", [
    ("", "no website in the register"),
    ("   ", "no website in the register"),
    ("ftp://delta.test/", "Not a web address"),
    ("see annual report", "not a usable web address"),
    ("bank", "not a usable web address"),                  # no dot: not a domain, never guessed
    ("bank.test/a@b", "not a usable web address"),          # an "@" is never part of a guessed address
    ("javascript:alert(1)", "not a usable web address"),
])
def test_unusable_websites_are_refused_with_a_reason(value, reason):
    with pytest.raises(TargetURLError, match=reason):
        targets.normalise_website(value)


def test_ids_are_ascii_slugs_with_fallback_and_length_cap():
    assert targets.slug("Alpha Bank Ltd.", 1) == "alpha-bank-ltd"
    assert targets.slug("Crédit Fictif Épargne", 2) == "credit-fictif-epargne"
    assert targets.slug("भारत निधि बैंक", 6) == "site-6"                    # no Latin letters: row-based id
    assert len(targets.slug("A" * 200, 3)) <= config.TARGET_ID_MAX_CHARS


def test_classify_madeup_register():
    entries, todo = targets.classify(targets.read_register(REGISTER)["rows"])
    assert [(e["id"], e["url"], e["scheme_assumed"]) for e in entries] == [
        ("alpha-bank-ltd", "https://www.alpha-bank.test/", False),
        ("beta-securities", "https://www.beta-sec.test/", True),
        ("site-6", "https://nidhi-bank.test/", False),
        ("alpha-bank-ltd-2", "https://alpha-bank-2.test/", False),
        ("eta-finance", "https://www.bank.example/", True),
        ("theta-amc", "http://theta-amc.test/", False),
    ]
    assert entries[1]["register_value"] == "www.beta-sec.test"           # the original value is kept
    reasons = {t["row"]: t["reason"] for t in todo}
    assert reasons == {
        3: "no website in the register",
        4: "Not a web address: 'ftp://delta.test/'. Only http:// and https:// URLs with a host can be audited.",
        5: "same website as beta-securities (register row 2)",
        8: "not a usable web address: 'see annual report'",
        11: "no website in the register",
    }


def test_ids_stay_unique_even_when_a_name_looks_like_a_suffix():
    rows = [{"row": i, "name": n, "website": f"https://s{i}.test/"} for i, n in
            enumerate(["Bank", "Bank", "Bank 2"], start=1)]
    entries, _ = targets.classify(rows)
    assert [e["id"] for e in entries] == ["bank", "bank-2", "bank-2-2"]


def test_row_without_a_name_goes_to_todo():
    entries, todo = targets.classify([{"row": 1, "name": "", "website": "https://x.test/"}])
    assert entries == [] and todo[0]["reason"] == "no entity name in the register"


# ---------------------------------------------------------------- step 2: selection, output, script, no network
ARGS = ["--group", "regulated_finance", "--source", "Made-up register", "--source-url", "https://register.example/list",
        "--downloaded-on", "2026-10-01"]


def _script():
    spec = importlib.util.spec_from_file_location("build_targets", ROOT / "scripts" / "build_targets.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _build(tmp_path, *extra, name="regulated_finance.yaml"):
    out = tmp_path / name
    assert _script().main([str(REGISTER), *ARGS, "--out", str(out), *extra]) == 0
    return out, yaml.safe_load(out.read_text(encoding="utf-8"))


def test_parse_size_reads_indian_grouping():
    assert targets.parse_size("1,25,000") == 125000 and targets.parse_size(" 48500.5 ") == 48500.5
    assert targets.parse_size("") is None and targets.parse_size("n/a") is None


def test_top_ranks_by_the_stated_measure_and_keeps_picked_rows_without_website(tmp_path):
    _, spec = _build(tmp_path, "--top", "4", "--size-col", "total assets (rs crore)")
    assert spec["selection"] == "top 4 by Total Assets (Rs crore) (largest first)"
    # largest four: Alpha 1,25,000; Gamma 92,000 (no website); Bharat 75,000; Eta 60,000
    assert [t["register_row"] for t in spec["targets"]] == [1, 6, 9]
    reasons = {t["register_row"]: t["reason"] for t in spec["todo"]}
    assert reasons[3] == "no website in the register"                      # picked, stays picked, goes to TODO
    assert reasons[10].startswith("no number in size column")             # Theta AMC has no size: cannot rank
    assert 2 not in reasons and 4 not in reasons                           # not picked: neither target nor TODO


def test_sample_is_reproducible_and_in_register_order(tmp_path):
    rows = targets.read_register(REGISTER)["rows"]
    a, _, method = targets.select(rows, sample=5, seed=42)
    b, _, _ = targets.select(rows, sample=5, seed=42)
    assert [r["row"] for r in a] == [r["row"] for r in b] == sorted(r["row"] for r in a)
    assert len(a) == 5 and method == "random sample of 5 (seed 42)"


@pytest.mark.parametrize("kw,msg", [
    ({"top": 3, "sample": 3, "seed": 1}, "not both"),
    ({"top": 3}, "--size-col"),
    ({"top": 0, "size_col": "x"}, "positive"),
    ({"sample": 3}, "--seed"),
    ({"top": 3, "size_col": "Nope"}, "Size column 'Nope' not found"),
])
def test_selection_options_are_checked(kw, msg):
    with pytest.raises(targets.RegisterError, match=msg):
        targets.select(targets.read_register(REGISTER)["rows"], **kw)


def test_yaml_has_provenance_roles_journeys_and_the_safeguard(tmp_path):
    out, spec = _build(tmp_path)
    assert spec["register"] == {"name": "Made-up register", "url": "https://register.example/list",
                                "downloaded_on": "2026-10-01", "file": "register_madeup.csv", "rows": 11,
                                "sha256": hashlib.sha256(REGISTER.read_bytes()).hexdigest()}
    assert spec["selection"] == "all rows of the register" and spec["built_with"].startswith("accessaudit ")
    eta = next(t for t in spec["targets"] if t["id"] == "eta-finance")
    assert eta["pages"] == [{"url": "https://www.bank.example/", "role": "home"}]
    assert (eta["url_check"], eta["url_confirmed"], eta["register_value"]) == ("scheme assumed", False, "www.bank.example")
    assert [p["role"] for p in eta["pages_todo"]] == ["signup", "login", "contact", "document"]
    assert [j["goal"] for j in eta["journeys"]] == [j["goal"] for j in config.TARGET_JOURNEYS]
    assert all(j["url"] == "https://www.bank.example/" for j in eta["journeys"])
    alpha = spec["targets"][0]
    assert "url_check" not in alpha and "url_confirmed" not in alpha          # full https address: nothing assumed
    for t in spec["targets"]:
        assert (t["sector"], t["source"], t["downloaded_on"]) == ("regulated_finance", "Made-up register", "2026-10-01")
    assert out.read_text(encoding="utf-8").startswith("# Targets built from an official register")


def test_yaml_is_accepted_by_the_batch_loader(tmp_path):
    _, spec = _build(tmp_path)
    urls = [u for t in spec["targets"] for u, role in page_entries(t)] + \
           [j["url"] for t in spec["targets"] for j in t["journeys"]]
    check_target_urls(urls)                                                    # same checks as `accessaudit batch`
    assert all(role in config.PAGE_ROLES for t in spec["targets"] for _, role in page_entries(t))
    assert all(".test/" in u or ".example/" in u for u in urls)


def test_same_input_gives_byte_identical_files(tmp_path):
    a, _ = _build(tmp_path, "--sample", "6", "--seed", "3", name="a.yaml")
    b, _ = _build(tmp_path, "--sample", "6", "--seed", "3", name="b.yaml")
    assert a.read_bytes() == b.read_bytes()
    assert targets.todo_path(a).read_bytes() == targets.todo_path(b).read_bytes()


def test_todo_csv_lists_reasons_and_blocks_formulas(tmp_path):
    out, spec = _build(tmp_path)
    rows = list(csv.DictReader(open(targets.todo_path(out), encoding="utf-8", newline="")))
    assert [r["register_row"] for r in rows] == ["3", "4", "5", "8", "11"]
    assert rows[-1]["name"] == "'=Iota Bank"                                   # CSV-injection guard (store.csv_safe)
    assert spec["todo"][-1]["name"] == "=Iota Bank"                            # YAML keeps the register value as is


def test_existing_output_is_not_overwritten_without_force(tmp_path, capsys):
    out, _ = _build(tmp_path)
    assert _script().main([str(REGISTER), *ARGS, "--out", str(out)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert _script().main([str(REGISTER), *ARGS, "--out", str(out), "--force"]) == 0


@pytest.mark.parametrize("args,msg", [
    (["--downloaded-on", "01-10-2026"], "YYYY-MM-DD"),
    (["--downloaded-on", "2026-02-30"], "not a real date"),
    (["--source-url", "ftp://register.example/"], "Not a web address"),
])
def test_bad_provenance_is_refused(tmp_path, capsys, args, msg):
    assert _script().main([str(REGISTER), *ARGS, *args, "--out", str(tmp_path / "x.yaml")]) == 2
    assert msg in capsys.readouterr().err and not (tmp_path / "x.yaml").exists()


def test_unknown_group_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        _script().main([str(REGISTER), *ARGS, "--group", "pricing", "--out", str(tmp_path / "x.yaml")])


def test_builder_makes_no_network_access(tmp_path, monkeypatch):
    """Every way to open a connection or resolve a name raises; the whole script still runs."""
    def no_network(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket.socket, "connect_ex", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    out, spec = _build(tmp_path, "--top", "5", "--size-col", "Total Assets (Rs crore)")
    assert spec["targets"] and targets.todo_path(out).exists()


def test_builder_code_imports_no_network_library():
    for f in (ROOT / "accessaudit" / "targets.py", ROOT / "scripts" / "build_targets.py",
              ROOT / "scripts" / "targets_from_pages.py"):
        imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)", f.read_text(encoding="utf-8"), flags=re.M)
        bad = [m for m in imports if m.split(".")[0] in ("socket", "http", "requests", "httpx", "playwright", "ssl")
               or m.startswith("urllib.request")]
        assert bad == [], (f.name, bad)


# ---------------------------------------------------------------- step 3: batch and baseline refuse unconfirmed
def _no_browser(*a, **k):
    raise AssertionError("a browser was started")


def _targets_file(tmp_path, confirmed):
    out, spec = _build(tmp_path, name=f"t-{confirmed}.yaml")
    for t in spec["targets"]:
        if "url_confirmed" in t and confirmed is not None:
            t["url_confirmed"] = confirmed
    out.write_text(yaml.safe_dump(spec, allow_unicode=True, sort_keys=False), encoding="utf-8")
    return out


def test_unconfirmed_lists_only_assumed_entries_not_set_to_true():
    t = [{"id": "a", "url_check": "scheme assumed", "url_confirmed": False},
         {"id": "b", "url_check": "scheme assumed", "url_confirmed": "true"},   # a quoted string is not a confirmation
         {"id": "c", "url_check": "scheme assumed"},
         {"id": "d", "url_check": "scheme assumed", "url_confirmed": True},
         {"id": "e"}]                                                          # full https address in the register
    assert targets.unconfirmed(t) == ["a", "b", "c"]
    targets.require_confirmed([t[3], t[4]])                                   # no error


def test_batch_refuses_unconfirmed_entries_before_anything_starts(tmp_path, monkeypatch, capsys):
    from accessaudit import auditor, cli
    monkeypatch.setattr(auditor, "open_browser", _no_browser)
    out_dir = tmp_path / "run"
    assert cli.main(["batch", str(_targets_file(tmp_path, None)), "--out", str(out_dir)]) == 2
    err = capsys.readouterr().err
    assert "Refusing to run: 2 target(s)" in err and "beta-securities, eta-finance" in err
    assert "url_confirmed: true" in err
    assert not out_dir.exists()                                                 # no database, no report


def test_batch_passes_the_guard_once_entries_are_confirmed(tmp_path, monkeypatch):
    from accessaudit import auditor, cli

    class Stop(Exception):
        pass

    def opened(*a, **k):
        raise Stop                                                              # the guard let it through
    monkeypatch.setattr(auditor, "open_browser", opened)
    monkeypatch.setenv("ACCESSAUDIT_CONTACT", "https://contact.example/")    # .example counts as real: contact needed
    with pytest.raises(Stop):
        cli.main(["batch", str(_targets_file(tmp_path, True)), "--out", str(tmp_path / "run")])


def test_baseline_script_refuses_unconfirmed_entries(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("baseline_axe", ROOT / "scripts" / "baseline_axe.py")
    baseline = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(baseline)
    monkeypatch.setattr(baseline, "open_browser", _no_browser)
    db = tmp_path / "b" / "results.db"
    assert baseline.main([str(_targets_file(tmp_path, None)), "--db", str(db)]) == 2
    assert "beta-securities, eta-finance" in capsys.readouterr().err and not db.exists()


# ---------------------------------------------------------------- real registers and target lists stay off git
MADE_UP = (".test", ".example")
FILE_EXTENSIONS = {"md", "py", "csv", "yaml", "yml", "json", "txt", "pdf", "html", "xlsx", "mhtml"}


def _domains(text: str, structured: bool) -> set[str]:
    """Host names in URLs and www. names; in YAML/CSV files also every bare domain-like value."""
    found = {h.lower() for h in re.findall(r"https?://([a-z0-9][^/\s'\"<>)`]*)", text, flags=re.I)}
    found |= {h.lower() for h in re.findall(r"\bwww\.[a-z0-9.-]+[a-z]", text, flags=re.I)}
    if structured:
        found |= {h.lower() for h in re.findall(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b", text, flags=re.I)
                  if h.rsplit(".", 1)[-1].lower() not in FILE_EXTENSIONS}
    return {h.split(":")[0].rstrip(".") for h in found}


def _real(domains: set[str]) -> set[str]:
    return {d for d in domains if not d.endswith(MADE_UP)}


def test_domain_check_catches_real_domains():
    # .invalid is reserved (RFC 2606): never a real site, yet not one of the made-up suffixes, so it must be flagged
    assert _real(_domains("url: https://www.bank.invalid/login and www.amc.invalid", False)) == {"www.bank.invalid",
                                                                                                  "www.amc.invalid"}
    assert _real(_domains("website,broker.invalid\n", True)) == {"broker.invalid"}
    assert _real(_domains("see https://register.example/list, www.bank.example and pages_todo.csv", True)) == set()
    assert _real(_domains("the script added `https://` to the address", False)) == set()


def test_tracked_files_under_targets_use_only_made_up_domains():
    tracked = subprocess.run(["git", "ls-files", "targets"], cwd=ROOT, capture_output=True, text=True,
                             check=True).stdout.split()
    assert tracked, "git ls-files found nothing under targets/"
    for name in tracked:
        f = ROOT / name
        bad = _real(_domains(f.read_text(encoding="utf-8"), f.suffix in (".yaml", ".yml", ".csv")))
        assert bad == set(), (name, sorted(bad))


def test_data_folder_is_git_ignored_and_nothing_under_it_is_tracked():
    for path in ("data/registers/amfi.xlsx", "data/registers/banks.csv", "data/targets/regulated_finance.yaml",
                 "data/targets/regulated_finance.todo.csv", "data/anything"):
        assert subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT).returncode == 0, path
    tracked = subprocess.run(["git", "ls-files", "data"], cwd=ROOT, capture_output=True, text=True).stdout
    assert tracked == ""


def test_builder_writes_to_the_git_ignored_data_folder_by_default(tmp_path, monkeypatch):
    script = _script()
    assert script.DEFAULT_OUT_DIR == ROOT / "data" / "targets"
    monkeypatch.setattr(script, "DEFAULT_OUT_DIR", tmp_path / "data" / "targets")   # never write into the real data/
    assert script.main([str(REGISTER), *ARGS]) == 0
    out = tmp_path / "data" / "targets" / "regulated_finance.yaml"
    assert out.exists() and targets.todo_path(out).exists()


# ---------------------------------------------------------------- targets from confirmed pages (scripts/targets_from_pages.py)
def _csv(path: Path, header: list[str], rows: list[list[str]]) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerows([header, *rows])
    return path


WEB_HEADER = ["id", "name", "group", "subgroup", "official_website", "website_source", "confirmed"]
PAGE_HEADER = ["id", "role", "rank", "suggested_url", "link_text", "matched", "note", "site_status", "final_url",
               "https", "page_title", "confirmed"]


def _from_pages(tmp_path, pages: list[list[str]], *extra: str):
    web = _csv(tmp_path / "w.csv", WEB_HEADER, [
        ["bank", "Made-up Bank", "regulated_finance", "Banks", "https://www.bank.test/", "register", "yes"],
        ["portal", "Made-up Portal", "government", "", "https://portal.test/", "", "yes"],
        ["shop", "Made-up Shop", "commercial", "", "https://shop.test/", "", "no"]])
    pf = _csv(tmp_path / "p.csv", PAGE_HEADER, [r[:2] + ["1", r[2], "", "", "", "ok", "", "yes", "", r[3]]
                                                for r in pages])
    spec = importlib.util.spec_from_file_location("targets_from_pages", ROOT / "scripts" / "targets_from_pages.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    out = tmp_path / "t.yaml"
    code = mod.main(["--websites", str(web), "--pages", str(pf), "--out", str(out), *extra])
    return code, out


def test_converter_writes_confirmed_sites_and_pages_in_the_example_layout(tmp_path, monkeypatch, capsys):
    def no_network(*a, **k):
        raise AssertionError("network access attempted")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)
    code, out = _from_pages(tmp_path, [
        ["bank", "login", "https://netbanking.bank.test/login", "yes"],
        ["bank", "login", "https://www.bank.test/other-login", ""],          # not confirmed: left out
        ["bank", "contact", "https://www.bank.test/contact", "yes"],
        ["shop", "login", "https://shop.test/login", "yes"]])                # website not confirmed: no target
    assert code == 0
    spec = yaml.safe_load(out.read_text(encoding="utf-8"))
    assert [t["id"] for t in spec["targets"]] == ["bank", "portal"]
    bank = spec["targets"][0]
    assert (bank["name"], bank["sector"], bank["subgroup"]) == ("Made-up Bank", "regulated_finance", "Banks")
    assert page_entries(bank) == [("https://www.bank.test/", "home"), ("https://netbanking.bank.test/login", "login"),
                                  ("https://www.bank.test/contact", "contact")]
    assert [j["goal"] for j in bank["journeys"]] == [j["goal"] for j in config.TARGET_JOURNEYS]
    assert [j["match"] for j in bank["journeys"]] == [j["match"] for j in config.TARGET_JOURNEYS]   # English + Hindi
    assert {j["url"] for j in bank["journeys"]} == {"https://www.bank.test/"}
    assert "no confirmed signup, document page" in capsys.readouterr().err
    example = yaml.safe_load((ROOT / "examples" / "targets.example.yaml").read_text(encoding="utf-8"))
    assert set(example["targets"][0]) - {"source", "downloaded_on"} <= set(bank)
    assert _from_pages(tmp_path, [])[0] == 2                              # never overwritten silently


def test_converter_takes_only_the_chosen_ids_and_refuses_unclear_input(tmp_path, capsys):
    code, out = _from_pages(tmp_path, [], "--ids", "portal")
    assert code == 0 and [t["id"] for t in yaml.safe_load(out.read_text(encoding="utf-8"))["targets"]] == ["portal"]
    out.unlink()
    assert _from_pages(tmp_path, [], "--ids", "shop")[0] == 2                           # website not confirmed
    assert "Not a confirmed website: shop" in capsys.readouterr().err
    assert _from_pages(tmp_path, [["bank", "login", "https://www.bank.test/a", "yes"],
                                  ["bank", "login", "https://www.bank.test/b", "yes"]])[0] == 2
    assert "more than one confirmed login page" in capsys.readouterr().err
    assert _from_pages(tmp_path, [["bank", "login", "http://www.bank.example/login", "yes"]])[0] == 2
    assert "not an https:// address" in capsys.readouterr().err
    assert not out.exists()


def test_journey_phrases_are_the_approved_english_and_hindi_lists():
    match = {j["goal"]: j["match"] for j in config.TARGET_JOURNEYS}
    assert {"लॉग इन", "लॉगिन", "लॉग-इन", "साइन इन"} <= set(match["Login"])
    assert {"खाता खोलें", "खाता खोलिए", "नया खाता", "साइन अप", "पंजीकरण करें", "रजिस्टर करें"} <= set(
        match["Open account / Sign up"])
    assert {"संपर्क", "सम्पर्क", "शिकायत", "ग्राहक सेवा", "हेल्पलाइन"} <= set(match["Contact / Grievance"])
    # too general on their own: they also appear in footers ("Registered office", "पंजीकरण संख्या")
    assert not {"register", "पंजीकरण"} & {m for ms in match.values() for m in ms}
    assert all(m == m.strip() and m for ms in match.values() for m in ms)
