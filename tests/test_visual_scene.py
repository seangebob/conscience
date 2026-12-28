# One visit from end to end, in a real browser: the globe, the flight, the graph, the panel, the globe
# beside the graph, and back. Each part has its own tests; this is for where they meet.

import pytest

from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_browser import START, chrome, page  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

SCENE = START + """
const by = id => document.getElementById(id), view = window.CONSCIENCE_VIEW;
const flying = () => document.documentElement.classList.contains("flying");
const middle = e => { const b = e.getBoundingClientRect(); return { x: b.left + b.width / 2, y: b.top + b.height / 2 }; };
const reach = e => { const m = middle(e), top = document.elementFromPoint(m.x, m.y); return Boolean(top) && (e === top || e.contains(top)); };
const person = () => [...document.querySelectorAll("#graph g.node.person")].find(g => Number(g.style.opacity) > 0.5 && reach(g.querySelector("circle")));
"""


@pytest.fixture
def visit(chrome, page):  # noqa: F811
    tabs = []

    def start(link="", **how):
        tab = chrome.open((page / "index.html").as_uri() + link, **how)
        tabs.append(tab)

        def press(target):            # a real click, on whatever is really there
            at = tab.run(SCENE + f"const e = {target}; e.scrollIntoView({{ block: 'nearest' }}); return middle(e);")
            for kind in ("mousePressed", "mouseReleased"):
                tab.call("Input.dispatchMouseEvent", type=kind, x=at["x"], y=at["y"], button="left", clickCount=1)
        return tab, press
    yield start
    for tab in tabs:
        assert tab.errors() == [] and tab.asked_for() == []
        tab.close()


@pytest.mark.parametrize("still", [False, True])
@pytest.mark.parametrize("size", [(1440, 900), (1100, 800), (800, 900), (420, 800)])
def test_the_whole_visit(visit, size, still):
    tab, press = visit(size=size, still=still)
    press("by('open-graph')")
    began = tab.run(SCENE + "return { flying: flying(), waits: by('to-dock').disabled, view: view.current() };")
    assert began == ({"flying": False, "waits": False, "view": "graph"} if still
                     else {"flying": True, "waits": True, "view": "home"})
    assert tab.run(SCENE + "await until(() => !flying()); await wait(50); return [view.current(), by('to-dock').disabled];") == ["graph", False]

    press("person().querySelector('circle')")
    assert tab.run(SCENE + "await wait(300); return !by('panel').hidden && reach(document.querySelector('#panel .close'));")

    if size[0] > 1100:                # with room for it, the panel is dragged wider
        at = tab.run(SCENE + "return { ...middle(by('panel-edge')), wide: by('panel').offsetWidth };")
        tab.call("Input.dispatchMouseEvent", type="mousePressed", x=at["x"], y=at["y"], button="left", clickCount=1)
        tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=at["x"] - 60, y=at["y"], button="left", buttons=1)
        tab.call("Input.dispatchMouseEvent", type="mouseReleased", x=at["x"] - 60, y=at["y"], button="left", clickCount=1)
        assert tab.run("return document.getElementById('panel').offsetWidth;") == at["wide"] + 60

    press("by('to-dock')")
    press("button('toronto')")
    lit = tab.run(SCENE + """
        await until(() => !globe.state().moving);
        await wait(100);
        const node = places.find(n => n.label === "toronto"), at = globe.where(node.where.lat, node.where.lon);
        return { docked: by("dock").contains(by("globe")), showing: globe.state().showing, light: colour("lights", at.x, at.y) };
    """)
    assert lit["docked"] and lit["showing"] and min(lit["light"][:3]) > 180

    name = tab.run("return document.querySelector('.place-people .who').textContent;")
    press("document.querySelector('.place-people .who')")
    chosen = tab.run(SCENE + """
        await wait(300);
        return { panel: document.querySelector("#panel h2").textContent, open: !by("dock").hidden,
          graph: document.querySelector("#graph .node.selected text").textContent, room: by("graph").clientWidth,
          apart: (() => { const g = by("graph").getBoundingClientRect(), p = by("panel").getBoundingClientRect();
            return g.height > 100 && (g.right <= p.left + 1 || g.bottom <= p.top + 1); })() };
    """)
    assert chosen["apart"], "the graph runs under the panel"
    assert (chosen["panel"], chosen["graph"]) == (name, name)
    assert chosen["open"] == (size[0] > 903)      # narrower, the details take the globe's turn
    assert chosen["room"] >= min(320, size[0])

    press("by('to-home')")
    home = tab.run(SCENE + """
        await until(() => !flying());
        await wait(200);
        return { view: view.current(), globe: by("home").contains(by("globe")), places: by("home").contains(by("places")),
          showing: globe.state().showing, pose: globe.state().pose, kept: button("toronto").getAttribute("aria-pressed"),
          again: reach(by("open-graph")), globes: document.querySelectorAll("#globe, #earth, #lights").length };
    """)
    assert home == {"view": "home", "globe": True, "places": True, "showing": True, "kept": "true", "again": True,
                    "globes": 3, "pose": {"spin": 1, "zoom": 1, "drop": 0, "fade": 0}}

    press("by('open-graph')")         # and the way there works a second time
    assert tab.run(SCENE + "await until(() => view.current() === 'graph' && !flying()); return reach(by('week')) && by('dock').hidden;")


def test_a_link_to_someone_opens_on_them_and_the_globe_still_opens(visit):
    tab, press = visit(link="#node=5", size=(1440, 900))
    first = tab.run(SCENE + "return { view: view.current(), who: document.querySelector('#panel h2').textContent, is: DATA.nodes.find(n => n.id === 5).label };")
    assert first["view"] == "graph" and first["who"] == first["is"]
    press("by('to-dock')")
    assert tab.run(SCENE + "return by('dock').contains(by('globe')) && globe.state().showing;")
    press("by('to-messages')")
    assert tab.run(SCENE + "return [by('graph-view').hidden, globe.state().showing];") == [True, False]
    press("by('to-graph')")
    assert tab.run(SCENE + "await wait(50); return !by('dock').hidden && globe.state().showing;")


def test_the_tip_about_people_is_seen_before_anyone_is_chosen(visit):
    tab, _ = visit(size=(1440, 900), still=True)
    assert tab.run(SCENE + "view.go('graph'); return by('panel').hidden && reach(document.querySelector('.legend .tip'));")
