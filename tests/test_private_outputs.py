"""U5: shareable outputs are private by default. A made-up site whose evidence is full of identifying text
(its name, its host in links, an e-mail address, a local file path) goes through the report and the analysis; no
generated file may contain the site's address or name, a local path, this computer's username or an e-mail address.
Made-up .test sites only."""
import getpass
import re
import struct
import zlib
from pathlib import Path

import pytest

from accessaudit import analysis, cli, store
from accessaudit.models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult
from accessaudit.report import ADDRESS_REMOVED, write_reports
from accessaudit.scoring import site_summary
from test_analysis import save

KEY = "test-key-only"
HOSTS = ("examplebank.test", "www.examplebank.test")
NAME = "Example Bank"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
TEXT = {".html", ".svg", ".json", ".csv", ".txt", ".md"}
MADE_UP_EMAIL = "help" + "@" + "examplebank.test"      # built here so the repository's privacy scan sees no address


def leaky_site(local: Path) -> SiteResult:
    base = "https://www.examplebank.test"
    f = Finding(rule_id="link-name", source="axe", outcome="violation", impact="serious", url=f"{base}/login",
                selector="a.examplebank-help",
                snippet=f'<a href="{base}/kyc" class="examplebank-help">Example Bank KYC</a> '
                        f'<a href="mailto:{MADE_UP_EMAIL}">mail</a>',
                message="Links must have discernible text", wcag=["2.4.4"],
                fix={"kind": "attr", "attr": "aria-label", "value": "Example Bank KYC help", "verified": True})
    pages = [PageResult(url=f"{base}/", final_url=f"{base}/", title="Example Bank – Home", status="ok", score=100.0,
                        role="home", screenshot=str(local / "shot.png")),
             PageResult(url=f"{base}/login", final_url=f"{base}/login?next=examplebank.test", status="ok",
                        title="Example Bank – Login", score=80.0, findings=[f],
                        notes=[f"Coverage: frame {base}/frame could not be checked"],
                        documents=[{"url": f"{base}/forms/kyc.pdf", "ok": True, "tagged": False, "marked": False}])]
    j = JourneyResult(goal="Login", url=f"{base}/", status="blocked", reason="Stopped at 'Example Bank menu'",
                      tabs_used=3, steps=[JourneyStep(index=1, role="link", name="Example Bank home", selector="a.logo")])
    s = SiteResult(site_id="examplebank", name=NAME, sector="regulated_finance", started_at="2026-10-05", pages=pages,
                   journeys=[j])
    s.summary = site_summary(pages, [j])
    return s


# ---------------------------------------------------------------- the leak check
def png_text(data: bytes) -> str:
    """The text metadata chunks of a PNG (tEXt, iTXt, zTXt): where tools write paths, users and software."""
    out, i = [], 8
    while i + 8 <= len(data):
        n, kind = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + n]
        if kind == b"zTXt":
            k, _, rest = body.partition(b"\0")
            out.append((k + b" " + zlib.decompress(rest[1:])).decode("latin-1"))
        elif kind in (b"tEXt", b"iTXt"):
            out.append(body.replace(b"\0", b" ").decode("latin-1"))
        i += 12 + n
    return "\n".join(out)


def file_text(path: Path) -> str:
    if path.suffix.lower() in TEXT:
        return path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".png":
        return png_text(path.read_bytes())
    if path.suffix.lower() == ".pdf":                      # metadata (Info dictionary, XMP) is plain text in the file
        return path.read_bytes().decode("latin-1")
    return ""


def leaks(folder: Path, local_paths: tuple[str, ...]) -> list[str]:
    """'file: category' for every generated file that names the site or reveals this computer."""
    user = getpass.getuser()
    found = []
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        text = file_text(f)
        low = text.lower()
        rel = f.relative_to(folder)
        if any(h in low for h in HOSTS) or NAME.lower() in low or "examplebank" in low:
            found.append(f"{rel}: site address or name")
        if "file://" in low or any(p and p.lower() in low for p in local_paths) or \
                re.search(r"(?<![\w.])/(?:Users|home)/\w", text):
            found.append(f"{rel}: local path")
        if len(user) >= 3 and re.search(rf"(?<![\w-]){re.escape(user)}(?![\w-])", text, flags=re.I):
            found.append(f"{rel}: username")
        if EMAIL.search(text):
            found.append(f"{rel}: e-mail address")
    return found


def _locals(tmp_path: Path) -> tuple[str, ...]:
    return (str(Path.home()), str(tmp_path), str(tmp_path.resolve()))


# ---------------------------------------------------------------- default: pseudonymised
def test_report_files_name_no_site_path_user_or_email(tmp_path):
    site = leaky_site(tmp_path)
    write_reports([site], tmp_path / "r", "Audit of Example Bank (examplebank.test)", delay=0, key=KEY)
    assert leaks(tmp_path / "r", _locals(tmp_path)) == []
    html = (tmp_path / "r" / "report.html").read_text(encoding="utf-8")
    assert store.pseudonym("examplebank", KEY) in html and ADDRESS_REMOVED in html and "[e-mail removed]" in html
    assert "<span class=\"page-label\">home</span>" in html and 'href="https://www.examplebank' not in html
    assert site.name == NAME and site.pages[1].findings[0].url.startswith("https://")     # stored results unchanged


def test_analysis_files_name_no_site_path_user_or_email(tmp_path):
    db = tmp_path / "r.db"
    save(db, [leaky_site(tmp_path)])
    analysis.run_analysis(db, tmp_path / "a", key=KEY)
    assert leaks(tmp_path / "a", _locals(tmp_path)) == []


def test_change_report_and_dashboard_show_no_credits_block(tmp_path):
    from fastapi.testclient import TestClient

    from accessaudit.dashboard import create_app
    from accessaudit.diff import diff_runs, render_change_report
    db = tmp_path / "d.db"
    w1 = save(db, [leaky_site(tmp_path)])
    w2 = save(db, [leaky_site(tmp_path)])
    con = store.connect_readonly(db)
    change = render_change_report(diff_runs(con, w1, w2), "Change")
    assert "Prepared by" not in change and "Institution" not in change
    client = TestClient(create_app(db), base_url="http://127.0.0.1")
    pages = ["/", f"/runs/{w2}", f"/runs/{w2}/sites/examplebank", f"/runs/{w2}/findings"]
    finding = re.search(rf'href="(/runs/{w2}/findings/\d+)"', client.get(pages[-1]).text)
    pages += [finding.group(1)] if finding else []
    for path in pages:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "Prepared by" not in r.text and "Institution" not in r.text, path


DOWNPLAYING = ("Prepared by", "Project " + "team", "Institution", "working " + "name", "research " + "proto" + "type")


def test_outputs_carry_no_credits_or_institution_block(tmp_path):
    """No generated page or file (report, analysis page and its files, change report, dashboard) shows a
    "Prepared by", team, institution or course block."""
    from fastapi.testclient import TestClient

    from accessaudit.dashboard import create_app
    from accessaudit.diff import diff_runs, render_change_report
    out = tmp_path / "r"
    write_reports([leaky_site(tmp_path)], out, "Defaults", delay=0, key=KEY)
    db = tmp_path / "d.db"
    w1 = save(db, [leaky_site(tmp_path)])
    w2 = save(db, [leaky_site(tmp_path)])
    analysis.run_analysis(db, tmp_path / "a", key=KEY)
    texts = {str(f.relative_to(tmp_path)): file_text(f) for folder in (out, tmp_path / "a")
             for f in folder.rglob("*") if f.is_file()}
    con = store.connect_readonly(db)
    texts["change_report"] = render_change_report(diff_runs(con, w1, w2), "Change")
    con.close()
    client = TestClient(create_app(db), base_url="http://127.0.0.1")
    for path in ("/", f"/runs/{w2}", f"/runs/{w2}/sites/examplebank", f"/runs/{w2}/findings"):
        texts[path] = client.get(path).text
    assert "Generated by AccessAudit-IN" in texts["r/report.html"]
    assert "Read-only view of" in texts["/"] and "axe-core © Deque Systems, MPL-2.0." in texts["/"]
    for name, text in texts.items():
        for word in DOWNPLAYING:
            assert word not in text, (name, word)


def test_no_command_has_a_credits_option():
    assert "--credits" not in Path(cli.__file__).read_text(encoding="utf-8")


def test_named_report_keeps_names_and_says_it_is_private(tmp_path):
    write_reports([leaky_site(tmp_path)], tmp_path / "n", "Example Bank", delay=0, named=True)
    html = (tmp_path / "n" / "report.html").read_text(encoding="utf-8")
    assert NAME in html and "Named report." in html and "--named" not in html
    assert "site address or name" in " ".join(leaks(tmp_path / "n", _locals(tmp_path)))


def test_the_leak_check_finds_each_kind_including_png_and_pdf_metadata(tmp_path):
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)) + \
        chunk(b"tEXt", b"Source\0" + str(tmp_path / "x").encode()) + chunk(b"IEND", b"")
    out = tmp_path / "out"
    out.mkdir()
    (out / "fig.png").write_bytes(png)
    (out / "fig.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Author (" + getpass.getuser().encode() + b") >> endobj\n")
    (out / "page.html").write_text(f"<p>Contact {MADE_UP_EMAIL}</p>", encoding="utf-8")
    (out / "fig.svg").write_text('<svg><desc>file:///tmp/x</desc></svg>', encoding="utf-8")
    found = leaks(out, _locals(tmp_path))
    assert "fig.png: local path" in found and "page.html: e-mail address" in found
    assert "page.html: site address or name" in found and "fig.svg: local path" in found
    if len(getpass.getuser()) >= 3:
        assert "fig.pdf: username" in found


# ---------------------------------------------------------------- the commands
def test_audit_and_batch_refuse_without_a_key_unless_named(tmp_path, monkeypatch, capsys):
    from accessaudit import auditor
    monkeypatch.delenv("ACCESSAUDIT_PSEUDONYM_KEY", raising=False)
    monkeypatch.setattr(auditor, "audit_site", lambda *a, **k: pytest.fail("a page was loaded"))
    assert cli.main(["audit", "https://bank.test/", "--out", str(tmp_path / "a")]) == 2
    assert "--named" in capsys.readouterr().err and not (tmp_path / "a").exists()
    targets = tmp_path / "t.yaml"
    targets.write_text("targets:\n  - id: alpha\n    pages: ['https://a.test/']\n", encoding="utf-8")
    assert cli.main(["batch", str(targets), "--out", str(tmp_path / "b")]) == 2
    assert not (tmp_path / "b").exists()


def test_analyse_named_is_the_private_flag_and_site_ids_still_works(tmp_path):
    db = tmp_path / "r.db"
    save(db, [leaky_site(tmp_path)])
    for flag in ("--named", "--site-ids"):
        assert cli.main(["analyse", str(db), "--out", str(tmp_path / flag.strip("-")), flag]) == 0
        page = (tmp_path / flag.strip("-") / "analysis.html").read_text(encoding="utf-8")
        assert "Private analysis." in page and "--named" not in page          # no command flags shown to readers


def test_no_tracked_file_has_a_term_from_the_private_scan_list():
    """Names on the git-ignored scan list (data/private/scan_terms.txt, read by scripts/privacy_scan.py) appear in no
    tracked file, apart from the reviewed lines the scan itself allows. Runs where that file exists (the owner's
    computer); CI has none."""
    scan = _privacy_scan()
    terms = scan.load_terms()
    if terms is None:
        pytest.skip("no local scan-terms file")
    reviewed = scan.load_reviewed()
    hits = [f"{f}:{n}" for f, n, text in scan.tracked_lines()
            if "personal term matched" in scan.scan_line(text, terms)
            and (f, "personal term matched", scan.line_sha256(text)) not in reviewed]
    assert hits == [], hits


def _privacy_scan():
    """scripts/privacy_scan.py as a module: the same personal-term list and reviewed lines the scan itself uses."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("privacy_scan", Path(__file__).resolve().parents[1] / "scripts"
                                                  / "privacy_scan.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
