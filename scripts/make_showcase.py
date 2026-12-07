"""Rebuild out/showcase/results.db, a demo database for the local dashboard (port 8766).

One run = the real demo audit (read from out/demo/results.db, written by `accessaudit demo`)
        + five MADE-UP sites on the reserved .test domain in three sectors, so the dashboard's
          sector chart and two-sector comparison have something to show.
The made-up sites are not real organisations and their numbers mean nothing. Nothing is fetched.

    accessaudit demo                       # once, creates out/demo/results.db
    python scripts/make_showcase.py        # then: accessaudit serve out/showcase/results.db --port 8766
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from accessaudit import store
from accessaudit.models import Finding, JourneyResult, JourneyStep, PageResult, SiteResult
from accessaudit.scoring import site_summary

ROOT = Path(__file__).resolve().parents[1]

# (site_id, sector, page score, critical image-alt findings, journey completed?)
MADE_UP = [
    ("bank1", "regulated_finance", 61.0, 3, False),
    ("bank2", "regulated_finance", 70.0, 1, True),
    ("bank3", "regulated_finance", 55.0, 1, True),
    ("gov1", "government", 80.1, 1, True),
    ("gov2", "government", 89.5, 1, True),
]


def made_up_site(site_id: str, sector: str, score: float, n_crit: int, journey_ok: bool) -> SiteResult:
    url = f"https://{site_id}.test/"
    findings = [Finding(rule_id="image-alt", source="axe", outcome="violation", impact="critical", url=url,
                        selector=f"#img{i}", snippet=f'<img src="banner{i}.png">', message="Images must have alternative text",
                        wcag=["1.1.1"], fix={"kind": "attr", "attr": "alt", "value": "[describe the image]", "verified": True,
                                              "explain": "Give the image a text alternative.", "needs_human_content": True})
                for i in range(n_crit)]
    findings.append(Finding(rule_id="IN-OTP-01", source="india", outcome="needs_review", impact="moderate", url=url,
                            selector="#otp", snippet="<p>Resend OTP in 30s</p>", message="OTP timer without a way to extend it",
                            wcag=["2.2.1"]))
    pages = [PageResult(url=url, final_url=url, title=f"{site_id} (made-up test site)", status="ok", score=score, findings=findings),
             PageResult(url=url + "private/", final_url="", title="", status="skipped_robots")]
    journey = JourneyResult(goal="Login", url=url, status="completed" if journey_ok else "blocked",
                            reason="Reached 'Login' (link) after 2 Tab presses." if journey_ok else "Keyboard focus is stuck on #dob (keyboard trap).",
                            tabs_used=2, steps=[JourneyStep(index=1, role="link", name="Login", selector="a")])
    s = SiteResult(site_id=site_id, name=f"Test site {site_id}", sector=sector, started_at="2026-10-05T10:00",
                   pages=pages, journeys=[journey])
    s.summary = site_summary(pages, [journey])
    return s


def build(demo_db: Path, out_db: Path) -> str:
    """Write a fresh showcase database; return its run id."""
    if not demo_db.is_file():
        raise FileNotFoundError(f"{demo_db} not found. Run `accessaudit demo` first.")
    src = store.connect_readonly(demo_db)
    runs = store.list_runs(src)
    if not runs:
        raise ValueError(f"{demo_db} has no runs. Run `accessaudit demo` again.")
    demo_run = runs[0]["run_id"]
    demo_sites = [store.load_site(src, demo_run, r[0])
                  for r in src.execute("SELECT site_id FROM sites WHERE run_id=? ORDER BY rowid", (demo_run,))]
    src.close()
    out_db.parent.mkdir(parents=True, exist_ok=True)
    out_db.unlink(missing_ok=True)                    # always one fresh run
    con = store.connect(out_db)
    run = store.new_run(con, notes="Showcase: demo site + made-up .test sites (not real data)")
    for s in demo_sites + [made_up_site(*row) for row in MADE_UP]:
        store.save_site(con, run, s)
    con.close()
    return run


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Rebuild the dashboard showcase database.")
    p.add_argument("--demo-db", type=Path, default=ROOT / "out" / "demo" / "results.db")
    p.add_argument("--out", type=Path, default=ROOT / "out" / "showcase" / "results.db")
    a = p.parse_args(argv)
    try:
        run = build(a.demo_db, a.out)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 2
    print(f"Showcase run {run} -> {a.out}\nView: accessaudit serve {a.out} --port 8766")
    return 0


if __name__ == "__main__":
    sys.exit(main())
