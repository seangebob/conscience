# The flight from the globe to the graph, in a real browser: its course, its end, and every way to cut
# it short.

import pytest

from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_browser import START, chrome, page  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

FLIGHT = START + """
const view = window.CONSCIENCE_VIEW, root = document.documentElement, open = document.getElementById("open-graph");
const flying = () => root.classList.contains("flying");
"""
# What has to be true once it is over, however it ended.
ENDED = FLIGHT + """
await until(() => !flying());
const app = document.getElementById("app"), someone = [...document.querySelectorAll("#graph g.node.person")]
  .find(g => Number(g.style.opacity) > 0.5);
const b = someone.querySelector("circle").getBoundingClientRect();
const top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
top.dispatchEvent(new MouseEvent("click", { bubbles: true }));
return { view: view.current(), pose: globe.state().pose, opacity: getComputedStyle(app).opacity, inert: home.inert,
  chose: document.querySelector("#panel h2")?.textContent === someone.querySelector("text").textContent, heard };
"""
LANDED = {"view": "graph", "pose": {"spin": 1, "zoom": 1, "drop": 0, "fade": 0}, "opacity": "1",
          "inert": False, "chose": True, "heard": ["graph"]}


@pytest.fixture
def fly(chrome, page):  # noqa: F811
    # The page, listening for changes of view. At the end it must have thrown and asked for nothing.
    tabs = []

    def start(**how):
        tab = chrome.open((page / "index.html").as_uri(), **how)
        tabs.append(tab)
        tab.run(START + "window.heard = []; addEventListener('viewchange', e => heard.push(e.detail.view));")
        return tab
    yield start
    for tab in tabs:
        assert tab.errors() == [] and tab.asked_for() == []
        tab.close()


def click(tab, x, y, times=1):
    for count in range(1, times + 1):
        for kind in ("mousePressed", "mouseReleased"):
            tab.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left", clickCount=count)


def press_open(tab, times=1):
    x, y = tab.run("""const b = document.getElementById("open-graph").getBoundingClientRect();
        return [b.left + b.width / 2, b.top + b.height / 2];""")
    click(tab, x, y, times)


def press_key(tab, key, code):
    for kind in ("rawKeyDown", "keyUp"):
        tab.call("Input.dispatchKeyEvent", type=kind, key=key, code=key, windowsVirtualKeyCode=code)


def test_the_flight_fades_the_words_sinks_the_globe_and_ends_on_the_graph(fly):
    tab = fly()
    seen = tab.run(FLIGHT + """
        const words = [...home.children].filter(e => e.id !== "globe"), log = [], began = performance.now();
        const look = () => ({ at: performance.now() - began, view: view.current(), ...globe.state().pose, lon: globe.state().lon,
          words: Math.max(...words.map(e => Number(getComputedStyle(e).opacity))),
          graph: Number(getComputedStyle(document.getElementById("app")).opacity) });
        open.click();
        while (flying() && log.length < 1000) { await new Promise(requestAnimationFrame); log.push(look()); }
        return log;
    """)
    assert 2300 < seen[-1]["at"] < 3500
    assert all(s["words"] == 0 for s in seen[:-1] if s["at"] > 600)
    before = [s for s in seen if s["view"] == "home"]
    after = [s for s in seen[:-1] if s["view"] == "graph"]
    assert before[-1]["fade"] > 0.95 and before[-1]["drop"] > 0.45      # gone before the graph comes
    for name in ("spin", "zoom", "drop", "fade"):
        values = [s[name] for s in seen[:-1]]
        assert values == sorted(values) and values[-1] > values[0], name    # never back and forth
    assert max(s["spin"] for s in seen) > 50 and seen[-2]["zoom"] > 7
    assert after[0]["graph"] < 0.5 and [s["graph"] for s in after] == sorted(s["graph"] for s in after)
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("times", [2, 3])
def test_pressing_it_again_neither_restarts_nor_skips_the_flight(fly, times):
    tab = fly()
    press_open(tab, times)
    seen = tab.run(FLIGHT + "const at = globe.state().pose.zoom; open.click(); await wait(100);"
                            " return [flying(), view.current(), globe.state().pose.zoom >= at];")
    assert seen == [True, "home", True]
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("how", ["click", "Escape"])
@pytest.mark.parametrize("after", [700, 2050])       # among the stars, and as the graph fades in
def test_a_click_or_escape_skips_to_the_end(fly, how, after):
    tab = fly()
    tab.run(FLIGHT + f"open.click(); const began = performance.now(); while (performance.now() - began < {after})"
                     " await wait(10);")
    if how == "click":
        click(tab, 400, 60)
    else:
        press_key(tab, "Escape", 27)
    assert tab.run(FLIGHT + "return flying();") is False
    assert tab.run(ENDED) == LANDED


def test_other_keys_do_not_skip_or_press_anything(fly):
    tab = fly()
    tab.run("document.getElementById('open-graph').focus();")
    press_key(tab, "Enter", 13)
    tab.run(FLIGHT + "if (!flying()) open.click(); await wait(500);")
    for key, code in (("Tab", 9), ("Enter", 13), ("a", 65)):
        press_key(tab, key, code)
    assert tab.run(FLIGHT + "return [flying(), document.querySelector('.place-panel').childNodes.length];") == [True, 0]
    assert tab.run(ENDED) == LANDED


def test_with_less_motion_it_switches_at_once(fly):
    tab = fly(still=True)
    assert tab.run(FLIGHT + "open.click(); return [flying(), view.current()];") == [False, "graph"]
    assert tab.run(ENDED) == LANDED


def test_asking_for_less_motion_partway_ends_it(fly):
    tab = fly()
    tab.run(FLIGHT + "open.click(); await wait(500);")
    tab.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    assert tab.run(FLIGHT + "await wait(100); return flying();") is False
    assert tab.run(ENDED) == LANDED


def test_going_to_the_graph_another_way_ends_it_and_changes_view_once(fly):
    tab = fly()
    assert tab.run(FLIGHT + "open.click(); await wait(500); view.go('graph'); return flying();") is False
    assert tab.run(ENDED) == LANDED


def test_choosing_a_person_goes_without_a_flight(fly):
    tab = fly()
    seen = tab.run(FLIGHT + """button("toronto").click(); document.querySelector(".place-people .who").click();
        return [flying(), view.current()];""")
    assert seen == [False, "graph"]


def test_it_flies_again_after_coming_back(fly):
    tab = fly()
    seen = tab.run(FLIGHT + """
        button("toronto").click();
        open.click(); await wait(500); view.go("graph");
        document.getElementById("to-home").click();
        await until(() => !flying());
        await wait(50);
        const words = ["home-title", "home-foot"].map(c => getComputedStyle(document.querySelector("." + c)).opacity);
        const back = { words, showing: globe.state().showing, chosen: button("toronto").getAttribute("aria-pressed") };
        heard.length = 0;
        open.click(); await wait(100);
        return { ...back, again: flying() };
    """)
    assert seen == {"words": ["1", "1"], "showing": True, "chosen": "true", "again": True}
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("size", [(1440, 900), (1280, 720), (1024, 600), (800, 900), (390, 800)])
def test_the_button_is_in_the_middle_and_covers_neither_headline_nor_place(fly, size):
    seen = fly(size=size, still=True).run(FLIGHT + """
        const box = e => { const b = e.getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
        const title = document.querySelector(".home-title"), out = { width: innerWidth, open: box(open), title: box(title), places: [] };
        for (const node of places) {
          button(node.label).click();
          const at = globe.where(node.where.lat, node.where.lon);
          out.places.push({ x: at.x, y: at.y, open: box(open), title: box(title) });
          button(node.label).click();
        }
        return out;
    """)
    left, top, right, _ = seen["open"]
    assert abs((left + right) / 2 - seen["width"] / 2) < 2 and top >= seen["title"][3]
    assert len(seen["places"]) == 3
    for at in seen["places"]:
        ring = 10                                   # pixels, the circle drawn round a chosen place
        assert at["open"][3] < at["y"] - ring or at["open"][1] > at["y"] + ring, at
        assert at["open"][1] >= at["title"][3]
