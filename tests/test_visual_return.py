# The flight back from the graph to the globe, in a real browser: its course, its end, every way to cut
# it short, and what is kept for the next visit.

import pytest

from conscience import visual
from tests.fixtures import browser
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_browser import chrome, page  # noqa: F401  (fixtures)
from tests.test_visual_flight import FLIGHT, click, fly, press_key  # noqa: F401  (fly: a fixture)

pytestmark = pytest.mark.skipif(browser.CHROME is None, reason="Chrome is not installed")

BACK = FLIGHT + """
const by = id => document.getElementById(id), app = by("app"), box = by("globe"), back = by("to-home");
const opacity = e => Number(getComputedStyle(e).opacity);
const reach = e => { const b = e.getBoundingClientRect(), top = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2);
  return Boolean(top) && (e === top || e.contains(top)); };
const person = () => [...document.querySelectorAll("#graph g.node.person")].find(g => Number(g.style.opacity) > 0.5);
const choose = g => g.querySelector("circle").dispatchEvent(new MouseEvent("click", { bubbles: true }));
const toGraph = () => { view.go("graph"); heard.length = 0; };
// Presses the button, then notes how everything looks on every frame until it is over.
const watch = async () => {
  const log = [], began = performance.now();
  back.click();
  while (flying() && log.length < 1000) {
    await new Promise(requestAnimationFrame);
    log.push({ at: performance.now() - began, view: view.current(), way: root.dataset.flight, ...globe.state().pose,
      globe: opacity(box), graph: opacity(app), docked: by("dock").contains(box), dock: !by("dock").hidden,
      words: Math.max(...[...home.children].filter(e => e !== box).map(opacity)) });
  }
  return log;
};
"""
# What has to be true once it is over, however it ended.
ENDED = BACK + """
await until(() => !flying());
const out = { view: view.current(), heard: [...heard], pose: globe.state().pose, showing: globe.state().showing,
  way: root.dataset.flight ?? null, inert: [home.inert, app.inert], focus: document.activeElement.id,
  faded: [home, ...home.children].filter(e => !e.matches(".grain") && opacity(e) < 1).map(e => e.id || e.className),
  globes: document.querySelectorAll("#globe, #earth, #lights").length, home: home.firstElementChild === box,
  open: reach(open), dock: !by("dock").hidden };
const place = button("vancouver"), was = place.getAttribute("aria-pressed");
out.reach = reach(place);
place.click();
out.chooses = place.getAttribute("aria-pressed") !== was;
place.click();
return out;
"""
LANDED = {"view": "home", "heard": ["home"], "pose": {"spin": 1, "zoom": 1, "drop": 0, "fade": 0}, "showing": True,
          "way": None, "inert": [False, False], "focus": "home", "faded": [], "globes": 3, "home": True,
          "open": True, "dock": False, "reach": True, "chooses": True}


def press(tab, name, times=1):
    # A real click, on whatever is really there.
    x, y = tab.run(f"const b = document.getElementById('{name}').getBoundingClientRect();"
                   " return [b.left + b.width / 2, b.top + b.height / 2];")
    click(tab, x, y, times)


def check_course(seen):
    before = [s for s in seen if s["view"] == "graph"]
    after = [s for s in seen[:-1] if s["view"] == "home"]      # the last look is after it landed
    assert len(before) > 3 and len(after) > 3
    assert all(s["way"] == "back" for s in seen[:-1])
    # First the graph goes, with the globe left as it was: it may be beside the graph.
    assert [s["graph"] for s in before] == sorted((s["graph"] for s in before), reverse=True)
    assert before[-1]["graph"] < 0.2
    assert all((s["spin"], s["drop"], s["fade"], s["globe"]) == (1, 0, 0, 1) for s in before)
    # Then the globe rises, from out of sight. A flash would be a first look at full strength.
    assert after[0]["globe"] < 0.1 and after[0]["drop"] > 0.45 and after[0]["spin"] > 50
    for name in ("spin", "drop", "fade"):
        values = [s[name] for s in after]
        assert values == sorted(values, reverse=True) and values[-1] < values[0], name   # never back and forth
    assert [s["globe"] for s in after] == sorted(s["globe"] for s in after)
    words = [s["words"] for s in after]
    assert words == sorted(words) and words[0] < 0.1 and words[-1] > 0.9       # back before the end, with no jump
    zoom = [s["zoom"] for s in seen[:-1]]
    assert zoom == sorted(zoom, reverse=True) and zoom[0] > 7 and zoom[-1] < 1.5


def test_the_graph_fades_then_the_globe_rises_with_no_flash(fly):  # noqa: F811
    tab = fly()
    seen = tab.run(BACK + "toGraph(); await wait(300); return watch();")
    assert 2300 < seen[-1]["at"] < 3500
    check_course(seen)
    assert tab.run(ENDED) == LANDED


def test_it_flies_back_from_messages(fly, located, page):  # noqa: F811
    visual.write(located, page, messages=True)
    tab = fly()
    tab.run(BACK + "toGraph(); by('to-messages').click(); await wait(200);")
    assert tab.run(BACK + "return [by('explorer').hidden, by('graph-view').hidden];") == [False, True]
    check_course(tab.run(BACK + "return watch();"))
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("size", [(1440, 900), (390, 844)])      # the frame beside the graph, and above it
def test_it_flies_back_with_the_globe_frame_and_the_panel_open(fly, size):  # noqa: F811
    tab = fly(size=size)
    ready = tab.run(BACK + """toGraph(); choose(person()); await wait(50); by("to-dock").click(); await wait(400);
        return [!by("dock").hidden, !by("panel").hidden, by("dock").contains(box)];""")
    assert ready == [True, True, True]
    seen = tab.run(BACK + "return watch();")
    check_course(seen)
    for look in seen:         # in the frame until the switch, never after
        assert look["docked"] == look["dock"] == (look["view"] == "graph"), look
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("still", [False, True])
@pytest.mark.parametrize("way", ["to-home", "to-messages", "a message"])
def test_leaving_the_graph_pauses_the_timeline_on_its_week(fly, located, page, way, still):  # noqa: F811
    visual.write(located, page, messages=True)
    tab = fly(still=still)
    leave = "window.EXPLORER.show()" if way == "a message" else f"by('{way}').click()"      # as a cited message does
    seen = tab.run(BACK + """
        const week = by("week"), play = by("play"), at = () => Number(week.value);
        toGraph(); week.value = 0; play.click();
        await until(() => at() >= 3);
        const playing = play.textContent, left = at();
        """ + leave + """;
        await wait(300);
        const soon = [at() - left, play.textContent];
        await until(() => !flying()); await wait(300);
        const away = at() - left;
        view.go("graph"); await wait(300);
        const again = at() - left;
        play.click(); await until(() => at() > left);
        return { playing, soon, away, again, resumed: at() > left && at() <= left + 2, back: play.textContent };
    """)
    assert seen == {"playing": "❚❚", "soon": [0, "▶"], "away": 0, "again": 0, "resumed": True, "back": "❚❚"}


def test_the_graph_is_refitted_after_it_lands_not_on_the_way(fly):  # noqa: F811
    # Closing the frame gives the graph more room. The full layout is slow with many people, and would stop the globe.
    tab = fly(size=(1440, 900))
    narrow = tab.run(BACK + """
        toGraph(); by("to-dock").click(); await wait(900);
        const real = window.layout;
        window.calls = [];
        window.layout = (...given) => { calls.push(flying()); return real(...given); };
        return by("graph").clientWidth;
    """)
    assert tab.run(BACK + "back.click(); await until(() => !flying()); await wait(700); return calls;") == [False]
    assert tab.run(ENDED) == LANDED
    seen = tab.run(BACK + """
        view.go("graph"); await wait(300);
        const g = by("graph").getBoundingClientRect(), nodes = [...document.querySelectorAll("#graph .node circle")];
        return { wide: g.width, nodes: nodes.length, outside: nodes.filter(n => { const b = n.getBoundingClientRect();
          return b.left < g.left - 1 || b.right > g.right + 1 || b.top < g.top - 1 || b.bottom > g.bottom + 1; }).length };
    """)
    assert seen["wide"] > narrow + 300 and seen["nodes"] > 0 and seen["outside"] == 0


@pytest.mark.parametrize("docked", [False, True])
def test_with_a_place_chosen_it_ends_on_that_place(fly, docked):  # noqa: F811
    tab = fly()
    tab.run(BACK + ("toGraph(); by('to-dock').click(); button('toronto').click();" if docked
                    else "button('toronto').click(); toGraph();") + "await until(() => !globe.state().moving);")
    check_course(tab.run(BACK + "return watch();"))
    seen = tab.run(BACK + """
        const arrived = !globe.state().moving;       // before the end, not after it
        await wait(100);
        const node = places.find(n => n.label === "toronto"), at = globe.where(node.where.lat, node.where.lon);
        return { arrived, off: Math.abs(at.x - box.clientWidth / 2), visible: at.visible, light: colour("lights", at.x, at.y),
          pressed: button("toronto").getAttribute("aria-pressed") };
    """)
    assert seen["arrived"] and seen["visible"] and seen["off"] < 2 and seen["pressed"] == "true"
    assert min(seen["light"][:3]) > 180
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("how", ["click", "Escape"])
@pytest.mark.parametrize("after", [450, 1500])       # as the graph fades, and as the globe rises
@pytest.mark.parametrize("docked", [False, True])
def test_a_click_or_escape_skips_to_the_end(fly, how, after, docked):  # noqa: F811
    tab = fly()
    tab.run(BACK + "toGraph(); await wait(100);" + ("by('to-dock').click(); await wait(100);" if docked else ""))
    tab.run(BACK + f"back.click(); const began = performance.now(); while (performance.now() - began < {after})"
                   " await wait(10);")
    if how == "click":
        click(tab, 640, 20)
    else:
        press_key(tab, "Escape", 27)
    assert tab.run(BACK + "return [flying(), view.current()];") == [False, "home"]
    assert tab.run(ENDED) == LANDED


def test_a_click_that_skips_does_not_press_the_button_under_it(fly):  # noqa: F811
    tab = fly()
    tab.run(BACK + "toGraph(); back.click(); await until(() => view.current() === 'home'); await wait(300);")
    press(tab, "open-graph")
    assert tab.run(BACK + "await wait(100); return [flying(), view.current()];") == [False, "home"]
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("times", [2, 3])
def test_a_double_click_neither_restarts_nor_skips_it(fly, times):  # noqa: F811
    tab = fly()
    tab.run(BACK + "toGraph(); await wait(300);")
    press(tab, "to-home", times)
    seen = tab.run(BACK + "await until(() => globe.state().pose.zoom > 1); const at = globe.state().pose.zoom; back.click(); await wait(100);"
                          " return [flying(), root.dataset.flight, globe.state().pose.zoom <= at];")
    assert seen == [True, "back", True]
    assert tab.run(ENDED) == LANDED


def test_with_less_motion_it_switches_at_once(fly):  # noqa: F811
    tab = fly(still=True)
    seen = tab.run(BACK + "toGraph(); back.click(); return [flying(), root.dataset.flight ?? null, view.current()];")
    assert seen == [False, None, "home"]
    assert tab.run(ENDED) == LANDED


@pytest.mark.parametrize("after", [200, 1500])
def test_asking_for_less_motion_partway_ends_it(fly, after):  # noqa: F811
    tab = fly()
    tab.run(BACK + f"toGraph(); back.click(); await wait({after});")
    tab.call("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    assert tab.run(BACK + "await wait(100); return flying();") is False
    assert tab.run(ENDED) == LANDED


def test_going_home_another_way_is_at_once_and_ends_the_flight(fly):  # noqa: F811
    tab = fly()
    assert tab.run(BACK + "toGraph(); view.go('home'); return [flying(), view.current()];") == [False, "home"]
    assert tab.run(BACK + "toGraph(); back.click(); await wait(200); view.go('home'); return flying();") is False
    assert tab.run(ENDED) == LANDED


def test_going_to_the_graph_partway_ends_the_flight_there(fly):  # noqa: F811
    tab = fly()
    seen = tab.run(BACK + """toGraph(); back.click(); await until(() => view.current() === "home"); await wait(100);
        view.go("graph"); await wait(700);
        return { flying: flying(), way: root.dataset.flight ?? null, view: view.current(), heard, inert: [home.inert, app.inert],
          graph: opacity(app), pose: globe.state().pose, back: reach(back) };""")
    assert seen == {"flying": False, "way": None, "view": "graph", "heard": ["home", "graph"], "inert": [False, False],
                    "graph": 1, "pose": LANDED["pose"], "back": True}


def test_there_and_back_three_times_leaves_everything_as_it_was(fly):  # noqa: F811
    tab = fly()
    for _ in range(3):
        press(tab, "open-graph")
        out = tab.run(BACK + """const way = root.dataset.flight; await until(() => !flying()); heard.length = 0; choose(person());
            await wait(100); return { way, view: view.current(), graph: opacity(app), inert: app.inert, back: reach(back),
              week: reach(by("week")), chose: !by("panel").hidden };""")
        assert out == {"way": "out", "view": "graph", "graph": 1, "inert": False, "back": True, "week": True, "chose": True}
        press(tab, "to-home")
        assert tab.run(BACK + "return root.dataset.flight;") == "back"
        assert tab.run(ENDED) == LANDED


def test_the_graph_keeps_the_person_and_the_panel_width_for_the_next_visit(fly):  # noqa: F811
    tab = fly(size=(1440, 900))
    look = """return { who: by("panel").querySelector("h2").textContent, wide: by("panel").offsetWidth, shown: !by("panel").hidden,
        graph: document.querySelector("#graph .node.selected text").textContent };"""
    usual = tab.run(BACK + "toGraph(); choose(person()); await wait(200); by('panel-edge').focus(); return by('panel').offsetWidth;")
    for _ in range(3):
        press_key(tab, "ArrowLeft", 37)
    before = tab.run(BACK + look)
    assert before["wide"] == usual + 72 and before["shown"] and before["who"] == before["graph"]
    press(tab, "to-home")
    assert tab.run(ENDED) == LANDED
    press(tab, "open-graph")
    assert tab.run(BACK + "await until(() => !flying()); await wait(100);" + look) == before
