"""M3.4: each check must fire on the problem it names, and stay quiet otherwise."""

import json

import pytest

from conscience.graph import verify
from conscience.graph.build import build_graph
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.people import build_people
from tests.fixtures.memdb import T0, add_chat, add_handle, add_lost_sent, add_message, memory_db

ADA, BOB, ME = "+16135550123", "+16135550124", "+16135550199"


@pytest.fixture
def mem(tmp_path):
    conn = memory_db(tmp_path / "memory.db")
    add_handle(conn, ME, is_self=1)
    add_handle(conn, ADA)
    return conn


def built(conn):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    build_people(conn)
    return build_graph(conn)


def findings(conn):
    return {f.name: f for f in verify.run_checks(conn)}


def node_of(conn, raw):
    return conn.execute(
        "SELECT n.id FROM nodes n JOIN person_handles ph ON ph.person_id = n.person_id"
        " WHERE ph.key = ?", (f"tel:{raw}",)).fetchone()[0]


def test_a_clean_graph_passes_everything(mem):
    for i in range(3):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i)
    add_message(mem, counterpart=ADA, from_me=1, ts=T0 + 9)
    built(mem)
    results = findings(mem)
    assert all(f.ok for f in results.values()), [n for n, f in results.items() if not f.ok]


def test_no_graph_is_a_step_not_run_rather_than_a_failure(mem):
    only = verify.run_checks(mem)
    assert len(only) == 1 and only[0].advisory and not only[0].ok


def test_a_citation_pointing_at_no_message_fails(mem):
    """A citation that resolves to nothing is worse than none: it reads as
    verified."""
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    assert findings(mem)["every cited message exists"].ok
    mem.execute("UPDATE edges SET evidence = ?", (json.dumps([999999]),))
    broken = findings(mem)["every cited message exists"]
    assert not broken.ok and not broken.advisory


@pytest.mark.parametrize("other_is_self", [False, True])
def test_copresence_sample_always_includes_the_quiet_participant(mem, other_is_self):
    add_handle(mem, BOB)
    room = add_chat(mem, [ADA, BOB])
    for i in range(100):
        add_message(mem, sender=ADA, chat_kind="group", chat_id=room, ts=T0 + i * 10)
    quiet = add_message(mem, sender=None if other_is_self else BOB, from_me=int(other_is_self),
                        chat_kind="group", chat_id=room, ts=T0 + 1)
    built(mem)
    raw, count = mem.execute("SELECT evidence, evidence_count FROM edges WHERE type='co_present'").fetchone()
    cited = json.loads(raw)
    assert quiet in cited and len(cited) <= 20 and count == 101
    check = verify.check_copresence_evidence_covers_both_people
    assert check(mem).ok
    mem.execute("UPDATE edges SET evidence = ? WHERE type='co_present'",
                (json.dumps([mid for mid in cited if mid != quiet]),))
    assert not check(mem).ok


def test_copresence_witnesses_must_share_the_same_room(mem):
    add_handle(mem, BOB)
    rooms = [add_chat(mem, [ADA, BOB]) for _ in range(2)]
    ids = []
    for room in rooms:
        ids.append([add_message(mem, sender=raw, chat_kind="group", chat_id=room)
                    for raw in (ADA, BOB)])
    built(mem)
    mem.execute("UPDATE edges SET evidence = ? WHERE type='co_present'",
                (json.dumps([ids[0][0], ids[1][1]]),))
    assert not verify.check_copresence_evidence_covers_both_people(mem).ok


def test_a_node_whose_person_is_gone_fails(mem):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    mem.execute("PRAGMA foreign_keys = OFF")
    mem.execute("DELETE FROM persons WHERE is_self = 0")
    assert not findings(mem)["every person node is a real person"].ok


def test_an_edge_weight_that_disagrees_with_m2_fails(mem):
    """The graph may not invent traffic M2 did not count."""
    for i in range(3):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i)
    built(mem)
    assert findings(mem)["edge weights are M2's counts"].ok
    mem.execute("UPDATE edges SET weight = weight + 1 WHERE type = 'messaged'")
    assert not findings(mem)["edge weights are M2's counts"].ok


def test_a_source_that_never_named_the_owner_is_a_review_not_a_failure(tmp_path):
    """M2.4 treats a missing self as a fact about the source. `messaged` edges
    need an owner to point at, so there is simply no direction to check — and
    reporting every relationship as wrong would be the worse answer."""
    conn = memory_db(tmp_path / "no-self.db")
    add_handle(conn, ADA)
    for i in range(3):
        add_message(conn, sender=ADA, counterpart=ADA, ts=T0 + i)
    assert built(conn)["messaged"] == 0
    weights = findings(conn)["edge weights are M2's counts"]
    assert not weights.ok and weights.advisory
    assert verify.report(verify.run_checks(conn)) is True, "a review must not fail the run"


def test_a_place_nobody_named_fails(mem):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    mem.execute("INSERT INTO nodes (kind, label) VALUES ('place', 'nowhere')")
    assert not findings(mem)["every place was named by someone"].ok


def test_a_mirrored_co_presence_pair_cannot_even_be_inserted(mem):
    """Stored both ways, a pair counts twice everywhere. The schema refuses it
    outright, which is a stronger guarantee than noticing afterwards — the
    invariant stays as a second line in case that CHECK is ever relaxed."""
    import sqlite3

    add_handle(mem, BOB)
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    a, b = sorted((node_of(mem, ADA), node_of(mem, BOB)))
    mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                " evidence, evidence_count) VALUES (?, ?, 'co_present', 1, ?, ?, '[1]', 1)",
                (a, b, T0, T0))
    assert findings(mem)["co-presence is stored once"].ok
    with pytest.raises(sqlite3.IntegrityError):
        mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts,"
                    " last_ts, evidence, evidence_count)"
                    " VALUES (?, ?, 'co_present', 1, ?, ?, '[1]', 1)", (b, a, T0, T0))


def test_a_lost_side_with_no_gap_recorded_fails(mem):
    """Without the gap, an absent edge reads as an absence of contact."""
    for i in range(3):
        add_message(mem, sender=ADA, counterpart=ADA, ts=T0 + i * 60)
    add_lost_sent(mem, ts=T0 + 30)
    built(mem)
    assert findings(mem)["lost sides are written down"].ok
    mem.execute("DELETE FROM graph_gaps")
    missing = findings(mem)["lost sides are written down"]
    assert not missing.ok and not missing.advisory


def test_a_place_only_one_person_named_is_a_review_not_a_failure(mem):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    mem.execute("INSERT INTO nodes (kind, label) VALUES ('place', 'somewhere')")
    place = mem.execute("SELECT id FROM nodes WHERE label = 'somewhere'").fetchone()[0]
    mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                " evidence, evidence_count) VALUES (?, ?, 'mentions', 1, ?, ?, '[1]', 1)",
                (node_of(mem, ADA), place, T0, T0))
    thin = findings(mem)["places only one person named"]
    assert not thin.ok and thin.advisory


def test_reviews_alone_do_not_fail_the_run(mem, capsys):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    mem.execute("INSERT INTO nodes (kind, label) VALUES ('place', 'somewhere')")
    place = mem.execute("SELECT id FROM nodes WHERE label = 'somewhere'").fetchone()[0]
    mem.execute("INSERT INTO edges (source_id, target_id, type, weight, first_ts, last_ts,"
                " evidence, evidence_count) VALUES (?, ?, 'mentions', 1, ?, ?, '[1]', 1)",
                (node_of(mem, ADA), place, T0, T0))
    assert verify.report(verify.run_checks(mem)) is True


def test_a_failed_invariant_fails_the_run(mem, capsys):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0)
    built(mem)
    mem.execute("UPDATE edges SET evidence = '[999999]'")
    assert verify.report(verify.run_checks(mem)) is False
    assert "FAIL" in capsys.readouterr().out


def test_the_report_prints_no_message_text(mem, capsys):
    add_message(mem, sender=ADA, counterpart=ADA, ts=T0, text="meet me at the docks")
    built(mem)
    verify.report(verify.run_checks(mem))
    assert "docks" not in capsys.readouterr().out
