# Research log — verified sources (checked 4–5 Oct 2026)

Rule: a fact goes into the final report, slides or any public release only if it is listed here with a source.
Re-check anything older than a month before any public release. Unverified items live in "Open items".

## Regulation and law (India)

| Fact | Source |
|---|---|
| *Pragya Prasun v. Union of India*, 30 Apr 2025: digital access part of Art. 21; directions on accessible digital KYC, alternatives to eye-blink liveness, human review of rejections | [Vinod Kothari summary](https://vinodkothari.com/2025/08/supreme-court-mandates-digital-accessibility-action-points-for-banks-and-nbfcs/) · [Business Standard](https://www.business-standard.com/india-news/digital-access-is-a-right-sc-directs-kyc-changes-for-disabled-persons-125043001529_1.html) |
| RBI KYC (Second Amendment) Directions, 14 Aug 2025: liveness must not exclude PwDs; Aadhaar face authentication accepted; PwD applications not rejected without recorded reasons | [KS&K newsletter](https://ksandk.com/newsletter/rbi-updates-kyc-rules-stronger-checks-more-inclusion/) |
| RBI consolidated Directions, 28 Nov 2025: Know Your Customer Directions, 2025 and Responsible Business Conduct Directions, 2025, which subsume the 14 Aug 2025 circulars | National Housing Bank letter Ref. MRO/DOS/DOC/2026/05106, 30 Jan 2026 (verified; reference only, no link recorded) |
| SEBI circular HO/53/12/13(2)2026-ITD5-M2IPC/I/24856/2026, 30 Oct 2026, "Extension of timeline with respect to compliance of Digital Accessibility Circulars": the appointment of the IAAP auditor, the accessibility audit and the remediation are extended to 31 Jan 2027; all other provisions unchanged | [SEBI circular (PDF)](https://www.sebi.gov.in/sebi_data/attachdocs/oct-2026/1793363799724.pdf) (verified) |
| **DRAFT, not in force:** Rights of Persons with Disabilities (Amendment) Rules, 2026, Ministry of Social Justice and Empowerment, S.O. 3962(E), 16 Jul 2026; refers to IS 17802 Parts 1 and 2 | Recorded from an official notice; reference only, no link recorded. Cite only as a draft; check its status before any claim (R10) |
| SEBI circular SEBI/HO/ITD-1/ITD_VIAP/P/CIR/2025/111, 31 Jul 2025: mandatory accessibility for all REs; WCAG 2.1 (or latest), GIGW, IS 17802, RPwD Act; IAAP-certified auditors; usability testing with PwDs; inclusive digital/e-/video KYC with human-assisted alternatives | [Official text hosted by NSDL](https://nsdl.co.in/downloadables/pdf/31_Circular_dated_July_31_2025.pdf) · [BarrierBreak summary](https://www.barrierbreak.com/sebi-circular-july-31-2025-mandatory-digital-accessibility-for-financial-sector-entities/) |
| SEBI circular 2025/121, 29 Aug 2025: timeline extension; IA/RA reporting moved to BSE | [regalert text](https://regalert.today/document/4b04a18e-b9d5-48d0-98c2-0e1b099b756a/text) |
| SEBI circular 2025/131, 25 Sep 2025: compliance guidelines and timelines | [Taxmann](https://www.taxmann.com/post/blog/sebi-announces-digital-accessibility-rules-for-regulated-entities) |
| SEBI clarification 8 Dec 2025: readiness report by 31 Mar 2026; "Accessibility" category in SCORES; investor charter | [Pivotal Accessibility](https://www.pivotalaccessibility.com/2025/12/sebi-clarifies-digital-accessibility-compliance-requirements-for-2026/) |
| SEBI circular 31 Jul 2026: audit **and** remediation deadline extended to **31 Oct 2026** | [TaxGuru](https://taxguru.in/sebi/sebi-extends-digital-accessibility-audit-remediation-timeline-october-31-2026-regulated-entities.html) · [Lexplosion](https://lexplosion.in/sebi-extends-due-date-for-conducting-accessibility-audit-till-october-31-2026/) |
| IS 17802 Part 1 (2021, requirements) and Part 2 (2022, conformance) notified under RPwD (Amendment) Rules 2023, G.S.R. 359(E), 10 May 2023 | [CABE Foundation](https://www.cabefoundation.com/p/standards-for-accessibility-of-ict.html) |
| GIGW 3.0 adopts WCAG 2.1 AA; covers websites and apps; developed by NIC with CERT-In and STQC | [Digit](https://www.digit.in/features/general/what-is-gigw-3-0-indian-govts-design-guidelines-for-official-websites-and-apps.html/amp/) |

## Standards and tools

| Fact | Source |
|---|---|
| WCAG 2.2 approved as ISO/IEC 40500:2025 (21 Oct 2025) | [W3C WAI news](https://www.w3.org/WAI/news/2025-10-21/wcag22-iso) |
| axe-core 4.13.0, licence MPL-2.0 (npm registry, checked 4 Oct 2026) | `npm view axe-core version license` |
| Deque study (10 Mar 2021): automated tests found 57% of issues by volume (2,000+ audits, ~300k issues) | [Deque](https://www.deque.com/blog/automated-testing-study-identifies-57-percent-of-digital-accessibility-issues) |
| Playwright `page.accessibility.snapshot()` is deprecated; Playwright recommends Axe for accessibility testing | [Playwright docs](https://playwright.dev/python/docs/api/class-accessibility) |
| SATYA — C-DAC Mumbai Chrome extension for IS 17802 / WCAG / EN 301 549 page scans (v2.0.8, May 2026, ~434 users) | [Chrome Web Store](https://chromewebstore.google.com/detail/fcnoiiboceamkmiedeonedolgophnlgi) |

## Statistical methods (validation) — opened 6 Oct 2026

| Fact | Source |
|---|---|
| Cohen's kappa κ = (Pr(a) − Pr(e)) / (1 − Pr(e)); interpretation bands 0–.20 none, .21–.39 minimal, .40–.59 weak, .60–.79 moderate, .80–.90 strong, > .90 almost perfect (Table 3) | McHugh ML, *Biochemia Medica* 2012;22(3):276–282 — [PMC3900052](https://pmc.ncbi.nlm.nih.gov/articles/PMC3900052/) |
| Worked example used as a unit test: 100 patients, both clinicians agree on 40 present + 40 absent (80%), chance 50%, κ = 0.6 (stated in the text; cells 40/10/10/40 follow) | McGinn T et al., *CMAJ* 2004;171(11):1369–1373, doi:10.1503/cmaj.1031981 — [PMC527344](https://pmc.ncbi.nlm.nih.gov/articles/PMC527344/) |
| Wilson score interval formula; worked example p̂ = 0.13, N = 200, one-sided 95% (z = 1.645) → p ≥ 0.09577 (unit test) | NIST/SEMATECH e-Handbook of Statistical Methods §7.2.4.1 — [itl.nist.gov](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm) |
| Wilson score interval (original paper) | Wilson EB, Probable inference, the law of succession, and statistical inference. *Journal of the American Statistical Association* 1927;22(158):209–212 (verified 20 Oct 2026) |
| Holm's step-down correction for several tests (RQ2) | Holm S, A simple sequentially rejective multiple test procedure. *Scandinavian Journal of Statistics* 1979;6(2):65–70 (verified 20 Oct 2026) |
| Bootstrap that resamples whole clusters (sites) for clustered data (site-level intervals) | Field CA, Welsh AH, Bootstrapping clustered data. *Journal of the Royal Statistical Society: Series B* 2007;69(3):369–390 (verified 20 Oct 2026) |

## Evidence on the state of accessibility

| Fact | Source |
|---|---|
| RBI study: only 15% of Indian banks fully comply with WCAG (date/method not given in secondary source — cite as "reported by Deque") | [Deque](https://www.deque.com/blog/insight-into-the-current-state-of-digital-accessibility-in-the-indian-banking-sector/) |
| Paul (2022/23), *Universal Access in the Information Society*: most of 65 Indian ministry websites fail WCAG 2.1 Level A | [Springer](https://link.springer.com/doi/10.1007/s10209-021-00861-9) |
| Post-ruling non-compliance examples (May 2025) | [Scroll](https://scroll.in/article/1082099/supreme-courts-e-kyc-ruling-is-legal-precedent-on-disability-access-meaningless) |
| No 2025–26 empirical audit of Indian financial apps found in compliance guides (search 4 Oct 2026) | [Half Accessible guide](https://halfaccessible.com/india-digital-accessibility-compliance/) |

## Closest research

| Work | Relevance | Source |
|---|---|---|
| AXNav — Taeb et al., CHI 2024 (Apple): LLM agent replays accessibility tests on iOS with VoiceOver | Related work on test journeys; this tool uses deterministic web journeys | [arXiv 2310.02424](https://arxiv.org/abs/2310.02424v3) |
| ScreenAudit (arXiv 2504.02110, 2025): LLM screen-reader error detection in mobile apps, 69.2% vs 31.3% coverage | Related work on screen-reader error detection (mobile) | [arXiv](https://arxiv.org/abs/2504.02110) |
| FixAlly (arXiv 2408.03827): LLM accessibility fix suggestions for iOS, 77% plausible | Contrast with the verify-gated fixes in AccessAudit-IN | [arXiv](https://arxiv.org/abs/2408.03827v1) |
| Maetam & Ratnasari, Edumatic 10(1), 26 Apr 2026: task-based WCAG 2.1 test of one Indonesian banking app | Shows formal compliance ≠ usable | [Edumatic](https://e-journal.hamzanwadi.ac.id/index.php/edumatic/article/view/34175) |

## Open items (must be closed before claims are published)

- **R1 IS 17802 clause mapping.** The tool derives "9.<WCAG SC>" assuming IS 17802-1 follows EN 301 549 clause
  numbering. Obtain IS 17802-1:2021 (links on the CABE Foundation page / BIS) and verify. Then set
  `is17802_verified=True` per criterion in `accessaudit/wcag.py`.
- **R2 Dataset recency.** Confirm that the self-collected audit corpus counts as a recent dataset for the final report
  and any public release.
- **R3 Ethics approval** for the user study: check whether an ethics committee review is required before it starts.
- **R4 Name.** "AccessAudit" is already used by an accessibility-audit service (digitalaccessaudit.com).
  Choose a distinctive name before publishing anything.
- **R5 Gap check.** 15-minute Google Scholar / IEEE Xplore / ACM DL search: "accessibility India SEBI audit",
  "IS 17802", "Indian banking website accessibility 2025 2026". Log results here.
- **R6 Official registers** for the sampling frame (SEBI intermediaries lists, RBI lists of banks, AMFI
  member list). Record download date for each.
- ~~**R8 Statistical sources for the study analysis.**~~ Closed 20 Oct 2026: Holm (1979), Field & Welsh (2007) and Wilson (1927) verified
  and added to "Statistical methods" above; the code is tested on hand-worked examples.
- **R7 Baseline comparison.** Plain-axe part: tooling built (`scripts/baseline_axe.py` + `accessaudit compare`, tested on
  the demo site). Still open: running it on the real sample and the SATYA comparison (manual).
- ~~**R9 SEBI deadline extension.**~~ Closed 12 Nov 2026: circular HO/53/12/13(2)2026-ITD5-M2IPC/I/24856/2026 of
  30 Oct 2026 is in the verified table with its official link.
- **R10 Draft RPwD (Amendment) Rules, 2026** (S.O. 3962(E), 16 Jul 2026): a draft. Check whether it has been notified
  in final form before citing it as law; it is also relevant to R1 (IS 17802 Parts 1 and 2).
