"""IN-FORM-01 1.1 (R1): a field is reported when no associated label is visible with text and its accessible name is
empty or only the placeholder; a placeholder of only spaces is never reported. 1.0 is unchanged. Made-up pages built
in the browser, no network."""
import pytest

from accessaudit import india_rules
from accessaudit.axe_runner import axe_source

URL = "https://bank.test/kyc"


@pytest.fixture()
def page(browser):
    ctx = browser.new_context()
    ctx.add_init_script(axe_source())       # as in an audit: axe-core is in every page before its own scripts
    p = ctx.new_page()
    yield p
    ctx.close()


def _fields(page, body, versions=("1.0", "1.1")):
    page.set_content(f"<!doctype html><html lang='en'><head><title>F</title></head><body><form>{body}</form>"
                     "</body></html>")
    data = india_rules.collect(page, versions)
    return {v: [f for f in india_rules.evaluate(data, URL, rules=v) if f.rule_id == "IN-FORM-01"] for v in versions}


CASES = {   # case: (fields, reported by 1.0, reported by 1.1)
    "whitespace-only placeholder": ('<input id="a" placeholder=" ">', True, False),
    "empty label[for]": ('<label for="a"></label><input id="a" placeholder="Email">', False, True),
    "hidden label[for]": ('<label for="a" style="display:none">Email</label><input id="a" placeholder="Email">',
                          False, True),
    "aria-labelledby to nothing": ('<input id="a" aria-labelledby="missing" placeholder="PAN">', False, True),
    "aria-labelledby to visible text": ('<span id="t">PAN number</span><input id="a" aria-labelledby="t" '
                                        'placeholder="10 letters and digits">', False, False),
    "wrapping label with text": ('<label>City <input id="a" placeholder="City"></label>', False, False),
    "aria-label only": ('<input id="a" aria-label="Mobile number" placeholder="98xxxxxxxx">', False, False),
    "placeholder only": ('<input id="a" placeholder="Name">', True, True),
    "visible label[for]": ('<label for="a">Name</label><input id="a" placeholder="As on PAN">', False, False),
}


@pytest.mark.parametrize("case", CASES)
def test_each_label_case(page, case):
    body, v1, v11 = CASES[case]
    out = _fields(page, body)
    assert (bool(out["1.0"]), bool(out["1.1"])) == (v1, v11), {v: [f.message for f in fs] for v, fs in out.items()}
    for f in out["1.1"]:
        assert f.outcome == "needs_review" and f.impact == "moderate" and f.wcag == ["3.3.2"] and f.selector == "#a"


def test_the_message_says_why_the_label_does_not_count(page):
    out = _fields(page, '<input id="a" aria-labelledby="missing" placeholder="PAN">'
                        '<label for="b"></label><input id="b" placeholder="Email">'
                        '<label for="c" hidden>Phone</label><input id="c" placeholder="Phone">', ("1.1",))["1.1"]
    why = {f.selector: f.message for f in out}
    assert "aria-labelledby points to an element that does not exist" in why["#a"]
    assert "its label is empty" in why["#b"] and "its label is hidden" in why["#c"]


def test_at_most_ten_per_page_as_before(page):
    body = "".join(f'<label for="f{i}"></label><input id="f{i}" placeholder="Field {i}">' for i in range(12))
    assert len(_fields(page, body, ("1.1",))["1.1"]) == 10


def test_a_1_0_only_collection_does_not_run_the_1_1_check(page):
    page.set_content("<!doctype html><html lang='en'><head><title>F</title></head><body>"
                     "<label for='a'></label><input id='a' placeholder='Email'></body></html>")
    page.evaluate("() => { window.axe.setup = () => { throw new Error('1.1 check ran'); }; }")
    data = india_rules.collect(page, ("1.0",))
    assert data["placeholderOnly11"] == [] and data["placeholderOnly"] == []


def test_without_axe_core_the_attribute_names_of_1_0_decide(browser):
    ctx = browser.new_context()
    p = ctx.new_page()
    p.set_content("<!doctype html><html lang='en'><head><title>F</title></head><body>"
                  "<input id='a' placeholder='Name'><input id='b' title='Name' placeholder='As on PAN'></body></html>")
    data = india_rules.collect(p, ("1.1",))
    ctx.close()
    assert [x["selector"] for x in data["placeholderOnly11"]] == ["#a"]
