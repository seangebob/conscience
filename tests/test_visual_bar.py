# The name in the top bar, which is the way back to the globe, in a real browser: that it flies back,
# and what it says when pointed at or reached by keyboard.

import pytest

from conscience import visual
from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_browser import chrome, page  # noqa: F401  (fixtures)
from tests.test_visual_flight import FLIGHT, click, fly  # noqa: F401  (fly: a fixture)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

SIZES = [(1440, 900), (1024, 650), (700, 900), (390, 844), (320, 568)]
BAR = FLIGHT + """
const by = id => document.getElementById(id), name = by("to-home");
const box = e => { const b = e.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height }; };
const apart = (a, b) => a.right <= b.left || b.right <= a.left || a.bottom <= b.top || b.bottom <= a.top;
const reach = e => { const b = box(e), top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); return Boolean(top) && (e === top || e.contains(top)); };
// The label drawn beside a button, and where; null when there is none.
const label = e => {
  const s = getComputedStyle(e, "::after"), b = e.getBoundingClientRect(), px = name => parseFloat(s[name]) || 0;
  if (s.content === "none" || s.content === "normal" || s.visibility === "hidden" || Number(s.opacity) === 0) return null;
  const move = s.transform === "none" ? { e: 0, f: 0 } : new DOMMatrix(s.transform);
  const left = b.left + e.clientLeft + px("left") + move.e, top = b.top + e.clientTop + px("top") + move.f;
  const across = s.boxSizing === "border-box" ? 0 : px("paddingLeft") + px("paddingRight") + px("borderLeftWidth") + px("borderRightWidth");
  const down = s.boxSizing === "border-box" ? 0 : px("paddingTop") + px("paddingBottom") + px("borderTopWidth") + px("borderBottomWidth");
  return { says: JSON.parse(s.content), left, top, right: left + px("width") + across, bottom: top + px("height") + down };
};
const fits = b => b.left >= 0 && b.top >= 0 && b.right <= innerWidth && b.bottom <= innerHeight;
"""


@pytest.fixture
def bar(fly, located, page):  # noqa: F811
    # The page on the graph, with Messages to go to.
    visual.write(located, page, messages=True)

    def start(**how):
        tab = fly(**how)
        tab.run(BAR + "view.go('graph'); heard.length = 0; await wait(300);")
        return tab
    return start


def point_at(tab, name):
    x, y = tab.run(BAR + f"const b = box(by('{name}')); return [b.left + b.width / 2, b.top + b.height / 2];")
    tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y)
    return x, y


def point_away(tab):
    tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=1, y=1)


def tab_to(tab, name):
    # Presses Tab until it gets there, as someone without a mouse would.
    tab.run("document.getElementById('app').focus();")
    for _ in range(40):
        for kind in ("rawKeyDown", "keyUp"):
            tab.call("Input.dispatchKeyEvent", type=kind, key="Tab", code="Tab", windowsVirtualKeyCode=9)
        if tab.run("return document.activeElement.id;") == name:
            return
    raise AssertionError(f"Tab never reached {name}")


@pytest.mark.parametrize("how", ["click", "Enter"])
@pytest.mark.parametrize("messages", [False, True])
def test_the_name_flies_back_to_the_globe(bar, messages, how):
    tab = bar()
    if messages:
        tab.run(BAR + "by('to-messages').click(); await wait(200);")
        assert tab.run(BAR + "return [by('graph-view').hidden, by('explorer').hidden];") == [True, False]
    assert tab.run(BAR + "return name.textContent;") == "conscience"
    if how == "click":
        click(tab, *point_at(tab, "to-home"))
    else:
        tab_to(tab, "to-home")
        tab.call("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", text="\r", windowsVirtualKeyCode=13)
        tab.call("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    assert tab.run(BAR + "return [flying(), root.dataset.flight];") == [True, "back"]
    assert tab.run(BAR + "await until(() => !flying()); return [view.current(), heard, globe.state().showing];") == ["home", ["home"], True]


@pytest.mark.parametrize("size", SIZES)
def test_the_name_says_what_it_does_when_pointed_at(bar, size):
    tab = bar(size=size, still=True)
    point_away(tab)
    assert tab.run(BAR + "return label(name);") is None
    point_at(tab, "to-home")
    seen = tab.run(BAR + "const l = label(name); return [l.says, fits(l)];")
    assert seen == ["Back to the globe", True]


def test_the_name_says_what_it_does_on_keyboard_focus(bar):
    tab = bar(still=True)
    tab_to(tab, "to-home")
    assert tab.run(BAR + "const l = label(name); return [l.says, fits(l)];") == ["Back to the globe", True]
