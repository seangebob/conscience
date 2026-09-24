"""M5.3: the windows picked for each relationship, why each was picked, and the checks."""

import json

import numpy as np
import pytest

from memgraph.graph.ner import SCHEMA as PLACE_SCHEMA
from memgraph.resolve.contacts import load_contacts
from memgraph.resolve.handles import resolve_handles
from memgraph.resolve.people import build_people
from memgraph.retrieve import verify
from memgraph.retrieve.embed import embed_windows
from memgraph.retrieve.index import Index, MissingVectors
from memgraph.retrieve.select import (
    BUSIEST_WEEKS, K, SUBSTANCE_WORDS, Window, anchors_for, build_selections,
    busiest_stretch, pick, relevance,
)
from memgraph.retrieve.windows import SESSION_GAP, build_windows
from memgraph.signal.frequency import WEEK, build_series
from memgraph.signal.shapes import build_shapes
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.memdb import add_chat, add_handle, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"
MONDAY = 1_704_067_200          # 2024-01-01, a Monday
FAKE = FakeEmbedder.model_id
TOPICS = ["dinner plans for friday night downtown", "the new job and the long commute",
          "moving apartments next month finally", "that concert was unbelievable honestly",
          "trip planning flights hotels and the itinerary", "exam season studying all week",
          "birthday party ideas and who to invite", "car trouble again the mechanic called"]


def resolve(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)


def places(conn, message_ids):
    """M3's place tables, holding one kept place mentioned in the given messages."""
    for stmt in PLACE_SCHEMA:
        conn.execute(stmt)
    conn.execute("INSERT INTO place_candidates VALUES ('toronto', 'GPE', ?, ?, 1, ?, ?, ?, 0, 0,"
                 " 1, NULL)", (len(message_ids),) * 5)
    conn.executemany("INSERT INTO place_mentions VALUES ('toronto', ?)",
                     [(m,) for m in message_ids])


@pytest.fixture
def story(tmp_path):
    """Ada, talked to directly most days for 20 weeks and then not at all — a
    fade M4 dates — and Bob, who writes in a group for 40 weeks. Before Bob's
    first word, Ada and you trade a few lines in the same group: the room's
    earliest window, and not Bob's."""
    conn = memory_db(tmp_path / "memory.db")
    for raw in (ME, ADA, BOB):
        add_handle(conn, raw, is_self=int(raw == ME))
    room = add_chat(conn, [ADA, BOB])
    ada = []
    for week in range(20):
        for day in range(3):
            start = MONDAY + week * WEEK + day * 86_400
            for i in range(3):
                ada.append(add_message(
                    conn, sender=None if i == 1 else ADA, counterpart=ADA, from_me=int(i == 1),
                    ts=start + i * 60, text=f"{TOPICS[(week + day) % 8]} {week} {day} {i}"))
    add_message(conn, sender=ADA, chat_kind="group", chat_id=room, ts=MONDAY + 3600,
                text="anyone around this weekend for the lake trip")
    add_message(conn, from_me=1, chat_kind="group", chat_id=room, ts=MONDAY + 3660,
                text="yes count me in for saturday")
    for week in range(40):
        for i in range(3):
            add_message(conn, sender=BOB, chat_kind="group", chat_id=room,
                        ts=MONDAY + week * WEEK + 3 * 86_400 + i * 60,
                        text=f"group chat about {TOPICS[week % 8]} {week} {i}")
        add_message(conn, from_me=1, chat_kind="group", chat_id=room,
                    ts=MONDAY + week * WEEK + 3 * 86_400 + 300, text=f"sounds good {week}")
    resolve(conn)
    build_series(conn)
    build_shapes(conn)
    places(conn, ada[100:102])
    build_windows(conn)
    embed_windows(conn, FakeEmbedder())
    return conn


def person(conn, raw):
    return conn.execute("SELECT person_id FROM person_handles WHERE key = ?",
                        (f"tel:{raw}",)).fetchone()[0]


def picks(conn, raw, kind):
    return conn.execute(
        "SELECT s.window_id, s.picked_for, s.anchors, w.first_ts FROM selections s"
        " JOIN windows w ON w.id = s.window_id WHERE s.person_id = ? AND s.chat_kind = ?"
        " ORDER BY s.rank", (person(conn, raw), kind)).fetchall()


# --- what a window is worth ------------------------------------------------------

def test_a_lone_lol_is_worth_almost_nothing_and_a_full_exchange_everything():
    assert relevance(Window(1, 0, words=1, from_me=0, theirs=1)) == pytest.approx(0.5 / SUBSTANCE_WORDS)
    assert relevance(Window(1, 0, words=40, from_me=2, theirs=3)) == 1.0


def test_a_window_with_only_one_of_you_counts_half():
    both = Window(1, 0, words=SUBSTANCE_WORDS, from_me=1, theirs=1)
    alone = Window(2, 0, words=SUBSTANCE_WORDS, from_me=0, theirs=3)
    assert relevance(alone) == relevance(both) / 2


def test_the_busiest_stretch_is_the_run_of_weeks_with_the_most_messages():
    weeks = [(i * WEEK, n) for i, n in enumerate([1, 0, 5, 5, 5, 5, 0, 9, 0, 0])]
    assert busiest_stretch(weeks) == (2 * WEEK, (2 + BUSIEST_WEEKS) * WEEK)


def test_the_busiest_stretch_takes_the_earliest_of_equals_and_needs_a_message():
    assert busiest_stretch([(i * WEEK, 1) for i in range(6)]) == (0, BUSIEST_WEEKS * WEEK)
    assert busiest_stretch([(i * WEEK, 0) for i in range(6)]) is None


# --- which windows stand for which moment --------------------------------------------

def cands(n, *, start=0, step=WEEK):
    return [Window(i, start + i * step, words=10, from_me=1, theirs=1, message_ids=[100 + i])
            for i in range(n)]


def test_earliest_and_latest_are_the_ends_of_the_record():
    groups = anchors_for(cands(10), weeks=[], changes=[], place_messages=set())
    assert groups["earliest"] == [0, 1, 2]
    assert groups["latest"] == [7, 8, 9]


def test_a_change_is_stood_for_by_the_windows_holding_the_messages_either_side():
    # The change in week 5; M4 cited message 104 before it and 106 after.
    groups = anchors_for(cands(10), weeks=[], changes=[(5, 5 * WEEK, 104, 106)],
                         place_messages=set())
    assert groups["change:5:before"] == [4, 3]       # its window, then the one further back
    assert groups["change:5:after"] == [6, 7]


def test_a_change_whose_cited_message_had_no_text_uses_the_nearest_window():
    groups = anchors_for(cands(10), weeks=[], changes=[(5, 5 * WEEK, 999, 998)],
                         place_messages=set())
    assert groups["change:5:before"][0] == 4 and groups["change:5:after"][0] == 5


def test_a_change_with_nothing_said_since_has_no_after():
    groups = anchors_for(cands(10), weeks=[], changes=[(9, 9 * WEEK + 1, 109, None)],
                         place_messages=set())
    assert "change:9:before" in groups and "change:9:after" not in groups


def test_a_place_window_holds_a_place():
    groups = anchors_for(cands(10), weeks=[], changes=[], place_messages={103})
    assert groups["place"] == [3]


# --- picking -------------------------------------------------------------------------

class StubIndex:
    """Similarity from given vectors, so a test decides which windows look alike."""
    def __init__(self, vectors: dict[int, list[float]]):
        ids = sorted(vectors)
        m = np.array([vectors[i] for i in ids], dtype=np.float32)
        self.inner = Index(ids, m / np.linalg.norm(m, axis=1, keepdims=True))

    def similarity(self, a, b):
        return self.inner.similarity(a, b)


def test_one_window_for_each_moment_before_a_second_for_any():
    groups = {"earliest": [1, 2], "busiest": [3, 4, 5, 6, 7, 8], "latest": [9, 10]}
    index = StubIndex({i: np.eye(12)[i] for i in range(1, 11)})
    rel = {i: 0.5 for i in range(1, 11)}
    chosen = pick(groups, rel, index, {i: i for i in range(1, 11)}, k=5)
    assert [why for _, why, _ in chosen] == ["earliest", "busiest", "latest", "earliest", "busiest"]


def test_a_moment_already_stood_for_waits_its_turn():
    # Window 1 is both earliest and busiest: busiest does not take a second
    # window in the first round, and the first window is what it stands for.
    groups = {"earliest": [1], "busiest": [1, 2, 3], "latest": [4]}
    index = StubIndex({i: np.eye(5)[i] for i in range(1, 5)})
    chosen = pick(groups, {i: 0.5 for i in range(1, 5)}, index, {i: i for i in range(1, 5)}, k=3)
    assert [(w, why) for w, why, _ in chosen] == [(1, "earliest"), (4, "latest"), (2, "busiest")]


def test_the_same_night_twice_loses_to_something_new():
    """Maximal marginal relevance: a near-copy of a pick is passed over for a
    slightly less wordy window that says something else."""
    groups = {"earliest": [1], "busiest": [2, 3]}
    index = StubIndex({1: [1, 0, 0], 2: [1, 0.01, 0], 3: [0, 0, 1]})
    rel = {1: 1.0, 2: 1.0, 3: 0.8}
    chosen = pick(groups, rel, index, {1: 1, 2: 2, 3: 3}, k=2)
    assert [w for w, _, _ in chosen] == [1, 3]
    assert chosen[1][2] == pytest.approx(0.0, abs=1e-6)     # how close it came to window 1


def test_substance_wins_when_nothing_is_alike():
    groups = {"busiest": [1, 2, 3]}
    index = StubIndex({i: np.eye(4)[i] for i in (1, 2, 3)})
    chosen = pick(groups, {1: 0.2, 2: 0.9, 3: 0.5}, index, {1: 1, 2: 2, 3: 3}, k=1)
    assert chosen[0][0] == 2 and chosen[0][2] is None


def test_a_small_relationship_gives_all_it_has():
    groups = {"earliest": [1, 2], "latest": [2]}
    index = StubIndex({1: [1, 0], 2: [0, 1]})
    assert len(pick(groups, {1: 1.0, 2: 1.0}, index, {1: 1, 2: 2}, k=8)) == 2


def test_when_the_moments_run_out_the_rest_of_the_relationship_fills_in():
    """A steady relationship has no changes, and its busiest weeks may be its
    first: without this, its middle would never be read."""
    groups = {"earliest": [1], "latest": [5]}
    index = StubIndex({i: np.eye(6)[i] for i in range(1, 6)})
    rel = {1: 0.5, 2: 0.1, 3: 0.9, 4: 0.4, 5: 0.5}
    chosen = pick(groups, rel, index, {i: i for i in range(1, 6)}, k=3, everything=[1, 2, 3, 4, 5])
    assert [(w, why) for w, why, _ in chosen] == [(1, "earliest"), (5, "latest"), (3, "elsewhere")]


def test_the_moments_come_before_the_rest_even_when_the_rest_says_more():
    groups = {"earliest": [1, 2]}
    index = StubIndex({i: np.eye(4)[i] for i in (1, 2, 3)})
    chosen = pick(groups, {1: 0.2, 2: 0.2, 3: 1.0}, index, {1: 1, 2: 2, 3: 3}, k=2,
                  everything=[1, 2, 3])
    assert [w for w, _, _ in chosen] == [1, 2]


# --- end to end ------------------------------------------------------------------

def test_every_relationship_with_a_shape_gets_k_windows(story):
    report = build_selections(story, model_id=FAKE)
    assert report["eligible"] == report["selected"] == 2
    assert report["windows"] == 2 * K
    for raw, kind in ((ADA, "direct"), (BOB, "group")):
        assert len(picks(story, raw, kind)) == K


def test_the_fade_is_stood_for_on_its_near_side(story):
    build_selections(story, model_id=FAKE)
    rows = picks(story, ADA, "direct")
    change = [json.loads(a) for _, _, a, _ in rows if "change" in a]
    assert change, "M4 dated Ada's fade; a window before it must be picked"
    week, = {a.split(":")[1] for anchors in change for a in anchors if a.startswith("change")}
    start, = story.execute("SELECT week_start FROM changepoints WHERE week = ?",
                           (int(week),)).fetchone()
    last_ada, = story.execute("SELECT max(ts_unix) FROM messages WHERE counterpart = ?",
                              (ADA,)).fetchone()
    assert start > last_ada       # a fade: nothing after it, so only the near side
    assert all(a.endswith(":before") for anchors in change for a in anchors if a.startswith("change"))


def test_a_group_relationship_only_takes_windows_its_person_wrote_in(story):
    build_selections(story, model_id=FAKE)
    bob = person(story, BOB)
    room_first = story.execute("SELECT id FROM windows WHERE chat_kind = 'group'"
                               " ORDER BY first_ts LIMIT 1").fetchone()[0]
    assert room_first not in [w for w, *_ in picks(story, BOB, "group")]
    for window_id, *_ in picks(story, BOB, "group"):
        wrote = story.execute(
            "SELECT count(*) FROM window_messages wm JOIN person_messages pm"
            " ON pm.message_id = wm.message_id WHERE wm.window_id = ? AND pm.person_id = ?",
            (window_id, bob)).fetchone()[0]
        assert wrote > 0


def test_the_place_is_picked_and_every_label_checks_out(story):
    build_selections(story, model_id=FAKE)
    anchors = [a for _, _, a, _ in picks(story, ADA, "direct")]
    assert any("place" in json.loads(a) for a in anchors)
    findings = verify.run_checks(story, model_id=FAKE, dim=FakeEmbedder.dim)
    assert [f.name for f in findings if not f.ok and not f.advisory] == []


def test_selecting_twice_gives_the_same_picks(story):
    build_selections(story, model_id=FAKE)
    first = story.execute("SELECT * FROM selections ORDER BY 1, 2, 3").fetchall()
    build_selections(story, model_id=FAKE)
    assert story.execute("SELECT * FROM selections ORDER BY 1, 2, 3").fetchall() == first


def test_selection_refuses_windows_without_vectors(story):
    story.execute("DELETE FROM embedding_cache WHERE rowid IN (SELECT rowid FROM embedding_cache LIMIT 1)")
    with pytest.raises(MissingVectors, match="memgraph retrieve"):
        build_selections(story, model_id=FAKE)


# --- rebuilding what selections stand on --------------------------------------------

def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_rebuilding_shapes_drops_the_selections_instead_of_failing(story):
    """Selections hold a foreign key into M4's relationships, the fifth table
    to do so: without a teardown, `shape` fails outright once they exist."""
    build_selections(story, model_id=FAKE)
    build_series(story)
    assert "selections" not in tables(story) and "windows" in tables(story)
    build_shapes(story)
    build_selections(story, model_id=FAKE)
    build_shapes(story)                       # on its own, as tests and callers may
    assert "selections" not in tables(story)


def test_re_extracting_places_drops_the_selections(story):
    from memgraph.graph.ner import extract_places, load_model

    build_selections(story, model_id=FAKE)
    extract_places(story, nlp=load_model())
    assert "selections" not in tables(story)


def test_resolving_again_drops_everything_retrieval_built_but_the_cache(story):
    build_selections(story, model_id=FAKE)
    resolve(story)
    assert not tables(story) & {"selections", "windows", "window_messages"}
    assert "embedding_cache" in tables(story)


# --- the checks catch what they claim to --------------------------------------------

def failing(conn):
    return {f.name for f in verify.run_checks(conn, model_id=FAKE, dim=FakeEmbedder.dim)
            if not f.ok and not f.advisory}


def test_a_false_label_is_caught(story):
    build_selections(story, model_id=FAKE)
    story.execute("UPDATE selections SET anchors = '[\"earliest\"]' WHERE rowid ="
                  " (SELECT rowid FROM selections ORDER BY rank DESC LIMIT 1)")
    assert failing(story) == {"every window is what it is labelled"}


def test_a_change_labelled_on_the_wrong_side_is_caught(story):
    """Ada faded: the window before it cannot also be the first one after."""
    build_selections(story, model_id=FAKE)
    story.execute("UPDATE selections SET anchors = replace(anchors, ':before', ':after')"
                  " WHERE anchors LIKE '%:before%'")
    assert failing(story) == {"every window is what it is labelled"}


def test_a_window_spanning_a_silence_is_caught(story):
    """Everything else about it consistent — one stream, counts that add up —
    but a day's silence inside: two conversations passed off as one."""
    first, second = [r[0] for r in story.execute(
        "SELECT id FROM windows WHERE chat_kind = 'direct' ORDER BY first_ts LIMIT 2")]
    story.execute("UPDATE window_messages SET window_id = ?, position = 99 WHERE rowid ="
                  " (SELECT rowid FROM window_messages WHERE window_id = ? ORDER BY position"
                  " LIMIT 1)", (first, second))
    story.execute("""UPDATE windows SET
        messages = (SELECT count(*) FROM window_messages WHERE window_id = windows.id),
        from_me = (SELECT sum(m.is_from_me) FROM window_messages wm JOIN messages m
                   ON m.id = wm.message_id WHERE wm.window_id = windows.id),
        first_ts = (SELECT min(m.ts_unix) FROM window_messages wm JOIN messages m
                    ON m.id = wm.message_id WHERE wm.window_id = windows.id),
        last_ts = (SELECT max(m.ts_unix) FROM window_messages wm JOIN messages m
                   ON m.id = wm.message_id WHERE wm.window_id = windows.id)
        WHERE id IN (?, ?)""", (first, second))
    assert "each window is one conversation, in order" in failing(story)


def test_a_window_from_someone_else_is_caught(story):
    build_selections(story, model_id=FAKE)
    bob_window = story.execute("SELECT id FROM windows WHERE chat_kind = 'group'"
                               " AND id NOT IN (SELECT window_id FROM selections)").fetchone()[0]
    story.execute("UPDATE selections SET window_id = ? WHERE chat_kind = 'direct' AND rank = 7",
                  (bob_window,))
    assert "picked windows belong to their relationship, once each" in failing(story)


def test_a_relationship_left_unselected_is_caught(story):
    build_selections(story, model_id=FAKE)
    story.execute("DELETE FROM selections WHERE chat_kind = 'group'")
    assert failing(story) == {"every relationship with a shape has a selection"}


def test_a_window_crossing_conversations_is_caught(story):
    later = story.execute("SELECT id FROM windows ORDER BY first_ts DESC LIMIT 1").fetchone()[0]
    first = story.execute("SELECT id FROM windows WHERE chat_kind = 'direct'"
                          " ORDER BY first_ts LIMIT 1").fetchone()[0]
    story.execute("UPDATE window_messages SET window_id = ?, position = 99 WHERE rowid ="
                  " (SELECT rowid FROM window_messages WHERE window_id = ? LIMIT 1)", (first, later))
    assert "each window is one conversation, in order" in failing(story)


def test_a_message_left_out_of_every_window_is_caught(story):
    story.execute("DELETE FROM window_messages WHERE rowid = (SELECT max(rowid) FROM window_messages)")
    assert "every message is in a window" in failing(story)


def test_text_changed_under_a_window_is_caught(story):
    story.execute("UPDATE messages SET text = 'edited' WHERE id ="
                  " (SELECT min(id) FROM messages WHERE counterpart = ?)", (ADA,))
    assert "window hashes match their text" in failing(story)


def test_a_missing_vector_is_caught(story):
    story.execute("DELETE FROM embedding_cache WHERE rowid = (SELECT min(rowid) FROM embedding_cache)")
    assert "every window has a vector from the pinned model" in failing(story)


# --- the command ------------------------------------------------------------------

def test_retrieve_selects_verifies_and_prints_no_text(story, tmp_path, monkeypatch, capsys):
    import memgraph.db
    from memgraph.__main__ import main
    from memgraph.retrieve import embed

    story.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["retrieve"]) == 0
    out = capsys.readouterr().out
    assert "windows picked" in out and "every window is what it is labelled" in out
    assert "dinner" not in out and "toronto" not in out.lower() and ADA not in out
    assert main(["verify"]) in (0, 1)
    assert "Retrieval (M5):" in capsys.readouterr().out


def test_retrieve_before_shape_points_at_shape(tmp_path, monkeypatch, capsys):
    import memgraph.db
    from memgraph.__main__ import main
    from memgraph.retrieve import embed

    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ADA)
    add_message(conn, sender=ADA, counterpart=ADA, ts=MONDAY, text="hi")
    resolve(conn)
    for stmt in PLACE_SCHEMA:
        conn.execute(stmt)
    conn.execute("CREATE TABLE nodes (x)")    # `graph` has run; `shape` has not
    conn.commit()
    monkeypatch.setattr(embed, "Embedder", FakeEmbedder)
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["retrieve"]) == 1
    assert "memgraph shape" in capsys.readouterr().err


def test_index_is_a_matrix_of_unit_vectors(story):
    index = Index.load(story, FAKE)
    ids = list(index.row)[:3]
    s = index.similarity(ids, ids)
    assert np.allclose(np.diag(s), 1.0, atol=1e-5)
    assert np.allclose(s, s.T)


def test_session_gap_and_week_are_consistent_with_the_fixture():
    # The story's days are a day apart: each day is its own conversation.
    assert 86_400 > SESSION_GAP


# --- the owner's view ------------------------------------------------------------

def shown(conn, query):
    import io

    from memgraph.retrieve.display import show_person

    out = io.StringIO()
    found = show_person(conn, query, out)
    return found, out.getvalue()


def test_the_view_shows_each_window_whole_with_why_oldest_first(story):
    build_selections(story, model_id=FAKE)
    found, text = shown(story, "6135550123")         # Ada, by her number
    assert found == 1
    assert f"direct — faded: {K} windows picked" in text
    assert "among the first on record" in text and "last before it went quiet" in text
    assert "a place comes up" in text
    numbered = [line for line in text.splitlines() if line.startswith("  ") and ". 20" in line]
    stamps = [line.split(". ", 1)[1][:16] for line in numbered]
    assert len(stamps) == K and stamps == sorted(stamps)
    assert "you: " in text and "them: " in text
    assert "dinner plans" in text or "new job" in text   # the messages themselves


def test_in_a_group_everyone_but_you_is_named(story):
    build_selections(story, model_id=FAKE)
    _, text = shown(story, "6135550124")             # Bob
    assert "group — " in text and "in an unnamed group" in text
    assert "them: " not in text
    assert "+16135550124: " in text                  # not in Contacts: shown by number


def test_a_relationship_without_a_shape_says_why_nothing_was_picked(story):
    build_selections(story, model_id=FAKE)
    _, text = shown(story, "6135550123")
    assert "group: nothing picked — no shape (too few messages)" in text


def test_the_view_says_when_no_one_or_too_many_match(story):
    build_selections(story, model_id=FAKE)
    assert shown(story, "nobody-like-this")[0] == 0
    found, text = shown(story, "61355501")           # Ada and Bob; never you
    assert found == 2 and "be more specific" in text


def test_showing_needs_no_model_and_rebuilds_nothing(story, tmp_path, monkeypatch, capsys):
    import memgraph.db
    from memgraph.__main__ import main
    from memgraph.retrieve import model

    build_selections(story, model_id=FAKE)
    story.commit()
    before = story.execute("SELECT count(*) FROM embedding_runs").fetchone()[0]
    monkeypatch.setattr(model, "MODEL_DIR", tmp_path / "no-model")
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["retrieve", "--person", "6135550123"]) == 0
    assert "windows picked" in capsys.readouterr().out
    assert story.execute("SELECT count(*) FROM embedding_runs").fetchone()[0] == before


def test_showing_before_selecting_says_what_to_run(story, tmp_path, monkeypatch, capsys):
    import memgraph.db
    from memgraph.__main__ import main

    story.execute("DROP TABLE IF EXISTS selections")
    story.execute("CREATE TABLE nodes (x)")       # `graph` has run: retrieve is what is missing
    story.commit()
    monkeypatch.setattr(memgraph.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["retrieve", "--person", "6135550123"]) == 1
    assert "memgraph retrieve" in capsys.readouterr().err


# --- the whole chain, twice ----------------------------------------------------------

def test_the_whole_pipeline_runs_twice_with_retrieval_on_top(tmp_path):
    """Ingest, resolve, graph, shape, retrieve — then all of it again. Every
    teardown failure in this project has shown itself on the second run, with
    the layers above already in place; and re-ingesting renumbers every
    message, so the second run must also embed nothing."""
    from memgraph.db import open_memory, open_snapshot
    from memgraph.graph.build import build_graph
    from memgraph.graph.ner import extract_places, load_model
    from memgraph.ingest.pipeline import ingest
    from memgraph.sources.imessage import STYLE_DIRECT, STYLE_GROUP, IMessageSource
    from tests.fixtures.chatdb import ChatDB, ns

    db = ChatDB(tmp_path / "chat.db")
    db.handle(1, ADA)
    db.handle(2, BOB)
    db.chat(10, STYLE_DIRECT, [1])
    db.chat(20, STYLE_GROUP, [1, 2])
    for week in range(20):
        for i in range(3):
            db.message(chat=10, date=ns(MONDAY + week * WEEK + i * 60), handle=1,
                       from_me=i == 1, text=f"{TOPICS[week % 8]} back in Toronto {week} {i}")
            db.message(chat=20, date=ns(MONDAY + week * WEEK + 86_400 + i * 60), handle=2,
                       text=f"group {TOPICS[week % 8]} {week} {i}")
    path = db.done()
    mem = open_memory(tmp_path / "memory.db")
    nlp = load_model()
    for run in range(2):
        ingest(IMessageSource(open_snapshot(path)), mem)
        resolve(mem)
        extract_places(mem, nlp=nlp)
        build_graph(mem)
        build_series(mem)
        build_shapes(mem)
        build_windows(mem)
        embedded = embed_windows(mem, FakeEmbedder())
        selected = build_selections(mem, model_id=FAKE)
        assert selected["selected"] == 2 and selected["windows"] > 0, f"run {run}"
        assert embedded["embedded"] == (embedded["needed"] if run == 0 else 0), f"run {run}"
    assert failing(mem) == set()
