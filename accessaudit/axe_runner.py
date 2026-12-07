"""Runs axe-core (vendored, MPL-2.0) inside a Playwright page and converts the
results into Findings.

Why vendored: the audit must be reproducible. The exact axe version is part of
the method ("axe-core 4.13.0"), so it ships with the package instead of being
fetched at run time.
"""
from __future__ import annotations

from functools import lru_cache
from importlib import resources

from . import config, pagejs
from .models import Finding
from .wcag import sc_from_axe_tags

AXE_VERSION = "4.13.0"


@lru_cache(maxsize=1)
def axe_source() -> str:
    return resources.files("accessaudit").joinpath("vendor/axe.min.js").read_text(encoding="utf-8")


_RUN_JS = """
async ({tags, resultTypes, iframes}) => {
  if (typeof axe === 'undefined') { return {error: 'axe-not-loaded'}; }
  const r = await axe.run(document, {
    runOnly: {type: 'tag', values: tags},
    resultTypes: resultTypes,
    iframes: iframes,
  });
  const slim = (items) => items.map(it => ({
    id: it.id, impact: it.impact, tags: it.tags, help: it.help,
    description: it.description, helpUrl: it.helpUrl,
    nodes: it.nodes.slice(0, 50).map(n => ({
      target: n.target, html: (n.html || '').slice(0, 400),
      impact: n.impact, failureSummary: n.failureSummary || '',
      data: (it.id === 'color-contrast' && n.any && n.any[0]) ? n.any[0].data : null
    })),
    nodeCount: it.nodes.length,
  }));
  return {
    violations: slim(r.violations), incomplete: slim(r.incomplete),
    passes: r.passes.map(p => ({id: p.id, impact: p.impact, tags: p.tags})),
    inapplicable: r.inapplicable.map(p => p.id),
    testEngine: r.testEngine,
  };
}
"""


def ensure_axe(page, all_frames: bool = True) -> int:
    """Make sure axe is defined in the page and every frame (or only the top frame, for the
    plain-loading baseline). Returns how many frames could not be reached: their content is
    not checked, which the caller reports as a coverage note.

    Normally the init script installed by browser.new_context() has already
    loaded it; this is a fallback for frames created in odd ways.
    """
    src = axe_source()
    unreachable = 0
    for frame in (page.frames if all_frames else [page.main_frame]):
        try:
            if not frame.evaluate("typeof axe !== 'undefined'"):
                frame.evaluate(src)
        except Exception:  # detached or cross-origin frame we cannot touch
            unreachable += 1
    return unreachable


def _target_to_selector(target) -> str:
    # axe targets are lists; nested lists mean "inside iframe / shadow DOM".
    parts = []
    for t in target or []:
        parts.append(" >>> ".join(t) if isinstance(t, list) else str(t))
    return " | ".join(parts)


def run_axe(page, url: str, *, all_frames: bool = True,
            advisory: bool = True) -> tuple[list[Finding], dict[str, str], dict[str, str], dict]:
    """Return (findings, rules_passed, rules_failed, meta).

    Conformance run (WCAG 2.1 A/AA)  -> violations / needs_review
    Advisory run (WCAG 2.2 AA + best practice) -> advisory (never counted as violations)
    all_frames=False: top frame only (the plain-loading baseline, like a default axe user).
    advisory=False: conformance run only (the plain-axe baseline).
    """
    unreachable = ensure_axe(page, all_frames=all_frames)
    findings: list[Finding] = []
    passed: dict[str, str] = {}
    failed: dict[str, str] = {}

    page.set_default_timeout(config.AXE_TIMEOUT_MS)
    res = pagejs.evaluate(page, _RUN_JS, {"tags": config.AXE_CONFORMANCE_TAGS,
                                  "resultTypes": ["violations", "incomplete", "passes"], "iframes": all_frames})
    if "error" in res:
        raise RuntimeError(res["error"])
    meta = {"axe_version": res.get("testEngine", {}).get("version", AXE_VERSION), "frames_unreachable": unreachable}

    for v in res["violations"]:
        impact = v.get("impact") or config.DEFAULT_IMPACT
        failed[v["id"]] = impact
        for n in v["nodes"]:
            fd = Finding(
                rule_id=v["id"], source="axe", outcome="violation",
                impact=n.get("impact") or impact, url=url,
                selector=_target_to_selector(n["target"]), snippet=n["html"],
                message=f'{v["help"]}. {n["failureSummary"]}'.strip(),
                wcag=sc_from_axe_tags(v["tags"]), help_url=v["helpUrl"])
            if n.get("data"):
                fd.fix = {"axe_data": n["data"]}  # colour data, consumed by fixes.py
            findings.append(fd)
    for v in res["incomplete"]:
        for n in v["nodes"][:10]:
            findings.append(Finding(
                rule_id=v["id"], source="axe", outcome="needs_review",
                impact=n.get("impact") or v.get("impact") or config.DEFAULT_IMPACT, url=url,
                selector=_target_to_selector(n["target"]), snippet=n["html"],
                message=f'Needs human review: {v["help"]}.',
                wcag=sc_from_axe_tags(v["tags"]), help_url=v["helpUrl"]))
    for p in res["passes"]:
        if p["id"] not in failed:
            passed[p["id"]] = p.get("impact") or ""

    if not advisory:
        return findings, passed, failed, meta
    # Advisory run: rules beyond the WCAG 2.1 AA target.
    adv = pagejs.evaluate(page, _RUN_JS, {"tags": config.AXE_ADVISORY_TAGS, "resultTypes": ["violations"], "iframes": all_frames})
    if "error" not in adv:
        for v in adv["violations"]:
            if v["id"] in failed:
                continue
            for n in v["nodes"][:10]:
                findings.append(Finding(
                    rule_id=v["id"], source="axe", outcome="advisory",
                    impact=n.get("impact") or v.get("impact") or "minor", url=url,
                    selector=_target_to_selector(n["target"]), snippet=n["html"],
                    message=f'Advisory (beyond WCAG 2.1 AA): {v["help"]}.',
                    wcag=sc_from_axe_tags(v["tags"]), help_url=v["helpUrl"]))
    return findings, passed, failed, meta


def recheck_rule(page, rule_id: str, selector: str) -> bool:
    """Run one axe rule on one element. True = rule now passes (or is inapplicable)."""
    js = """
    async ({rule, sel}) => {
      const el = document.querySelector(sel);
      if (!el) return {missing: true};
      const r = await axe.run(el, {runOnly: {type: 'rule', values: [rule]}});
      return {violations: r.violations.length};
    }"""
    ensure_axe(page)
    res = pagejs.evaluate(page, js, {"rule": rule_id, "sel": selector})
    if res.get("missing"):
        return False
    return res["violations"] == 0
