"""JRN-FOCUS 1.1 (R1): a focus stop passes when anything visible changes between focused and unfocused (element,
parent or grandparent); 1.0 is unchanged. Made-up pages built in the browser, no network."""
import pytest

from accessaudit.journey import _FOCUS_PROPS, focus_changed, run_journey, run_journey_versions

GOAL = {"goal": "Login", "match": ["log in"]}


def _style(**over):
    s = {p: "none" if p in ("outlineStyle", "boxShadow", "backgroundImage") else "0px" for p in _FOCUS_PROPS}
    s.update(over)
    return s


# ---------------------------------------------------------------- the pure comparison
@pytest.mark.parametrize("prop,value", [("outlineStyle", "solid"), ("boxShadow", "0 0 0 2px red"),
                                        ("borderTopColor", "rgb(0, 0, 0)"), ("backgroundColor", "rgb(255, 255, 0)"),
                                        ("color", "rgb(255, 255, 255)"), ("textDecorationLine", "underline")])
def test_each_property_counts_as_a_change_in_both_directions(prop, value):
    plain, focused = {"self": _style()}, {"self": _style(**{prop: value})}
    assert focus_changed(focused, plain) and focus_changed(plain, focused)


def test_no_change_is_no_change():
    s = {"self": _style(outlineStyle="solid"), "parent": _style(), "grandparent": _style()}
    assert not focus_changed(s, {k: dict(v) for k, v in s.items()})


def test_outline_details_without_an_outline_are_not_a_change():
    """Chromium's focus style sets outline-offset (and width, colour) even under outline: none: nothing is drawn."""
    plain = {"self": _style(outlineStyle="none", outlineOffset="0px", outlineColor="rgb(0, 0, 238)")}
    focused = {"self": _style(outlineStyle="none", outlineOffset="1px", outlineColor="rgb(0, 95, 204)")}
    assert not focus_changed(focused, plain)
    assert focus_changed({"self": _style(outlineStyle="auto", outlineOffset="1px")}, plain)


def test_a_change_on_the_parent_or_grandparent_counts_and_missing_parts_are_skipped():
    base = {"self": _style(), "parent": _style(), "grandparent": _style()}
    assert focus_changed({**base, "parent": _style(backgroundColor="red")}, base)
    assert focus_changed({**base, "grandparent": _style(outlineStyle="solid")}, base)
    assert not focus_changed({"self": _style(), "parent": None}, {"self": _style(), "parent": _style(color="red")})


# ---------------------------------------------------------------- one journey per case (browser)
LOGIN = '<a href="#login" class="go">Log in</a>'
CASES = {   # case: (style, body, 1.0 flags, 1.1 flags)
    "border only": ("#t{outline:none;border:2px solid transparent} #t:focus{border-color:#000}",
                    '<a id="t" href="#a">Offers</a>', True, False),
    "background and colour": ("#t{outline:none} #t:focus{background:#000;color:#fff}",
                              '<button id="t">Menu</button>', True, False),
    "underline appears": ("#t{outline:none;text-decoration:none} #t:focus{text-decoration:underline}",
                          '<a id="t" href="#a">Help</a>', True, False),
    "outline that never changes": ("#t,#t:focus,#t:focus-visible{outline:2px solid #000;outline-offset:0}",
                                   '<a id="t" href="#a">Rates</a>', False, True),
    "nothing at all": ("#t{outline:none}", '<a id="t" href="#a">Branches</a>', True, True),
    "focus-within on the parent": ("#t{outline:none} #w:focus-within{background:#ff0}",
                                   '<div id="w"><a id="t" href="#a">Loans</a></div>', True, False),
    "fades in over 200 ms": ("#t{outline:none;transition:background-color .2s} #t:focus{background:#000;color:#fff}",
                             '<a id="t" href="#a">Cards</a>', True, False),
}


@pytest.fixture()
def page(browser):
    ctx = browser.new_context()
    p = ctx.new_page()
    yield p
    ctx.close()


def _walk(page, style, body):
    page.set_content(f"<!doctype html><html lang='en'><head><title>Focus</title><style>{style}</style></head>"
                     f"<body><main>{body} {LOGIN}</main></body></html>")
    return run_journey_versions(page, GOAL, "about:blank", ("1.0", "1.1"))


@pytest.mark.parametrize("case", CASES)
def test_each_focus_indicator_case(page, case):
    style, body, v1_flags, v11_flags = CASES[case]
    out = _walk(page, style, body)
    for version, flagged in (("1.0", v1_flags), ("1.1", v11_flags)):
        j = out[version]
        assert j.status == "completed", j.reason
        focus = [f for f in j.findings if f.rule_id == "JRN-FOCUS"]
        assert bool(focus) == flagged, (version, [f.message for f in focus])
        if focus:
            assert focus[0].selector == "#t" and focus[0].outcome == "needs_review" and focus[0].wcag == ["2.4.7"]
            assert focus[0].message.startswith("1 focus stop(s)")
    assert [s.selector for s in out["1.0"].steps] == [s.selector for s in out["1.1"].steps]   # one walk


def test_a_stop_that_disappears_when_focus_leaves_is_not_judged(page):
    style = "#t,#gone{outline:none}"
    body = ('<a id="t" href="#a">Plain</a><a id="gone" href="#b" onblur="this.style.display=\'none\'">Menu item</a>')
    j = _walk(page, style, body)["1.1"]
    focus = [f for f in j.findings if f.rule_id == "JRN-FOCUS"]
    assert len(focus) == 1 and focus[0].message.startswith("1 focus stop(s)")      # #t; #gone not judged
    assert "1 other stop(s) could not be judged" in focus[0].message


def test_the_last_stop_is_judged_too(page):
    page.set_content("<!doctype html><html lang='en'><head><title>F</title><style>.go{outline:none}</style></head>"
                     f"<body><main>{LOGIN}</main></body></html>")
    out = run_journey_versions(page, GOAL, "about:blank", ("1.1",))["1.1"]
    assert out.status == "completed" and [f.selector for f in out.findings if f.rule_id == "JRN-FOCUS"] == ["html > body > main > a"]


def test_rules_1_0_alone_does_not_read_styles_twice(page, monkeypatch):
    from accessaudit import journey
    monkeypatch.setattr(journey._FocusTracker, "_run", lambda *a, **k: pytest.fail("1.1 read during a 1.0 walk"))
    page.set_content(f"<!doctype html><html lang='en'><head><title>F</title></head><body>{LOGIN}</body></html>")
    assert run_journey(page, GOAL, "about:blank", rules="1.0").status == "completed"
