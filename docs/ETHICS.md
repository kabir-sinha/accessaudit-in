# Ethics, legality and data handling

The study follows responsible-scanning and research-integrity practice: copyright, data privacy and the ethical use of
datasets and tools.

## Automated auditing
- **Public pages only.** No log-in to third-party services. No account creation with fake identities.
- **Never submit forms, never type data** into third-party sites. The journey agent only presses Tab.
- **robots.txt respected** (RFC 9309: unreachable robots ⇒ treat as disallow; most specific rule wins, Allow on a tie).
  Python's own parser cross-checks every decision; if they disagree, the page is not loaded, unless the only cause is
  Python's known substring match of a User-agent value (then RFC 9309 decides and the reason says so). No override flag in the CLI.
- **Page finder** (`accessaudit find-pages`, run manually, never in CI): reads robots.txt, then loads each confirmed
  home page once (≥ 5 s between any two loads) and reads its links. It never clicks, types, logs in or opens a suggested
  page; bot-protection pages are reported and excluded. Its output is suggestions that a person confirms.
  `--retry-failed` visits again only the sites that were not read, once, with the same User-Agent, robots.txt rules
  and spacing; a site still unreachable is reported as not testable by automated tools, never worked around.
- **Politeness:** ≥ 5 s between requests to the same host by default; CLI refuses < 2 s; ≤ 25 pages per site.
  PDFs: size checked with HEAD first (no side effects; kept); > 20 MB skipped; at most 5 per site per run, the rest listed as "skipped: cap".
- **Only GET requests leave the browser.** Every other request a page tries (form posts, beacons, API calls) is
  aborted before it is sent and counted per page; no permission (location, notifications, camera, microphone) is
  granted, service workers and downloads are off, and every site gets a fresh browser context with no stored state.
- **Run limits:** 90 s per page and 15 min per site; a site is stopped at its first 403, 429 or challenge page, and its
  remaining pages are recorded as not requested. robots.txt is read again when each site is audited, and a
  Crawl-delay longer than the 5 s default is honoured.
- **Request caps and stop switch:** at most 40 requests per site and 1,000 per run (page and journey loads, PDF HEAD
  and GET, robots.txt); a request past a cap is never made, and what was not requested is recorded with the reason.
  Wave 1 needed at most 21 per site and 427 for its run. A file named `STOP` in the run's folder, or Ctrl-C, ends
  `batch` or the baseline after the current page; the site in progress is not saved and `--resume` continues the run.
- **No evasion.** Bot-protection/WAF pages are detected and *excluded*. The crawler does not rotate IPs, spoof devices
  or solve CAPTCHAs. Coverage gaps are reported honestly.
- The User-Agent names the tool and "academic accessibility research", plus a contact taken from the environment
  variable `ACCESSAUDIT_CONTACT` (a project e-mail address or web page). The contact is never stored in the code,
  the database, the reports, the snapshots or the find-pages file (released files also pass a geo/PII scan): a page that echoes the User-Agent back has it
  replaced by `[contact]`, and a run records only `contact_set: yes` (tested with a made-up contact). `accessaudit audit`, `accessaudit batch` and `scripts/baseline_axe.py` refuse to run
  against a real website while it is unset; the local demo site and `.test` sites do not need it.

## Snapshots of audited pages (internal only)
- For reproducibility, the HTML of each audited public page is kept as a gzip-compressed snapshot under the run's
  `out/` folder (git-ignored), named by run id, site id and the page's template role, never by its URL; at most 5 MB
  per page (`config.SNAPSHOT_MAX_BYTES`). Pages excluded for robots.txt or bot protection are not kept.
- Snapshots are copies of public pages whose copyright stays with the site owner. They are used only to re-check the tool's
  own findings: never exported, never shown in the dashboard or the analysis, never published or shared, and never
  committed (tests enforce each of these).
- Do not open a snapshot in a browser connected to the internet: the page's own scripts could contact third parties.
- Retention: snapshots are kept until the final report and the paper are accepted, and
  at most 12 months after wave 2; then they are deleted together with the run's data.

## Publishing results
- Public dataset is **anonymised**: sites are keyed HMAC pseudonyms; pages are their template role (home, signup,
  login, contact, document) or a keyed pseudonym; no names, hosts, URL paths, HTML snippets, selectors or messages.
  A test pins the exact columns.
- The wave **change report** (`accessaudit diff`) follows the same rule by default: site pseudonyms, page labels
  and element selectors as keyed codes, written only if the release scan passes. `--named` (real names and
  selectors) is for private use and is never shared.
- **Responsible disclosure:** before any organisation is named (paper, talk, media), email them their findings
  with evidence and allow at least 30 days to respond/fix. Keep the email log in `docs/disclosure_log.md` (private).
- Phrase results as observations at a date ("on 12 Nov 2026 the login page…"), never as legal conclusions.
  AccessAudit-IN is not a certification; only IAAP-certified audits count for SEBI compliance.

## User study (persons with disabilities)
- Check whether ethics committee approval is required (RESEARCH.md R3). Do not start before.
- Informed consent (plain language, accessible format, read aloud if needed); right to stop at any time.
- Participants use **demo pages and public pages only** — never their own bank accounts or real KYC.
- Record only task outcomes and comments; no audio/video of faces without explicit consent; no personal data in git.
- Offer a thank-you that does not pressure participation; accessibility of the venue/remote setup checked first.
