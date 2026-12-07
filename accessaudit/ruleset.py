"""Rules version (R1): which version of the AccessAudit-IN rules made a run, recorded with the run.

A finding count means something only together with the rules that produced it. config.RULES_VERSION names the
version new runs use, config.RULE_VERSIONS the rules whose version is not 1.0. Every run records, in runs.env_json:
  rules_version   the version the run used ("1.0" or "1.1"; a run recorded before versions existed counts as 1.0)
  rule_versions   the version of each of AccessAudit-IN rules in that run
  rules_sha256    a SHA-256 of the rule source (RULE_FILES), so the exact code can be identified later
numbers.json and manifest.json copy them. axe-core's own rules are versioned by the axe-core version.

RECORDED_SHA256 holds the hash of the rule source for the current version. tests/test_ruleset.py fails when a rule
file changes without it being updated, which is the moment to decide whether config.RULES_VERSION must go up.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import config

PACKAGE = Path(__file__).resolve().parent
V1 = "1.0"
# The files that decide what is a finding and how it is scored. Hashed by content only (never stored as paths).
RULE_FILES = ("vendor/axe.min.js", "axe_runner.py", "india_rules.py", "journey.py", "docs_check.py", "wcag.py",
              "scoring.py")
# The AccessAudit-IN rules (axe-core's are versioned by the axe-core version).
OWN_RULES = ("IN-LANG-01", "IN-CAPTCHA-01", "IN-CAPTCHA-02", "IN-KYC-01", "IN-OTP-01", "IN-FORM-01", "IN-STMT-01",
             "JRN-REACH", "JRN-TRAP", "JRN-NAME", "JRN-LABEL", "JRN-FOCUS",
             "DOC-TAGGED", "DOC-TEXT", "DOC-LANG", "DOC-TITLE")
# SHA-256 of RULE_FILES for config.RULES_VERSION (see the module docstring).
RECORDED_SHA256 = {"1.1": "f2a644ac946dc4ac1196af54f82c46c8876db79980fb6661d55ebdffcb049639"}


def rules_sha256() -> str:
    """SHA-256 over the rule files, each preceded by its name, in RULE_FILES order."""
    h = hashlib.sha256()
    for name in RULE_FILES:
        h.update(name.encode() + b"\n" + (PACKAGE / name).read_bytes())
    return h.hexdigest()


def check(version: str) -> str:
    """The version itself if the engine can run it; ValueError otherwise."""
    if version not in config.RULES_VERSIONS:
        raise ValueError(f"rules version must be one of {config.RULES_VERSIONS}, not {version!r}")
    return version


def rule_version(rule_id: str, version: str) -> str:
    """The version of one rule in a run that used `version`: its entry in config.RULE_VERSIONS when that is not newer
    than the run's version, else 1.0."""
    own = config.RULE_VERSIONS.get(rule_id, V1)
    return own if _key(own) <= _key(version) else V1


def rule_versions(version: str) -> dict[str, str]:
    """{rule id: version} for every rule of ours in a run that used `version`."""
    check(version)
    return {r: rule_version(r, version) for r in OWN_RULES}


def changed_rules(old: str = V1, new: str | None = None) -> list[str]:
    """Rules whose version differs between two rule versions (the paired-run comparison skips no other rule)."""
    new = new or config.RULES_VERSION
    a, b = rule_versions(old), rule_versions(new)
    return [r for r in OWN_RULES if a[r] != b[r]]


def record(version: str | None = None) -> dict:
    """What a run records about its rules (runs.env_json)."""
    version = check(version or config.RULES_VERSION)
    return {"rules_version": version, "rule_versions": rule_versions(version)}


def of_env(env: dict | None) -> str:
    """The rules version a stored run used. Runs recorded before versions existed (wave 1) used 1.0."""
    return (env or {}).get("rules_version") or V1


def _key(version: str) -> tuple[int, ...]:
    return tuple(int(x) for x in version.split("."))
