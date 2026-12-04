"""M1 ingestion against synthetic chat.db files."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from conscience.db import open_memory, open_snapshot
from conscience.ingest.pipeline import format_report, ingest, spot_check
from conscience.sources.imessage import (
    APPLE_EPOCH, STYLE_DIRECT, STYLE_GROUP, IMessageSource, apple_time_to_unix,
)
from conscience.demo.chatdb import ChatDB, ns

T0 = 1_700_000_000  # 2023-11-14T22:13:20Z
ALICE, BOB, CAROL, DAVE = 1, 2, 3, 4


@pytest.fixture
def build(tmp_path):
    """Returns (ChatDB builder, run) where run() ingests and returns (report, memory conn)."""
    db = ChatDB(tmp_path / "chat.db")
    for rowid, ident in [(ALICE, "+15550000001"), (BOB, "+15550000002"),
                         (CAROL, "carol@example.com"), (DAVE, "+15550000004")]:
        db.handle(rowid, ident)

    def run():
        source = IMessageSource(open_snapshot(db.done()))
        mem = open_memory(tmp_path / "memory.db")
        return ingest(source, mem), mem

    return db, run


def row(mem, mid):
    """A message by its id in the *source* (chat.db ROWID), with chat_id
    translated back to the source's chat id so tests read naturally."""
    mem.row_factory = sqlite3.Row
    found = mem.execute(
        "SELECT m.*, CAST((SELECT c.source_id FROM chats c WHERE c.id = m.chat_id) AS INTEGER)"
        " AS source_chat_id FROM messages m WHERE m.source_id = ?", (str(mid),)).fetchone()
    if found is None:
        return None
    # chat_id reads as the source's chat id, so tests can name the chats they built.
    return {**dict(found), "chat_id": found["source_chat_id"]}


def misses(mem, mid):
    return {r[0] for r in mem.execute(
        "SELECT reason FROM ingest_misses WHERE source_id = ?", (str(mid),))}


def chat_pk(mem, source_chat_id):
    return mem.execute("SELECT id FROM chats WHERE source_id = ?", (str(source_chat_id),)).fetchone()[0]


# --- timestamps -------------------------------------------------------------

@pytest.mark.parametrize("raw, unix", [
    (ns(T0), T0),                           # modern: nanoseconds since 2001
    (T0 - APPLE_EPOCH, T0),                 # legacy: seconds since 2001
    (0, APPLE_EPOCH),
    (100_000_000_001, APPLE_EPOCH + 100),   # just past the boundary: read as ns
])
def test_apple_time(raw, unix):
    assert apple_time_to_unix(raw) == unix


def test_both_epochs_ingest_to_the_same_instant(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    a = db.message(chat=10, date=ns(T0), handle=ALICE, text="new")
    b = db.message(chat=10, date=T0 - APPLE_EPOCH, handle=ALICE, text="old")
    _, mem = run()
    assert row(mem, a)["ts_unix"] == row(mem, b)["ts_unix"] == T0
    assert row(mem, a)["ts_utc"] == "2023-11-14T22:13:20Z"


# --- what counts as a message ------------------------------------------------

def test_tapbacks_and_system_items_are_skipped(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    keep = db.message(chat=10, date=ns(T0), handle=ALICE, text="hi")
    tap = db.message(chat=10, date=ns(T0 + 1), handle=ALICE, text="Loved “hi”", assoc=2000)
    sysitem = db.message(chat=10, date=ns(T0 + 2), handle=ALICE, item_type=1)
    report, mem = run()
    assert row(mem, keep) and not row(mem, tap) and not row(mem, sysitem)
    assert report["skipped_tapbacks"] == 1 and report["skipped_system_items"] == 1


# --- text ----------------------------------------------------------------------

def test_text_column_preferred(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE, text="column", blob_text="blob")
    _, mem = run()
    assert (row(mem, m)["text"], row(mem, m)["text_source"]) == ("column", "text")


@pytest.mark.parametrize("empty", [None, ""])
def test_blob_used_when_column_empty(build, empty):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE, text=empty, blob_text="only in blob 🎉")
    _, mem = run()
    assert (row(mem, m)["text"], row(mem, m)["text_source"]) == ("only in blob 🎉", "attributedBody")
    assert not misses(mem, m)


def test_attachment_placeholder_is_not_text_and_not_a_miss(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE, text="￼", blob_text="￼", attachment=True)
    _, mem = run()
    assert row(mem, m)["text"] is None and row(mem, m)["text_source"] == "none"
    assert not misses(mem, m)


def test_attachment_with_caption_keeps_caption(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE, text="￼look at this", attachment=True)
    _, mem = run()
    assert row(mem, m)["text"] == "look at this"


def test_undecodable_blob_is_logged(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE, blob=b"\x04\x0bstreamtypedgarbage")
    _, mem = run()
    assert misses(mem, m) == {"decode_failed", "no_text"}


def test_textless_message_without_attachment_is_a_miss(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=ALICE)
    _, mem = run()
    assert misses(mem, m) == {"no_text"}


# --- chats: kind, counterpart, members --------------------------------------------

def test_direct_and_group_from_style(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.chat(20, STYLE_GROUP, [ALICE, BOB, CAROL], name="trip")
    d = db.message(chat=10, date=ns(T0), handle=ALICE, text="a")
    g = db.message(chat=20, date=ns(T0), handle=BOB, text="b", roomname="chat20")
    _, mem = run()
    assert (row(mem, d)["chat_kind"], row(mem, d)["counterpart"]) == ("direct", "+15550000001")
    assert (row(mem, g)["chat_kind"], row(mem, g)["counterpart"]) == ("group", None)


def test_unknown_style_falls_back_to_member_count(build):
    db, run = build
    db.chat(10, 0, [ALICE])
    db.chat(20, 0, [ALICE, BOB])
    d = db.message(chat=10, date=ns(T0), handle=ALICE, text="a")
    g = db.message(chat=20, date=ns(T0), handle=BOB, text="b")
    _, mem = run()
    assert row(mem, d)["chat_kind"] == "direct" and row(mem, g)["chat_kind"] == "group"


def test_sent_direct_message_counterpart_is_the_chat_member(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), from_me=True, text="yo")
    _, mem = run()
    r = row(mem, m)
    assert (r["sender"], r["counterpart"], r["is_from_me"]) == (None, "+15550000001", 1)


def test_sent_direct_message_with_multiple_members_uses_chat_identifier(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE, BOB], identifier="+15550000001")
    m = db.message(chat=10, date=ns(T0), from_me=True, text="yo")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_kind"], r["counterpart"]) == ("direct", "+15550000001")
    assert "unknown_recipient" not in misses(mem, m)


def test_all_group_participants_including_those_who_left(build):
    """chat_handle_join lists current members only; past posters must not vanish."""
    db, run = build
    db.chat(20, STYLE_GROUP, [ALICE, BOB])  # DAVE left
    db.message(chat=20, date=ns(T0), handle=DAVE, text="bye all", roomname="chat20")
    report, mem = run()
    members = dict(mem.execute("SELECT handle, is_current FROM chat_members WHERE chat_id = ?",
                               (chat_pk(mem, 20),)))
    assert members == {"+15550000001": 1, "+15550000002": 1, "+15550000004": 0}
    assert report["former_members_added"] == 1


# --- messages that lost their chat link --------------------------------------------

def test_orphan_received_direct_is_inferred_from_sender(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=None, date=ns(T0), handle=ALICE, text="lost link")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_id"], r["chat_link"], r["chat_kind"], r["counterpart"]) == (10, "inferred", "direct", "+15550000001")


def test_orphan_inference_prefers_matching_service(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE], service="iMessage")
    db.chat(11, STYLE_DIRECT, [ALICE], service="SMS")
    m = db.message(chat=None, date=ns(T0), handle=ALICE, text="sms", service="SMS")
    _, mem = run()
    assert row(mem, m)["chat_id"] == 11


def test_orphan_with_ambiguous_chat_stays_unlinked_but_keeps_counterpart(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.chat(11, STYLE_DIRECT, [ALICE])
    m = db.message(chat=None, date=ns(T0), handle=ALICE, text="which one")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_id"], r["chat_link"], r["counterpart"]) == (None, "unlinked", "+15550000001")
    assert not misses(mem, m)


def test_orphan_sender_without_direct_chat_keeps_counterpart(build):
    db, run = build
    m = db.message(chat=None, date=ns(T0), handle=CAROL, text="no chat on record")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_kind"], r["chat_link"], r["counterpart"]) == ("direct", "unlinked", "carol@example.com")


def test_orphan_group_message_resolved_by_room_name(build):
    db, run = build
    db.chat(20, STYLE_GROUP, [ALICE, BOB], identifier="chat777")
    m = db.message(chat=None, date=ns(T0), handle=BOB, text="group orphan", roomname="chat777")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_id"], r["chat_link"], r["chat_kind"]) == (20, "inferred", "group")


def test_orphan_sent_message_has_unknown_recipient(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=None, date=ns(T0), from_me=True, text="to whom?")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_kind"], r["counterpart"]) == ("direct", None)
    assert misses(mem, m) == {"unknown_recipient"}


def test_message_in_two_chats_is_flagged_and_not_linked_arbitrarily(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.chat(11, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, extra_chats=(11,), date=ns(T0), handle=ALICE, text="dup")
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_id"], r["chat_link"], r["chat_kind"], r["counterpart"]) == (
        None, "unlinked", "direct", "+15550000001"
    )
    assert "multi_chat" in misses(mem, m)


def test_message_in_direct_and_group_chat_uses_room_name(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.chat(20, STYLE_GROUP, [ALICE, BOB], identifier="group20")
    m = db.message(
        chat=20, extra_chats=(10,), date=ns(T0), handle=ALICE,
        text="dup", roomname="group20",
    )
    _, mem = run()
    r = row(mem, m)
    assert (r["chat_id"], r["chat_link"], r["chat_kind"], r["counterpart"]) == (
        20, "inferred", "group", None
    )
    assert "multi_chat" in misses(mem, m)


def test_received_message_without_sender_is_skipped_and_logged(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    m = db.message(chat=10, date=ns(T0), handle=0, text="who?")
    report, mem = run()
    assert row(mem, m) is None and misses(mem, m) == {"unknown_sender"}


# --- report, idempotency, atomicity ---------------------------------------------

def test_report_counts_and_coverage(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    for i in range(9):
        db.message(chat=10, date=ns(T0 + i), handle=ALICE, text=f"m{i}")
    db.message(chat=10, date=ns(T0 + 9), handle=ALICE)  # no text
    db.message(chat=10, date=ns(T0 + 10), handle=ALICE, attachment=True)  # excluded from coverage
    report, mem = run()
    assert report["messages"] == 11 and report["textable_messages"] == 10
    assert report["text_coverage"] == 0.9
    assert "FAIL" in format_report(report)
    stored = json.loads(mem.execute("SELECT report FROM ingest_runs").fetchone()[0])
    assert stored["messages"] == 11


def test_sources_may_be_given_one_at_a_time_in_a_list_or_as_a_generator(build, tmp_path):
    """A generator is the natural shape once sources come from configuration."""
    db, _ = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="hi")
    path = db.done()

    def source():
        return IMessageSource(open_snapshot(path))

    for i, arg in enumerate([source(), [source()], (source() for _ in range(1))]):
        mem = open_memory(tmp_path / f"memory{i}.db")
        report = ingest(arg, mem)
        assert report["messages"] == 1
        assert report["sources"] == ["imessage_mac"]


def test_rerun_rebuilds_without_duplicates(build, tmp_path):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="once")
    first, _ = run()
    second = ingest(IMessageSource(open_snapshot(tmp_path / "chat.db")),
                    open_memory(tmp_path / "memory.db"))
    mem = open_memory(tmp_path / "memory.db")
    assert first["messages"] == second["messages"] == 1
    assert mem.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    assert mem.execute("SELECT count(*) FROM ingest_runs").fetchone()[0] == 2


def test_failed_run_leaves_previous_tables_intact(build, tmp_path):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="keep me")
    run()
    broken = tmp_path / "broken.db"
    sqlite3.connect(broken).execute("CREATE TABLE chat (x)").connection.close()
    with pytest.raises(sqlite3.OperationalError):
        ingest(IMessageSource(open_snapshot(broken)), open_memory(tmp_path / "memory.db"))
    mem = open_memory(tmp_path / "memory.db")
    assert mem.execute("SELECT text FROM messages").fetchone()[0] == "keep me"


def test_spot_check_spans_years(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    for year_offset in range(3):
        for i in range(5):
            db.message(chat=10, date=ns(T0 + year_offset * 366 * 86400 + i), handle=ALICE, text=f"y{year_offset}-{i}")
    _, mem = run()
    picked = spot_check(mem, n=6, seed=1)
    assert len(picked) == 6
    assert len({r["ts_utc"][:4] for r in picked}) == 3
    assert [r["ts_unix"] for r in picked] == sorted(r["ts_unix"] for r in picked)


def test_the_same_seed_gives_the_same_sample(build):
    """A seed that does not guarantee the same rows twice guarantees nothing.
    The shuffle is seeded; what goes into it has to be ordered too, because
    row order without ORDER BY is SQLite's choice, not ours."""
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    for i in range(40):
        db.message(chat=10, date=ns(T0 + i * 86_400), handle=ALICE, text=f"m{i}")
    _, mem = run()
    first = [r["id"] for r in spot_check(mem, n=8, seed=7)]
    second = [r["id"] for r in spot_check(mem, n=8, seed=7)]
    assert first == second and len(first) == 8


def test_spot_check_fills_sample_when_years_are_uneven(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="sparse year")
    for i in range(9):
        db.message(
            chat=10, date=ns(T0 + 366 * 86400 + i),
            handle=ALICE, text=f"dense year {i}",
        )
    _, mem = run()
    picked = spot_check(mem, n=10, seed=1)
    assert len(picked) == 10
    assert len({r["ts_utc"][:4] for r in picked}) == 2


# --- end to end through the CLI ------------------------------------------------------

def test_cli_ingest_end_to_end(build, tmp_path):
    db, _ = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="hello")
    snap = tmp_path / "data" / "snapshots"
    snap.mkdir(parents=True)
    db.done().rename(snap / "chat.db")
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path / "data")}
    result = subprocess.run([sys.executable, "-m", "conscience", "ingest"], env=env,
                            capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent)
    assert result.returncode == 0, result.stderr
    assert "messages ingested" in result.stdout and "PASS" in result.stdout
    assert "hello" not in result.stdout, "ingest output must never contain message text"
    assert (tmp_path / "data" / "memory.db").exists()


def test_cli_missing_snapshot_has_friendly_error(tmp_path):
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path / "missing")}
    result = subprocess.run(
        [sys.executable, "-m", "conscience", "ingest"], env=env,
        capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
    )
    assert result.returncode == 1
    assert "Run scripts/snapshot.sh first" in result.stderr
    assert "Traceback" not in result.stderr


def test_cli_spot_check_before_ingest_has_friendly_error(tmp_path):
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(tmp_path / "empty")}
    result = subprocess.run(
        [sys.executable, "-m", "conscience", "spot-check"], env=env,
        capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
    )
    assert result.returncode == 1
    assert "python -m conscience ingest" in result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("error, step", [
    ("no such table: messages", "ingest"),
    ("no such table: person_messages", "resolve"),
    ("no such table: handle_keys", "resolve"),
    ("no such table: place_candidates", "graph"),
    ("no such table: nodes", "graph"),
    ("no such table: main.edges", "graph"),
    ("no such table: relationships", "shape"),
    ("no such table: changepoints", "shape"),
])
def test_a_missing_table_names_the_step_that_builds_it(error, step):
    from conscience.__main__ import missing_step
    assert missing_step(error) == step


def test_places_after_resolve_points_at_graph_not_back_at_resolve(build, tmp_path):
    """`resolve` clears extracted places. Telling the user to run `resolve`
    again — which is what this said — clears them again: the advice looped."""
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="hi")
    data = tmp_path / "data"
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data)}
    (data / "snapshots").mkdir(parents=True)
    db.done().rename(data / "snapshots" / "chat.db")
    repo = Path(__file__).resolve().parent.parent
    for command in ("ingest", "resolve"):
        subprocess.run([sys.executable, "-m", "conscience", command], env=env,
                       capture_output=True, text=True, cwd=repo, check=True)
    result = subprocess.run([sys.executable, "-m", "conscience", "places"], env=env,
                            capture_output=True, text=True, cwd=repo)
    assert result.returncode == 1
    assert "conscience graph" in result.stderr
    assert "conscience resolve" not in result.stderr.split("—")[0]
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("done, command, expected", [
    ((), ["people"], "ingest"),
    ((), ["places"], "ingest"),
    ((), ["verify"], "ingest"),
    ((), ["shape", "--list"], "ingest"),
    (("ingest",), ["places"], "resolve"),
    (("ingest",), ["shape", "--list"], "resolve"),
    (("ingest",), ["shape"], "resolve"),
    (("ingest", "resolve"), ["places"], "graph"),
    (("ingest", "resolve"), ["shape", "--list"], "shape"),
])
def test_advice_names_the_first_step_not_yet_run(build, tmp_path, done, command, expected):
    """The missing table names the layer that builds it, but that layer may
    itself be missing its inputs. Pointing at `graph` when nothing has been
    ingested sends the user to a step that fails at once."""
    db, _ = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    db.message(chat=10, date=ns(T0), handle=ALICE, text="hi")
    data = tmp_path / "data"
    (data / "snapshots").mkdir(parents=True)
    db.done().rename(data / "snapshots" / "chat.db")
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data)}
    repo = Path(__file__).resolve().parent.parent
    for step in done:
        subprocess.run([sys.executable, "-m", "conscience", step], env=env,
                       capture_output=True, text=True, cwd=repo, check=True)
    result = subprocess.run([sys.executable, "-m", "conscience", *command], env=env,
                            capture_output=True, text=True, cwd=repo)
    assert result.returncode == 1 and "Traceback" not in result.stderr
    assert f"conscience {expected}`" in result.stderr, result.stderr


@pytest.mark.parametrize("attachment_only", [False, True], ids=["empty", "attachment-only"])
def test_cli_ingest_without_textable_messages_is_success(tmp_path, attachment_only):
    data = tmp_path / "data"
    snap = data / "snapshots"
    snap.mkdir(parents=True)
    db = ChatDB(snap / "chat.db")
    if attachment_only:
        db.handle(ALICE, "+15550000001")
        db.chat(10, STYLE_DIRECT, [ALICE])
        db.message(chat=10, date=ns(T0), handle=ALICE, attachment=True)
    db.done()
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(data)}
    result = subprocess.run(
        [sys.executable, "-m", "conscience", "ingest"], env=env,
        capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent,
    )
    assert result.returncode == 0, result.stderr
    assert "text coverage (non-attachment): n/a" in result.stdout
    assert "target >= 98%: N/A" in result.stdout


def test_an_undated_message_is_skipped_logged_and_kept_out_of_the_timeline(build):
    db, run = build
    db.chat(10, STYLE_DIRECT, [ALICE])
    undated = db.message(chat=10, date=None, handle=ALICE, text="when was this?")
    dated = db.message(chat=10, date=ns(T0), handle=ALICE, text="now")
    report, mem = run()
    assert row(mem, undated) is None and misses(mem, undated) == {"no_timestamp"}
    assert row(mem, dated) is not None
    assert mem.execute("SELECT min(ts_unix) FROM messages").fetchone()[0] == T0
    assert report["skipped_no_timestamp"] == 1
    assert "undated, skipped           1" in format_report(report)
