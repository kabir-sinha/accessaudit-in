"""Browser tests: full pipeline on the demo site + edge conditions."""
import time
from pathlib import Path

import pytest

from accessaudit import config, crawler
from accessaudit.auditor import audit_page, audit_site, new_context
from accessaudit.bench import evaluate

pytestmark = pytest.mark.browser


def test_benchmark_all_planted_barriers(demo_site):
    res = evaluate(demo_site)
    failed = [c for c in res["checks"] if not c["ok"]]
    assert not failed, failed


def test_bench_rules_1_0_unchanged_and_rules_1_1_with_its_own_checks(demo_paired):
    """R1: the 1.0 half passes exactly the 45 checks it always had; the 1.1 half passes those and the v1_1 section;
    the v1_1 checks are not trivially true: the 1.0 half fails them."""
    from accessaudit.bench import load_truth
    v1, v11 = evaluate(demo_paired, "1.0"), evaluate(demo_paired.paired, "1.1")
    assert (v1["passed"], v1["total"]) == (45, 45), [c for c in v1["checks"] if not c["ok"]]
    assert v11["passed"] == v11["total"] > 45, [c for c in v11["checks"] if not c["ok"]]
    assert not any(c["check"].startswith("[rules 1.1]") for c in v1["checks"])
    wrong = evaluate(demo_paired, "1.1")
    failed = {c["check"] for c in wrong["checks"] if not c["ok"]}
    assert failed and all(c.startswith("[rules 1.1]") for c in failed)
    assert {"captcha3p.html", "formlabels.html"} <= set(load_truth()["v1_1"]["pages"])
    for name in ("captcha3p.html: does not report IN-CAPTCHA-01", "formlabels.html: IN-FORM-01 reported on exactly",
                 "journey focus.html: JRN-FOCUS names #permanent"):
        assert any(c.startswith("[rules 1.1] " + name) for c in failed), name


def test_clean_page_scores_100_and_no_violations(demo_site):
    p = next(p for p in demo_site.pages if p.url.endswith("/clean.html"))
    assert p.score == 100.0
    assert not [f for f in p.findings if f.outcome == "violation"]


def test_every_violation_has_evidence(demo_site):
    for p in demo_site.pages:
        for f in p.findings:
            assert f.url and f.message
            if f.source == "axe":
                assert f.selector and f.snippet, f


def test_summary_counts_match_findings(demo_site):
    s = demo_site.summary
    page_v = sum(1 for p in demo_site.pages if p.status == "ok" for f in p.findings if f.outcome == "violation")
    jrn_v = sum(1 for j in demo_site.journeys for f in j.findings if f.outcome == "violation")
    assert sum(s["violations_by_impact"].values()) == page_v + jrn_v


def test_fix_verification_is_honest(demo_site):
    """Verified fixes exist, and anything inside an iframe is NOT claimed as verified."""
    fx = [f for p in demo_site.pages for f in p.findings if f.fix]
    assert any(f.fix["verified"] for f in fx)
    for f in fx:
        if " | " in f.selector:
            assert f.fix["verified"] is False and "iframe" in f.fix.get("verify_note", "")


def test_page_left_unmodified_after_fix_verification(server, browser):
    """Verification must undo its DOM changes (otherwise later checks would be wrong)."""
    ctx = new_context(browser)
    try:
        r1 = audit_page(ctx, server.base + "index.html", throttle=crawler.Throttle(0), check_pdfs=False)
        r2 = audit_page(ctx, server.base + "index.html", throttle=crawler.Throttle(0), check_pdfs=False, verify_fixes=False)
        k = lambda r: sorted((f.rule_id, f.selector) for f in r.findings if f.outcome == "violation")  # noqa: E731
        assert k(r1) == k(r2)
    finally:
        ctx.close()


@pytest.mark.parametrize("path,status", [("missing.html", "error"), ("data.json", "skipped_non_html"),
                                         ("private/secret.html", "skipped_robots")])
def test_non_auditable_pages(server, browser, path, status):
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, server.base + path, throttle=crawler.Throttle(0))
        assert r.status == status and not r.findings
    finally:
        ctx.close()


def test_redirect_records_final_url(server, browser):
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, server.base + "redirect", throttle=crawler.Throttle(0))
        assert r.status == "ok" and r.final_url.endswith("/clean.html")
    finally:
        ctx.close()


def test_slow_page_within_timeout(server, browser):
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, server.base + "slow.html", throttle=crawler.Throttle(0))
        assert r.status == "ok"
    finally:
        ctx.close()


def test_timeout_is_reported_not_crashed(server, browser, monkeypatch):
    monkeypatch.setattr(config, "NAV_TIMEOUT_MS", 500)
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, server.base + "slow.html", throttle=crawler.Throttle(0))
        assert r.status == "error" and "Timeout" in r.error
    finally:
        ctx.close()


def test_big_page_is_bounded(server, browser):
    ctx = new_context(browser)
    try:
        t = time.time()
        r = audit_page(ctx, server.base + "big.html", throttle=crawler.Throttle(0), check_pdfs=False)
        assert r.status == "ok"
        assert time.time() - t < 90
        alt = [f for f in r.findings if f.rule_id == "image-alt"]
        assert 1 <= len(alt) <= 50          # node list is capped, evidence stays readable
    finally:
        ctx.close()


def test_journey_on_page_without_focusable_elements(server, browser):
    site = audit_site(browser, {"id": "e", "pages": [], "journeys": [
        {"url": server.base + "empty.html", "goal": "Login", "match": ["login"]}]}, delay=0)
    assert site.journeys[0].status == "not_found"


def test_throttle_enforces_delay():
    th = crawler.Throttle(0.4)
    t = time.monotonic()
    th.wait("http://a.example/x")
    th.wait("http://a.example/y")
    th.wait("http://b.example/z")      # other host: no wait
    assert 0.35 <= time.monotonic() - t < 0.8


def test_robots_unreachable_means_disallow():
    crawler.clear_cache()
    assert crawler.allowed("http://127.0.0.1:9/never") is False   # port 9: connection refused


def test_report_is_itself_accessible(demo_site, browser, tmp_path):
    """Dogfooding: the generated report must have zero violations, light and dark, with all details open."""
    from accessaudit import india_rules
    from accessaudit.axe_runner import run_axe
    from accessaudit.report import write_reports
    paths = write_reports([demo_site], tmp_path, "test", delay=0, key="test-key-only")
    for scheme in ("light", "dark"):
        ctx = new_context(browser)
        pg = ctx.new_page()
        pg.emulate_media(color_scheme=scheme)
        pg.goto(Path(paths["html"]).resolve().as_uri())
        pg.evaluate("() => document.querySelectorAll('details').forEach(d => d.open = true)")
        f, _, _, _ = run_axe(pg, "report")
        f += india_rules.evaluate(india_rules.collect(pg), "report")
        assert not [x for x in f if x.outcome == "violation"], (scheme, [(x.rule_id, x.selector) for x in f])
        ctx.close()


def test_store_and_anonymised_export(demo_site, tmp_path):
    """The anonymised dataset has exactly the pinned columns and nothing that can identify a site:
    no name, host, URL path, HTML snippet, selector or message."""
    import csv
    from urllib.parse import urlparse

    from accessaudit import store
    from accessaudit.auditor import all_findings
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con)
    store.save_site(con, run, demo_site)
    with pytest.raises(RuntimeError):
        store.export_dataset(con, run, tmp_path / "ds", key="")
    files = store.export_dataset(con, run, tmp_path / "ds", key="test-key")
    assert sorted(f.name for f in files) == sorted(store.EXPORT_COLUMNS)
    rows = {}
    for f in files:
        with f.open(newline="", encoding="utf-8") as fh:
            table = list(csv.reader(fh))
        assert table[0] == store.EXPORT_COLUMNS[f.name], f.name            # exact column list
        rows[f.name] = table[1:]
    text = "".join(f.read_text(encoding="utf-8") for f in files)
    assert "demo-bank" not in text and "Demo Bank" not in text              # no site id or name
    assert "127.0.0.1" not in text and "http" not in text                   # no host, no URL
    for page in demo_site.pages:                                            # no URL path or file name of any page
        path = urlparse(page.url).path                                      # e.g. /private/secret.html
        assert path not in text and path.rsplit("/", 1)[-1] not in text, path
    assert ".html" not in text and "/private" not in text
    # No evidence text. Structural check first: the characters HTML and CSS selectors are made of never occur.
    # (a double quote is allowed: CSV itself quotes fields that contain a comma, e.g. "3.1.1,3.1.2")
    assert not set(text) & set("<>#[]='"), sorted(set(text) & set("<>#[]='"))
    for f in all_findings(demo_site):
        for evidence in (f.snippet, f.message):
            assert not evidence or evidence not in text, evidence[:40]
        # a selector with selector syntax (e.g. "html > body > main", ".icon-search") must not appear; a bare tag
        # name such as "html" is not identifying and cannot be told apart from rule ids like "html-has-lang"
        if any(c in f.selector for c in " >.#[:|"):
            assert f.selector not in text, f.selector
    # pages are labelled by template role, or by a keyed pseudonym when they have none
    labels = [r[1].split("/", 1)[1] for r in rows["pages.csv"]]
    assert "home" in labels and "signup" in labels
    assert all(lab in ("home", "signup") or lab.startswith("P-") for lab in labels)
    assert all(r[1].split("/", 1)[1] in labels or r[1].split("/", 1)[1].startswith("P-") for r in rows["findings.csv"])
    assert con.execute("SELECT COUNT(*) FROM findings").fetchone()[0] > 0

def test_bench_still_treats_demo_scanned_pdf_as_a_violation(demo_site):
    doc_text = [f for p in demo_site.pages for f in p.findings if f.rule_id == "DOC-TEXT"]
    scanned = [f for f in doc_text if f.url.endswith("scanned.pdf")]
    assert scanned and all(f.outcome == "violation" for f in scanned)


def test_demo_pdfs_are_stored_in_the_documents_table(demo_site, tmp_path):
    from accessaudit import store
    con = store.connect(tmp_path / "r.db")
    run = store.new_run(con)
    store.save_site(con, run, demo_site)
    rows = con.execute("SELECT url, ok, tagged, marked, has_text FROM documents WHERE run_id = ?", (run,)).fetchall()
    by_name = {u.rsplit("/", 1)[-1]: (ok, tagged, marked, text) for u, ok, tagged, marked, text in rows}
    assert by_name["tagged.pdf"] == (1, 1, 1, 1) and by_name["scanned.pdf"][3] == 0
    assert by_name["untagged.pdf"][1] == 0


def test_pdfs_are_capped_per_site_in_page_order_and_the_rest_listed(server, browser, monkeypatch):
    """Demo site: the home page links two PDFs and clean.html one; with a cap of 2 the third is listed, not fetched."""
    monkeypatch.setattr(config, "AUDIT_MAX_PDFS_PER_SITE", 2)
    crawler.clear_cache()
    site = audit_site(browser, {"id": "demo", "name": "Demo", "sector": "demo",
                                "pages": [server.base, server.base + "clean.html"]}, delay=0, verify_fixes=False)
    home, clean = site.pages
    assert [d["url"].rsplit("/", 1)[-1] for d in home.documents] == ["untagged.pdf", "scanned.pdf"]
    assert all(d.get("error") != "skipped: cap" for d in home.documents)
    assert clean.documents == [{"url": server.base + "docs/tagged.pdf", "text": "Account opening form (accessible PDF)",
                                "ok": False, "error": "skipped: cap"}]
    assert not any(f.rule_id.startswith("DOC-") and "tagged.pdf" in f.url for f in clean.findings)


def test_a_page_skipped_by_robots_records_the_status_and_the_rule(server, browser):
    ctx = new_context(browser)
    try:
        r = audit_page(ctx, server.base + "private/secret.html", throttle=crawler.Throttle(0))
    finally:
        ctx.close()
    assert r.status == "skipped_robots"
    assert r.error == "robots.txt HTTP 200; disallowed by rule 'Disallow: /private/' in group 'User-agent: *'"
