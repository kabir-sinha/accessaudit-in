"""scripts/privacy_scan.py on fake values only. Every value is assembled at run time (e.g. "alice" + "@" + ...), so
this file itself passes the scan it tests."""
import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("privacy_scan", ROOT / "scripts" / "privacy_scan.py")
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)

AT, DOT = "@", "."
FAKE = {
    "e-mail address": "write to alice" + AT + "example" + DOT + "test",
    "phone number": "call " + "98" + "76543210",
    "ID number": "id " + "1234 " + "5678 " + "9012",
    "home-folder path": "/" + "Users" + "/testuser/project",
    "device or hardware name": "built on a " + "Mac" + "Book Pro",
    "clock time or time zone": "ran at " + "14" + ":" + "05",
    "IP address": "server " + "10" + ".0.0.7",
    "MAC address": "nic " + ":".join(["0a"] * 6),
    "key or token": "key " + "sk" + "-test-000000",
    "real domain": "see https://www" + DOT + "made-up-site" + DOT + "com/page",
}


@pytest.mark.parametrize("category", sorted(FAKE))
def test_each_pattern_is_caught(category):
    assert category in S.scan_line(FAKE[category])


@pytest.mark.parametrize("line", [
    "def scan_line(line: str) -> list[str]:",
    "Serve on http://127.0.0.1:8765/ and https://site" + DOT + "test/ or https://register" + DOT + "example/list",
    "login" + DOT + "bank" + DOT + "example and www" + DOT + "w3" + DOT + "org/TR/WCAG21/ are fine",
    "theme.TOKENS = {'bg': '#ffffff'}; rows[:120]; version 4.13.0; client.app.state",
    "SEBI circular: https://www" + DOT + "sebi" + DOT + "gov" + DOT + "in/sebi_data/attachdocs/x.pdf",
])
def test_clean_text_passes(line):
    assert S.scan_line(line) == []


def test_an_is17802_clause_number_is_not_an_ip_address_but_a_bare_ip_still_is():
    clause = "IS 17802 " + "9" + ".1.4.3 (mapped via EN 301 549)"
    assert S.scan_line(clause) == []
    assert S.scan_line("clause " + "9" + ".1.4.3") == ["IP address"]           # no "IS 17802 " before it
    assert S.scan_line(clause + " on server " + "10" + ".0.0.7") == ["IP address"]  # a real IP on the same line
    assert S.scan_line("IS 17802 " + "10" + ".0.0.7") == ["IP address"]         # clauses start with 9


def test_the_scanner_and_this_test_file_pass_their_own_scan():
    for f in ("scripts/privacy_scan.py", "tests/test_privacy_scan.py"):
        lines = [(f, i, t) for i, t in enumerate((ROOT / f).read_text(encoding="utf-8").splitlines(), start=1)]
        assert S.scan(lines, None) == [], f


def _terms(tmp_path, *terms):
    f = tmp_path / "scan_terms.txt"
    f.write_text("# made-up terms\n" + "\n".join(terms) + "\n", encoding="utf-8")
    return f


def test_personal_terms_are_read_and_matched_but_never_echoed(tmp_path, capsys):
    term = "zy" + "xwvq"
    text = tmp_path / "pr.md"
    text.write_text("Title\nThanks to " + term.upper() + " for the review\n", encoding="utf-8")
    assert S.main(["--text", str(text), "--terms", str(_terms(tmp_path, term))]) == 1
    out = capsys.readouterr()
    assert "pr.md:2: personal term matched" in out.out
    assert term not in (out.out + out.err).lower()


def test_a_missing_terms_file_warns_and_still_scans(tmp_path, capsys):
    text = tmp_path / "pr.md"
    text.write_text(FAKE["e-mail address"] + "\n", encoding="utf-8")
    assert S.main(["--text", str(text), "--terms", str(tmp_path / "missing.txt")]) == 1
    out = capsys.readouterr()
    assert "not found; personal terms were not checked" in out.err
    assert "pr.md:1: e-mail address" in out.out and "alice" not in out.out


def test_clean_text_exits_zero(tmp_path):
    text = tmp_path / "pr.md"
    text.write_text("## What\nAdd a scan.\n", encoding="utf-8")
    assert S.main(["--text", str(text), "--terms", str(_terms(tmp_path, "zy" + "xwvq"))]) == 0


def test_staged_and_branch_modes_read_only_added_lines_with_their_line_numbers(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test" + AT + "example" + DOT + "test")
    (repo / "a.txt").write_text(FAKE["home-folder path"] + "\nclean\n", encoding="utf-8")   # already on main
    git("add", "a.txt")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "task/x")
    (repo / "a.txt").write_text(FAKE["home-folder path"] + "\nclean\n" + FAKE["key or token"] + "\n", encoding="utf-8")
    git("add", "a.txt")
    monkeypatch.setattr(S, "ROOT", repo)
    staged = S.added_lines(S._git("diff", "--cached", "-U0", "--no-color"))
    assert [(f, n) for f, n, _ in staged] == [("a.txt", 3)]
    assert S.scan(staged, None) == ["a.txt:3: key or token"]       # the old line on main is not re-reported
    git("commit", "-q", "-m", "add")
    assert S.main(["--branch", "--terms", str(_terms(tmp_path, "zy" + "xwvq"))]) == 1


def test_all_mode_scans_every_tracked_line_and_skips_only_reviewed_unchanged_lines(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    (repo / "accessaudit" / "vendor").mkdir(parents=True)
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    hit = FAKE["clock time or time zone"]
    (repo / "a.txt").write_text("clean\n" + hit + "\n", encoding="utf-8")
    (repo / "accessaudit" / "vendor" / "lib.js").write_text(hit + "\n", encoding="utf-8")   # third-party: skipped
    (repo / "b.bin").write_bytes(b"\0" + hit.encode())                                    # binary: skipped
    git("add", ".")
    monkeypatch.setattr(S, "ROOT", repo)
    terms = str(_terms(tmp_path, "zy" + "xwvq"))
    assert S.main(["--all", "--terms", terms]) == 1
    assert "a.txt:2: clock time or time zone" in capsys.readouterr().out
    (repo / "scripts").mkdir()
    reviewed = repo / "scripts" / S.ALLOW_FILE.name
    reviewed.write_text(f"a.txt\tclock time or time zone\t{S.line_sha256(hit)}\tmade-up fixture\n", encoding="utf-8")
    assert S.main(["--all", "--terms", terms]) == 0                     # reviewed and unchanged
    out = capsys.readouterr().out
    assert "1 reviewed line match(es) skipped" in out and hit not in out
    (repo / "a.txt").write_text("clean\n" + hit + " changed\n", encoding="utf-8")
    assert S.main(["--all", "--terms", terms]) == 1                     # edited line: scanned again


def test_branch_mode_on_a_first_push_scans_every_tracked_file(tmp_path, monkeypatch, capsys):
    """A branch's first push has an all-zero base: nothing to diff, so every tracked line is scanned (like --all)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test" + AT + "example" + DOT + "test")
    hit = FAKE["clock time or time zone"]
    (repo / "a.txt").write_text("clean\n" + hit + "\n", encoding="utf-8")
    git("add", "a.txt")
    git("commit", "-q", "-m", "first")
    monkeypatch.setattr(S, "ROOT", repo)
    terms = str(_terms(tmp_path, "zy" + "xwvq"))
    assert S.is_zero_commit("0" * 40) and S.is_zero_commit("0" * 64)
    assert not S.is_zero_commit("main") and not S.is_zero_commit("") and not S.is_zero_commit("0" * 7)
    assert S.main(["--branch", "--base", "0" * 40, "--terms", terms]) == 1
    out = capsys.readouterr().out
    assert "first push" in out and "a.txt:2: clock time or time zone" in out
    assert S.main(["--branch", "--base", "HEAD", "--terms", terms]) == 0       # normal case: only what the branch adds
    assert "first push" not in capsys.readouterr().out
    (repo / "scripts").mkdir()
    (repo / "scripts" / S.ALLOW_FILE.name).write_text(
        f"a.txt\tclock time or time zone\t{S.line_sha256(hit)}\tmade-up fixture\n", encoding="utf-8")
    assert S.main(["--branch", "--base", "0" * 40, "--terms", terms]) == 0     # reviewed lines count as on --all


def test_scanner_uses_only_the_standard_library_and_no_network():
    src = (ROOT / "scripts" / "privacy_scan.py").read_text(encoding="utf-8")
    imports = {m.split()[1].split(".")[0] for m in src.splitlines() if m.startswith(("import ", "from "))}
    assert imports <= {"__future__", "argparse", "hashlib", "re", "subprocess", "sys", "pathlib"}


def test_only_the_regulators_domain_was_added_to_the_allow_list():
    assert "real domain" in S.scan_line("see https://www" + DOT + "notsebi" + DOT + "gov" + DOT + "in/x")
    assert "real domain" in S.scan_line("see https://www" + DOT + "rbi" + DOT + "org" + DOT + "in/x")
    assert {d for d in S.ALLOWED_DOMAINS if d.endswith(DOT + "in")} == {"sebi" + DOT + "gov" + DOT + "in"}
