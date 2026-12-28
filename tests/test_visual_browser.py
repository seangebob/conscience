# The page in a real browser: the globe is drawn, places are where they should be, nothing is fetched.

import re

import pytest

from conscience import visual
from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

SIZES = [(1440, 900), (800, 900)]
# Helpers for every check. `where` is measured from #home.
START = """
const globe = window.CONSCIENCE_GLOBE, home = document.getElementById("home");
const wait = ms => new Promise(done => setTimeout(done, ms));
const until = async test => { for (let i = 0; i < 100 && !test(); i++) await wait(50); return test(); };
const places = DATA.nodes.filter(n => n.kind === "place" && n.where && n.where.status === "placed");
const button = name => [...document.querySelectorAll("#places .place-list button")].find(b => b.textContent.startsWith(name));
const colour = (id, x, y) => {
  const canvas = document.getElementById(id), scale = canvas.width / canvas.clientWidth;
  return [...canvas.getContext("2d").getImageData(Math.round(x * scale), Math.round(y * scale), 1, 1).data];
};
await until(() => globe.state().ready);
"""


@pytest.fixture(scope="module")
def chrome(tmp_path_factory):
    running = browser.Browser(tmp_path_factory.mktemp("profile"))
    yield running
    running.close()


@pytest.fixture
def page(located, tmp_path):  # noqa: F811
    visual.write(located, tmp_path / "visual")
    return tmp_path / "visual"


@pytest.fixture
def ask(chrome, page):
    # Runs a check on the page, which must then have thrown nothing and asked for nothing.
    def run(check, **how):
        tab = chrome.open((page / "index.html").as_uri(), **how)
        answer = tab.run(START + check)
        assert tab.errors() == [] and tab.asked_for() == []
        tab.close()
        return answer
    return run


@pytest.mark.parametrize("still", [False, True])
@pytest.mark.parametrize("size", SIZES)
def test_the_globe_is_drawn_and_every_demo_place_can_be_turned_to(ask, size, still):
    seen = ask("""
        const out = { ready: globe.state().ready, places: {} };
        for (const node of places) {
          button(node.label).click();
          await until(() => !globe.state().moving);
          await wait(100);
          const at = globe.where(node.where.lat, node.where.lon), box = home.getBoundingClientRect();
          const top = document.elementFromPoint(at.x + box.left, at.y + box.top);
          out.places[node.label] = { ...at, middle: home.clientWidth / 2, height: home.clientHeight,
            light: colour("lights", at.x, at.y), listed: globe.state().lights.includes(node.label),
            under: top && top.closest(".place-panel, .home-title, .place-list") ? top.closest(".place-panel, .home-title, .place-list").className : null };
        }
        return out;
    """, size=size, still=still)
    assert seen["ready"], "the Earth's picture was never unpacked"
    assert set(seen["places"]) == {"toronto", "montreal", "vancouver"}
    for name, at in seen["places"].items():
        assert at["visible"] and at["listed"], name
        assert abs(at["x"] - at["middle"]) < 2 and 0 < at["y"] < at["height"], name
        assert min(at["light"][:3]) > 180 and at["light"][3] > 150, (name, at["light"])
        assert at["under"] is None, f"{name} is hidden by {at['under']}"


@pytest.mark.parametrize("size", SIZES)
def test_a_long_panel_hides_neither_its_place_nor_the_way_out(ask, size):
    # A place many people named, in a wide window and a narrow one.
    seen = ask("""
        const node = places[0];
        button(node.label).click();
        const people = document.querySelector(".place-people"), one = people.children[0];
        for (let i = 0; i < 30; i++) people.append(one.cloneNode(true));
        await wait(100);
        const reach = (x, y) => { const top = document.elementFromPoint(x, y); return top && !top.closest(".place-panel"); };
        const middle = e => { const b = e.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; };
        const at = globe.where(node.where.lat, node.where.lon), box = home.getBoundingClientRect();
        return { place: reach(at.x + box.left, at.y + box.top),
          list: places.every(n => reach(...middle(button(n.label)))),
          graph: reach(...middle(document.getElementById("open-graph"))) };
    """, size=size, still=True)
    assert seen == {"place": True, "list": True, "graph": True}


@pytest.mark.parametrize("size", SIZES)
def test_close_puts_the_panel_away_and_lets_the_globe_turn_again(ask, size):
    seen = ask("""
        button("toronto").click();
        await until(() => !globe.state().moving);
        const { lon } = globe.state();
        document.querySelector(".place-panel .close").click();
        const panel = document.querySelector(".place-panel");
        const out = { empty: !panel.childNodes.length, focus: document.activeElement === button("toronto"),
          pressed: button("toronto").getAttribute("aria-pressed"),
          title: getComputedStyle(document.querySelector(".home-title")).visibility };
        await until(() => !globe.state().moving && globe.state().lon !== lon);
        return { ...out, turning: globe.state().lon !== lon };
    """, size=size)
    assert seen == {"empty": True, "focus": True, "pressed": "false", "title": "visible", "turning": True}


@pytest.mark.parametrize("messages", [False, True])
@pytest.mark.parametrize("way", ["a person", "the button"])
def test_the_globe_leads_to_the_graph_even_from_messages(chrome, located, tmp_path, way, messages):  # noqa: F811
    # With Messages open, the graph is hidden: going to the timeline has to bring it back.
    visual.write(located, tmp_path / "visual", messages=messages)
    tab = chrome.open((tmp_path / "visual" / "index.html").as_uri(), still=True)
    seen = tab.run(START + """
        const graph = document.getElementById("graph-view"), explorer = document.getElementById("explorer");
        document.getElementById("to-messages").click();
        const before = graph.hidden && !explorer.hidden;
        document.getElementById("to-home").click();
        button("toronto").click();
        const who = document.querySelector(".place-people .who"), name = who.textContent;
        (%s).click();
        await wait(200);
        const box = graph.getBoundingClientRect(), panel = document.getElementById("panel");
        return { before, graph: !graph.hidden && box.height > 100, explorer: explorer.hidden,
          timeline: !document.getElementById("timeline").hidden, arrived: box.top >= 0 && box.top < 100,
          pressed: document.getElementById("to-graph").getAttribute("aria-pressed"),
          person: panel.querySelector("h2")?.textContent === name };
    """ % ("who" if way == "a person" else 'document.getElementById("open-graph")'))
    assert tab.errors() == [] and tab.asked_for() == []
    tab.close()
    assert seen == {"before": True, "graph": True, "explorer": True, "timeline": True, "arrived": True,
                    "pressed": "true", "person": way == "a person"}


def test_the_picture_and_the_places_agree(ask):
    # Deep inland and far out at sea, on every side: a flipped or shifted picture fails this.
    land = {"Sahara": (23, 12), "Australia": (-25, 132), "Brazil": (-10, -52), "Arabia": (22, 48)}
    sea = {"North Pacific": (30, -150), "South Pacific": (-30, -120), "Indian Ocean": (-25, 80),
           "South Atlantic": (-25, -15)}
    seen = ask("""
        const out = {};
        for (const [name, [lat, lon]] of Object.entries(%s)) {
          globe.turnTo(lat, lon);
          await wait(50);
          const at = globe.where(lat, lon), [r, g, b] = colour("earth", at.x, at.y);
          out[name] = r - b;
        }
        return out;
    """ % str({k: list(v) for k, v in {**land, **sea}.items()}), still=True)
    assert min(seen[n] for n in land) > max(seen[n] for n in sea) + 20, seen


def test_it_turns_west_to_east_and_stops_behind_the_graph_while_the_stars_go_on(ask):
    seen = ask("""
        const { lon } = globe.state(), before = globe.where(0, lon).x;
        await wait(1000);
        const after = globe.where(0, lon).x, moving = globe.state().running;
        const stars = () => document.getElementById("sky").toDataURL();
        window.CONSCIENCE_VIEW.go("graph");
        const held = globe.state(), sky = stars();
        await wait(500);
        const now = globe.state();
        return { before, after, moving, showing: now.showing, held: now.lon === held.lon,
          stars: now.clock > held.clock && stars() !== sky };
    """)
    assert seen["after"] > seen["before"] + 1 and seen["moving"]
    assert seen["showing"] is False and seen["held"] and seen["stars"]


def test_with_less_motion_it_holds_still_and_turns_at_once(ask):
    seen = ask("""
        const before = globe.state();
        await wait(1000);
        const after = globe.state();
        globe.turnTo(43.65, -79.38);
        const turned = globe.state().lon;
        return { same: before.lon === after.lon && before.clock === after.clock, running: after.running, turned };
    """, still=True)
    assert seen == {"same": True, "running": False, "turned": pytest.approx(-79.38)}


def test_asking_for_less_motion_partway_finishes_the_turn(chrome, page):
    tab = chrome.open((page / "index.html").as_uri())
    tab.run(START + "globe.turnTo(-25, 132); await wait(300);")
    tab.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    seen = tab.run(START + "await wait(200); const { lon, moving, running } = globe.state(); return { lon, moving, running };")
    assert seen == {"lon": pytest.approx(132), "moving": False, "running": False}


def test_a_link_to_someone_opens_on_them(chrome, page):
    shown = """return ["home", "app"].filter(id =>
        getComputedStyle(document.getElementById(id)).visibility === "visible");"""
    address = (page / "index.html").as_uri()
    assert chrome.open(address).run(shown) == ["home"]
    assert chrome.open(address + "#node=1").run(shown) == ["app"]


def test_going_between_the_views_says_so_and_never_scrolls(ask):
    seen = ask("""
        const heard = [], view = window.CONSCIENCE_VIEW;
        window.addEventListener("viewchange", e => heard.push([e.detail.from, e.detail.view]));
        document.getElementById("open-graph").click();
        const focus = document.activeElement.id, again = view.go("graph");
        document.getElementById("to-home").click();
        const page = document.documentElement;
        return { heard, focus, again, now: view.current(), back: document.activeElement.id,
          scrolls: page.scrollHeight > page.clientHeight || page.scrollWidth > page.clientWidth };
    """, still=True)
    assert seen == {"heard": [["home", "graph"], ["graph", "home"]], "focus": "app", "again": False,
                    "now": "home", "back": "home", "scrolls": False}


@pytest.mark.parametrize("size", [(1440, 900), (1100, 700), (800, 900)])
def test_the_graph_refits_when_a_side_column_opens_or_closes(ask, size):
    # Everyone, names included, stays inside the graph's own space, and nothing is drawn again. On a
    # narrow window the panel is out of sight while the dock is open (dock.css), so closing it changes nothing.
    seen = ask("""
        const graph = document.getElementById("graph"), dock = document.getElementById("dock");
        const panel = document.getElementById("panel"), first = graph.querySelector("g.node");
        window.CONSCIENCE_VIEW.go("graph");
        panel.hidden = false;
        const look = async () => {
          await wait(500);
          const box = graph.getBoundingClientRect(), out = [];
          for (const g of graph.querySelectorAll("g.node")) for (const part of g.querySelectorAll("circle, text")) {
            const b = part.getBoundingClientRect();
            if (b.left < box.left - 1 || b.right > box.right + 1 || b.top < box.top - 1 || b.bottom > box.bottom + 1)
              out.push(g.textContent);
          }
          return { space: Math.round(box.width * box.height), out };
        };
        const steps = [await look()];
        dock.style.height = "120px";
        dock.hidden = false; steps.push(await look());
        panel.hidden = true; steps.push(await look());
        dock.hidden = true; steps.push(await look());
        panel.hidden = false; steps.push(await look());
        return { steps, same: graph.querySelector("g.node") === first };
    """, size=size)
    start, docked, wide, alone, back = seen["steps"]
    assert seen["same"] and [s["out"] for s in seen["steps"]] == [[]] * 5
    assert start["space"] == back["space"] < alone["space"] and wide["space"] < alone["space"]
    if size[0] > 903:
        assert docked["space"] < start["space"] and docked["space"] < wide["space"]
    else:
        assert docked["space"] == wide["space"]


def test_the_globe_fits_a_tall_box_beside_the_graph(ask):
    # What the dock does: the one globe moves, and still puts a chosen place where it says.
    seen = ask("""
        const box = document.getElementById("globe"), dock = document.getElementById("dock");
        window.CONSCIENCE_VIEW.go("graph");
        dock.hidden = false; dock.append(box);
        box.style.height = "569px";
        button("toronto").click();
        await wait(200);
        const node = places.find(n => n.label === "toronto"), at = globe.where(node.where.lat, node.where.lon);
        return { ...at, width: box.clientWidth, height: box.clientHeight, showing: globe.state().showing,
          light: colour("lights", at.x, at.y) };
    """, still=True)
    assert seen["showing"] and seen["visible"] and seen["height"] == 569
    assert abs(seen["x"] - seen["width"] / 2) < 2 and 0 < seen["y"] < 569
    assert min(seen["light"][:3]) > 180


def test_a_pose_moves_the_globe_and_stars_and_home_puts_it_back(ask):
    seen = ask("""
        const box = document.getElementById("globe"), sky = () => document.getElementById("sky").toDataURL();
        const before = globe.where(0, 0).y, rest = sky();
        globe.pose({ zoom: 3 });
        const zoomed = sky();
        globe.pose({ zoom: 8, drop: 0.5, fade: 0.25 });
        const out = { sunk: (globe.where(0, 0).y - before) / box.clientHeight, opacity: box.style.opacity,
          moved: zoomed !== rest, looped: sky() === rest, spin: globe.state().pose.spin };
        window.CONSCIENCE_VIEW.go("graph"); window.CONSCIENCE_VIEW.go("home");
        return { ...out, pose: globe.state().pose };
    """, still=True)
    assert seen == {"sunk": pytest.approx(0.5), "opacity": "0.75", "moved": True, "looped": True, "spin": 1,
                    "pose": {"spin": 1, "zoom": 1, "drop": 0, "fade": 0}}


def test_the_sky_stays_evenly_full_all_the_way_through_a_zoom(ask):
    # Light in the middle and in the outer half of the window, each per pixel, against the sky at rest.
    seen = ask("""
        const canvas = document.getElementById("sky"), out = {};
        for (const zoom of [1, 1.1, 1.3, 1.7, 2.2, 2.8, 3.2, 4, 5, 6, 7, 7.7]) {
          globe.pose({ zoom });
          const { width, height } = canvas, { data } = canvas.getContext("2d").getImageData(0, 0, width, height);
          const light = [0, 0], area = [0, 0];
          for (let y = 0, i = 3; y < height; y++) for (let x = 0; x < width; x++, i += 4) {
            const outer = Math.max(Math.abs(x / width - 0.5), Math.abs(y / height - 0.5)) > Math.SQRT1_2 / 2 ? 1 : 0;
            light[outer] += data[i]; area[outer] += 1;
          }
          out[zoom] = light.map((sum, i) => sum / area[i]);
        }
        return out;
    """, still=True)
    rest = sum(seen.pop("1")) / 2
    for zoom, (middle, outer) in seen.items():
        assert 0.4 * rest < outer < 2.5 * rest and 0.4 < outer / middle < 2.5, (zoom, middle, outer, rest)


def test_a_faster_spin_turns_even_a_chosen_place_and_then_returns_to_it(ask):
    seen = ask("""
        button("toronto").click();
        await until(() => !globe.state().moving);
        const { lon } = globe.state();
        globe.pose({ spin: 40 });
        await wait(500);
        const away = Math.abs(globe.state().lon - lon);
        globe.pose({ spin: 1 });
        await until(() => !globe.state().moving);
        return { away, back: Math.abs(globe.state().lon - lon) };
    """)
    assert seen["away"] > 5 and seen["back"] < 0.01


def test_the_checks_notice_a_request_and_a_refusal(chrome, page):
    # What the tests above would see if the page ever asked for a web font: refused, then let through.
    html = (page / "index.html").read_text()
    font = '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=X">\n</head>'
    (page / "index.html").write_text(html.replace("</head>", font))
    refused = chrome.open((page / "index.html").as_uri())
    assert "Content Security Policy" in " ".join(refused.errors())
    (page / "index.html").write_text(re.sub(
        r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", html, flags=re.S).replace("</head>", font))
    assert chrome.open((page / "index.html").as_uri()).asked_for() == [
        "https://fonts.googleapis.com/css2?family=X"]
