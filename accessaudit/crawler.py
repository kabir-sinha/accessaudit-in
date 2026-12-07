"""Polite crawling rules: robots.txt (RFC 9309), per-host delay, page caps, request caps and the stop switch.

robots.txt handling follows RFC 9309:
  - 2xx: obey the rules for the crawler's user agent (or '*'): the most specific matching rule wins, Allow on a tie
  - 4xx (e.g. 404, no robots file): everything allowed
  - 5xx / network error: treat as complete disallow (be safe)
Python's urllib.robotparser checks every decision; if it disagrees, the page is treated as disallowed.
"""
from __future__ import annotations

import os
import re
import signal
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urljoin, urlparse

from . import config

ROBOTS_AGENT = "AccessAudit-IN"      # the product token matched against robots.txt User-agent lines
CONTACT_REDACTED = "[contact]"

# base URL -> (the robots.txt lines, or "allow_all" / "disallow_all", what happened when robots.txt was fetched)
_ROBOTS_CACHE: dict[str, tuple[list[str] | str, str]] = {}


class RobotsDecision(NamedTuple):
    allowed: bool
    reason: str                # plain words: the HTTP status or network error, and the rule that decided
    unreachable: bool = False  # robots.txt could not be read (5xx or network error), so everything is disallowed


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class ContactError(ValueError):
    """The contact for the User-Agent is missing or unusable."""


class TargetURLError(ValueError):
    """A target is not an auditable web address."""


WEB_SCHEMES = ("http", "https")

# ---------------------------------------------------------------- request caps (crawl safety)
# A request = one the crawler makes itself: a page or journey load, a PDF HEAD or GET, a robots.txt fetch (what the
# browser loads for a page is bounded by the page count). The defaults live here, not in config.py, which is frozen
# with the rules until wave 2 is done.
DEFAULT_SITE_REQUEST_CAP = 40     # wave 1 and its re-run: at most 21 per site (5 pages, 3 journeys, 10 PDF, robots)
DEFAULT_RUN_REQUEST_CAP = 1000    # wave 1: 427 in its run; 40 sites at wave 1's per-site maximum would be 840
STOP_FILE = "STOP"                # this file in a run's folder ends the run between pages (Ctrl-C writes it)


class CapReached(Exception):
    """The next request would go past a request cap: it is not made."""

    def __init__(self, scope: str, cap: int | None):
        self.scope, self.cap = scope, cap
        super().__init__(f"the site's request cap ({cap}) was reached" if scope == "site"
                         else "the run's request cap was reached")


class RequestBudget:
    """Counts requests against a per-site cap and what is left of the run's cap (None = no cap)."""

    def __init__(self, site_cap: int | None = DEFAULT_SITE_REQUEST_CAP, run_left: int | None = None):
        self.site_cap, self.run_left, self.used = site_cap, run_left, 0

    def left(self) -> float:
        caps = [c - self.used for c in (self.site_cap, self.run_left) if c is not None]
        return min(caps) if caps else float("inf")

    def take(self) -> None:
        if self.left() < 1:
            site_left = float("inf") if self.site_cap is None else self.site_cap - self.used
            raise CapReached("site" if site_left < 1 else "run", self.site_cap)
        self.used += 1


_BUDGET: RequestBudget | None = None   # the budget of the site being audited (one site at a time per process)


def use_budget(budget: RequestBudget | None) -> RequestBudget | None:
    """From now on every request counts against `budget` (None = not counted). Returns the budget it replaces."""
    global _BUDGET
    before, _BUDGET = _BUDGET, budget
    return before


def requests_left() -> float:
    return float("inf") if _BUDGET is None else _BUDGET.left()


def _take() -> None:
    if _BUDGET is not None:
        _BUDGET.take()


def count_note(site) -> str:
    """'' for a counted site; 'upper bound' when its process ended without a count (the site cap is used instead)."""
    return "" if getattr(site, "requests_used", None) is not None else "upper bound: the process gave no count"


class RunControl:
    """The run's request cap and the stop switch of `batch` and the baseline script. A STOP file in the run's folder,
    or Ctrl-C (which writes that file), ends the run between pages; the site in progress is not saved, and `--resume`
    audits it again. used: requests already made by the run (a resumed run)."""

    def __init__(self, folder: Path, site_cap: int, run_cap: int, used: int = 0):
        self.stop_file = Path(folder) / STOP_FILE
        self.site_cap, self.run_cap, self.used = site_cap, run_cap, used
        self.stopped = ""          # why the run stopped ("" = it did not)

    def why_stop(self) -> str:
        """Why the run must stop before its next site ("" = it may go on)."""
        if self.stop_file.exists():
            return "stopped by the operator"
        if self.used >= self.run_cap:
            return f"the run's request cap ({self.run_cap}) was reached"
        return ""

    def site_kwargs(self) -> dict:
        """audit_site's keyword arguments for the next site."""
        return {"request_cap": self.site_cap, "run_requests_left": self.run_cap - self.used,
                "stop_file": self.stop_file}

    def count(self, site) -> int:
        """Adds a finished site's requests to the run; a site whose process ended without a count is taken at its
        cap (an upper bound). Returns the number added."""
        n = getattr(site, "requests_used", None)
        n = self.site_cap if n is None else n
        self.used += n
        return n

    @contextmanager
    def ctrl_c(self):
        """The first Ctrl-C writes the STOP file (the run ends after the current page); a second one stops at once."""
        def first(signum, frame):
            self.stop_file.write_text("Ctrl-C\n", encoding="utf-8")
            print(f"\nStopping after the current page ({self.stop_file} written). Press Ctrl-C again to stop at once.",
                  flush=True)
            signal.signal(signal.SIGINT, signal.default_int_handler)
        old = signal.signal(signal.SIGINT, first)
        try:
            yield self
        finally:
            signal.signal(signal.SIGINT, old)


def check_target_url(url: str) -> str:
    """Return url if it is an auditable web address, else raise TargetURLError saying why.

    Only http:// and https:// with a host are allowed: file:, ftp:, data: or javascript: targets would make the
    robots.txt step read local files or other protocols. URLs with a user name or password are refused too,
    because the URL is stored in the database and shown in reports."""
    try:
        p = urlparse(str(url).strip())
        host = p.hostname
    except ValueError:
        raise TargetURLError(f"Not a web address: {url!r}. Only http:// and https:// URLs with a host can be audited.")
    if p.scheme.lower() not in WEB_SCHEMES or not host:
        raise TargetURLError(f"Not a web address: {url!r}. Only http:// and https:// URLs with a host can be audited.")
    if p.username is not None or p.password is not None:
        raise TargetURLError("A target URL contains a user name or password. Remove it: credentials in a URL would be "
                             "stored in the results database and shown in reports.")
    return url


def check_target_urls(urls: list[str]) -> None:
    for u in urls:
        check_target_url(u)


def is_local_or_test(url: str) -> bool:
    """True for the local demo server and for made-up sites on the reserved .test domain."""
    host = (urlparse(url).hostname or "").lower()
    return host in LOCAL_HOSTS or host == "test" or host.endswith(".test")


def contact() -> str:
    """Contact from the environment ('' if unset). Rejected if it could break an HTTP header."""
    value = os.environ.get(config.CONTACT_ENV, "").strip()
    if value and (len(value) > config.CONTACT_MAX_CHARS or not value.isascii() or not value.isprintable()):
        raise ContactError(f"{config.CONTACT_ENV} must be at most {config.CONTACT_MAX_CHARS} printable ASCII characters.")
    return value


def require_contact(urls: list[str]) -> None:
    """Real sites must be able to reach the operator: refuse to audit them while no contact is configured.
    The local demo server and .test sites need none."""
    if all(is_local_or_test(u) for u in urls):
        return
    if not contact():
        raise ContactError(f"Set {config.CONTACT_ENV} (a contact e-mail address or web page shown to the audited site in "
                           "the User-Agent) before auditing a real website.")


def user_agent() -> str:
    c = contact()
    return f"{config.USER_AGENT[:-1]}; contact: {c})" if c else config.USER_AGENT


def redact_contact(text: str) -> str:
    """The contact goes into request headers only. A page that echoes the User-Agent back must not carry it into the
    database, reports or snapshots, so every copy (plain or URL-encoded, any case) becomes [contact]."""
    c = contact()
    if not c or not text:
        return text
    for form in {c, urllib.parse.quote(c, safe="")}:
        text = re.sub(re.escape(form), CONTACT_REDACTED, text, flags=re.I)
    return text


def _one_line(e: Exception) -> str:
    """An error as one short line: its type and the first line of its message (no call logs)."""
    first = (str(e).strip().splitlines() or [""])[0]
    return f"{type(e).__name__}: {first}"[:config.ERROR_MAX_CHARS] if first else type(e).__name__


def _robots_for(url: str) -> tuple[list[str] | str, str]:
    p = urlparse(url)
    if p.scheme.lower() not in WEB_SCHEMES or not p.hostname:
        # defence in depth: never open file:, ftp:, data: ... from the robots step
        return "disallow_all", "not an http(s) address: robots.txt not requested"
    base = f"{p.scheme}://{p.netloc}"
    if base in _ROBOTS_CACHE:
        return _ROBOTS_CACHE[base]
    _take()          # a request cap reached: robots.txt is not fetched (CapReached), and nothing is cached
    try:
        req = urllib.request.Request(urljoin(base, "/robots.txt"), headers={"User-Agent": user_agent()})
        with urllib.request.urlopen(req, timeout=15) as r:
            lines = r.read().decode("utf-8", "replace").splitlines()
            result: tuple[list[str] | str, str] = (lines, f"robots.txt HTTP {r.status}")
    except urllib.error.HTTPError as e:
        result = ("allow_all", f"robots.txt HTTP {e.code}: no rules apply (RFC 9309)") if 400 <= e.code < 500 else \
            ("disallow_all", f"robots.txt HTTP {e.code}: treated as disallow all (RFC 9309)")
    except Exception as e:
        result = "disallow_all", f"robots.txt could not be read ({_one_line(e)}): treated as disallow all (RFC 9309)"
    _ROBOTS_CACHE[base] = result
    return result


def _groups(lines: list[str]) -> list[tuple[list[str], list[tuple[bool, str]], float | None]]:
    """robots.txt -> [(user agents, [(is_allow, pattern)], crawl delay or None)]. Consecutive User-agent lines share
    one group; an empty Allow or Disallow value is no rule; Crawl-delay (not in RFC 9309, but widely used) is kept;
    other fields (Sitemap) are ignored."""
    groups: list[tuple[list[str], list[tuple[bool, str]], float | None]] = []
    agents: list[str] = []
    rules: list[tuple[bool, str]] | None = None
    delay: float | None = None
    for raw in lines:
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (x.strip() for x in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if rules is not None:                 # a User-agent line after rules starts a new group
                groups.append((agents, rules, delay))
                agents, rules, delay = [], None, None
            agents.append(value)
        elif key in ("allow", "disallow", "crawl-delay") and agents:
            rules = [] if rules is None else rules
            if key == "crawl-delay":
                try:
                    delay = max(0.0, float(value))
                except ValueError:
                    pass
            elif value:
                rules.append((key == "allow", value))
    if agents:
        groups.append((agents, rules or [], delay))
    return groups


def _our_groups(lines: list[str], agent: str = ROBOTS_AGENT) -> tuple[list, str]:
    """The groups that apply to the crawler: those naming the product token (case-insensitive), else '*'; and their label."""
    token = agent.lower()
    groups = _groups(lines)
    mine = [g for g in groups if any(a.split("/")[0].strip().lower() == token for a in g[0])]
    if mine:
        return mine, f"User-agent: {agent}"
    return [g for g in groups if "*" in (a.strip() for a in g[0])], "User-agent: *"


def _norm(s: str) -> str:
    """Percent-encoding made uniform, so /a%2Db and /a-b compare equal."""
    return urllib.parse.quote(urllib.parse.unquote(s), safe="/?&=;:@!,'()+~")


def _matches(pattern: str, path: str) -> bool:
    """RFC 9309 pattern: '*' is any run of characters, a final '$' anchors the end; otherwise a prefix match."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    regex = ".*".join(re.escape(_norm(piece)) for piece in body.split("*")) + ("$" if anchored else "")
    return re.match(regex, path) is not None


def rfc9309_decide(lines: list[str], url: str, agent: str = ROBOTS_AGENT) -> tuple[bool, str]:
    """The decision for `url` and the rule that made it. The group is the one(s) naming the product token
    (case-insensitive), else '*'; groups with the same agent are combined. Among matching rules the longest pattern
    wins and Allow wins a tie (RFC 9309 section 2.2.2). No group or no matching rule: allowed."""
    chosen, label = _our_groups(lines, agent)
    if not chosen:
        return True, "no group for the agent or '*'"
    parts = urlparse(url)
    path = _norm((parts.path or "/") + (f"?{parts.query}" if parts.query else ""))
    best: tuple[tuple[int, bool], bool, str] | None = None
    for allow, pattern in (r for g in chosen for r in g[1]):
        if _matches(pattern, path) and (best is None or (len(pattern), allow) > best[0]):
            best = ((len(pattern), allow), allow, pattern)
    if best is None:
        return True, f"no matching rule in group '{label}'"
    return best[1], f"rule '{'Allow' if best[1] else 'Disallow'}: {best[2]}' in group '{label}'"


def _stdlib_allows(lines: list[str], url: str) -> bool:
    """The cross-check: Python's own robots.txt parser on the same lines."""
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(lines)
    return rp.can_fetch(ROBOTS_AGENT, url)


SUBSTRING_DEFECT = "parser disagreement: urllib substring user-agent match (known defect)"


def _substring_only(agents: list[str], agent: str = ROBOTS_AGENT) -> bool:
    """True for a group that urllib.robotparser applies to the crawler only because one of its User-agent values occurs inside
    the product token (e.g. 'es' in 'AccessAudit-IN'). RFC 9309 matches the product token exactly, so such a group
    does not apply to the crawler."""
    token = agent.lower()
    names = [a.split("/")[0].strip().lower() for a in agents]
    return "*" not in names and token not in names and any(n and n in token for n in names)


def _without_substring_groups(lines: list[str]) -> list[str]:
    """The same robots.txt rebuilt without the groups urllib would apply to the crawler only by substring."""
    out: list[str] = []
    for agents, rules, _delay in _groups(lines):
        if _substring_only(agents):
            continue
        out += [f"User-agent: {a}" for a in agents]
        out += [f"{'Allow' if allow else 'Disallow'}: {path}" for allow, path in rules] + [""]
    return out


def _word(ok: bool) -> str:
    return "allowed" if ok else "disallowed"


def robots_check(url: str, ignore_robots: bool = False) -> RobotsDecision:
    """May the crawler load `url`, and why: the robots.txt HTTP status or network error and the rule that decided.
    One matcher (rfc9309_decide) gives both the decision and the reason; if urllib.robotparser disagrees, the page
    is treated as disallowed and both results are recorded. One exception: when the only cause of the disagreement is
    urllib's substring match of a User-agent value (urllib agrees once those groups are left out), the RFC 9309
    decision stands and the reason names the known defect."""
    if ignore_robots:
        return RobotsDecision(True, "robots.txt ignored (demo and tests only)")
    lines, fetched = _robots_for(url)
    if lines == "allow_all":
        return RobotsDecision(True, fetched)
    if lines == "disallow_all":
        return RobotsDecision(False, fetched, unreachable=True)
    ok, why = rfc9309_decide(lines, url)  # type: ignore[arg-type]
    by = f"by {why}" if why.startswith("rule") else f"({why})"
    py = _stdlib_allows(lines, url)  # type: ignore[arg-type]
    if py != ok and _stdlib_allows(_without_substring_groups(lines), url) == ok:  # type: ignore[arg-type]
        return RobotsDecision(ok, f"{fetched}; {_word(ok)} {by}; {SUBSTRING_DEFECT}")
    if py != ok:
        return RobotsDecision(False, f"{fetched}; parsers disagree: RFC 9309 matcher {_word(ok)} {by}, "
                                     f"urllib.robotparser {_word(py)}; treated as disallowed")
    return RobotsDecision(ok, f"{fetched}; {_word(ok)} {by}")


def allowed(url: str, ignore_robots: bool = False) -> bool:
    return robots_check(url, ignore_robots).allowed


def crawl_delay(url: str) -> float | None:
    """The Crawl-delay (seconds) of the group that applies to the crawler on this host, if robots.txt gives one."""
    lines, _ = _robots_for(url)
    if not isinstance(lines, list):
        return None
    delays = [g[2] for g in _our_groups(lines)[0] if g[2] is not None]
    return max(delays) if delays else None


def clear_cache() -> None:
    _ROBOTS_CACHE.clear()


class Throttle:
    """Ensures at least `delay` seconds between requests to the same host, or the host's robots.txt Crawl-delay
    when that is longer (read for the URL being requested; a site that never gets a request is never asked)."""

    def __init__(self, delay: float = config.MIN_DELAY_SECONDS, robots: bool = True):
        self.delay = delay
        self.robots = robots          # False: the demo and tests that ignore robots.txt
        self._last: dict[str, float] = {}

    def gap(self, url: str) -> float:
        d = crawl_delay(url) if self.robots else None
        return max(self.delay, d or 0.0)

    def pending(self, url: str) -> float:
        """Seconds a request to url would wait now."""
        last = self._last.get(urlparse(url).netloc)
        return 0.0 if last is None else max(0.0, self.gap(url) - (time.monotonic() - last))

    def wait(self, url: str) -> None:
        """Called before every request the crawler makes to a site: counts it (CapReached if a cap is reached, and the
        request is not made), then keeps the delay."""
        _take()
        host = urlparse(url).netloc
        wait = self.pending(url)
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.monotonic()


def same_site(a: str, b: str) -> bool:
    ha, hb = urlparse(a).hostname or "", urlparse(b).hostname or ""
    strip = lambda h: h[4:] if h.startswith("www.") else h  # noqa: E731
    return strip(ha) == strip(hb)
