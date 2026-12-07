# Study protocol (write it before collecting data; changes are logged at the bottom)

## Design
Observational audit in two waves on the same sites: wave 1 **before** the SEBI accessibility audit-and-remediation
deadline (31 Oct 2026, extended to 31 Jan 2027; RESEARCH.md) and wave 2 after it, so the study measures change across
the deadline. Unit of analysis: one site (platform).

## Groups (sampling frame from official registers; record download date — RESEARCH.md R6)
| Group | Definition | Target n |
|---|---|---|
| `regulated_finance` | SEBI-regulated (brokers, AMCs, depositories, exchanges) + RBI-regulated banks | 20–30 |
| `government` | Central government citizen services (bound by GIGW 3.0, not by the SEBI deadline) | 15–20 |
| `commercial` | Large consumer platforms outside these regimes (e-commerce, food, travel) | 15–20 |

Selection: within each register, take the largest entities by a public size measure (state the measure),
or a random sample if no measure exists. Write the list in `data/targets/*.yaml` (git-ignored, never committed)
**before** auditing.
`scripts/build_targets.py` applies this rule to a register saved as CSV (`--top N --size-col` or
`--sample N --seed S`) and records the register, download date and selection method in the file; a selected row
without a usable website stays selected and goes to the TODO list (see `targets/README.md`). Registers are kept in
`data/registers/`, also git-ignored.

## Pages per site (fixed template, same for all)
1. Home page · 2. Account opening / sign-up start page · 3. Login page · 4. Grievance/contact page ·
5. One key document page (e.g. KYC form / charges / scheme document listing)

Template pages are chosen by a person: `accessaudit find-pages` only suggests, and every suggestion is reviewed for
every site and role before the pilot; the agreement between the suggestions and the review is reported. Never chosen
automatically: checkout, payment, OTP-submission and session or authentication redirect URLs. The public login page
itself stays in the template and is audited without logging in.

## Journeys per site
`Login` · `Open account` / `Sign up` · `Contact / Grievance` (English + Hindi phrases, `config.TARGET_JOURNEYS`, written
into the targets file)

## Metrics
Primary: site score (median page score). Secondary: % pages with a critical violation; violations per page by
impact; journey completion rate; prevalence of each IN-* rule; PDF tagging rate.
The PDF tagging rate is computed from the `documents` table (every PDF checked, tagged or not; each PDF counted once
per site); PDFs that could not be read are counted apart. This is how the metric is stored, not a change to it.

## Analysis
- RQ1/RQ3: descriptive statistics with 95% bootstrap CIs.
- RQ2: Mann-Whitney U (two-sided), Cliff's delta (effect size), bootstrap CI of the median difference.
  Holm correction if several pairwise tests. Report as association, not causation. Significance level 0.05 on the
  Holm-adjusted p-values (clarified 2026-11-16; see the change log).
- RQ4: journeys vs page scans — count blocked journeys on pages with zero axe critical violations.
- Wave comparison (`accessaudit diff`, wave 1 vs wave 2, same sites): only pages audited in both waves are compared;
  findings are matched by page + rule + outcome + element (persisting), then page + rule + outcome with a changed
  element (persisting, element moved), the rest fixed / new; the four counts are always reported separately.
  Journeys are compared by status. Site score change uses each wave's median page score.
- Baseline comparison (main technical comparison): every audited page is also audited with plain axe-core 4.13.0
  (same loading, only the checks differ; `tool = 'axe-plain'`). Report what only AccessAudit-IN finds (India rules → RQ3,
  keyboard journeys → RQ4, PDF checks) and pages plain axe scores 100 where AccessAudit-IN finds violations. Validity
  check: the shared axe rules must give identical results in both runs. Robustness: repeat with default loading
  (`--plain-loading`).
- RQ5: share of violations with a verified fix, by rule.

## Data collection
Wave 1 runs in one short window before 31 Jan 2027 (the extended SEBI deadline), in group order `regulated_finance`,
`government`, `commercial`, with UTC start and end times recorded per site; wave 2 runs after the deadline. Before each
collection run, `accessaudit bench` runs on the tagged commit used for the run. The benchmark is a verification check
(the engine still finds the barriers planted in the demo site), not an accuracy measure: real-world precision comes
from the validation below.

## Validation (see VALIDATION.md)
Intra-rater design: one labeller labels a stratified sample of findings in two blinded passes at least 7 days apart, the
second on a reshuffled copy; Cohen's kappa between the passes; precision per rule with a Wilson 95% interval. The design
was fixed before any labelling (change log, 2026-11-13 and 2026-11-14).

## Threats to validity
Automated coverage is partial · headless/bot blocking may bias the sample (report excluded sites) ·
page selection affects scores (fixed template mitigates) · sites change daily (record timestamps; the HTML of each
audited page is kept as a gzip snapshot under the run's `out/` folder, named by run, site id and page role, at most
5 MB per page, internal only: used to re-check findings, never exported, shown in the dashboard or analysis, or
published; kept until the final report and paper are accepted, at most 12 months after wave 2, then deleted with the
run's data) · software versions are locked for both waves (`requirements-lock.txt`) and recorded with each run.

## Change log
- 2026-10-05: protocol drafted.
- 2026-10-10: added the plain axe-core baseline comparison (before any data collection), after review
  for a clear technical contribution.
- 2026-10-10: wave comparison method specified (before any data collection).
- 2026-10-20: analysis implemented as `accessaudit analyse` (before any data collection). Recorded decisions: Wilson
  interval for proportions of sites, bootstrap resampling whole sites for anything built from pages, journeys or
  findings; Holm over the two RQ2 tests only, secondary metrics descriptive; RQ4 "page scan" = the AccessAudit-IN run's axe-core
  findings; RQ5 share = verified / fixes suggested, with verified / all page violations also shown; waves descriptive
  only. Checked PDFs are now stored (`documents` table) so the PDF tagging rate has its denominator; no metric changed.
- 2026-10-21: reproducibility (before any data collection): the promised HTML snapshots are implemented as internal
  gzip files (`pages.snapshot` holds the path); package versions are locked for both waves (Playwright 1.64.0,
  validated against 1.63.0 on the demo site with identical results) and each run records its software versions.
  No metric changed.
- 2026-10-21: snapshot retention set: until the final report and paper are accepted, at most
  12 months after wave 2, then deleted with the run's data (also in ETHICS.md).
- 2026-10-25: sampling plan fixed (before any data collection; refined 2026-10-26, still before any data collection).
  Registers are saved in `data/registers/` and target lists written to `data/targets/`; both are git-ignored and never
  committed. Each entity appears in one group only, in the priority order `regulated_finance`, `government`,
  `commercial`. Names are compared after normalising (case, punctuation, legal suffixes, "MF" = "Mutual Fund") and must
  match exactly; near-misses go to the TODO list, never matched automatically. Websites missing from the registers go
  to the TODO list for manual confirmation; no URL is guessed. The SHA-256 of every source file is recorded in the targets
  file.
  - `regulated_finance`:
    - the 8 largest asset management companies by AMFI average AUM (Jul–Sep 2026), each confirmed on SEBI's list of
      registered mutual funds;
    - the 8 largest scheduled commercial banks by total assets on 31 March 2025 (RBI, Statistical Tables relating to
      Banks in India 2024-25, table 1), each confirmed, with its bank type, on RBI's list of scheduled commercial banks;
    - all 7 market infrastructure institutions named on SEBI's investor website (NSE, BSE, MCX, NCDEX, MSEI, NSDL,
      CDSL);
    - the stockbroking companies among the NSE Indices constituents of Nifty Capital Markets and Nifty India
      Internet: a constituent counts as a broker only if its normalised name exactly matches an entry in SEBI's
      register of stock brokers; brokers are de-duplicated by SEBI registration number.
  - `government` (revised 2026-10-26, before any data collection): the central ministry services portals assessed in
    NeSDA 2021 (DARPG report, published 28 Feb 2022; downloaded 2026-10-26), one site per portal, all of them up to 20;
    if there are more than 20, a seeded random sample of 20 (the seed is recorded in the targets file).
  - `commercial`: the constituents of Nifty India Internet, minus those in the NSE industry "Financial Services", minus
    anything already in `regulated_finance`; companies that may be government-owned are flagged in the TODO list, with
    the reason, for manual confirmation.
  - Limitations: unlisted brokers are excluded; market capitalisation is not client count; regional rural banks are not
    in RBI's bank-wise tables, so they cannot be ranked by total assets; NeSDA 2025 results were not publicly available
    on 2026-10-26, so the government frame uses NeSDA 2021.
- 2026-10-26: decisions (before any data collection). The AMFI size measure is the average AUM
  excluding "Fund of Funds – Domestic" (the first "Average AUM" column of AMFI's file). Near-misses checked by hand are recorded as confirmed
  manual matches, each with its reason, in `data/registers/manual_matches.csv`; excluded entities
  (e.g. a government-owned company in the commercial frame) are recorded, with the reason, in
  `data/registers/manual_exclusions.csv` and listed in `registers_excluded.csv`. Both files are git-ignored and their
  SHA-256 is recorded with the sources. SEBI's broker register is used as re-saved from SEBI's .xls as CSV; only the
  name and registration-number columns are read, and a broker with several registrations is one entity. No metric
  changed.
- 2026-10-26: broker rule refined (before any data collection). A constituent in the NSE industry
  "Financial Services" of either index that does not exactly match SEBI's broker register goes to the TODO list
  instead of dropping out. A listed parent counts as a broker through its SEBI-registered broking subsidiary only by a
  confirmed manual match, recorded with its reason and the subsidiary's registration number; it is never inferred by
  the code.
- 2026-10-26: broker rule refined again (before any data collection): a listed parent counts
  through its SEBI-registered broking subsidiary only when stockbroking is its main business, by confirmed manual
  match. Each TODO row is resolved by hand and recorded with its reason in
  `data/registers/manual_exclusions.csv`: entities already selected under their register names (as an MII or an AMC)
  are cleared, and Financial Services constituents that are not stockbrokers for this study (wealth managers,
  distributors, registrars and transfer agents, a power exchange, payments and insurance-broking companies) are left
  out; they appear in `registers_excluded.csv`. No metric changed.
- 2026-10-26: `commercial` refined (before any data collection): for each company the audited site
  is the consumer platform the company names as its main one on its own official website; for a company with several
  platforms, the largest by the company's own reporting. Companies without a consumer platform (e.g. business-to-
  business distribution) are excluded, with the reason, in `data/registers/manual_exclusions.csv`.
- 2026-10-26: page selection (before any data collection): `accessaudit find-pages` suggests the signup, login,
  contact and document pages from the links on each confirmed home page (robots.txt read first, one page load per
  site, at least 5 s between loads, no clicking, typing or login, no suggested page opened). Suggestions only: the
  every URL is confirmed by hand before it enters a targets file. Government portal addresses are taken from the
  NeSDA 2021 report where it gives them; the rest are found by hand on official sources. No metric
  changed.
- 2026-10-27: government portal rule set (before any data collection): for each NeSDA 2021
  ministry, the audited site is the portal delivering the most of its services listed in the report's Annexure 8.3.2;
  ties are broken by the first service listed. A ministry whose listed services do not identify a specific portal is
  excluded, with the reason, in `data/registers/manual_exclusions.csv` (one ministry, leaving 11 government sites).
  No metric changed.
- 2026-10-27: website rules set (before any data collection): in `commercial`, ties between a
  company's platforms are broken by the first platform listed on the company's own site; app-only services and
  platforms without an official website link are excluded, with the reason, in `data/registers/manual_exclusions.csv`
  (one government portal, two commercial companies). Websites are recorded with their official source; an address
  listed without a scheme, or listed as http, is recorded as https with "scheme assumed" until it is
  confirms it. Final frame: 50 sites (28 `regulated_finance`, 10 `government`, 12 `commercial`). No metric changed.
- 2026-10-27: address rule set (before any data collection): when a home page redirects to a
  different domain, the final domain is used. Redirects to a language, city or in-page path are kept as given, because
  they depend on the visitor. Each address was checked on 2026-10-27; 49 of 50 confirmed, 1 pending.
- 2026-10-27: one depository's site could not be reached over https from the study's networks (tested on two
  networks on 2026-10-27) and is excluded, since the study audits only over https. Final sample: 49 sites (27 / 10 /
  12). `find-pages` now records each home page's final address after redirects, whether it was https, and its title,
  so the address rule can be checked for every site. No metric changed.
- 2026-11-11: SEBI's circular of 30 Oct 2026 extended the IAAP audit and remediation deadline to 31 Jan 2027. Wave 1
  is run before it and wave 2 after it, so the study measures change across the deadline. (Source link to be recorded
  in RESEARCH.md: open item R9, unverified in this repository until then.)
- 2026-11-11: A site still unreachable after one retry (robots, bot protection or load error) is reported as not
  testable by automated tools, counted in the results, and replaced by the next-ranked entity from the same official
  list and selection rule. Sites are never accessed by evading bot protection.
- 2026-11-11: Pilot: in each group, the first site by id whose find-pages status is ok and which has at least 3 of
  its 4 template pages confirmed.
- 2026-11-11: tool changes before any audit run: at most 5 PDFs are downloaded per site per run, in page order
  (`config.AUDIT_MAX_PDFS_PER_SITE`), and the rest are listed as "skipped: cap"; robots.txt and load failures are
  recorded with their exact reason; robots.txt rules are applied as RFC 9309 specifies (most specific match wins,
  Allow on a tie), cross-checked with Python's parser, and a disagreement counts as disallowed; journeys in the targets file use English phrases until the Hindi phrases are
  checked. No metric changed.
- 2026-11-11, **deviation** (decided after the find-pages failures were seen, before any audit run): a site still
  unreachable after one retry is replaced by the next-ranked entity under the same official list and selection rule;
  the primary analysis uses the original sites only and the replacements enter a sensitivity analysis. Exchanges and
  depositories are not replaced (no comparable entity), so that subgroup is reported reduced. "Not testable by
  automated tools" is reported separately, never scored or ranked, and means only that automated assessment was not
  possible.
- 2026-11-12: SEBI circular HO/53/12/13(2)2026-ITD5-M2IPC/I/24856/2026 (30 Oct 2026) recorded in RESEARCH.md (R9
  closed); the deadline used above is its 31 Jan 2027. Template-page review rule and the data-collection section added
  (wave-1 window and order, UTC times per site, the benchmark on the tagged commit); the Design paragraph now states the
  two waves around the extended deadline (as decided on 2026-11-11). No metric changed.
- 2026-11-12: robots.txt cross-check. Python's urllib.robotparser matches a User-agent value as a substring of the
  product token, so a group for an agent called "es" was applied to the crawler ("es" occurs inside "AccessAudit-IN"); RFC 9309
  matches the product token exactly. Rule: when the RFC 9309 matcher and urllib disagree only because of such a
  substring match (urllib agrees once those groups are left out), the RFC 9309 decision stands and the reason records
  "parser disagreement: urllib substring user-agent match (known defect)"; any other disagreement still means
  disallowed. Reason: the cross-check exists to catch errors in the tool's matcher, not to import a known defect of the
  standard library. Decided after the find-pages results were seen (four sites affected); no metric changed.
- 2026-11-12: brokers and commercial: the sampling frame is exhausted (every remaining Nifty Capital Markets and Nifty
  India Internet constituent is already selected or was excluded with a reason), so failing brokers and commercial
  sites cannot be replaced and those subgroups are reported reduced, like exchanges and depositories. The frame is not
  widened. Hindi journey phrases approved and added to the three journeys. The SEBI circular's
  official link is recorded in RESEARCH.md ([PDF](https://www.sebi.gov.in/sebi_data/attachdocs/oct-2026/1793363799724.pdf)).
- 2026-11-12, made before the pilot: pilot fallback. If no site in a group has at least 3 of its 4 template pages
  confirmed, the pilot takes the group's site with the most confirmed pages, ties broken by id. Needed because no
  commercial site met the threshold (sign-up and login are mostly behind pop-ups or apps). Pilot sites come from the
  original sites only. No metric changed.
- 2026-11-12: PDF size checks keep using a HEAD request before any download (it has no side effects on the site and
  avoids downloading files over the size limit). Private outputs (`accessaudit export --named`, `accessaudit analyse
  --site-ids`) are never released and are written only inside `data/` (git-ignored): the operator passes
  `--out data/...`. The commands do not yet refuse another folder; a guard in the code is proposed, not built.
- 2026-11-12, before wave 1: pilot findings (3 sites, one per group) and fixes. (1) Journey goals were reached on a
  number box named "Contact" and on a long news-ticker link: a goal now counts only on a link, button, menuitem or tab
  whose accessible name has at most 80 characters. (2) The same journey finding was counted once per journey: journey
  findings are now counted once per site by rule and element (raw evidence kept). (3) An AES-encrypted PDF could not
  be read: the `cryptography` package was added (pypdf also upgraded from 6.21.2 to 6.21.4 for 7 known
  vulnerabilities); the demo audit and the benchmark are identical before and after. (4) One site's robots.txt answered
  503 during the baseline run: the baseline now retries such a site once at the end of its run and records both
  attempts. RQ1 reworded: "How accessible are SEBI/RBI-regulated digital platforms before the 31 Jan 2027 deadline
  (wave 1), and how does this change after it (wave 2)?" One asset-management company (the next by AMFI average AUM)
  replaces an original one that could not be audited, with 3 confirmed template pages. Measures unchanged except the journey goal rule above.
- 2026-11-13: the wave-1 baseline ran about 17 h after the audit; 19 of 119 pages differed due to site content changes
  (whole-site changes and rotating content). Primary comparison on the 100 matching pages, all 119 as sensitivity.
  Failure handling changed after wave 1 (per-site process isolation, 120 s evaluate timeout); detection rules
  unchanged.
- 2026-11-13: interpreter updated from 3.13.6 to 3.13.18 by the OS package manager between the wave 1 audit and the
  baselines; detection unaffected (axe runs in the pinned Chromium); now pinned and checked.
- 2026-11-13: validation: findings are labelled by one trained annotator in two blinded passes at least 7 days apart,
  the second on a reshuffled copy; precision from the labels, intra-rater agreement (Cohen's kappa) between passes.
- 2026-11-14: validation sample stratified by rule family before labelling: all own-rule findings from the 30-page
  sample plus up to 10 per axe-core rule (seed 7); axe-core's own accuracy is not a claim of this study.
- 2026-11-14: validation sample redrawn (seed 11, disjoint pages) before any human labelling, because the first sample
  was exposed to automated pre-labels. Pseudonym key rotated before any release.
- 2026-11-16, before any run that uses it: **rules v1.1** of the AccessAudit-IN rules (approved on
  2026-11-15; details in RULES.md). Four rules change, every other rule stays 1.0:
  - JRN-FOCUS: a focus stop passes when anything visible changes between focused and unfocused (outline, shadow,
    border, background, colour or text decoration of the element, its parent or grandparent), as WCAG 2.4.7 asks;
    1.0 accepted only an outline or a shadow, so it flagged underlines and backgrounds and passed outlines that never
    change.
  - IN-CAPTCHA-02: same rule id; a hidden, zero-size, transparent or off-page CAPTCHA frame is advisory, a visible one
    still needs review (1.0: every frame needed review).
  - IN-CAPTCHA-01: an element IN-CAPTCHA-02 already covers is not reported again (1.0 could report a third-party frame
    twice, once as a critical image-CAPTCHA violation).
  - IN-FORM-01: the accessible name and any visible associated label decide; empty, hidden or broken labels are now
    found and a placeholder of only spaces is never reported.

  Why: these behaviours were identified while reviewing wave 1 findings (for example, 3 third-party CAPTCHA frames
  reported under both IN-CAPTCHA rules) and from WCAG 2.4.7's definition of a visible focus indicator. Rules 1.1 is
  therefore informed by wave 1 data; wave 1 results stay on rules 1.0 and any 1.1 precision figure is reported as
  optimistic. Every run
  records its rules version (`rules_version`, per-rule versions and a hash of the rule files) in the database,
  `numbers.json` and the manifest. **Wave 1 stays on rules 1.0**: its runs recorded no version and count as 1.0; they
  are never re-scored, because only partial HTML snapshots without styles were stored, which cannot be re-evaluated reliably. The wave comparison (T7) uses rules 1.0 in both waves.
  **Paired runs:** a run that needs both versions is made as one crawl (each page and journey loaded once, so the
  requests and pauses are as in wave 1), evaluated with rules 1.0 and 1.1 and stored as two runs that name each
  other. Validity check (`accessaudit compare-rules`): pages, journeys and every unchanged rule must be identical in
  both runs, otherwise the comparison is not used until the difference is explained. Rules 1.1 results are reported
  as a separately labelled analysis, with the per-rule 1.0 vs 1.1 table. `analyse` and `diff` refuse to compare runs
  with different rules versions unless `--allow-mixed-rules` is given (recorded in the manifest), and `analyse` does
  not pick half of a paired run unless `--run` names it. Scores can change only through IN-CAPTCHA-01 (the only
  changed rule that is a violation); on wave 1, the 3 duplicates found in the stored data change no page score.
- 2026-11-16, clarification (no change in method): the reporting significance level is **0.05**, applied to the
  Holm-adjusted p-values of the two RQ2 tests. The protocol named no level before; the analysis page's
  plain-language verdict has used 0.05 (`config.ALPHA`) since 2026-11-15. Intervals stay 95%.
- 2026-11-17, re-run on rules 1.0 and 1.1 (a paired run of the wave-1 targets file): its plain axe-core baseline
  stopped after 38 of 40 sites, when the process auditing one site ended without a result. A second baseline was
  started by mistake, hung on one site and was stopped by hand after 28 sites; it is kept, marked "ABORTED DUPLICATE"
  in its run notes and never chosen by default (runs whose notes start with "ABORTED" are skipped). The first
  baseline is the re-run's baseline. From now on a site whose audit process ends without a result is saved with its
  pages and journeys as errors ("audit process ended: …") and the run goes on with the next site; the baseline
  writes a run ledger and can be resumed (`--resume`) instead of being started again.
- 2026-11-17, change in method (T6): the comparison with plain axe-core uses only the sites both runs cover. Sites
  only one run covers are left out and named in T6 with the reason (for example "not in the baseline run"), the same
  principle as leaving out pages whose shared axe rules differ. Before, the analysis refused such a baseline. On a
  site both runs cover, different page lists are still refused. Wave 1's baseline covers every site, so its T6 is
  unchanged.
- 2026-11-18, locked environment (no change in method): opentelemetry-api 1.45.1 → 1.45.2 in `requirements-lock.txt`
  for a security advisory (GHSA-mf5v-w3w3-f6cg). The package is required only by the dashboard's web framework; the
  audit engine, rules and analysis do not use it. The demo audit before and after the upgrade gives identical pages,
  findings, scores and figures, and the benchmark passes for both rule versions. Runs record the new version; wave 1
  results are unchanged (they are read from its database, not re-run).
- 2026-11-19: wording-only edits to this document (neutral voice); no change of method.
- 2026-12-07, locked environment (no change in method): SHA-256 hashes added to every pin in `requirements-lock.txt`;
  no package version changed. Runs after this date record a different `lock_sha256` for this reason only; the
  installed packages are identical.
- 2026-12-07, crawl safety (no change in method): request caps per site (40) and per run (1,000) and a stop switch
  (a STOP file or Ctrl-C ends a run between pages; `--resume` continues it); wave 1 and the re-run stayed well below
  both (at most 21 requests per site, 427 per run), so none of their results would change.
- 2026-12-07, wave 2 design (no change in method): wave 2 is one crawl evaluated with rules 1.0 and 1.1 (a paired run,
  as the 17 Nov re-run was), stored as two runs that name each other. The wave comparison (T7) stays as stated above:
  wave 1 (rules 1.0) against wave 2 (rules 1.0). A secondary comparison, the 17 Nov re-run (rules 1.1) against wave 2
  (rules 1.1), is reported separately and labelled as secondary. No comparison in the primary analysis mixes rules
  versions. Every comparison names its run ids explicitly, and they are recorded in the manifest. Every comparison is
  made on a combined analysis database built read-only from the source databases (`accessaudit combine`), whose
  hashes are unchanged.
- 2026-12-07, template pages in wave 2 (decided before wave 2): the wave-2 batch on 1 Feb 2027 is itself the
  template-page check: a page that answers 404 or redirects elsewhere is marked moved. Moved pages are found again from
  the confirmed home page (`find-pages`, robots.txt and ≥ 5 s between requests, logged separately), confirmed by hand
  and audited in a small separate run within the wave-2 window; a page that cannot be found is left out and listed.
  Only pages audited in both waves are compared, as above.
- 2026-12-07, engine freeze until wave 2 is complete: pull request #3 (`accessaudit combine`, the explicit choice of
  runs in `diff` and `analyse`, the request caps in each run's record) is the last change before the freeze. After it,
  no change to the crawler, the auditor, the rules, scoring or the analysis until wave 2 has been collected and
  analysed, except a security fix that affects the crawler. Any such fix is logged here, with the demo audit and the
  benchmark shown identical before and after.
