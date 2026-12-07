"""Software environment of a run (E1): the locked package versions and what each run records.

Both study waves must run on exactly the versions in requirements-lock.txt, or a difference between the waves could
be a difference in the browser or a library instead of in the websites. `accessaudit batch` and the baseline script
refuse to start when an installed package differs from the lock. Each run records its environment in runs.env_json:
software versions only (Python, Playwright, Chromium, axe-core, the lock file's hash) - never the operating system,
machine name, user or any path, which would be device details.
"""
from __future__ import annotations

import hashlib
import platform
import re
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from . import ruleset
from .axe_runner import AXE_VERSION
from .crawler import contact

LOCK_FILE = Path(__file__).resolve().parents[1] / "requirements-lock.txt"
ENV_KEYS = ("python", "playwright", "chromium", "axe_core", "lock_sha256", "contact_set", "git_sha", "git_tag",
            "git_dirty", "config_sha256", "rules_sha256", "rules_version", "rule_versions")
PACKAGE = Path(__file__).resolve().parent


class EnvironmentDrift(RuntimeError):
    """The Python release or installed packages differ from requirements-lock.txt (or the lock file is missing)."""


_PYTHON_LINE = re.compile(r"^# Python (\d+\.\d+\.\d+)\b", re.M)


def locked_python(path: Path | None = None) -> str | None:
    """The exact Python release named in the lock file's header ("# Python 3.13.18 ..."), or None if it names none.
    The standard library changes between patch releases (urllib.robotparser did), so it is locked like a package."""
    m = _PYTHON_LINE.search((path or LOCK_FILE).read_text(encoding="utf-8"))
    return m.group(1) if m else None


def _norm(name: str) -> str:
    """Package names compare like pip does: case-insensitive, '-', '_' and '.' are the same (PEP 503)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def read_lock(path: Path | None = None) -> dict[str, str]:
    """{normalised package name: exact version} from a lock file of 'name==version' entries. An entry may continue
    over lines ending in a backslash and carry options such as --hash=sha256:...; only name and version are read."""
    text = (path or LOCK_FILE).read_text(encoding="utf-8")
    pins = {}
    for line in re.sub(r"\\\n", " ", text).splitlines():
        words = line.split("#", 1)[0].split()
        if words and not words[0].startswith("-"):
            name, _, ver = words[0].partition("==")
            pins[_norm(name)] = ver
    return pins


def drift(path: Path | None = None) -> list[tuple[str, str, str | None]]:
    """(package, locked version, installed version or None) for every package that differs from the lock; the Python
    release is checked like a package ("python") when the lock's header names one."""
    out = []
    py = locked_python(path)
    if py and py != platform.python_version():
        out.append(("python", py, platform.python_version()))
    for name, locked in read_lock(path).items():
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = None
        if installed != locked:
            out.append((name, locked, installed))
    return out


def require_no_drift(path: Path | None = None) -> None:
    path = path or LOCK_FILE                 # looked up at call time, so the lock file in use is always the current one
    if not path.is_file():
        raise EnvironmentDrift(f"Lock file {path.name} not found: real-site runs must use the locked versions.")
    bad = drift(path)
    if bad:
        shown = ", ".join(f"{n} {i or 'not installed'} (lock: {v})" for n, v, i in bad)
        raise EnvironmentDrift(f"Refusing to run: installed packages differ from {path.name}: {shown}. Install the "
                               "locked versions (pip install -r requirements-lock.txt; for python, a .venv made with the locked release) so "
                               "both waves use the same software.")


def _git(*args: str) -> str:
    """Output of a git command in this repository, or '' (not a git checkout, or git missing)."""
    import subprocess
    try:
        return subprocess.run(["git", *args], cwd=PACKAGE.parent, capture_output=True, text=True, timeout=10,
                              check=True).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _sha256(*files: Path) -> str:
    h = hashlib.sha256()
    for f in files:
        h.update(f.read_bytes())
    return h.hexdigest()


def code_identity() -> dict:
    """Which code ran: commit, exact tag if the commit has one, whether there were uncommitted changes (yes/no only:
    file names are not recorded), and hashes of config.py and the rule files (ruleset.RULE_FILES)."""
    dirty = _git("status", "--porcelain", "--untracked-files=no")
    sha = _git("rev-parse", "HEAD")
    return {"git_sha": sha, "git_tag": _git("describe", "--tags", "--exact-match") if sha else "",
            "git_dirty": ("yes" if dirty else "no") if sha else "",
            "config_sha256": _sha256(PACKAGE / "config.py"),
            "rules_sha256": ruleset.rules_sha256()}


def run_environment(chromium: str = "", path: Path | None = None, rules: str | None = None) -> dict:
    """What a run records: software versions, code identity and the rules version it used (ruleset.record; default
    config.RULES_VERSION), no device details and no paths. Of the contact, only whether one was set: the value itself
    is never stored."""
    path = path or LOCK_FILE
    lock = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
    return {"python": platform.python_version(), "playwright": version("playwright"), "chromium": chromium,
            "axe_core": AXE_VERSION, "lock_sha256": lock, "contact_set": "yes" if contact() else "no",
            **code_identity(), **ruleset.record(rules)}


def differences(envs: dict[str, dict | None]) -> list[str]:
    """Plain-language list of what differs between the recorded environments of several runs (missing ones skipped)."""
    known = {label: env for label, env in envs.items() if env}
    out = []
    for key in ENV_KEYS:
        values = {label: env.get(key, "") for label, env in known.items()}
        if key == "rule_versions":      # a dict: shown as the rules whose version is not 1.0
            values = {label: ", ".join(f"{r} {ver}" for r, ver in sorted((rv or {}).items()) if ver != ruleset.V1)
                      or ("all 1.0" if rv else "")
                      for label, rv in values.items()}
        if len(set(values.values())) > 1:
            out.append(f"{key}: " + " vs ".join(f"{v or 'not recorded'} ({label})" for label, v in values.items()))
    return out
