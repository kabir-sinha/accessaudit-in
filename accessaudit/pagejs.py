"""Run a script in a page with a time limit.

Playwright's page.evaluate has no timeout of its own: a script whose promise never settles (an axe run stuck on a
page, a page that breaks a promise the tool waits for) would wait for ever. evaluate() races the script against a timer
inside the page and raises EvaluateTimeout when the timer wins, so the page is recorded as an error and the run goes
on. A page whose own script spins for ever blocks the timer too; that case is caught one level up, by stopping the
site's child process (isolate.py)."""
from . import config

TIMEOUT_MARK = "AccessAudit-IN evaluate time limit reached"

# The script is called with its argument inside a race against a timer; the timer is cleared when the script settles,
# so a finished script leaves nothing running in the page.
_RACE = """([arg, ms]) => new Promise((resolve, reject) => {
  const timer = setTimeout(() => reject(new Error('@MARK@ (' + ms + ' ms)')), ms);
  Promise.resolve().then(() => (@SCRIPT@)(arg)).then(
    value => { clearTimeout(timer); resolve(value); },
    error => { clearTimeout(timer); reject(error); });
})"""


class EvaluateTimeout(RuntimeError):
    """The script did not finish within the time limit."""


def evaluate(target, script: str, arg=None, timeout_ms: float | None = None):
    """target.evaluate(script, arg) with a time limit (config.EVALUATE_TIMEOUT_MS by default). `script` must be a
    function expression such as "(x) => ..." or "async ({a}) => ...". target is a Playwright Page or Frame."""
    ms = int(config.EVALUATE_TIMEOUT_MS if timeout_ms is None else timeout_ms)
    try:
        return target.evaluate(_RACE.replace("@MARK@", TIMEOUT_MARK).replace("@SCRIPT@", script.strip()), [arg, ms])
    except Exception as e:
        if TIMEOUT_MARK in str(e):
            raise EvaluateTimeout(f"{TIMEOUT_MARK} ({ms} ms)") from None
        raise
