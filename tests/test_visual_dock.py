# The globe beside the graph, in a real browser: one globe, moved there and back, with everything usable.

import pytest

from conscience import visual
from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_browser import START, ask, chrome, page  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

DOCK = """
const by = id => document.getElementById(id), view = window.CONSCIENCE_VIEW;
const box = e => { const b = e.getBoundingClientRect(); return { left: b.left, right: b.right, top: b.top, bottom: b.bottom, width: b.width, height: b.height }; };
const reach = e => { const b = box(e), top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); return Boolean(top) && (e === top || e.contains(top)); };
const onHome = () => by("home").firstElementChild === by("globe") && by("open-graph").nextElementSibling === by("places");
const frame = document.querySelector(".dock-frame");
"""


@pytest.mark.parametrize("size", [(1440, 900), (1440, 760)])
def test_globe_graph_and_panel_are_all_open_and_usable(ask, size):  # noqa: F811
    seen = ask(DOCK + """
        view.go("graph");
        by("to-dock").click();
        await wait(400);
        button("toronto").click();
        await wait(100);
        const node = places.find(n => n.label === "toronto"), at = globe.where(node.where.lat, node.where.lon);
        const who = document.querySelector(".place-people .who"), name = who.textContent, usable = reach(who);
        who.click();
        await wait(400);
        const g = box(by("globe")), top = document.elementFromPoint(g.left + at.x, g.top + at.y);
        return { usable, frame: box(frame), dock: box(by("dock")), graph: box(by("graph")), panel: box(by("panel")),
          person: by("panel").querySelector("h2").textContent === name, open: !by("dock").hidden,
          selected: document.querySelector("#graph .node.selected text").textContent === name,
          showing: globe.state().showing, light: colour("lights", at.x, at.y), covered: Boolean(top && top.closest("#places")),
          nodes: [...document.querySelectorAll("#graph .node circle")].every(reach), week: reach(by("week")),
          globes: document.querySelectorAll("#globe, #earth, #lights").length };
    """, size=size, still=True)
    assert seen["usable"] and seen["person"] and seen["selected"] and seen["open"] and seen["showing"]
    assert seen["nodes"] and seen["week"] and not seen["covered"] and seen["globes"] == 3
    assert min(seen["light"][:3]) > 180
    assert seen["frame"]["width"] / seen["frame"]["height"] == pytest.approx(9 / 16, abs=0.01)
    assert seen["dock"]["right"] <= seen["graph"]["left"] and seen["graph"]["right"] <= seen["panel"]["left"]
    assert seen["graph"]["width"] >= 320 and seen["panel"]["right"] <= size[0]
    assert seen["frame"]["top"] >= seen["dock"]["top"] and seen["frame"]["bottom"] <= seen["dock"]["bottom"]


# Opens the globe and a place, then chooses someone from its list, and notes what is in reach at each step.
TURNS = DOCK + """
const circles = () => [...document.querySelectorAll("#graph .node circle")];
const inside = (a, b) => a.left >= b.left - 1 && a.right <= b.right + 1 && a.top >= b.top - 1 && a.bottom <= b.bottom + 1;
const look = () => ({ globe: !by("dock").hidden, panel: by("panel").offsetWidth > 0, all: circles().every(reach),
  names: [...document.querySelectorAll("#graph .node text")].every(t => inside(box(t), box(by("graph")))), graph: box(by("graph")), dock: box(by("dock")), side: box(by("panel")) });
view.go("graph");
by("to-dock").click();
button("toronto").click();
await wait(400);
const node = places.find(n => n.label === "toronto"), at = globe.where(node.where.lat, node.where.lon);
const who = document.querySelector(".place-people .who"), name = who.textContent;
who.scrollIntoView({ block: "nearest" });
const opened = { ...look(), usable: reach(who), way: reach(document.querySelector(".dock-close")), frame: box(frame),
  clear: box(by("globe")).top + at.y - 9 >= box(by("places")).bottom         // the place's ring too
    || box(by("globe")).left + at.x - 9 >= box(by("places")).right };
who.focus();
who.click();
await wait(400);
const person = () => by("panel").querySelector("h2").textContent === name;
const chosen = { ...look(), person: person(), focus: by("panel").contains(document.activeElement) };
"""


@pytest.mark.parametrize("size", [(1100, 800), (1024, 650), (904, 700)])
def test_the_globe_never_covers_the_graph_when_all_three_fit(ask, size):  # noqa: F811
    seen = ask(TURNS + "return { opened, chosen };", size=size, still=True)
    opened, chosen = seen["opened"], seen["chosen"]
    assert opened["usable"] and opened["way"] and opened["clear"] and opened["all"] and opened["frame"]["width"] >= 280
    assert chosen["globe"] and chosen["panel"] and chosen["person"] and chosen["all"]
    assert chosen["dock"]["right"] <= chosen["graph"]["left"] and chosen["graph"]["right"] <= chosen["side"]["left"]
    assert chosen["graph"]["width"] >= 320 and chosen["side"]["width"] >= 280 and chosen["side"]["right"] <= size[0]


@pytest.mark.parametrize("size", [(903, 700), (800, 900), (624, 800), (623, 800), (390, 844), (390, 650), (320, 568)])
def test_on_a_narrow_window_the_globe_and_the_details_take_turns(ask, size):  # noqa: F811
    seen = ask(TURNS + """
        by("to-dock").click(); await wait(400);
        const again = look();
        document.querySelector(".dock-close").click(); await wait(400);
        return { opened, chosen, again, closed: { ...look(), person: person() } };
    """, size=size, still=True)
    opened, chosen, again, closed = (seen[step] for step in ("opened", "chosen", "again", "closed"))
    beside = size[0] >= 624           # on a phone, above
    assert opened["usable"] and opened["way"] and opened["clear"] and opened["frame"]["width"] >= 280
    assert opened["all"] and opened["names"]          # the globe is open, and everyone is still in reach
    # Choosing someone closes the globe, so the graph and the details are both in reach.
    assert (chosen["globe"], chosen["panel"], chosen["person"], chosen["all"], chosen["focus"]) == (False, True, True, True, True)
    # The globe can be opened again, and closing it brings the same details back.
    assert (again["globe"], again["panel"], again["all"], again["names"]) == (True, False, True, True)
    assert (closed["globe"], closed["panel"], closed["person"], closed["all"]) == (False, True, True, True)
    if beside:
        assert again["dock"]["right"] <= again["graph"]["left"] and again["graph"]["width"] >= 320
    else:
        assert again["dock"]["bottom"] <= again["graph"]["top"] and again["graph"]["width"] == size[0]


def test_making_the_window_narrow_keeps_the_details_and_closes_the_globe(chrome, page):  # noqa: F811
    tab = chrome.open((page / "index.html").as_uri(), size=(1440, 900), still=True)
    assert tab.run(START + TURNS + "return [chosen.globe, chosen.panel];") == [True, True]
    tab.call("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
    seen = tab.run(START + DOCK + """await wait(500);
        return [by("dock").hidden, reach(by("panel").querySelector("h2")), [...document.querySelectorAll("#graph .node circle")].every(reach)];""")
    assert tab.errors() == []
    tab.close()
    assert seen == [True, True, True]


@pytest.mark.parametrize("way", [".dock-close", "#to-dock", "#to-home"])
def test_closing_puts_the_globe_back_and_stops_drawing_it(ask, way):  # noqa: F811
    seen = ask(DOCK + """
        const one = by("globe"), started = onHome();
        view.go("graph");
        by("to-dock").click();
        await until(() => globe.state().showing);
        const { lon } = globe.state();
        await wait(300);
        const turning = globe.state().lon !== lon, away = frame.contains(one) && frame.contains(by("places"));
        document.querySelector("%s").click();
        await until(() => !document.documentElement.classList.contains("flying"));     // going home flies
        const back = onHome() && by("globe") === one, closed = by("dock").hidden, held = globe.state().lon;
        const focus = document.activeElement.id;
        await wait(300);
        const still = globe.state().lon === held, showing = globe.state().showing;
        view.go("home");
        await wait(300);
        const g = box(one);
        return { started, turning, away, back, closed, still, showing, focus, expanded: by("to-dock").getAttribute("aria-expanded"),
          home: globe.state().showing && globe.state().lon !== held && g.width === innerWidth && g.height === innerHeight };
    """ % way)
    home = way == "#to-home"
    assert seen.pop("focus") == ("home" if home else "to-dock") or way == "#to-dock"
    assert seen == {"started": True, "turning": True, "away": True, "back": True, "closed": True,
                    "still": not home, "showing": home, "expanded": "false", "home": True}


def test_a_chosen_place_stays_chosen_there_and_back(ask):  # noqa: F811
    seen = ask(DOCK + """
        button("montreal").click();
        const node = places.find(n => n.label === "montreal"), out = [];
        const look = async () => {
          await wait(200);
          const at = globe.where(node.where.lat, node.where.lon), g = by("globe");
          out.push(at.visible && Math.abs(at.x - g.clientWidth / 2) < 2 && at.y > 0 && at.y < g.clientHeight
            && Math.min(...colour("lights", at.x, at.y).slice(0, 3)) > 180 && button("montreal").getAttribute("aria-pressed") === "true");
        };
        await look();
        view.go("graph"); by("to-dock").click(); await look();
        view.go("home"); await look();
        return out;
    """, still=True)
    assert seen == [True, True, True]


def test_the_button_waits_for_the_flight(ask):  # noqa: F811
    seen = ask(DOCK + """
        const root = document.documentElement, out = [];
        root.classList.add("flying");
        view.go("graph");
        await wait(20);
        by("to-dock").click();
        out.push(by("to-dock").disabled, by("dock").hidden);
        root.classList.remove("flying");
        await wait(20);
        by("to-dock").click();
        out.push(by("to-dock").disabled, by("dock").hidden);
        return out;
    """, still=True)
    assert seen == [True, True, False, False]


def test_messages_hides_it_and_the_graph_brings_it_back(chrome, located, tmp_path):  # noqa: F811
    visual.write(located, tmp_path / "visual", messages=True)
    tab = chrome.open((tmp_path / "visual" / "index.html").as_uri() + "#node=1", size=(1440, 900))
    seen = tab.run(START + DOCK + """
        const shown = () => [globe.state().showing, getComputedStyle(by("to-dock")).display !== "none"];
        const linked = view.current() === "graph" && by("dock").hidden && Boolean(by("panel").querySelector("h2"));
        by("to-dock").click(); await wait(100);
        const out = [shown()];
        by("to-messages").click(); await wait(100); out.push(shown());
        by("to-graph").click(); await wait(100); out.push(shown());
        return { linked, out };
    """)
    assert tab.errors() == [] and tab.asked_for() == []
    tab.close()
    assert seen == {"linked": True, "out": [[True, True], [False, False], [True, True]]}
