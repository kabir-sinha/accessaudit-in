"""IN-CAPTCHA-01 and IN-CAPTCHA-02 1.1 (R1): one IN-CAPTCHA-02 id whose outcome follows visibility; IN-CAPTCHA-01 does
not report what IN-CAPTCHA-02 covers. Made-up pages built in the browser, local frames only (no network)."""
import pytest

from accessaudit import india_rules
from accessaudit.axe_runner import axe_source

URL = "https://bank.test/signup"


def _frame(shown=True, selector="iframe"):
    return {"selector": selector, "html": "<iframe>", "shown": shown}


# ---------------------------------------------------------------- the outcome mapping (pure)
@pytest.mark.parametrize("shown,v11", [(True, "needs_review"), (False, "advisory"), (None, "needs_review")])
def test_the_outcome_follows_visibility_in_1_1_only(shown, v11):
    data = {"thirdPartyCaptcha": [_frame(shown)]}
    old = india_rules.evaluate(data, URL, rules="1.0")
    new = india_rules.evaluate(data, URL, rules="1.1")
    assert [(f.rule_id, f.outcome) for f in old] == [("IN-CAPTCHA-02", "needs_review")]
    assert [(f.rule_id, f.outcome) for f in new] == [("IN-CAPTCHA-02", v11)]
    if v11 == "advisory":
        assert new[0].message.startswith("Invisible CAPTCHA frame present") and new[0].wcag == ["1.1.1"]


@pytest.fixture()
def page(browser):
    ctx = browser.new_context()
    ctx.add_init_script(axe_source())
    p = ctx.new_page()
    yield p
    ctx.close()


WIDGET = "data:text/html,<p>captcha widget</p>"


def _collect(page, body):
    page.set_content(f"<!doctype html><html lang='en'><head><title>C</title></head><body>{body}"
                     "<p style='height:1200px'>Long page</p></body></html>")
    return india_rules.collect(page)


# ---------------------------------------------------------------- visibility in the browser
@pytest.mark.parametrize("body,shown", [
    (f'<iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78"></iframe>', True),
    (f'<iframe title="reCAPTCHA" src="{WIDGET}" width="0" height="0"></iframe>', False),
    (f'<iframe title="reCAPTCHA" src="{WIDGET}" width="1" height="1"></iframe>', False),
    (f'<div style="visibility:hidden"><iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78"></iframe></div>',
     False),
    (f'<div style="display:none"><iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78"></iframe></div>',
     False),
    (f'<iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78" '
     'style="position:absolute;top:-10000px"></iframe>', False),
    (f'<div style="opacity:0"><iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78"></iframe></div>', False),
    (f'<p style="height:900px">Text</p><iframe title="reCAPTCHA" src="{WIDGET}" width="304" height="78"></iframe>',
     True),      # below the first screen but on the page: a user scrolls to it
])
def test_each_visibility_case(page, body, shown):
    frames = _collect(page, body)["thirdPartyCaptcha"]
    assert [f["shown"] for f in frames] == [shown]


# ---------------------------------------------------------------- IN-CAPTCHA-01 1.1: no double report
def test_a_covered_candidate_is_skipped_in_1_1_only():
    data = {"captchas": [{"selector": "iframe.captcha", "html": "<iframe>", "alt": None, "hasAlternative": False,
                          "covered": True},
                         {"selector": "img.captcha", "html": "<img>", "alt": None, "hasAlternative": False,
                          "covered": False}],
            "thirdPartyCaptcha": [_frame(True, "iframe.captcha")]}
    old = sorted((f.rule_id, f.selector) for f in india_rules.evaluate(data, URL, rules="1.0"))
    new = sorted((f.rule_id, f.selector) for f in india_rules.evaluate(data, URL, rules="1.1"))
    assert old == [("IN-CAPTCHA-01", "iframe.captcha"), ("IN-CAPTCHA-01", "img.captcha"),
                   ("IN-CAPTCHA-02", "iframe.captcha")]
    assert new == [("IN-CAPTCHA-01", "img.captcha"), ("IN-CAPTCHA-02", "iframe.captcha")]


def test_the_frame_and_widget_containers_are_covered_but_an_own_image_captcha_is_not(page):
    data = _collect(page, f'<iframe class="captcha" title="reCAPTCHA" src="{WIDGET}" width="304" height="78" '
                          'style="background:#eee"></iframe>'
                          '<div class="g-recaptcha"><img class="captcha-logo" src="data:," alt="captcha"></div>'
                          '<form><img id="captcha" src="data:," alt="captcha" width="120" height="40"></form>')
    covered = {c["selector"]: c["covered"] for c in data["captchas"]}
    assert sorted(covered.values()) == [False, True, True] and covered["#captcha"] is False
    rules = sorted(f.rule_id for f in india_rules.evaluate(data, URL, rules="1.1"))
    assert rules == ["IN-CAPTCHA-01", "IN-CAPTCHA-02"]          # the own image CAPTCHA, and the frame once
    assert sorted(f.rule_id for f in india_rules.evaluate(data, URL, rules="1.0")).count("IN-CAPTCHA-01") == 3
