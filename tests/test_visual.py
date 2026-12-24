"""M8: the page and the data behind it.

The three boxes M8 must tick, each held by a test here:
  - scrubbing across a known gap shows a relationship fading and returning:
    the demo's Sam is written to go quiet for a year, and his line's activity
    must climb, fall to zero through the gap, and climb again;
  - every citation in the panel opens the real message text: each one's text
    is the cited message's, exactly as the prompt showed it;
  - it loads with wifi off: the page names nothing outside its own folder,
    and its content policy forbids fetching anything.
"""

import json
import re
import sqlite3
import stat

import pytest

from conscience import db as memdb
from conscience import visual
from conscience.demo import history
from conscience.narrate.prompt import _clean
from conscience.visual import export
from tests.fixtures.story import story  # noqa: F401  (a fixture)


def test_activity_is_the_share_of_recent_weeks_with_a_message():
    weekly = [1, 0, 0, 0, 2, 2, 0, 0]
    assert export.activity(weekly, window=4) == [0.25, 0.25, 0.25, 0.25, 0.25, 0.5, 0.5, 0.5]
    assert export.activity([0] * 5, window=2) == [0.0] * 5
    assert export.activity([3] * 10, window=4)[-1] == 1.0


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    """The demo history through ingest, resolve, graph and shape: no model needed."""
    from _pytest.monkeypatch import MonkeyPatch

    from conscience import __main__ as cli
    folder = tmp_path_factory.mktemp("visual")
    history.build(folder)
    snap = folder / "snapshots"
    patch = MonkeyPatch()
    for name, value in {"DATA_DIR": folder, "SNAPSHOT_DIR": snap, "CHAT_DB": snap / "chat.db",
                        "CONTACTS_DIR": snap / "contacts", "MEMORY_DB": folder / "memory.db",
                        "OVERRIDES": folder / "overrides.toml"}.items():
        patch.setattr(memdb, name, value)
    try:
        for step in ("ingest", "resolve", "graph", "shape"):
            assert cli.main([step]) == 0
        yield folder
    finally:
        patch.undo()


def node(data, label):
    return next(n for n in data["nodes"] if n["label"] == label)


def edge(data, a, b, kind):
    ids = {node(data, a)["id"], node(data, b)["id"]}
    return next(e for e in data["edges"] if {e["source"], e["target"]} == ids and e["kind"] == kind)


def test_a_known_gap_fades_and_returns(demo_db):
    data = export.build(sqlite3.connect(demo_db / "memory.db"))
    line = edge(data, "You", "Sam Okafor", "messaged")["activity"]
    # Sam writes in weeks 0–28, is away weeks 29–88, and is back from week 89.
    before, gap, after = line[10:29], line[29 + export.ACTIVE_WINDOW:89], line[89 + export.ACTIVE_WINDOW:]
    assert min(before) > 0.3 and max(gap) == 0 and min(after) > 0.2
    assert node(data, "Sam Okafor")["shapes"]["direct"]["shape"] == "reawakened"


def test_a_faded_relationship_stays_faded_to_the_end(demo_db):
    data = export.build(sqlite3.connect(demo_db / "memory.db"))
    theo = edge(data, "You", "Theo Park", "messaged")["activity"]
    assert max(theo[:60]) == 1.0 and theo[-1] == 0
    assert node(data, "You")["activity"] == [1.0] * data["weeks"]     # you are always there


def test_every_node_and_edge_has_a_value_for_every_week(demo_db):
    data = export.build(sqlite3.connect(demo_db / "memory.db"))
    assert data["weeks"] == 156
    for item in data["nodes"] + data["edges"]:
        assert len(item["activity"]) == data["weeks"]
        assert all(0 <= a <= 1 for a in item["activity"])
    kinds = {e["kind"] for e in data["edges"]}
    assert kinds == {"messaged", "co_present", "mentions"}
    # `messaged` is stored once each way; the page draws it once.
    pairs = [(e["source"], e["target"]) for e in data["edges"] if e["kind"] == "messaged"]
    assert len(pairs) == len(set(pairs))
    # A one-on-one line follows the other person's one-on-one messages, whichever end is you.
    by_id = {n["id"]: n for n in data["nodes"]}
    for e in data["edges"]:
        if e["kind"] == "messaged":
            other = next(by_id[i] for i in (e["source"], e["target"]) if by_id[i]["kind"] != "self")
            assert e["activity"] == export.activity(other["direct"]), other["label"]
    assert {n["label"] for n in data["nodes"] if n["kind"] == "place"} == {
        "toronto", "montreal", "vancouver"}


def test_without_narrations_the_page_still_builds(demo_db):
    data = export.build(sqlite3.connect(demo_db / "memory.db"))
    assert all(n["narration"] == {} for n in data["nodes"])
    assert export.counts(data)["sentences"] == 0


def test_every_citation_opens_the_message_it_cites(narrated_story):
    from conscience.narrate.generate import narrate
    from tests.test_narrate import FakeLLM

    conn = narrated_story
    # Real messages have capitals and punctuation; the panel must show them as written.
    conn.execute("UPDATE messages SET text = upper(substr(text, 1, 1)) || substr(text, 2) || ' — OK!'"
                 " WHERE text IS NOT NULL")
    narrate(conn, FakeLLM())        # a citation shows what the narrator was shown
    data = export.build(conn)
    by_person = {n["id"]: n for n in data["nodes"]}
    nodes = {pid: by_person[nid] for nid, pid in conn.execute(
        "SELECT id, person_id FROM nodes WHERE person_id IS NOT NULL")}
    checked = 0
    for person_id, kind, position, raw in conn.execute(
            "SELECT person_id, chat_kind, position, cited_message_ids FROM claims"):
        cites = nodes[person_id]["narration"][kind][position]["cites"]
        texts = [_clean(t or "") for (t,) in (conn.execute("SELECT text FROM messages WHERE id = ?", (m,))
                                              .fetchone() for m in json.loads(raw))]
        assert [c["text"] for c in cites] == texts
        assert all(c["day"] and c["who"] and c["n"] > 0 for c in cites)
        checked += len(cites)
    assert checked > 0


@pytest.fixture
def narrated_story(story):
    """The story fixture, picked and narrated by a scripted model."""
    from conscience.narrate.generate import narrate
    from conscience.retrieve.select import build_selections
    from tests.fixtures.fake_embedder import FakeEmbedder
    from tests.test_narrate import FakeLLM

    from conscience.graph.build import build_graph
    build_selections(story, model_id=FakeEmbedder.model_id)
    narrate(story, FakeLLM())
    build_graph(story)
    return story


# -- the page ----------------------------------------------------------------

PAGE_FILES = [visual.PAGE / name for name in visual.FILES]


def test_the_page_names_nothing_outside_its_folder():
    for path in PAGE_FILES:
        text = path.read_text()
        urls = re.findall(r"[a-z]+://[^\s\"')]+", text)
        assert urls in ([], ["http://www.w3.org/2000/svg"]), (path.name, urls)  # a namespace, never fetched
        for ref in re.findall(r'(?:src|href)="([^"]+)"', text):
            assert "/" not in ref and ":" not in ref, (path.name, ref)
    html = (visual.PAGE / "index.html").read_text()
    assert re.findall(r'(?:src|href)="([^"]+)"', html) == ["style.css", "data.js", "messages.js",
                                                          "explore.js", "app.js"]


def test_the_page_forbids_fetching_anything():
    html = (visual.PAGE / "index.html").read_text()
    policy = re.search(r'http-equiv="Content-Security-Policy"\s+content="([^"]+)"', html)[1]
    rules = dict(r.strip().split(" ", 1) for r in policy.split(";"))
    assert rules["default-src"] == "'none'" and rules["connect-src"] == "'none'"


@pytest.mark.parametrize("script", ["app.js", "explore.js"])
def test_message_text_never_becomes_markup(script):
    js = (visual.PAGE / script).read_text()
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function", js)


def test_write_puts_the_page_owner_only_beside_itself(demo_db, tmp_path):
    folder = tmp_path / "visual"
    counts = visual.write(sqlite3.connect(demo_db / "memory.db"), folder)
    assert sorted(p.name for p in folder.iterdir()) == ["app.js", "data.js", "explore.js", "index.html", "messages.js", "style.css"]
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())
    raw = (folder / "data.js").read_text()
    assert raw.startswith("window.CONSCIENCE = ") and raw.rstrip().endswith(";")
    data = json.loads(raw[len("window.CONSCIENCE = "):].rstrip().rstrip(";"))
    assert data["weeks"] == counts["weeks"] == 156 and counts["people"] == 7


def test_the_command_prints_counts_and_a_path_never_text(demo_db, monkeypatch, capsys):
    from conscience import __main__ as cli
    for name, value in {"DATA_DIR": demo_db, "MEMORY_DB": demo_db / "memory.db"}.items():
        monkeypatch.setattr(memdb, name, value)
    opened, real = [], cli.subprocess.run
    monkeypatch.setattr(cli.subprocess, "run", lambda cmd, **kw: opened.append(cmd)
                        if cmd[0] == "open" else real(cmd, **kw))
    assert cli.main(["visual"]) == 0
    out = capsys.readouterr().out
    assert "wrote" in out and str(demo_db / "visual" / "index.html") in out
    # The path is pytest's and can hold any digits (pytest-555/): look everywhere else.
    rest = out.replace(str(demo_db), "")
    for name in ("Maya", "Theo", "Sam", "Priya", "Jonah", "montreal", "555"):
        assert name not in rest
    assert opened == []
    assert cli.main(["visual", "--open"]) == 0
    assert opened == [["open", str(demo_db / "visual" / "index.html")]]


def test_a_line_from_you_follows_the_other_person_too(demo_db, tmp_path):
    copy = tmp_path / "memory.db"
    copy.write_bytes((demo_db / "memory.db").read_bytes())
    conn = sqlite3.connect(copy)
    conn.execute("DELETE FROM edges WHERE type = 'messaged' AND source_id !="
                 " (SELECT id FROM nodes WHERE is_self = 1)")       # only the rows that start at you
    data = export.build(conn)
    sam = node(data, "Sam Okafor")
    assert edge(data, "You", "Sam Okafor", "messaged")["activity"] == export.activity(sam["direct"])
