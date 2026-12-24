"""The message explorer: `conscience visual --messages`, and the page's Messages view.

What the export holds (every message once, its text exactly, each kept in the
conversation the source put it in, unmatched handles left as handles), that it
is written only when asked and taken back out when not, and — run in Node
against the written page — that its filters return what scripts/messages.py's
do, that citations and the graph open the right messages, and that a 300,000
message history is read a chunk and drawn a page at a time.
"""

import json
import os
import random
import re
import shutil
import sqlite3
import stat
import subprocess
import time
from datetime import datetime
from pathlib import Path

import pytest

from conscience import db, visual
from conscience.__main__ import main
from conscience.graph.build import build_graph
from conscience.messages import Filters, person_messages
from conscience.visual import explore, export
from tests.fixtures.memdb import add_chat, add_handle, add_lost_sent, add_message, memory_db
from tests.fixtures.story import resolve, story  # noqa: F401  (story is a fixture)

NODE = shutil.which("node")
HARNESS = Path(__file__).parent / "fixtures" / "page_harness.js"
needs_node = pytest.mark.skipif(NODE is None, reason="Node is not installed")
TZ = "America/Toronto"          # the page and Python must agree on local days: one zone for both

ADA, BOB, ME, STRANGER = "+16135550123", "+16135550124", "+16135550199", "+15555550142"
ID, TS, MINE, SENDER, TEXT, WITH, ATTACH = range(7)


@pytest.fixture(autouse=True)
def zone(monkeypatch):
    monkeypatch.setenv("TZ", TZ)
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def ts(day: str, hour: int = 12) -> int:
    return int(datetime.strptime(f"{day} {hour}", "%Y-%m-%d %H").timestamp())


@pytest.fixture
def mixed(tmp_path):
    """Direct and group chats, unlinked messages, a handle no one resolves to,
    text that is not plain ASCII, and a message with no text."""
    conn = memory_db(tmp_path / "memory.db")
    for raw in (ADA, BOB):
        add_handle(conn, raw)
    add_handle(conn, ME, is_self=1)
    direct = add_chat(conn, [ADA], kind="direct")
    room = add_chat(conn, [ADA, BOB])
    conn.execute("UPDATE chats SET name = 'Lake trip' WHERE id = ?", (room,))
    add_message(conn, sender=ADA, counterpart=ADA, chat_id=direct, ts=ts("2025-03-01"), text="Dinner friday?")
    add_message(conn, from_me=1, counterpart=ADA, chat_id=direct, ts=ts("2025-03-01", 13),
                text="yes!\nsee you there 🎉")
    add_message(conn, sender=ADA, counterpart=ADA, chat_id=direct, ts=ts("2025-03-31", 23),
                text="late in MARCH, Straße")
    photo = add_message(conn, sender=ADA, counterpart=ADA, chat_id=direct, ts=ts("2025-04-02"), text=None)
    conn.execute("UPDATE messages SET has_attachment = 1 WHERE id = ?", (photo,))
    add_message(conn, sender=ADA, chat_kind="group", chat_id=room, ts=ts("2025-03-02"),
                text="ΟΔΟΣ café <b>not bold</b>")
    add_message(conn, from_me=1, chat_kind="group", chat_id=room, ts=ts("2025-03-02", 13),
                text="mine to the room")
    add_message(conn, sender=BOB, chat_kind="group", chat_id=room, ts=ts("2025-03-03"), text="bob, dinner?")
    add_message(conn, sender=STRANGER, counterpart=STRANGER, chat_link="unlinked",
                ts=ts("2025-03-04"), text="who is this? strasse")
    add_lost_sent(conn, ts=ts("2025-03-05"))
    add_message(conn, sender=BOB, chat_kind="group", chat_link="unlinked", ts=ts("2025-03-06"),
                text="a group line with no chat")
    resolve(conn)
    build_graph(conn)
    conn.commit()
    return conn


def pid(conn, raw):
    return conn.execute("SELECT person_id FROM person_handles WHERE key = ?", (f"tel:{raw}",)).fetchone()[0]


def rows(chunks):
    return [r for chunk in chunks for r in chunk]


# -- what the export holds -------------------------------------------------------

def test_every_message_is_kept_once_with_its_text_exactly(mixed):
    index, chunks = explore.build(mixed)
    kept = {r[ID]: r for r in rows(chunks)}
    stored = dict(mixed.execute("SELECT id, text FROM messages").fetchall())
    assert sorted(kept) == sorted(stored) and index["total"] == len(stored)
    assert {i: r[TEXT] for i, r in kept.items()} == stored
    assert "yes!\nsee you there 🎉" in stored.values()


def test_conversations_keep_direct_group_and_unlinked_apart(mixed):
    index, chunks = explore.build(mixed)
    by_key = {}
    for c in index["conversations"]:
        texts = [r[TEXT] for r in rows(chunks)[c["start"]:c["start"] + c["count"]]]
        by_key[(c["key"], c["kind"], c["name"])] = (c, texts)
    ada, bob = pid(mixed, ADA), pid(mixed, BOB)
    room, room_texts = by_key[("chat", "group", "Lake trip")]
    assert room["people"] == sorted([ada, bob]) and len(room_texts) == 3
    direct, texts = by_key[("chat", "direct", None)]
    assert direct["people"] == [ada] and texts[0] == "Dinner friday?" and texts[-1] is None
    stranger, texts = by_key[("direct", "direct", None)]
    assert stranger["people"] == [] and stranger["handles"] == [STRANGER] and texts == ["who is this? strasse"]
    assert by_key[("norecipient", "direct", None)][0]["count"] == 1
    assert by_key[("nogroup", "group", None)][1] == ["a group line with no chat"]
    starts = sorted((c["start"], c["count"]) for c in index["conversations"])
    assert [s for s, _ in starts] == [sum(n for _, n in starts[:i]) for i in range(len(starts))]


def test_an_unmatched_sender_stays_a_handle_and_yours_is_you(mixed):
    _, chunks = explore.build(mixed)
    by_text = {r[TEXT]: r for r in rows(chunks)}
    assert by_text["who is this? strasse"][SENDER] == STRANGER
    assert by_text["Dinner friday?"][SENDER] == pid(mixed, ADA)
    assert by_text["mine to the room"][SENDER] is None and by_text["mine to the room"][MINE] == 1


def test_who_a_message_is_with_is_person_messages_answer(mixed):
    _, chunks = explore.build(mixed)
    view = dict(mixed.execute("SELECT message_id, person_id FROM person_messages").fetchall())
    assert {r[ID]: r[WITH] for r in rows(chunks)} == {i: view.get(i) for i, *_ in
                                                     mixed.execute("SELECT id FROM messages")}


def test_before_resolve_every_message_is_still_there_by_handle(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_message(conn, sender=ADA, counterpart=ADA, text="before resolve")
    index, chunks = explore.build(conn)
    assert index["people"] == [] and rows(chunks)[0][SENDER] == ADA
    assert index["conversations"][0]["handles"] == [ADA]


def test_an_empty_history_has_an_empty_index(tmp_path):
    index, chunks = explore.build(memory_db(tmp_path / "memory.db"))
    assert (index["total"], index["chunks"], index["conversations"], chunks) == (0, 0, [], [])


def test_chunks_hold_chunk_messages_each(mixed, monkeypatch):
    monkeypatch.setattr(explore, "CHUNK", 3)
    index, chunks = explore.build(mixed)
    assert [len(c) for c in chunks] == [3, 3, 3, 1] and index["chunks"] == 4 and index["chunk"] == 3


# -- writing it: only when asked -------------------------------------------------

def read_script(path: Path, head: str):
    raw = path.read_text()
    assert raw.isascii() and raw.startswith(head)
    return json.loads(raw[len(head):].rstrip().rstrip(";").rstrip(")"))


def read_chunk(path: Path) -> tuple[int, str, list]:
    """(number, generation, rows) from a messages-NNNN.js."""
    raw = path.read_text()
    m = re.fullmatch(r'window\.CONSCIENCE_CHUNK\((\d+), "(\w+)", (.*)\);\n', raw, flags=re.DOTALL)
    assert raw.isascii() and m, raw[:80]
    return int(m[1]), m[2], json.loads(m[3])


def test_without_the_flag_no_message_is_written(mixed, tmp_path):
    folder = tmp_path / "visual"
    counts = visual.write(mixed, folder)
    assert counts["explorer"] is None
    assert read_script(folder / "messages.js", "window.CONSCIENCE_MESSAGES = ") is None
    assert not list(folder.glob("messages-*.js"))
    assert "Dinner" not in "".join(p.read_text() for p in folder.iterdir())


def test_with_the_flag_every_message_is_written_owner_only(mixed, tmp_path):
    folder = tmp_path / "visual"
    counts = visual.write(mixed, folder, messages=True)
    assert counts["explorer"] == 10
    index = read_script(folder / "messages.js", "window.CONSCIENCE_MESSAGES = ")
    _, _, chunk = read_chunk(folder / "messages-0000.js")
    assert index["total"] == len(chunk) == 10
    assert "yes!\nsee you there 🎉" in [r[TEXT] for r in chunk]            # escaped, then read back
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in folder.iterdir())


def test_leaving_the_flag_off_takes_the_messages_back_out(mixed, tmp_path, monkeypatch):
    folder = tmp_path / "visual"
    monkeypatch.setattr(explore, "CHUNK", 3)
    visual.write(mixed, folder, messages=True)
    assert len(list(folder.glob("messages-*.js"))) == 4
    monkeypatch.setattr(explore, "CHUNK", 5)
    visual.write(mixed, folder, messages=True)                            # fewer chunks: the rest go
    assert sorted(p.name for p in folder.glob("messages-*.js")) == ["messages-0000.js", "messages-0001.js"]
    visual.write(mixed, folder)
    assert not list(folder.glob("messages-*.js"))
    assert read_script(folder / "messages.js", "window.CONSCIENCE_MESSAGES = ") is None


def test_a_chunk_that_is_a_link_is_refused(mixed, tmp_path):
    folder, elsewhere = tmp_path / "visual", tmp_path / "elsewhere.js"
    folder.mkdir()
    elsewhere.write_text("unrelated")
    (folder / "messages-0000.js").symlink_to(elsewhere)
    with pytest.raises(visual.UnsafeDestination, match="is a link to"):
        visual.write(mixed, folder, messages=True)
    assert elsewhere.read_text() == "unrelated"


def test_the_command_takes_the_flag_and_prints_counts_never_text(mixed, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DATA_DIR", tmp_path)
    monkeypatch.setattr(db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["visual"]) == 0
    assert "add --messages" in capsys.readouterr().out
    assert main(["visual", "--messages"]) == 0
    out = capsys.readouterr().out
    assert "messages to explore" in out and "10" in out
    for text in ("Dinner", "dinner", "Lake trip", "who is this", ADA, STRANGER):
        assert text not in out.replace(str(tmp_path), "")


@pytest.fixture
def narrated(story):
    from conscience.graph.build import build_graph
    from conscience.narrate.generate import narrate
    from conscience.retrieve.select import build_selections
    from tests.fixtures.fake_embedder import FakeEmbedder
    from tests.test_narrate import FakeLLM

    build_selections(story, model_id=FakeEmbedder.model_id)
    narrate(story, FakeLLM())
    build_graph(story)
    story.commit()
    return story


def test_every_citation_names_its_message_and_where_it_is(narrated):
    data = export.build(narrated)
    index, chunks = explore.build(narrated)
    every = rows(chunks)
    cites = [c for n in data["nodes"] for s in n["narration"].values() for x in s for c in x["cites"]]
    assert cites
    text = dict(narrated.execute("SELECT id, text FROM messages").fetchall())
    for c in cites:
        assert every[index["cited"][str(c["id"])]][ID] == c["id"]
        assert " ".join(text[c["id"]].split()) == c["text"]


def test_every_file_of_an_export_names_one_generation(mixed, tmp_path, monkeypatch):
    folder = tmp_path / "visual"
    monkeypatch.setattr(explore, "CHUNK", 3)
    seen = []
    for _ in range(2):
        visual.write(mixed, folder, messages=True)
        data = read_script(folder / "data.js", "window.CONSCIENCE = ")
        index = read_script(folder / "messages.js", "window.CONSCIENCE_MESSAGES = ")
        chunks = [read_chunk(p) for p in sorted(folder.glob("messages-*.js"))]
        assert [n for n, _, _ in chunks] == list(range(index["chunks"]))
        assert {g for _, g, _ in chunks} == {index["generation"]} == {data["generation"]}
        seen.append(index["generation"])
    assert seen[0] != seen[1]                                   # each export a generation of its own


# -- the page, run in Node -------------------------------------------------------

def page(folder: Path, check: str, hash_: str = "") -> dict:
    script = folder.parent / "check.js"
    script.write_text(check)
    out = subprocess.run([NODE, str(HARNESS), "--page", str(folder), str(script)], capture_output=True,
                         text=True, timeout=300, env={"PAGE_HASH": hash_, "PATH": "", "TZ": TZ})
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


SHOWN = """
    const shown = () => page.ids["ex-messages"].children.map(li => Number(li.getAttribute("data-id")));
"""


def ask(**f) -> str:
    """JS setting the filter inputs, as typing would, and waiting for the page."""
    lines = [f'page.ids["ex-{k}"].value = {json.dumps(v)};' for k, v in
             {"text": f.get("grep", ""), "from": f.get("start", ""), "to": f.get("end", ""),
              "who": f.get("who", "both"), "kind": f.get("chat", "all")}.items()]
    return "\n".join(lines) + '\npage.ids["ex-text"].dispatch("input"); await page.settle();'


FILTERS = [
    {}, {"grep": "DINNER"}, {"grep": "strasse"}, {"grep": "STRASSE"}, {"grep": "οδος"}, {"grep": "🎉"},
    {"grep": "\n"}, {"start": "2025-03-02", "end": "2025-03-31"}, {"end": "2025-03-01"},
    {"chat": "group"}, {"chat": "direct", "who": "me"}, {"who": "them"},
    {"grep": "e", "start": "2025-03-02", "who": "them"},
]


@needs_node
@pytest.mark.parametrize("f", FILTERS, ids=lambda f: json.dumps(f, ensure_ascii=False))
def test_a_persons_filtered_messages_are_what_messages_py_returns(mixed, tmp_path, f):
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    ada = pid(mixed, ADA)
    seen = page(folder, SHOWN + f"""
        page.context.window.EXPLORER.openPerson({ada}); await page.settle();
        {ask(**f)}
        return {{ ids: shown(), errors: page.errors }};
    """)
    args = {k: v for k, v in f.items() if k != "chat"}
    for k in ("start", "end"):
        if k in args:
            args[k] = datetime.strptime(args[k], "%Y-%m-%d")
    expected = [r[0] for r in person_messages(mixed, ada, Filters(**args, chat=f.get("chat", "all")))]
    assert seen["errors"] == []
    assert seen["ids"] == expected


@needs_node
@pytest.mark.parametrize("grep", ["dinner", "STRASSE", "🎉", "<b>", "no chat", "nothing has this"])
def test_a_search_of_everything_finds_every_message_with_it(mixed, tmp_path, grep):
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    seen = page(folder, SHOWN + ask(grep=grep) + "return { ids: shown(), status: page.ids['ex-status'].textContent };")
    expected = [i for i, t in mixed.execute("SELECT id, text FROM messages WHERE text IS NOT NULL"
                                            " ORDER BY ts_unix, id") if grep.casefold() in t.casefold()]
    assert seen["ids"] == expected
    assert ("nothing matches" in seen["status"]) == (not expected)


@needs_node
def test_text_is_shown_as_written_never_as_markup(mixed, tmp_path):
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    seen = page(folder, ask(grep="café") + """
        const li = page.ids["ex-messages"].children[0];
        return { text: li.children[1].textContent, kids: li.children[1].children.length };
    """)
    assert seen == {"text": "ΟΔΟΣ café <b>not bold</b>", "kids": 0}


@needs_node
def test_the_page_folds_case_as_python_does(mixed, tmp_path):
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    words = ["Straße", "STRASSE", "ẞ", "ΟΔΟΣ", "ὈΔΥΣΣΕΎΣ", "ﬁne", "İstanbul", "Ꭰꭰ", "ǅ", "Élise", "😀Ab"]
    seen = page(folder, f"return {json.dumps(words)}.map(page.context.window.EXPLORER.fold);")
    assert seen == [w.casefold() for w in words]


@needs_node
def test_a_long_conversation_is_drawn_a_page_at_a_time(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ADA)
    for i in range(250):
        add_message(conn, sender=ADA, counterpart=ADA, ts=ts("2025-01-01") + 60 * i, text=f"line {i}")
    resolve(conn)
    build_graph(conn)
    folder = tmp_path / "visual"
    visual.write(conn, folder, messages=True)
    seen = page(folder, SHOWN + """
        const ex = page.context.window.EXPLORER;
        ex.openConvo(ex.convos[0]); await page.settle();
        const last = shown();
        const older = page.ids["ex-pages"].children.find(b => b.textContent === "Older");
        older.dispatch("click"); await page.settle();
        const before = shown();
        page.ids["ex-pages"].children.find(b => b.textContent === "Oldest").dispatch("click"); await page.settle();
        return { last, before, first: shown(), where: page.ids["ex-pages"].textContent };
    """)
    ids = [r[0] for r in conn.execute("SELECT id FROM messages ORDER BY ts_unix, id")]
    assert seen["last"] == ids[150:] and seen["before"] == ids[50:150] and seen["first"] == ids[:100]
    assert "1–100 of 250 messages" in seen["where"]


@needs_node
def test_a_citation_opens_its_message_among_its_neighbours(narrated, tmp_path):
    folder = tmp_path / "visual"
    visual.write(narrated, folder, messages=True)
    data = export.build(narrated)
    person = next(n for n in data["nodes"] if any(n["narration"].values()))
    chat, told = next((k, v) for k, v in person["narration"].items() if v)
    cited = told[0]["cites"][0]
    seen = page(folder, SHOWN + f"""
        const node = page.nodes().find(g => g.children[0].textContent.startsWith({json.dumps(person["label"] + ":")}));
        node.dispatch("click");
        page.ids.panel.querySelectorAll("button.cite")[0].dispatch("click");
        page.ids.panel.querySelectorAll("button.open-in").find(b => b.textContent.includes("conversation")).dispatch("click");
        await page.settle();
        const focus = page.ids["ex-messages"].querySelectorAll("li.focus");
        return {{ focus: focus.map(li => Number(li.getAttribute("data-id"))), shown: shown(),
                 text: focus.length ? focus[0].children[1].textContent : null,
                 hidden: page.ids["graph-view"].hidden, errors: page.errors }};
    """)
    assert seen["errors"] == []
    assert seen["focus"] == [cited["id"]] and seen["hidden"]
    assert " ".join(seen["text"].split()) == cited["text"]
    conversation = narrated.execute("SELECT chat_id FROM messages WHERE id = ?", (cited["id"],)).fetchone()[0]
    around = {i for (i,) in narrated.execute("SELECT id FROM messages WHERE chat_id IS ?", (conversation,))}
    assert len(seen["shown"]) > 1 and set(seen["shown"]) <= around


@needs_node
def test_a_person_on_the_graph_opens_their_conversations(narrated, tmp_path):
    folder = tmp_path / "visual"
    visual.write(narrated, folder, messages=True)
    data = export.build(narrated)
    person = next(n for n in data["nodes"] if n["kind"] == "person")
    seen = page(folder, f"""
        const node = page.nodes().find(g => g.children[0].textContent.startsWith({json.dumps(person["label"] + ":")}));
        node.dispatch("click");
        page.ids.panel.querySelectorAll("button.open-in")[0].dispatch("click");
        await page.settle();
        const ex = page.context.window.EXPLORER;
        return {{ person: ex.state.person, listed: page.ids["ex-convos"].children.length,
                 shown: page.ids["ex-messages"].children.length, errors: page.errors }};
    """)
    expected = person_messages(narrated, person["person"], Filters())
    assert seen["errors"] == []
    assert seen["person"] == person["person"] and seen["listed"] >= 1
    assert seen["shown"] == min(len(expected), 100)


@needs_node
def test_without_the_messages_the_view_says_how_to_add_them(mixed, tmp_path):
    folder = tmp_path / "visual"
    visual.write(mixed, folder)
    seen = page(folder, """
        page.ids["to-messages"].dispatch("click"); await page.settle();
        return { status: page.ids["ex-status"].textContent, read: page.scriptsRead,
                 graphHidden: page.ids["graph-view"].hidden, errors: page.errors };
    """)
    assert seen["errors"] == [] and seen["read"] == [] and seen["graphHidden"]
    assert "conscience visual --messages" in seen["status"]


# -- 300,000 messages ------------------------------------------------------------

def large(folder: Path, n: int = 300_000) -> dict:
    """The explorer's files for n made-up messages in 600 conversations, written
    the way visual.write writes them, without building a memory.db that size."""
    rng = random.Random(7)
    words = "dinner lunch coffee train lake trip home work late soon call later".split()
    people = [[i, f"Person {i}", "person", 0, [f"tel:+1613555{i:04d}"]] for i in range(1, 401)]
    convos, messages, t = [], [], 1_500_000_000
    for c in range(600):
        size = n // 600 + (1 if c < n % 600 else 0)
        who = 1 + c % 400
        group = c >= 500
        convos.append({"key": "chat", "kind": "group" if group else "direct", "name": f"Room {c}" if group else None,
                       "transport": None, "via": None, "people": [who], "handles": [], "count": size,
                       "first": t, "last": t + size * 60, "start": len(messages)})
        for i in range(size):
            mine = rng.random() < 0.4
            messages.append([len(messages) + 1, t + i * 60, int(mine), None if mine else who,
                             " ".join(rng.choices(words, k=6)) + ("\n🎉" if i % 97 == 0 else ""), who, 0])
    folder.mkdir()
    for name in visual.FILES:
        shutil.copy(visual.PAGE / name, folder / name)
    (folder / "data.js").write_bytes(visual._script("window.CONSCIENCE = ", {
        "weeks": 0, "origin": None, "start": None, "window": 8, "nodes": [], "edges": [],
        "generation": "large"}, ";\n"))
    index = {"chunk": explore.CHUNK, "chunks": -(-len(messages) // explore.CHUNK), "total": len(messages),
             "people": people, "conversations": convos, "cited": {}, "fold": explore.fold_table(),
             "generation": "large"}
    (folder / "messages.js").write_bytes(visual._script("window.CONSCIENCE_MESSAGES = ", index, ";\n"))
    for k in range(index["chunks"]):
        rows_ = messages[k * explore.CHUNK:(k + 1) * explore.CHUNK]
        (folder / explore.chunk_name(k)).write_bytes(
            visual._script(f'window.CONSCIENCE_CHUNK({k}, "large", ', rows_, ");\n"))
    return {"messages": messages, "convos": convos}


@needs_node
def test_300000_messages_are_read_a_chunk_and_drawn_a_page_at_a_time(tmp_path):
    made = large(tmp_path / "visual")
    expected = sum("🎉" in m[TEXT] for m in made["messages"])
    seen = page(tmp_path / "visual", """
        const ex = page.context.window.EXPLORER;
        let t = Date.now();
        ex.openConvo(ex.convos[0]); await page.settle();
        const opened = { ms: Date.now() - t, read: page.scriptsRead.length, drawn: page.ids["ex-messages"].children.length };
        t = Date.now();
        page.ids["ex-status"].querySelectorAll("button.close")[0].dispatch("click");
        page.ids["ex-text"].value = "🎉"; page.ids["ex-text"].dispatch("input"); await page.settle();
        const first = { ms: Date.now() - t, read: page.scriptsRead.length, drawn: page.ids["ex-messages"].children.length,
                        status: page.ids["ex-status"].textContent };
        t = Date.now();
        page.ids["ex-text"].value = "DINNER lake"; page.ids["ex-text"].dispatch("input"); await page.settle();
        const again = { ms: Date.now() - t, drawn: page.ids["ex-messages"].children.length };
        return { opened, first, again, listed: page.ids["ex-convos"].children.length, errors: page.errors };
    """)
    assert seen["errors"] == []
    assert seen["opened"]["read"] == 1 and seen["opened"]["drawn"] == 100      # one chunk, one page
    assert seen["first"]["read"] == 60 and seen["first"]["drawn"] == 100       # every chunk, still one page
    assert f"{expected:,} matches" in seen["first"]["status"]
    assert seen["listed"] == 101                                               # 100 and "show more"
    # Generous bounds for a slow machine; on the one it was written on these
    # take about a tenth of that (docs/scaling.md).
    assert seen["opened"]["ms"] < 2000 and seen["first"]["ms"] < 15000 and seen["again"]["ms"] < 5000


def test_the_export_of_300000_messages_takes_seconds(tmp_path):
    """explore.build on a memory.db that size: one pass, no query per message."""
    conn = memory_db(tmp_path / "memory.db")
    for i in range(400):
        add_handle(conn, f"+1613555{i:04d}")
    rng = random.Random(3)
    conn.executemany(
        "INSERT INTO messages (source, source_id, chat_id, chat_kind, chat_link, is_from_me, sender,"
        " counterpart, ts_unix, ts_utc, text, text_source, has_attachment)"
        " VALUES ('imessage_mac', ?, NULL, 'direct', 'unlinked', ?, ?, ?, ?, '', ?, 'text', 0)",
        [(str(i), mine, None if mine else raw, raw, 1_500_000_000 + i * 30, f"message {i}")
         for i in range(300_000) for mine in [int(rng.random() < 0.4)] for raw in [f"+1613555{i % 400:04d}"]])
    resolve(conn)
    started = time.perf_counter()
    index, chunks = explore.build(conn)
    took = time.perf_counter() - started
    assert index["total"] == 300_000 and len(chunks) == 60
    assert took < 30, took


# -- a page left open while the page is written again ------------------------------

def written_again(conn, folder: Path, between, **again) -> None:
    """The page as a browser holds it when it was opened from one export and
    the page was then written again under it: the first export's data.js and
    messages.js, already read, over the second's files."""
    visual.write(conn, folder, messages=True)
    opened = {name: (folder / name).read_bytes() for name in ("data.js", "messages.js")}
    between(conn)
    visual.write(conn, folder, **again)
    for name, body in opened.items():
        (folder / name).write_bytes(body)


def newer_conversation(conn):
    """A new chat, newer than every other: it sorts first, so every message
    after it moves along, and an old index's places name other messages."""
    (raw,) = conn.execute("SELECT raw FROM handles WHERE is_self = 0 ORDER BY id LIMIT 1").fetchone()
    chat = add_chat(conn, [raw], kind="direct", source_id="newer")
    for i in range(6):
        add_message(conn, sender=raw, counterpart=raw, chat_id=chat, ts=2_000_000_000 + i, text=f"newer {i}")
    conn.commit()


STALE = "written again since it was opened"


@needs_node
def test_a_citation_on_a_page_written_again_opens_nothing_and_says_reload(narrated, tmp_path):
    folder = tmp_path / "visual"
    written_again(narrated, folder, newer_conversation, messages=True)
    data = export.build(narrated)
    person = next(n for n in data["nodes"] if any(n["narration"].values()))
    seen = page(folder, SHOWN + f"""
        const node = page.nodes().find(g => g.children[0].textContent.startsWith({json.dumps(person["label"] + ":")}));
        node.dispatch("click");
        page.ids.panel.querySelectorAll("button.cite")[0].dispatch("click");
        page.ids.panel.querySelectorAll("button.open-in").find(b => b.textContent.includes("conversation")).dispatch("click");
        await page.settle();
        return {{ shown: shown(), status: page.ids["ex-status"].textContent, read: page.scriptsRead,
                 errors: page.errors }};
    """)
    assert seen["errors"] == []
    assert seen["shown"] == [] and STALE in seen["status"] and "Reload" in seen["status"]
    assert seen["read"] == ["messages-0000.js"]              # read, and refused


@needs_node
def test_a_search_on_a_page_written_again_draws_nothing_of_the_new_export(mixed, tmp_path, monkeypatch):
    monkeypatch.setattr(explore, "CHUNK", 3)
    folder = tmp_path / "visual"
    written_again(mixed, folder, newer_conversation, messages=True)
    seen = page(folder, SHOWN + ask(grep="e") + """
        const first = { shown: shown(), status: page.ids["ex-status"].textContent };
        page.context.window.EXPLORER.openConvo(page.context.window.EXPLORER.convos[0]); await page.settle();
        return { first, then: { shown: shown(), status: page.ids["ex-status"].textContent }, errors: page.errors };
    """)
    assert seen["errors"] == []
    for view in (seen["first"], seen["then"]):
        assert view["shown"] == [] and STALE in view["status"]


@needs_node
def test_a_page_whose_messages_were_taken_out_says_reload(mixed, tmp_path):
    folder = tmp_path / "visual"
    written_again(mixed, folder, lambda conn: None)              # again, without --messages
    assert not list(folder.glob("messages-*.js"))
    seen = page(folder, SHOWN + ask(grep="dinner") + "return { shown: shown(), status: page.ids['ex-status'].textContent };")
    assert seen["shown"] == [] and STALE in seen["status"]


@needs_node
def test_a_page_reloaded_while_it_is_written_says_reload(mixed, tmp_path):
    """data.js from one export, messages.js from the next: the index is not
    the graph's, so its citations cannot be trusted to name its messages."""
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    old = (folder / "data.js").read_bytes()
    visual.write(mixed, folder, messages=True)
    (folder / "data.js").write_bytes(old)
    seen = page(folder, """
        page.ids["to-messages"].dispatch("click"); await page.settle();
        return { status: page.ids["ex-status"].textContent, read: page.scriptsRead };
    """)
    assert STALE in seen["status"] and seen["read"] == []


@needs_node
def test_the_same_export_reads_as_before(mixed, tmp_path, monkeypatch):
    """Nothing written again: every chunk is its own and is read."""
    monkeypatch.setattr(explore, "CHUNK", 3)
    folder = tmp_path / "visual"
    visual.write(mixed, folder, messages=True)
    seen = page(folder, SHOWN + ask(grep="e") + "return { shown: shown(), status: page.ids['ex-status'].textContent };")
    assert seen["shown"] and STALE not in seen["status"]
