# Validation

## Done (5 Oct 2026)
- **536 automated tests** (`pytest -q`): unit tests for every pure function; browser integration tests;
  edge cases (404, non-HTML, redirects, slow page, timeout, 5,000-element page, empty page, robots, iframes,
  bot-protection pages); honesty checks (iframe fixes not claimed verified; DOM restored after verification);
  CSV-injection guard; anonymised export leaks no names/hosts.
- **Benchmark** (`accessaudit bench`): 45/45 checks on the demo site — every planted barrier found, the clean
  reference page has zero violations, WCAG criteria correct (3.1.1 vs 3.1.2), journeys behave as expected,
  robots and bot-protection pages excluded. The detection code never reads `ground_truth.yaml`.
- **Dogfooding (strict, `tests/test_report.py`):** the tool's own report has zero violations *and* zero WCAG 2.2 /
  best-practice advisories in light, dark, reader-forced themes, 320 px width and with JavaScript removed; it
  reflows at 320 px (WCAG 1.4.10), survives WCAG 1.4.12 text spacing, works in forced-colours (high-contrast)
  mode, prints every collapsed finding, and every colour pair in `theme.py` meets 4.5:1 (text) / 3:1 (UI).
  Untrusted page content (titles, snippets) is escaped; the file loads nothing from the network.
- **Dashboard (`tests/test_dashboard.py`):** every page type (runs, run overview, site, findings list, finding detail,
  404, a site with a hostile `<script>` name) has zero violations and zero advisories in light and dark; key pages
  also at 320 px (no horizontal scroll), with scripts blocked and with a forced theme. Filters work by keyboard with
  JavaScript off; focus is always visible. Security: database opened read-only (a write attempt fails and the file is
  never modified), wrong `Host` header rejected, strict Content-Security-Policy with no inline code, untrusted text
  escaped, unknown IDs give an accessible 404, invalid page numbers are rejected.
- **Store round trip (`tests/test_store.py`):** `save_site` → `load_site` keeps pages, findings, fixes, journeys and
  the stored summary, on synthetic data and on the real demo audit.
- **Real-site smoke test** (public, robots-allowed pages): during development (4–5 Oct 2026) PyPI and
  GitHub were audited end-to-end incl. journeys, a bot-protected site was correctly excluded and a robots-disallowed
  URL was correctly skipped. This was run in a cloud development environment, not on the machine used for the study, and
  no data from it was retained. No real website has been audited from the project machine.

**Limitation:** the demo site was written for this project, so the benchmark is a regression suite, not proof of accuracy
on real sites. Real accuracy must come from the human-labelled sample below.

**Coverage notes:** pages with coverage notes (`pages.notes`, e.g. frames axe-core could not check, or a test fix that
could not be undone) are flagged when results are interpreted: their counts are a lower bound, not a full result.

## How to run the labelling
Design (intra-rater, fixed before any labelling; see the protocol's change log, 2026-11-13 and 2026-11-14): one labeller
labels a stratified sample of findings in two blinded passes at least 7 days apart, the second on a reshuffled copy.
```bash
accessaudit sample out/run1/results.db --out labels/        # stratified sample; fixed seed
# labels/sheet.csv (blind: no severity/outcome), labels/key.csv (kept away from the labeller), labels/manifest.json
# pass 1 and, at least 7 days later, pass 2 on a reshuffled copy: fill `label` with barrier / not_barrier / unsure
accessaudit agreement labels/pass1.csv labels/pass2.csv      # kappa (+ 95% CI), disagreements.csv, precision.csv
accessaudit agreement labels/pass1.csv labels/pass2.csv --resolved labels/final.csv   # precision after review
```
Cohen's kappa between the two passes is reported twice: on all three labels, and on decisive labels only (the number of
items excluded for "unsure" is printed). Precision per rule uses the decisive labels both passes agree on (or the
resolved file), with a Wilson 95% interval (z = 1.96), separately for violations and needs-review findings. `labels/`
is git-ignored.

## Validation plan
Done:
1. Labelling tools: blind sheets, stratified sampling, kappa with its interval, per-rule precision with a Wilson 95%
   interval (`accessaudit sample`, `accessaudit agreement`).
2. Sample drawn before any human labelling: stratified by rule family, on pages disjoint from the earlier draw.

Remaining:
1. Pass 1 and, at least 7 days later, pass 2 on a reshuffled copy; intra-rater kappa between the passes.
2. Precision per rule from the agreed decisive labels, with a Wilson 95% interval.

## Planned extensions
1. Journeys: a manual keyboard and screen-reader run of the same goals, for the recall of JRN-* findings.
2. Baseline: SATYA and plain axe-core on the same pages (RESEARCH.md R7).
3. Fix verification: for 20 verified fixes, apply the change in a local copy and confirm with a screen reader.
