"""CI guards (scripts/check_tracked.py, check_test_count.py, install_hooks.py) and the workflow that runs them."""
import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from accessaudit import environment

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "tests.yml"


def _script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, check=True, capture_output=True, text=True)  # noqa: E731
    git("init", "-q", "-b", "main")
    return repo, git


def test_tracked_data_databases_and_stray_screenshots_are_refused():
    T = _script("check_tracked")
    assert T.problems(["accessaudit/demo_site/logo.png", "tests/data/x.png", "docs/screenshots/a.png",
                       "accessaudit/cli.py"]) == []
    assert T.problems(["data/targets/w.csv", "out/results.db", "x.sqlite3", "docs/shot.png", "Data/x"]) == [
        "data/targets/w.csv: data/ is never committed", "out/results.db: databases are never committed",
        "x.sqlite3: databases are never committed",
        "docs/shot.png: screenshots and images only in accessaudit/demo_site/, tests/, docs/screenshots/",
        "Data/x: data/ is never committed"]


def test_local_working_files_from_the_local_list_are_refused(tmp_path):
    T = _script("check_tracked")
    f = tmp_path / "local_files.txt"
    f.write_text("# made-up local files\nNOTES.local.md\nscratch/\n", encoding="utf-8")
    local = T.local_files(f)
    assert local == ("NOTES.local.md", "scratch/")
    assert T.problems(["NOTES.local.md", "scratch/plan.md", "docs/scratch/x.md", "README.md"], local) == [
        "NOTES.local.md: local working files are never committed",
        "scratch/plan.md: local working files are never committed"]
    assert T.local_files(tmp_path / "missing.txt") == ()                  # CI: generic checks only
    assert T.problems(["NOTES.local.md"]) == []


def test_this_repository_tracks_nothing_it_must_not():
    assert _script("check_tracked").main() == 0


def test_test_count_guard():
    C = _script("check_test_count")
    assert C.collected("tests/a.py::t\n\n573 tests collected in 1.20s\n") == 573
    assert C.collected("1 test collected in 0.1s") == 1
    with pytest.raises(ValueError):
        C.collected("no tests ran")
    assert C.check(580, 580, 573) == []
    assert C.check(579, 580, None) == ["579 tests collected, fewer than the floor of 580"]
    assert C.check(580, 570, 573) == ["the floor was lowered from 573 to 570"]


def test_the_floor_matches_the_suite():
    floor = int((ROOT / "tests" / "test_count_floor.txt").read_text(encoding="utf-8").split()[0])
    run = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=ROOT, capture_output=True, text=True,
                         env=os.environ | {"PYTHONDONTWRITEBYTECODE": "1"})
    assert _script("check_test_count").collected(run.stdout) >= floor


def test_hook_installer_writes_only_the_repositorys_three_hooks(tmp_path):
    H = _script("install_hooks")
    repo, _ = _repo(tmp_path)
    before = {p for p in repo.rglob("*")}
    assert H.main([], root=repo) == 0
    hook, msg, push = (repo / ".git" / "hooks" / n for n in ("pre-commit", "commit-msg", "pre-push"))
    assert {p for p in repo.rglob("*")} - before <= {hook, msg, push}
    assert "scripts/privacy_scan.py --all" in push.read_text(encoding="utf-8") and os.access(push, os.X_OK)
    text = hook.read_text(encoding="utf-8")
    assert H.MARKER in text and "scripts/privacy_scan.py --staged" in text and os.access(hook, os.X_OK)
    text = msg.read_text(encoding="utf-8")
    assert H.MARKER in text and 'check_commit_messages.py --message-file "$1"' in text and os.access(msg, os.X_OK)
    assert "[ -f scripts/check_commit_messages.py ] || exit 0" in text   # branches from before the check still commit
    assert H.main([], root=repo) == 0                                   # its own hooks: replaced quietly
    msg.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    assert H.main([], root=repo) == 2 and "echo mine" in msg.read_text(encoding="utf-8")
    assert H.main(["--force"], root=repo) == 0


# Assembled at run time from parts, so no tracked file holds an attribution line, an e-mail address or a tool name.
CO, AT, TOOL = "Co-" + "Authored-By: ", "@", "Example" + " Tool"
ATTRIBUTION = [CO + f"{TOOL} <bot{AT}example.org>", CO + f"Asha Example <asha{AT}example.org>",
               "\N{ROBOT FACE} Generated " + f"with [{TOOL}](https://tool.example/)", "Written " + f"by {TOOL}",
               "Example-Session" + "-Id: 0123abcd", "Assisted" + f"-by: {TOOL}"]
LINKS = ["See https://tool.example/code/session_" + "0123abcd for the log", "https://tool.example/share/" + "abc123"]
FINE = ["Fix the keyboard trap on the login page", "Details: the cursor is now visible",
        "README block generated by numbers.update_readme", "Generated by AccessAudit-IN 0.1.0.",
        "The footer reads Generated by AccessAudit-IN", "Merge pull request from a branch",
        "Reviewed the session timeout warning on the OTP page", "Session: the OTP page keeps the session for 5 minutes",
        "https://github.example/owner/repo/pull/12"]


@pytest.mark.parametrize("line", ATTRIBUTION + LINKS)
def test_commit_message_check_refuses_attribution_lines(line):
    C = _script("check_commit_messages")
    assert len(C.check_text(f"Fix a thing\n\n{line}\n", commit=True)) == 1      # last paragraph: trailer block
    assert len(C.check_text(line)) == 1                                           # PR text: any line


@pytest.mark.parametrize("line", FINE)
def test_commit_message_check_allows_ordinary_lines(line):
    C = _script("check_commit_messages")
    assert C.check_text(line) == []                                              # PR text
    assert C.check_text(f"Subject\n\n{line}\n\nBody continues here.\n", commit=True) == []   # not a trailer block


def test_a_co_author_line_is_refused_anywhere_in_a_commit_message():
    C = _script("check_commit_messages")
    middle = "Subject\n\nFirst paragraph.\n" + ATTRIBUTION[0] + "\nMore text.\n\nLast paragraph.\n"
    assert C.check_text(middle, commit=True) == [(4, "attribution trailer")]


def test_trailers_count_only_in_the_trailer_block_of_a_commit():
    C = _script("check_commit_messages")
    body = "Subject\n\nExample" + "-Session: kept for 5 minutes in the text.\nMore text.\n"
    assert C.check_text(body, commit=True) == []                                 # prose paragraph, not trailers
    assert C.check_text(body + "\nSigned-off-by: A <a" + AT + "example.org>\n", commit=True) == []
    assert C.check_text(body + "\n" + ATTRIBUTION[0] + "\n", commit=True) == [(6, "attribution trailer")]


def test_commit_message_check_on_a_range_a_message_file_and_pr_text(tmp_path, capsys):
    C = _script("check_commit_messages")
    repo, git = _repo(tmp_path)
    git("-c", "user.name=T", "-c", f"user.email=t{AT}example.org", "commit", "-q", "--allow-empty", "-m", "Start")
    git("-c", "user.name=T", "-c", f"user.email=t{AT}example.org", "commit", "-q", "--allow-empty", "-m", "Clean change")
    assert C.main(["--base", "HEAD~1"], root=repo) == 0
    git("-c", "user.name=T", "-c", f"user.email=t{AT}example.org", "commit", "-q", "--allow-empty", "-m",
        "Change\n\n" + ATTRIBUTION[0])
    assert C.main(["--base", "HEAD~2"], root=repo) == 1
    assert C.main(["--base", "HEAD~2", "--head", "HEAD~1"], root=repo) == 0
    out = capsys.readouterr().out
    assert "Example" not in out and "attribution trailer" in out             # the kind, never the line
    f = tmp_path / "COMMIT_EDITMSG"
    f.write_text("Change\n# " + ATTRIBUTION[0] + "\n", encoding="utf-8")   # git drops comment lines
    assert C.main(["--message-file", str(f)], root=repo) == 0
    f.write_text("task/x\nTitle\n" + ATTRIBUTION[2] + "\n", encoding="utf-8")
    assert C.main(["--text", str(f)], root=repo) == 1


def test_commit_message_check_on_a_first_push_checks_every_commit(tmp_path, capsys):
    C = _script("check_commit_messages")
    repo, git = _repo(tmp_path)
    who = ("-c", "user.name=T", "-c", f"user.email=t{AT}example.org")
    git(*who, "commit", "-q", "--allow-empty", "-m", "Start\n\n" + ATTRIBUTION[0])   # root commit
    git(*who, "commit", "-q", "--allow-empty", "-m", "Clean change")
    assert C.main(["--base", "HEAD~1"], root=repo) == 0                             # normal push: only the new commit
    assert "1 commit message(s) checked" in capsys.readouterr().out
    assert C.main(["--base", "0" * 40], root=repo) == 1                             # first push: every commit
    assert "2 commit message(s) checked" in capsys.readouterr().out


def _bench_paths_script():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return next(s for s in wf["jobs"]["test"]["steps"] if s.get("id") == "paths")["run"]


def test_bench_path_rule_runs_the_bench_on_a_first_push_and_by_path_otherwise(tmp_path):
    """Runs the workflow's own shell step in a made-up repository: an all-zero BASE means everything changed."""
    repo, git = _repo(tmp_path)
    who = ("-c", "user.name=T", "-c", f"user.email=t{AT}example.org")
    (repo / "docs").mkdir()
    (repo / "accessaudit").mkdir()
    (repo / "docs" / "a.md").write_text("a\n", encoding="utf-8")
    git("add", ".")
    git(*who, "commit", "-q", "-m", "docs")
    (repo / "docs" / "a.md").write_text("b\n", encoding="utf-8")
    git(*who, "commit", "-q", "-am", "docs only")
    (repo / "accessaudit" / "x.py").write_text("x = 1\n", encoding="utf-8")
    git("add", ".")
    git(*who, "commit", "-q", "-m", "engine")

    def bench(base):
        out = tmp_path / f"out_{len(list(tmp_path.glob('out_*')))}"
        out.write_text("", encoding="utf-8")
        subprocess.run(["bash", "-e", "-c", _bench_paths_script()], cwd=repo, check=True,
                       env={**os.environ, "BASE": base, "GITHUB_OUTPUT": str(out)})
        return "bench=yes" in out.read_text(encoding="utf-8")

    assert bench("0" * 40)                 # first push of a branch
    assert bench("HEAD~1")                 # the engine changed
    assert bench("HEAD~2")                 # HEAD~2..HEAD includes the engine change
    assert not bench("HEAD")               # nothing changed
    git("checkout", "-q", "HEAD~1")
    assert not bench("HEAD~1")             # documentation only


def test_workflow_runs_the_privacy_job_the_count_guard_and_the_bench_by_path():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    privacy = " ".join(str(s.get("run", "")) for s in wf["jobs"]["privacy"]["steps"])
    assert "check_tracked.py" in privacy and "privacy_scan.py --branch" in privacy and "--text" in privacy
    env = [s.get("env", {}) for s in wf["jobs"]["privacy"]["steps"]]
    assert any({"TITLE", "BODY", "BRANCH"} <= set(e) for e in env)       # PR text passed as variables, never inlined
    assert "check_commit_messages.py --base" in privacy and "check_commit_messages.py --text" in privacy
    steps = wf["jobs"]["test"]["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    assert any("check_test_count.py" in r for r in runs)
    bench = next(s for s in steps if s.get("run") == "accessaudit bench")
    assert bench["if"] == "steps.paths.outputs.bench == 'yes'"
    assert all(j["runs-on"] == "ubuntu-24.04" for j in wf["jobs"].values())
    assert {s["with"]["python-version"] for j in wf["jobs"].values() for s in j["steps"]
            if "setup-python" in str(s.get("uses", ""))} == {environment.locked_python()}


def test_workflow_is_hardened_and_scans_history_for_secrets():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert wf["permissions"] == {"contents": "read"}
    assert wf["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"   # main finishes
    for name, job in wf["jobs"].items():
        assert 0 < job["timeout-minutes"] <= 60, name
        for s in job["steps"]:
            if "uses" in s:
                assert re.fullmatch(r"actions/[\w-]+@[0-9a-f]{40}", s["uses"]), s["uses"]   # pinned to a commit
            if "actions/checkout" in s.get("uses", ""):
                assert s["with"]["persist-credentials"] is False, name
    leaks = wf["jobs"]["gitleaks"]
    runs = " ".join(str(s.get("run", "")) for s in leaks["steps"])
    assert "sha256sum -c" in runs and not re.search(r"\| *(?:ba)?sh\b", runs)    # verified, never piped
    assert '--redact' in runs and '--log-opts="--all"' in runs
    assert re.fullmatch(r"[0-9a-f]{64}", leaks["env"]["GITLEAKS_TARBALL_SHA256"])


def test_dependabot_groups_actions_and_keeps_python_to_security_updates():
    cfg = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    by = {u["package-ecosystem"]: u for u in cfg["updates"]}
    assert set(by) == {"github-actions", "pip"}
    assert by["github-actions"]["schedule"]["interval"] == "monthly" and by["github-actions"]["groups"]
    assert by["github-actions"]["open-pull-requests-limit"] == 1
    assert by["pip"]["open-pull-requests-limit"] == 0      # version updates off; security updates still open
