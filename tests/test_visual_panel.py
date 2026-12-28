# The right panel in a real browser: opened by a click, closed, dragged, and never squeezing the graph.

import pytest

from conscience import visual
from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

START = """
const wait = ms => new Promise(done => setTimeout(done, ms));
const frame = () => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)));
const box = id => document.getElementById(id).getBoundingClientRect();
const width = id => Math.round(box(id).width);
const edge = document.getElementById("panel-edge"), details = document.getElementById("panel");
const node = label => drawn.nodes.find(n => n.data.label === label);
const press = async key => { edge.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true })); await frame(); };
"""


@pytest.fixture(scope="module")
def chrome(tmp_path_factory):
    running = browser.Browser(tmp_path_factory.mktemp("profile"))
    yield running
    running.close()


@pytest.fixture
def tab(chrome, located, tmp_path):  # noqa: F811
    visual.write(located, tmp_path / "visual")
    opened = []

    def show(size=(1440, 900), link="#node=0"):
        # A link opens straight on the graph; no one has the id 0.
        found = chrome.open((tmp_path / "visual" / "index.html").as_uri() + link, size=size)
        found.ask = lambda check: found.run(START + check)
        found.ask("localStorage.clear();")       # what the last test left, read before this could run
        reload(found)
        opened.append(found)
        return found

    yield show
    for each in opened:
        assert each.errors() == [] and each.asked_for() == []
        each.close()


def reload(tab):
    tab.run("window.before = true;")
    tab.call("Page.reload")
    tab.run("while (window.before || document.readyState !== 'complete')"
            " await new Promise(done => setTimeout(done, 20));")


def mouse(tab, kind, x, y, **more):
    tab.call("Input.dispatchMouseEvent", type=kind, x=x, y=y, button="left",
             buttons=0 if kind == "mouseReleased" else 1, clickCount=1, **more)


def drag(tab, by, steps=12):
    at = tab.ask("const b = box('panel-edge'); return [b.left + b.width / 2, b.top + b.height / 2];")
    mouse(tab, "mousePressed", *at)
    for i in range(1, steps + 1):
        mouse(tab, "mouseMoved", at[0] + by * i / steps, at[1])
    mouse(tab, "mouseReleased", at[0] + by, at[1])
    tab.ask("await frame();")


def test_the_panel_opens_on_a_click_and_closes_back_to_that_person(tab):
    seen = tab().ask("""
        const out = { before: details.hidden, edgeBefore: edge.hidden, full: width("graph") };
        node("Sam Okafor").g.dispatchEvent(new MouseEvent("click", { bubbles: true }));
        await wait(400);
        out.open = !details.hidden && !edge.hidden; out.name = details.querySelector("h2").textContent;
        out.panel = width("panel"); out.beside = width("graph");
        const whole = box("graph-view");         // side by side, each the full height, handle and all
        out.tall = ["graph", "panel", "panel-edge"].map(id => [box(id).top - whole.top, box(id).height - whole.height].map(Math.round));
        details.scrollTop = 1e6;
        out.closeInView = details.querySelector(".close").getBoundingClientRect().top >= box("panel").top;
        details.querySelector(".close").click();
        await wait(400);
        return { ...out, after: details.hidden, edgeAfter: edge.hidden, again: width("graph"), selected: selected === null,
                 marked: document.querySelectorAll("#graph .selected").length, focus: document.activeElement === node("Sam Okafor").g };
    """)
    assert seen["before"] and seen["edgeBefore"] and seen["after"] and seen["edgeAfter"]
    assert seen["open"] and seen["name"] == "Sam Okafor" and seen["closeInView"]
    assert seen["panel"] == 400 and seen["beside"] == seen["full"] - 400 and seen["again"] == seen["full"]
    assert seen["selected"] and seen["marked"] == 0 and seen["focus"]
    assert seen["tall"] == [[0, 0]] * 3


def test_dragging_changes_the_width_within_its_limits_and_the_graph_refits(tab):
    page = tab()
    page.ask("select(node('Sam Okafor').data); await wait(300);")
    inside = """
        await wait(400);
        const g = box("graph");
        return { panel: width("panel"), graph: width("graph"), now: Number(edge.getAttribute("aria-valuenow")),
                 dragging: edge.classList.contains("dragging"),
                 inside: drawn.nodes.every(n => { const b = n.g.querySelector("circle").getBoundingClientRect();
                   return b.left >= g.left - 1 && b.right <= g.right + 1; }) };
    """
    for by, panel in ((-150, 550), (-900, 720), (1200, 280)):
        drag(page, by)
        seen = page.ask(inside)
        assert seen == {"panel": panel, "graph": 1440 - panel, "now": panel, "dragging": False, "inside": True}


def test_the_keyboard_moves_it_and_a_double_click_resets_it(tab):
    page = tab()
    seen = page.ask("""
        select(node("Sam Okafor").data); await frame();
        const out = [];
        for (const key of ["ArrowLeft", "ArrowRight", "ArrowRight", "Home", "End"]) { await press(key); out.push(width("panel")); }
        edge.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })); await frame();
        return [...out, width("panel")];
    """)
    assert seen == [424, 400, 376, 280, 720, 400]


def test_the_width_is_remembered(tab):
    page = tab()
    kept = page.ask("select(node('Sam Okafor').data); await frame(); await press('ArrowLeft'); return localStorage.length;")
    reload(page)
    assert kept == 1
    assert page.ask("select(node('Sam Okafor').data); await frame(); return width('panel');") == 424


def test_without_storage_the_panel_still_resizes(tab):
    page = tab()
    seen = page.ask("""
        Storage.prototype.setItem = () => { throw new DOMException("no", "SecurityError"); };
        select(node("Sam Okafor").data); await frame(); await press("ArrowLeft"); return width("panel");
    """)
    assert seen == 424


@pytest.mark.parametrize("size, dock", [((1440, 900), 440), ((1100, 700), 440), ((904, 700), 304)])
def test_the_graph_keeps_enough_room_and_the_chosen_width_comes_back(tab, size, dock):
    seen = tab(size).ask(f"""
        select(node("Sam Okafor").data); await frame(); await press("End");
        const chosen = width("panel"), side = document.getElementById("dock");
        side.style.width = "{dock}px"; side.hidden = false; await wait(400);
        const tight = [width("graph"), width("panel")];
        side.hidden = true; await wait(400);
        return {{ chosen, tight, back: width("panel"), across: document.documentElement.scrollWidth }};
    """)
    assert seen["tight"][0] >= 320 and seen["tight"][1] >= 280
    assert seen["back"] == seen["chosen"] and seen["across"] <= size[0]


def test_a_globe_frame_over_the_graph_takes_nothing_from_the_panel(tab):
    seen = tab((1000, 700)).ask("""
        select(node("Sam Okafor").data); await frame(); await press("End");
        const before = width("panel"), side = document.getElementById("dock");
        side.style.cssText = "position: absolute; width: 400px; height: 300px"; side.hidden = false; await wait(300);
        return [before, width("panel")];
    """)
    assert seen == [680, 680]


def test_a_narrow_window_puts_the_panel_under_the_graph(tab):
    seen = tab((700, 900)).ask("""
        select(node("Sam Okafor").data); await wait(400);
        return { panel: width("panel"), below: box("panel").top >= box("graph").bottom - 1, graph: Math.round(box("graph").height),
                 edge: getComputedStyle(edge).display };
    """)
    assert seen["panel"] == 700 and seen["below"] and seen["graph"] >= 300 and seen["edge"] == "none"


def test_a_link_to_someone_opens_their_panel(tab):
    page = tab()
    number = page.ask("return node('Sam Okafor').data.id;")
    assert tab(link=f"#node={number}").ask("return [details.hidden, details.querySelector('h2').textContent];") == [False, "Sam Okafor"]


def test_escape_closes_it_only_from_inside(tab):
    seen = tab().ask("""
        select(node("Sam Okafor").data);
        const escape = () => new KeyboardEvent("keydown", { key: "Escape", bubbles: true });
        document.body.dispatchEvent(escape()); const outside = details.hidden;
        details.querySelector(".close").dispatchEvent(escape());
        return [outside, details.hidden];
    """)
    assert seen == [False, True]
