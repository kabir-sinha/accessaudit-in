"""Replacements for audit_site that tests/test_isolate.py runs inside the site's child process. They live in their
own module (not a test_ file) because a child process imports them by name."""
from accessaudit import auditor, docs_check


def promise_never_settles(browser, target, progress=None, **kwargs):
    """Finishes the first page, then waits for ever on a page script whose promise never settles, called directly
    (without accessaudit.pagejs's time limit): the kind of wait the page time limit cannot interrupt."""
    page = browser.new_page()
    page.goto(target["pages"][0])
    progress(0, "page", target["pages"][0], "ok")
    page.evaluate("() => new Promise(() => {})")


def pdf_parse_never_returns(browser, target, progress=None, **kwargs):
    """The real audit, with a PDF parser that never returns (plain Python: no browser timeout can stop it)."""
    def forever(body):
        while True:
            pass
    docs_check.analyse_pdf = forever
    return auditor.audit_site(browser, target, progress=progress, **kwargs)


def fails(browser, target, progress=None, **kwargs):
    raise ValueError("broken on purpose")


def dies_after_first_page(browser, target, progress=None, **kwargs):
    """Finishes the first page, then the process ends at once without sending a result (as when its browser
    connection breaks with EPIPE)."""
    import os
    progress(0, "page", target["pages"][0], "ok")
    os._exit(3)


def fails_on_one_site(browser, target, progress=None, **kwargs):
    """Raises on the site with id "bad"; audits every other site normally."""
    if target["id"] == "bad":
        raise ValueError("broken on purpose")
    return auditor.audit_site(browser, target, progress=progress, **kwargs)
