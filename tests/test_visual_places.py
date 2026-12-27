# The places on the page: every one listed, on the globe or not, and who named it.

import json
import re
import shutil
import subprocess

import pytest

from conscience import visual
from conscience.visual import export
from tests.test_visual import demo_db, located  # noqa: F401  (fixtures)
from tests.test_visual_page import HARNESS, NODE, WEEKS, person

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")


def place(node_id, label, status, named, messages=None, **where):
    found = {"status": status, "lat": None, "lon": None, "kind": None, "country": None, "by": None, **where}
    return {**person(node_id, label, "place", messages or sum(named.values())),
            "where": found if status else None, "unsure": status == "ambiguous",
            "named_by": [{"id": i, "count": n} for i, n in named.items()]}


def history(*places):
    ada = {**person(2, "Ada"), "shapes": {"direct": {"shape": "steady", "why": "every week"}}}
    return {"weeks": WEEKS, "origin": 1_704_067_200, "start": "2024-01-01", "window": 8,
            "nodes": [person(1, "You", "self"), ada, person(3, "Ben"), *places], "edges": []}


TORONTO = place(4, "toronto", "placed", {2: 5, 1: 1}, lat=43.7, lon=-79.4, kind="city", country="CA",
                by="lookup")
VANCOUVER = place(5, "vancouver", "ambiguous", {3: 2})

START = """
    const calls = [];
    page.window.CONSCIENCE_GLOBE = { turnTo: (lat, lon) => calls.push([lat, lon]), clear: () => calls.push("clear") };
    const places = page.ids.places;
    const button = name => places.querySelectorAll("button").find(b => b.textContent.startsWith(name));
"""


def run(tmp_path, data, check):
    # The page's own scripts, in the order a browser runs them.
    names = ("explore.js", "view.js", "app.js", "places.js")
    for name in names:
        shutil.copy(visual.PAGE / name, tmp_path / name)
    (tmp_path / "data.js").write_text(f"window.CONSCIENCE = {json.dumps(data)};")
    (tmp_path / "index.html").write_text("".join(f'<script src="{n}"></script>' for n in ("data.js", *names)))
    (tmp_path / "check.js").write_text(START + check)
    out = subprocess.run([NODE, str(HARNESS), "--page", str(tmp_path), str(tmp_path / "check.js")],
                         capture_output=True, text=True, timeout=60, env={"PATH": ""})
    assert out.returncode == 0, out.stderr
    seen = json.loads(out.stdout)
    assert seen.pop("errors") == []
    return seen


def test_every_place_is_a_button_and_an_unsure_one_says_so(tmp_path):
    seen = run(tmp_path, history(VANCOUVER, TORONTO, place(6, "eu", "too_large", {1: 1})), """
        return { buttons: places.querySelectorAll("button").map(b => b.textContent), errors: page.errors };
    """)
    assert seen["buttons"] == ["toronto", "vancouvernot sure where this is", "eunot on the globe"]


def test_choosing_a_place_turns_the_globe_and_shows_who_named_it(tmp_path):
    seen = run(tmp_path, history(TORONTO, VANCOUVER), """
        button("toronto").dispatch("click");
        const pressed = button("toronto").getAttribute("aria-pressed"), text = places.textContent;
        const people = places.querySelectorAll("button.who").map(b => b.textContent);
        button("toronto").dispatch("click");
        return { calls, pressed, text, people, away: places.querySelectorAll("button.who").length, errors: page.errors };
    """)
    assert seen["calls"] == [[43.7, -79.4], "clear"] and seen["pressed"] == "true"
    assert seen["people"] == ["Ada", "You"] and seen["away"] == 0
    for words in ("Named in 6 messages", "city, Canada", "steady one-on-one", "5 messages", "1 message"):
        assert words in seen["text"], words
    assert "Only" not in seen["text"]


def test_a_choice_changes_only_the_buttons_it_concerns(tmp_path):
    seen = run(tmp_path, history(TORONTO, VANCOUVER, place(6, "eu", "too_large", {1: 1})), """
        const names = ["toronto", "vancouver", "eu"], steps = [];
        let touched = [];
        for (const name of names) {
          const b = button(name), set = b.setAttribute.bind(b);
          b.setAttribute = (key, value) => { touched.push(name); set(key, value); };
        }
        for (const name of ["toronto", "vancouver", "vancouver"]) {
          touched = [];
          button(name).dispatch("click");
          steps.push([names.filter(n => button(n).getAttribute("aria-pressed") === "true"), touched.sort()]);
        }
        return { steps, errors: page.errors };
    """)
    assert seen["steps"] == [[["toronto"], ["toronto"]], [["vancouver"], ["toronto", "vancouver"]],
                             [[], ["vancouver"]]]


@pytest.mark.parametrize("by, words, absent", [
    ("lookup", "city, Canada", "worked out"), ("owner", "you chose this one", "worked out"),
    ("evidence", "worked out from your messages", "you chose")])
def test_a_placed_place_says_how_it_was_settled(tmp_path, by, words, absent):
    odd = place(4, "london $(x)", "placed", {2: 1}, lat=43.0, lon=-81.2, kind="city", country="CA", by=by)
    seen = run(tmp_path, history(odd), """
        button("london").dispatch("click");
        return { calls, text: places.textContent, code: places.querySelectorAll("code").map(c => c.textContent),
                 errors: page.errors };
    """)
    assert seen["calls"] == [[43.0, -81.2]] and words in seen["text"] and absent not in seen["text"]
    assert seen["code"] == (["uv run python -m conscience places --change NAME"] if by == "evidence" else [])


def test_a_full_name_is_shown_when_the_data_has_one(tmp_path):
    london = place(4, "london", "placed", {2: 1}, lat=43.0, lon=-81.2, kind="city", country="CA",
                   by="owner", described="London, Ontario, Canada")
    seen = run(tmp_path, history(london), """
        button("london").dispatch("click");
        return { text: places.textContent, errors: page.errors };
    """)
    assert "London, Ontario, Canada · you chose this one" in seen["text"]


def test_an_unsure_place_never_turns_the_globe_and_gives_the_command(tmp_path):
    seen = run(tmp_path, history(TORONTO, VANCOUVER), """
        button("vancouver").dispatch("click");
        return { calls, text: places.textContent, errors: page.errors };
    """)
    assert seen["calls"] == ["clear"]
    assert "More than one place has this name" in seen["text"] and "conscience places --ambiguous" in seen["text"]
    assert "Only Ben named it." in seen["text"]


@pytest.mark.parametrize("status, words", [
    ("set_aside", "none of the places"), ("a_building", "a building"), ("too_large", "too large"),
    ("not_in_list", "isn't in the place list"), ("no_list", "scripts/fetch_places.py"),
    (None, "places --locate"), ("something_newer", "It has no position")])
def test_a_place_off_the_globe_says_why(tmp_path, status, words):
    seen = run(tmp_path, history(place(4, "somewhere", status, {2: 1})), """
        button("somewhere").dispatch("click");
        return { calls, text: places.textContent, errors: page.errors };
    """)
    assert seen["calls"] == ["clear"] and "Not on the globe." in seen["text"] and words in seen["text"]


def test_a_person_opens_on_the_timeline(tmp_path):
    seen = run(tmp_path, history(TORONTO), """
        button("toronto").dispatch("click");
        places.querySelectorAll("button.who")[0].dispatch("click");
        return { panel: page.ids.panel.querySelectorAll("h2")[0].textContent, to: page.document.body.dataset.view,
                 focused: page.document.activeElement === page.ids.panel, errors: page.errors };
    """)
    assert seen == {"panel": "Ada", "to": "graph", "focused": True}


def test_messages_from_people_off_the_graph_are_counted(tmp_path):
    seen = run(tmp_path, history(place(4, "oslo", "not_in_list", {2: 1}, messages=4)), """
        button("oslo").dispatch("click");
        return { text: places.textContent, errors: page.errors };
    """)
    assert "3 messages are from people who aren't on the graph" in seen["text"]
    assert "Only" not in seen["text"]       # someone else named it too


def test_no_places_and_no_globe_are_both_fine(tmp_path):
    seen = run(tmp_path, history(), "return { text: places.textContent, errors: page.errors };")
    assert "No places yet" in seen["text"]
    seen = run(tmp_path, history(TORONTO), """
        delete page.window.CONSCIENCE_GLOBE;
        button("toronto").dispatch("click");
        return { text: places.textContent, errors: page.errors };
    """)
    assert "Named in 6 messages" in seen["text"]


def test_the_demo_s_real_export_fills_the_panel(tmp_path, located):  # noqa: F811
    data = export.build(located)
    seen = run(tmp_path, data, """
        const text = {};
        for (const name of ["toronto", "montreal", "vancouver"]) {
            button(name).dispatch("click");
            text[name] = places.querySelectorAll("div.place-panel")[0].textContent;
        }
        return { calls, text, errors: page.errors };
    """)
    where = {n["label"]: n["where"] for n in data["nodes"] if n["kind"] == "place"}
    assert seen["calls"] == [[w["lat"], w["lon"]] if w["status"] == "placed" else "clear"
                             for w in (where[name] for name in seen["text"])]
    assert where["toronto"]["status"] == where["montreal"]["status"] == "placed"
    assert "Canada" in seen["text"]["toronto"] and "Only Theo Park named it." in seen["text"]["vancouver"]


def test_text_from_the_data_never_becomes_markup():
    js = (visual.PAGE / "places.js").read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function", js)
