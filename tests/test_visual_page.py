"""The page itself, run in Node against a stand-in DOM (tests/fixtures/page_harness.js).

Three things a browser would show and the export tests cannot: an empty
history opens to a page that says so, a narrow window still places every node
inside it, and a resize does not redo the whole layout for every event it fires.
"""

import json
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from conscience import visual
from conscience.visual import export
from tests.fixtures.memdb import memory_db

NODE = shutil.which("node")
HARNESS = Path(__file__).parent / "fixtures" / "page_harness.js"
pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")

WEEKS = 12


def person(node_id, label, kind="person", messages=5):
    act = [0.5] * WEEKS
    return {"id": node_id, "kind": kind, "label": label, "messages": messages,
            "direct": [1] * WEEKS if kind != "self" else [], "group": [0] * WEEKS if kind != "self" else [],
            "shapes": {}, "changes": [], "narration": {}, "activity": [1.0] * WEEKS if kind == "self" else act}


def star(n):
    """You in the middle and n - 1 people, each joined to you."""
    nodes = [person(1, "You", "self")] + [person(i, f"P{i}", messages=i) for i in range(2, n + 1)]
    edges = [{"source": 1, "target": i, "kind": "messaged", "weight": i, "activity": [0.5] * WEEKS}
             for i in range(2, n + 1)]
    return {"weeks": WEEKS, "origin": 1_704_067_200, "start": "2024-01-01", "window": 8,
            "nodes": nodes, "edges": edges}


def run(tmp_path, data, check, *, hash_=""):
    (tmp_path / "data.json").write_text(json.dumps(data))
    (tmp_path / "check.js").write_text(check)
    out = subprocess.run([NODE, str(HARNESS), str(visual.PAGE / "app.js"), str(tmp_path / "data.json"),
                          str(tmp_path / "check.js")], capture_output=True, text=True, timeout=120,
                         env={"PAGE_HASH": hash_, "PATH": ""})
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def inside(points, width, height):
    return all(math.isfinite(p["x"]) and math.isfinite(p["y"])
               and 0 <= p["x"] <= width and 0 <= p["y"] <= height for p in points)


# -- an empty history ------------------------------------------------------------

def test_an_empty_export_has_every_field_the_page_reads(tmp_path):
    empty = export.build(memory_db(tmp_path / "memory.db"))
    assert set(empty) >= {"weeks", "origin", "start", "window", "nodes", "edges"}
    assert empty["weeks"] == 0 and empty["nodes"] == [] and empty["edges"] == []


def test_an_empty_history_opens_to_a_page_that_says_so(tmp_path):
    seen = run(tmp_path, export.build(memory_db(tmp_path / "memory.db")), """
        const { ids } = page;
        return { errors: page.errors, when: ids.when.textContent, panel: ids.panel.textContent,
                 sliderOff: ids.week.disabled, playOff: ids.play.disabled,
                 ready: page.document.body.dataset.ready, spark: ids.spark.getAttribute("viewBox") };
    """)
    assert seen["errors"] == []
    assert seen["ready"] == "1"
    for bad in ("Invalid", "undefined", "NaN"):
        assert bad not in seen["when"] and bad not in seen["panel"]
    assert "no messages" in seen["panel"].lower() and "conscience ingest" in seen["panel"]
    assert seen["sliderOff"] and seen["playOff"]
    assert seen["spark"] is None                     # no zero-width viewBox


# -- a narrow window -------------------------------------------------------------

@pytest.mark.parametrize("n", [2, 3, 6])
def test_at_180px_a_small_graph_lands_inside_the_frame(tmp_path, n):
    seen = run(tmp_path, star(n), """
        const data = page.context.window.CONSCIENCE;
        page.resize(180, 600); page.advance(5000);
        return { laid: page.context.layout(data.nodes, data.edges, 180, 600),
                 drawn: page.placed(), errors: page.errors };
    """)
    assert seen["errors"] == []
    assert inside(seen["laid"], 180, 600), seen["laid"]
    assert inside(seen["drawn"], 180, 600), seen["drawn"]


def test_a_wide_window_lays_out_as_before(tmp_path):
    """The margins only give way when the window is too narrow for them."""
    seen = run(tmp_path, star(6), """
        const data = page.context.window.CONSCIENCE;
        return page.context.layout(data.nodes, data.edges, 900, 600);
    """)
    assert all(50 <= p["x"] <= 750 and 40 <= p["y"] <= 560 for p in seen)


# -- resizing --------------------------------------------------------------------

RESIZE_BURST = """
    const counter = page.countLayouts();
    const before = page.nodes();
    const during = [];
    for (let i = 0; i < 20; i++) {
        const width = 900 - 25 * i;
        page.resize(width, 600); page.advance(16);
        during.push({ width, inside: page.placed().every(p =>
            Number.isFinite(p.x) && Number.isFinite(p.y) && p.x >= 0 && p.x <= width && p.y >= 0 && p.y <= 600) });
    }
    const whileResizing = counter.calls;
    page.advance(5000);
    const after = page.nodes();
    return { whileResizing, settled: counter.calls, during,
             sameNodes: before.length === after.length && before.every((g, i) => g === after[i]),
             final: page.placed(), errors: page.errors };
"""


def test_a_burst_of_resizes_lays_out_once_when_it_stops(tmp_path):
    seen = run(tmp_path, star(150), RESIZE_BURST)
    assert seen["errors"] == []
    assert seen["whileResizing"] == 0
    assert seen["settled"] == 1
    assert all(step["inside"] for step in seen["during"])   # usable all the way through
    assert seen["sameNodes"]                                # moved, not rebuilt
    assert inside(seen["final"], 900 - 25 * 19, 600)


def test_a_resize_that_ends_where_it_began_lays_out_nothing(tmp_path):
    seen = run(tmp_path, star(20), """
        const counter = page.countLayouts();
        const before = page.placed();
        page.resize(900, 600); page.advance(5000);
        const same = counter.calls;
        page.resize(500, 400); page.advance(16); page.resize(900, 600); page.advance(5000);
        return { same, back: counter.calls, before, after: page.placed() };
    """)
    assert seen["same"] == 0
    assert seen["back"] == 0
    assert seen["after"] == seen["before"]


def test_keyboard_and_citations_survive_a_resize(tmp_path):
    data = star(4)
    data["nodes"][1]["narration"] = {"direct": [{
        "text": "They talked about the move.", "flagged": False,
        "cites": [{"n": 1, "who": "P2", "day": "2024-01-03", "text": "we're moving in March"}]}]}
    seen = run(tmp_path, data, """
        const node = page.nodes()[1];
        node.focus();
        node.dispatch("keydown", { key: "Enter" });
        const chosen = page.ids.panel.querySelectorAll("h2")[0].textContent;
        page.ids.panel.querySelectorAll("button.cite")[0].dispatch("click");
        page.resize(500, 400); page.advance(16); page.resize(480, 380); page.advance(5000);
        const stillFocused = page.document.activeElement === node && page.nodes().includes(node);
        const open = page.ids.panel.querySelectorAll("blockquote.message").length;
        page.nodes()[2].dispatch("keydown", { key: " " });
        return { chosen, stillFocused, open, then: page.ids.panel.querySelectorAll("h2")[0].textContent,
                 errors: page.errors };
    """)
    assert seen["errors"] == []
    assert seen["chosen"] == "P2"
    assert seen["stillFocused"]
    assert seen["open"] == 1
    assert seen["then"] == "P3"
