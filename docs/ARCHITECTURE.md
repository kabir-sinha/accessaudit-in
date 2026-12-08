# Architecture

Diagrams drawn from the code (use-case, data-flow levels 0 and 1, component, sequence for auditing one page, ER of the
SQLite schema) are in [`docs/diagrams/README.md`](diagrams/README.md); `tests/test_diagrams.py` checks them against the
real schema, modules, imports and commands.

```
targets.yaml (sites, sector, pages, journeys)
   │
   ▼
crawler ── robots.txt (RFC 9309) · ≥5 s per-host throttle · same-site rule · page cap (25)
   │
   ▼
browser (Playwright Chromium, en-IN, 1366×768) ── axe-core injected into every frame before page scripts
   │   load: DOMContentLoaded → network idle (≤6 s) → DOM quiet for 1.5 s (≤6 s)
   │   bot-protection / WAF page? ──► status blocked_by_protection (excluded, never worked around)
   ▼
per page
   ├─ axe_runner   WCAG 2.1 A/AA run  → violations / needs_review       (+ WCAG 2.2 & best practice → advisory)
   ├─ india_rules  one JS pass collects facts → pure Python decides     (IN-LANG/CAPTCHA/KYC/OTP/FORM/STMT)
   ├─ docs_check   same-site PDFs (HEAD size check, cached per site)     (DOC-TEXT/TAGGED/LANG/TITLE)
   ├─ fixes        suggest → apply in live DOM → re-run same check → undo → verified true/false
   └─ scoring      page score = 100 × Π exp(−w(impact)/45) over failed rules
   ▼
per journey (goal = names the target may be announced as, e.g. "Login", "लॉग इन")
   └─ journey      Tab only; at each stop ask Chromium's accessibility tree (CDP) for role + name
                   → completed | blocked (JRN-REACH / TRAP / LABEL) | not_found | error
   ▼
SiteResult ──► store (SQLite evidence) ──► report (static accessible HTML + JSON)
                                       ──► export (anonymised CSV, HMAC pseudonyms, CSV-injection guard)
                                       ──► study (Mann-Whitney U, Cliff's delta, bootstrap CI)
                                       ──► baseline (scripts/baseline_axe.py: same pages + loading, axe only,
                                           runs.tool='axe-plain') ──► compare (what only AccessAudit-IN finds)
                                       ──► diff (two waves: fixed / new / persisting / persisting-moved
                                           + accessible change report)
                                       ──► dashboard (`accessaudit serve`: read-only, 127.0.0.1 only;
                                           store.load_site → the report's own templates and CSS)
```

## Key design decisions (and why) — be ready to defend these

| Decision | Why | Alternative rejected |
|---|---|---|
| Build on axe-core, vendored | Industry-standard, open (MPL-2.0), low false positives; vendoring pins the version so results are reproducible | Writing every WCAG rule from scratch (years of work, less trusted) |
| WCAG 2.1 AA as the conformance target; 2.2 advisory | SEBI circular and GIGW 3.0 name WCAG 2.1 | Counting 2.2 failures as violations (would overstate non-compliance) |
| India rules: JS collects, Python decides | Decision logic is unit-testable without a browser (fast tests, easy to explain) | All logic in JS |
| Conservative outcomes (`needs_review`) | Heuristics like "blink" text or OTP timers are often but not always barriers | Reporting every heuristic as a violation (false positives hurt credibility) |
| Journeys read the accessibility tree via CDP | Measures what a screen reader announces (role + name), not pixels | Screenshot/vision models (heavier, non-deterministic, need GPU/API) |
| Deterministic journey agent | Reproducible results; explainable; runs offline at no cost | Non-deterministic planners (results could not be reproduced) |
| Fix "verified" = same check passes after applying | Honest, mechanical, testable; separates structure from content quality | Claiming fixes are correct without checking |
| Score = product of per-rule penalties | Monotonic, cannot be diluted by adding content, one sentence to explain | Lighthouse-style weighted pass ratio (needs per-rule weights for passes) |
| Site score = median page score | Robust to one broken page | Mean |
| Bot-protection detection & exclusion | Auditing a WAF page would silently corrupt the dataset | Evading protection (unethical, possibly illegal) |
| SQLite + static HTML | Zero setup, offline, portable, easy to archive with the final report | Postgres / SPA dashboard |
| Dashboard = server-rendered FastAPI + Jinja, filters as GET forms | Works with JS off, every view has a shareable URL, reuses the report's templates (`_components.html.j2`) | Single-page app (needs JS, duplicate UI code, more to audit) |
| Baseline = plain axe-core with *identical loading* (option A) | Every difference is then due to the AccessAudit-IN checks; the shared axe rules must match exactly (tested) | Default axe loading as the main baseline (mixes better loading with more checks; kept only as `--plain-loading` robustness check) |
| Wave matching in two passes, "element moved" counted separately | A redesign changes selectors; without pass 2 one persisting barrier would look like "1 fixed + 1 new" and inflate both | Matching by selector only (overstates fixes) or by rule only (hides real fixes on the same page) |
| Dashboard is a read-only, loopback-only viewer | Opens SQLite with `mode=ro`, binds 127.0.0.1, trusted-host check (DNS rebinding), strict CSP with no inline code | Editable dashboard / LAN access (risk to evidence and privacy) |
| Report = one offline HTML file, system fonts, JS only as enhancement | Opens anywhere (email, air-gapped computer), makes no third-party request, prints to PDF; every finding is in the HTML even with JS off | Web fonts / CDN chart libraries (network dependency, privacy leak, more to audit) |
| Colour tokens as Python data (`theme.py`) checked by a contrast test | One source of truth for report and dashboard; a colour change that breaks WCAG contrast fails CI | Hand-edited CSS colours (silent regressions) |
| No "good/poor" colour bands on scores | No standard defines score thresholds; WCAG conformance is per criterion, so bands would invent a judgement | Traffic-light scores |
| Anonymised export with keyed HMAC pseudonyms | Shareable dataset without naming firms before disclosure; stable IDs across runs | Plain hashing (guessable by hashing known names) |

## Data model (SQLite)

`runs(run_id, started_at, tool_version, axe_version, notes, browser, tool, env_json)` — `tool`: accessaudit | axe-plain;
`env_json`: the run's software versions (Python, Playwright, Chromium, axe-core, lock file hash), never device details.
`sites(run_id, site_id, name, sector, started_at, summary_json)`
`pages(run_id, site_id, url, final_url, status, error, title, lang, score, n_rules_passed, n_rules_failed, role, notes, snapshot)` —
`role`: template role; `notes`: JSON list of coverage notes (not in the anonymised export); `snapshot`: path of the
internal HTML snapshot under the run's `out/` folder (never exported or shown). Older databases get
`tool`, `role` and `notes` added automatically when opened for writing.
`findings(run_id, site_id, page_url, rule_id, source, outcome, impact, wcag, selector, snippet, message, fix_json)`
`journeys(run_id, site_id, goal, url, status, reason, tabs_used, steps_json)`
`documents(run_id, site_id, page_url, url, ok, error, pages, tagged, marked, has_text, text_errors, lang_set, title_set)` —
one row per PDF checked from an audited page (for the PDF tagging rate). The PDF URL stays in this database: the
export and the analysis never show it. Language and title are stored only as set / not set; old databases get the
table automatically when opened for writing.

## Extensions

1. ~~`accessaudit serve` dashboard~~ — done: runs, run overview with sector chart + study panel, site page,
   findings list with filters and pagination, finding detail; strict dogfood tests on every page.
2. ~~Target-list builder~~ — done: `scripts/build_targets.py` turns a register saved as CSV into a targets file
   with source and download date per entry, page roles and the protocol's journeys; rows without a usable website go
   to a TODO list; bare domains get https:// marked "scheme assumed" and must be confirmed before `batch` runs.
   Page finder (`accessaudit find-pages`, `page_finder.py`): suggests the four non-home page roles from the links on each
   confirmed home page (robots.txt first, one load per site, ≥ 5 s apart); every URL is confirmed by hand.
3. Validation tooling: export a stratified sample for human labelling (one labeller, two blinded passes); compute
   intra-rater Cohen's kappa and per-rule precision with a Wilson 95% interval.
4. Optional Android module (UiAutomator2/Appium on a physical phone) — reuses Finding/scoring/report.
5. ~~Study analysis~~ — done: `accessaudit analyse` (`analysis.py`, `figures.py`) reads one database read-only and
   writes tables T0–T7, figures F1–F6, `manifest.json` and an accessible `analysis.html`. Wilson intervals for
   proportions of sites, a bootstrap that resamples sites for everything built from pages, journeys or findings; only
   the protocol's two RQ2 tests, Holm-corrected; scipy optional. Sites pseudonymised by default.
