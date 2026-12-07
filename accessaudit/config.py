"""Every tunable number lives here, with the reason for its value.

If you change a value, change the reason too: each value should be defensible in one
sentence.
"""

# --- Politeness / ethics -------------------------------------------------
# Public pages only, audited slowly, with the tool identified. The contact shown to audited sites is not stored
# in the code: it comes from the environment variable below and real-site runs refuse to start without it.
USER_AGENT = "Mozilla/5.0 (compatible; AccessAudit-IN/0.1; academic accessibility research)"
CONTACT_ENV = "ACCESSAUDIT_CONTACT"   # e.g. a project e-mail address or web page; never committed
CONTACT_MAX_CHARS = 200               # a header value, not a document
# Seconds to wait between two page loads on the same host. 5 s keeps load on
# any site negligible (at most 12 requests/minute for HTML pages).
MIN_DELAY_SECONDS = 5.0
# Hard cap on pages audited per site per run (keeps runs bounded and polite).
MAX_PAGES_PER_SITE = 25
# PDFs downloaded per site per run, first ones in page order; more are listed as "skipped: cap". A document page can
# link dozens of PDFs, and each download is another request to the site; five show how a site handles its documents.
AUDIT_MAX_PDFS_PER_SITE = 5
# Run safety (wave 1): a page that takes longer than this is stopped (loading waits are cut to the time left, later
# steps skipped with a note); a site that takes longer is stopped and its remaining pages recorded as not requested.
PAGE_TIME_LIMIT_S = 90         # a slow page: 45 s load + 12 s settling + axe still fits, with room for PDFs and fixes
SITE_TIME_LIMIT_S = 15 * 60    # five template pages and three journeys at 5 s spacing fit many times over
BROWSER_RESTART_SITES = 10     # a fresh browser process every N sites: memory from long runs is released
# The limits above are checked between steps, so a step that never returns (a page script that spins, a PDF parser
# that loops) would hang the run (wave 1: one site hung for hours). Each site of `batch` and of the baseline script
# therefore runs in its own child process, stopped when the site limit plus a margin has passed (isolate.py).
ISOLATE_SITES = True           # False only in tests that patch functions inside the test process
SITE_HANG_MARGIN_S = 120       # browser start, the last journey and closing fit in 2 min; only a stuck step goes past
KILL_GRACE_S = 5               # after asking the child to stop, wait this long before killing it outright
EVALUATE_TIMEOUT_MS = 120_000  # one script run in a page (axe, rule collection, a fix test): 2 min, axe takes < 1 min
DISK_MIN_FREE_GB = 10          # batch refuses to start with less free space where it writes
# Estimate only, not a measurement: the snapshot cap (5 MB) plus about 1 MB for a viewport screenshot per page.
DISK_ESTIMATE_MB_PER_PAGE = 6
ERROR_MAX_CHARS = 300          # an error or robots.txt reason kept for a page: the first line is what explains it

# --- Page loading ----------------------------------------------------------
NAV_TIMEOUT_MS = 45_000        # slow Indian gov/bank sites can take >20 s
SETTLE_TIMEOUT_MS = 6_000      # extra wait for JS-rendered content (SPA)
DOM_QUIET_MS = 1_500           # DOM unchanged this long => page considered rendered
                               # (carousels that never stop are cut off by SETTLE_TIMEOUT_MS)
AXE_TIMEOUT_MS = 60_000        # axe on very large DOMs can be slow
VIEWPORT = {"width": 1366, "height": 768}  # most common Indian desktop size class
MAX_PDF_BYTES = 20 * 1024 * 1024           # skip giant PDFs (annual reports can be 100 MB)
SNAPSHOT_MAX_BYTES = 5 * 1024 * 1024       # cap per HTML snapshot (a chosen limit, not a measured page size): keeps out/ small
PDF_TEXT_PAGES = 5                         # pages searched for text: enough to decide "has any text", fast on long PDFs

# --- axe-core rule selection --------------------------------------------------
# SEBI's July 2025 circular names WCAG 2.1 (or latest); GIGW 3.0 adopts WCAG 2.1 AA.
# So the conformance target is WCAG 2.1 Level A + AA. WCAG 2.2-only rules are
# run separately and reported as "advisory" so they never inflate violations.
AXE_CONFORMANCE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]
AXE_ADVISORY_TAGS = ["wcag22aa", "best-practice"]

# --- Severity weights -------------------------------------------------------
# axe "impact" levels. Weights follow a roughly geometric scale so one critical
# barrier (e.g. an unlabelled login button) outweighs several minor issues.
IMPACT_WEIGHTS = {"critical": 10, "serious": 5, "moderate": 2, "minor": 1}
DEFAULT_IMPACT = "moderate"
# Page score = 100 * product over failed rules of exp(-weight / SCORE_K).
# With K = 45 each failed rule multiplies the score by:
#   critical 0.80, serious 0.90, moderate 0.96, minor 0.98.
# Failed *rules* are counted, not failed elements, so 300 unlabelled icons from
# one template bug do not drown everything else (element counts are still
# reported separately). The score ignores how many rules passed, so a page
# cannot "dilute" barriers by adding more content.
SCORE_K = 45.0

# --- Keyboard journey ------------------------------------------------------
# A sighted mouse user reaches a header "Login" link in 1 click. The journey gets a
# keyboard user up to 60 Tab presses before declaring "not reachable in
# reasonable effort" (WCAG 2.4.1 bypass blocks exists for exactly this reason).
JOURNEY_MAX_TABS = 60
# A journey goal counts as reached only on an element a user activates to go somewhere, with a short name: in the
# pilot a number box named "Contact" and a news-ticker link holding "complaint" in a long sentence ended journeys.
JOURNEY_GOAL_ROLES = ("link", "button", "menuitem", "tab")
JOURNEY_GOAL_NAME_MAX_CHARS = 80   # longer accessible names are sentences or tickers, not navigation labels
JOURNEY_SVG_MAX_STOPS = 30   # stops drawn in a journey's path picture (V4); the full list of stops is always in the text
# Same element focused this many times in a row => focus is stuck (trap).
TRAP_REPEAT_LIMIT = 3
# JRN-FOCUS 1.1 reads a stop's style once its transitions end: a focus ring that fades in over 200 ms counts. Capped,
# so an endless animation cannot hold the walk (each stop waits at most this long).
FOCUS_TRANSITION_WAIT_MS = 300

# --- Indic scripts -> acceptable BCP-47 primary language subtags -------------
# Used by IN-LANG-01. If text in a script appears inside an element whose
# effective `lang` is not one of these, screen readers will use the wrong voice
# (e.g. read Hindi with an English voice) -> WCAG 3.1.1 / 3.1.2.
INDIC_SCRIPTS = {
    "Devanagari": {"range": (0x0900, 0x097F), "langs": {"hi", "mr", "ne", "sa", "kok", "mai", "doi", "brx", "bho", "sd", "ks"}},
    "Bengali":    {"range": (0x0980, 0x09FF), "langs": {"bn", "as", "mni"}},
    "Gurmukhi":   {"range": (0x0A00, 0x0A7F), "langs": {"pa"}},
    "Gujarati":   {"range": (0x0A80, 0x0AFF), "langs": {"gu"}},
    "Odia":       {"range": (0x0B00, 0x0B7F), "langs": {"or"}},
    "Tamil":      {"range": (0x0B80, 0x0BFF), "langs": {"ta"}},
    "Telugu":     {"range": (0x0C00, 0x0C7F), "langs": {"te"}},
    "Kannada":    {"range": (0x0C80, 0x0CFF), "langs": {"kn", "tcy"}},
    "Malayalam":  {"range": (0x0D00, 0x0D7F), "langs": {"ml"}},
}
# Language to suggest when fixing / marking text in each script (most common use).
SCRIPT_DEFAULT_LANG = {"Devanagari": "hi", "Bengali": "bn", "Gurmukhi": "pa", "Gujarati": "gu", "Odia": "or",
                       "Tamil": "ta", "Telugu": "te", "Kannada": "kn", "Malayalam": "ml"}
# Minimum Indic characters in a text node before it is judged (avoids flagging
# a single stray glyph or the rupee-adjacent symbols).
INDIC_MIN_CHARS = 3

# --- Rules version (R1) ----------------------------------------------------------
# The version of the AccessAudit-IN rules that a run uses, recorded in the run (runs.env_json), numbers.json and manifest.json.
# Wave 1 ran on 1.0 (every rule as first written). 1.1 changes the fAccessAudit-IN rules below; v1.0 stays selectable
# (--rules 1.0) and both can run from one crawl (--rules paired) so a difference comes from the rules alone.
RULES_VERSION = "1.1"         # the default for new runs; docs/STUDY_PROTOCOL.md change log, 2026-11-15
RULES_VERSIONS = ("1.0", "1.1")   # every version the engine can still run, oldest first
RULE_VERSIONS = {             # rules whose version is not 1.0, with the reason (docs/RULES.md, v1.1 section)
    "JRN-FOCUS": "1.1",       # any visible change between unfocused and focused (element, parent, grandparent)
    "IN-CAPTCHA-02": "1.1",   # hidden, zero-size or off-screen CAPTCHA frames are advisory, visible ones need review
    "IN-CAPTCHA-01": "1.1",   # frames already reported by IN-CAPTCHA-02 are not reported again as image CAPTCHAs
    "IN-FORM-01": "1.1",      # accessible name + visible associated label; empty placeholders and broken labels
}

# IN-CAPTCHA-02 1.1: a CAPTCHA frame smaller than this (CSS px, either side) shows nothing a user can act on, like the
# 0x0 or 1x1 frames of invisible reCAPTCHA; such frames, and hidden, transparent or off-page ones, are advisory.
CAPTCHA_FRAME_MIN_PX = 2

# --- Report -----------------------------------------------------------------
# Reports and change reports show the date only: a clock time and time zone say when and where someone worked,
# which a shared report does not need. The database keeps the full timestamp of every run.
REPORT_SHOW_TIME = False
# Distinct evidence examples shown per rule in the HTML report; the rest stay in
# results.json / the CSV export (keeps a 500-element template bug readable).
REPORT_MAX_EVIDENCE_PER_RULE = 8

# --- Study -----------------------------------------------------------------
STUDY_TARGET_GROUP_SIZE = 15  # lower end of the per-group target n in docs/STUDY_PROTOCOL.md (15–20 sites)
BOOTSTRAP_N = 5000            # resamples for bootstrap CIs: percentile limits stable to ~0.01 at this size
Z_95 = 1.959964               # two-sided 95% standard-normal quantile, used for every reported interval
ANALYSIS_SEED = 7             # fixed seed: the same database always gives the same bootstrap intervals (B6)
ANALYSIS_MIN_N_FOR_CI = 2     # below this an interval says nothing: the estimate is shown, the CI "not computed"
ANALYSIS_NOTE_INLINE_CHARS = 80   # longer notes fold behind a "Note" toggle (V2) so tables stay scannable; short ones stay visible
# Site names written all in capitals are shown in title case (display only; labels.display_name). Initialisms that
# contain a vowel cannot be told from words by a rule, so a study may list its own in this git-ignored local file,
# one per line ("#" starts a comment). Missing file = no extra initialisms; the generic rules still apply.
NAME_ABBREVIATIONS_FILE = "data/name_abbreviations.txt"   # relative to the repository root
ALPHA = 0.05                  # reporting level for the plain-language verdict only (Holm-adjusted p below it =
                              # "statistically significant"); the protocol names no level, so the page states this one
FIGURE_A4_WIDTH_MM = 174      # V6: A4 (210 mm) minus 18 mm margins each side: the text width of a report page
FIGURE_COLUMN_WIDTH_MM = 88   # V6: one column of a two-column paper (about 88 mm wide)
FIGURE_MIN_TEXT_PT = 7        # V6: smallest printed text in a figure; below this, print figures become hard to read
# Print figures name a standard, non-variable font: Chromium embeds a variable system font (system-ui on macOS) as
# Type 3, which many PDF tools and screen readers handle badly. Helvetica on macOS; Arial or Liberation Sans elsewhere.
FIGURE_PRINT_FONT = "Helvetica, Arial, 'Liberation Sans', sans-serif"

# --- Validation (accessaudit sample / agreement) -----------------------------
VALIDATION_PAGES_PER_SECTOR = 10   # 3 groups x 10 = 30 pages, the sample size planned in docs/VALIDATION.md
VALIDATION_SEED = 7                # fixed seed: the same database always gives the same sample
VALIDATION_SNIPPET_CHARS = 300     # enough HTML to judge the element, short enough for a spreadsheet cell

# --- Targets ---------------------------------------------------------------
# Template roles of the five pages audited per site (docs/STUDY_PROTOCOL.md). A page's role replaces its URL path
# in the anonymised export, so paths (which can reveal the organisation) never leave this computer.
PAGE_ROLES = ("home", "signup", "login", "contact", "document")
TARGET_GROUPS = ("regulated_finance", "government", "commercial")   # the protocol's three groups, nothing else
REGISTER_TOP_AMCS = 8          # sampling plan (STUDY_PROTOCOL.md, 2026-10-25): the 8 largest AMCs by AMFI average AUM
REGISTER_TOP_BANKS = 8         # sampling plan: the 8 largest scheduled commercial banks by total assets
REGISTER_RBI_YEAR = "2025"     # RBI Statistical Tables 2024-25: balance sheets as on 31 March 2025
REGISTER_MIIS = ("NSE", "BSE", "MCX", "NCDEX", "MSEI", "NSDL", "CDSL")   # the 7 MIIs the protocol names
REGISTER_GOV_MAX = 20          # sampling plan: all NeSDA 2021 ministry services portals up to 20, else a sample of 20
REGISTER_SAMPLE_SEED = 7       # fixed seed for that sample, as for the analysis and validation samples
REGISTER_NEAR_MISS = 0.85      # name similarity (0-1) from which a non-identical name goes to TODO, not ignored
REGISTER_HEADER_ROWS = 10      # rows searched for a register's column names (SEBI puts a title and column groups above)
# Words in a company name that suggest a public sector undertaking; such commercial entries are flagged in TODO for
# the project lead to confirm (a hint for review, never a decision: the registers carry no ownership field).
REGISTER_PSU_HINTS = ("indian railway", "corporation of india", "government", "bharat ", "hindustan ")
TARGET_ID_MAX_CHARS = 60    # ids stay readable in file names and tables; long legal names are cut, not hashed
# The protocol's three journeys, English + Hindi (Hindi phrases approved by the project lead, P5). Matching is a
# case-insensitive substring test on the accessible name (journey.py), so only specific phrases: "register" alone
# would also match "Registered office", and "पंजीकरण" alone would match "पंजीकरण संख्या" (registration number).
TARGET_JOURNEYS = (
    {"goal": "Login", "match": ["login", "log in", "sign in", "लॉग इन", "लॉगिन", "लॉग-इन", "साइन इन"]},
    {"goal": "Open account / Sign up", "match": ["open account", "open an account", "sign up", "खाता खोलें",
                                                 "खाता खोलिए", "नया खाता", "साइन अप", "पंजीकरण करें",
                                                 "रजिस्टर करें"]},
    {"goal": "Contact / Grievance", "match": ["contact", "grievance", "complaint", "संपर्क", "सम्पर्क", "शिकायत",
                                              "ग्राहक सेवा", "हेल्पलाइन"]},
)

# --- Page finder (accessaudit find-pages) -----------------------------------
# Suggests the four non-home page roles from links on a site's home page; the project lead confirms each one.
# One page is loaded per site (the home page) and none of the suggested pages is ever opened.
FINDER_MAX_SUGGESTIONS = 3         # per role: enough to choose from, few enough to check by hand
FINDER_MAX_LINKS = 2000            # links read per home page; large portals have a few hundred, this bounds the work
FINDER_TITLE_MAX_CHARS = 120       # home-page title kept to check the site is the organisation's; longer is clutter
FINDER_TEXT_MAX_CHARS = 120        # link text kept per suggestion: enough to recognise it in a spreadsheet cell
# Phrases matched case-insensitively in a link's accessible name (English + Hindi). Specific phrases only, as for the
# journeys: "register" alone would also match "Registered office". The same phrases, letters and digits only, are looked
# for in the link's path with its punctuation removed, e.g. "/login" or "/open-account".
FINDER_KEYWORDS = {
    "signup": ("open account", "open an account", "open demat", "sign up", "signup", "register now", "new account",
               "account opening", "खाता खोलें"),
    "login": ("login", "log in", "sign in", "signin", "लॉग इन", "लॉगिन"),
    "contact": ("contact", "grievance", "complaint", "customer care", "help desk", "संपर्क", "शिकायत"),
    "document": ("kyc", "charges", "tariff", "fees", "forms", "downloads", "scheme documents", "केवाईसी", "शुल्क"),
}

# --- Dashboard (accessaudit serve) ------------------------------------------
DASHBOARD_PORT = 8765        # unprivileged, rarely used port; the server only listens on 127.0.0.1
DASHBOARD_PAGE_SIZE = 50     # findings per page: long enough to scan, short enough for a screen reader list
