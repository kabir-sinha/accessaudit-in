"""Benchmark against the planted barriers in the demo site.

The audit runs first and never sees ground_truth.yaml. Then every expectation
is checked: planted barriers must be found (recall), clean controls must stay
clean (no false positives), WCAG criteria and journey outcomes must match.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from .demo_server import demo_site_dir
from .models import SiteResult


# Template roles for two demo pages, so the anonymised export is exercised with and without a role.
DEMO_ROLES = {"index.html": "home", "captcha.html": "signup"}


def demo_target(base: str) -> dict:
    gt = load_truth()
    v11 = gt.get("v1_1", {})       # rules 1.1 fixtures (R1): audited in every run, checked for rules 1.1 only
    pages = list(gt["pages"].keys()) + list(v11.get("pages", {})) + gt["robots"]["disallowed"] + \
        gt.get("protection", {}).get("blocked", [])
    return {"id": "demo-bank", "name": "Demo Bank (planted barriers)", "sector": "demo", "demo": True,
            "pages": [{"url": base + p, "role": DEMO_ROLES[p]} if p in DEMO_ROLES else base + p for p in pages],
            "journeys": [{"url": base + j["page"], "goal": j["goal"],
                          "match": ["login", "log in", "sign in", "लॉग इन", "लॉगिन"]}
                         for j in gt["journeys"] + v11.get("journeys", [])]}


def load_truth() -> dict:
    return yaml.safe_load((Path(demo_site_dir()) / "ground_truth.yaml").read_text(encoding="utf-8"))


def evaluate(site: SiteResult, rules: str = "1.0") -> dict:
    """Checks of one audit of the demo site against ground_truth.yaml. rules: the rules version the site was audited
    with; the expectations hold for every version, and the v1_1 section is checked for rules 1.1 and later only."""
    from . import ruleset
    gt = load_truth()
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = ""):
        checks.append({"check": name, "ok": bool(ok), "detail": detail})

    by_page = {p.url.rsplit("/", 1)[-1] if not p.url.endswith("/") else "": p for p in site.pages}
    _pages_and_journeys(gt, site, by_page, add)

    for d in gt["robots"]["disallowed"]:
        p = by_page.get(d.rsplit("/", 1)[-1])
        add(f"robots: {d} skipped", p is not None and p.status == "skipped_robots", p.status if p else "missing")

    for d in gt.get("protection", {}).get("blocked", []):
        p = by_page.get(d)
        add(f"protection: {d} excluded", p is not None and p.status == "blocked_by_protection", p.status if p else "missing")

    if ruleset._key(rules) >= ruleset._key("1.1") and gt.get("v1_1"):
        _pages_and_journeys(gt["v1_1"], site, by_page, lambda name, ok, detail="": add("[rules 1.1] " + name, ok, detail))

    passed = sum(c["ok"] for c in checks)
    return {"passed": passed, "total": len(checks), "checks": checks}


def _pages_and_journeys(gt: dict, site: SiteResult, by_page: dict, add) -> None:
    """The page and journey checks of one ground-truth section (the base file, or its v1_1 section)."""
    for page_name, spec in gt.get("pages", {}).items():
        p = by_page.get(page_name)
        if p is None or p.status != "ok":
            add(f"{page_name}: audited", False, p.error if p else "missing")
            continue
        found: dict[str, list] = {}
        for f in p.findings:
            found.setdefault((f.rule_id, f.outcome), []).append(f)
        for outcome, rules in (spec.get("expect") or {}).items():
            for r in rules:
                add(f"{page_name}: finds {r} as {outcome}", (r, outcome) in found)
        for r in spec.get("absent", []):
            add(f"{page_name}: does not report {r}", not any(k[0] == r for k in found))
        if spec.get("absent_all_violations"):
            v = [f.rule_id for f in p.findings if f.outcome == "violation"]
            add(f"{page_name}: zero violations on clean reference page", not v, ", ".join(v))
        for r, n in (spec.get("max_count") or {}).items():
            c = sum(len(v) for k, v in found.items() if k[0] == r)
            add(f"{page_name}: {r} reported at most {n}x", c <= n, f"got {c}")
        for r, sc in (spec.get("wcag") or {}).items():
            got = [f.wcag for f in p.findings if f.rule_id == r]
            add(f"{page_name}: {r} mapped to WCAG {sc}", bool(got) and all(g == sc for g in got), f"got {got}")
        for r in spec.get("fix_verified", []):
            got = [f for f in p.findings if f.rule_id == r]
            add(f"{page_name}: fix for {r} verified", bool(got) and all(f.fix and f.fix.get("verified") for f in got))
        for r, per in (spec.get("count") or {}).items():
            for outcome, n in per.items():
                c = len(found.get((r, outcome), []))
                add(f"{page_name}: {r} reported {n}x as {outcome}", c == n, f"got {c}")
        for r, sels in (spec.get("selectors") or {}).items():
            got = sorted(f.selector for f in p.findings if f.rule_id == r)
            add(f"{page_name}: {r} reported on exactly {', '.join(sels)}", got == sorted(sels), f"got {got}")

    for j in gt.get("journeys", []):
        res = [x for x in site.journeys if x.url.endswith(j["page"]) and x.goal == j["goal"]]
        if not res:
            add(f"journey {j['page']}: ran", False)
            continue
        r = res[0]
        add(f"journey {j['page']}: status {j['expect_status']}", r.status == j["expect_status"], f"got {r.status}: {r.reason}")
        if j.get("expect_rule"):
            add(f"journey {j['page']}: reports {j['expect_rule']}", any(f.rule_id == j["expect_rule"] for f in r.findings))
        got = [f for f in r.findings if f.rule_id == j.get("expect_rule")]
        if j.get("selector"):
            add(f"journey {j['page']}: {j['expect_rule']} names {j['selector']}",
                bool(got) and got[0].selector == j["selector"], f"got {[f.selector for f in got]}")
        for phrase in j.get("message", []):
            add(f"journey {j['page']}: {j['expect_rule']} says \"{phrase}\"",
                bool(got) and phrase in got[0].message, f"got {[f.message for f in got]}")
