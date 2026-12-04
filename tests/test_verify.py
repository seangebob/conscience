"""M2.8: the checks must fire on the problems they name, and stay quiet otherwise."""

import pytest

from conscience.resolve import verify
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.overrides import Overrides
from conscience.resolve.people import build_people
from conscience.demo.contactsdb import ContactsDB
from tests.fixtures.memdb import T0, add_chat, add_handle, add_lost_sent, add_message, memory_db

ADA, BOB = "+16135550123", "+16135550124"
SHORTCODE = "262966"


@pytest.fixture
def mem(tmp_path):
    return memory_db(tmp_path / "memory.db")


def handle(conn, raw, *, is_self=0):
    add_handle(conn, raw, is_self=is_self)


def talk(conn, raw, count, *, from_me=0, chat_kind="direct", week=0, chat_id=None):
    for i in range(count):
        add_message(conn, sender=None if from_me else raw,
                    counterpart=raw if chat_kind == "direct" else None,
                    chat_kind=chat_kind, from_me=from_me, chat_id=chat_id,
                    ts=T0 + week * 604_800 + i)


def resolve(conn, contacts=(), overrides=None):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, list(contacts), region="CA")
    build_people(conn, overrides)


def findings(conn):
    return {f.name: f for f in verify.run_checks(conn)}


def test_a_clean_resolution_passes_everything(mem):
    handle(mem, ADA)
    handle(mem, "+16135550999", is_self=1)
    talk(mem, ADA, 5)
    resolve(mem)
    results = findings(mem)
    assert all(f.ok for f in results.values()), [f.name for f in results.values() if not f.ok]
    assert verify.report(list(results.values()), verify.coverage(mem))


def test_unmapped_handle_fails_the_invariant(mem):
    handle(mem, ADA)
    resolve(mem)
    mem.execute("DELETE FROM person_handles")
    check = findings(mem)["every handle belongs to a person"]
    assert not check.ok and not check.advisory


def test_lost_message_attribution_fails(mem):
    handle(mem, ADA)
    talk(mem, ADA, 3)
    resolve(mem)
    mem.execute("DELETE FROM person_handles WHERE key = ?", (f"tel:{ADA}",))
    check = findings(mem)["messages attributed to someone"]
    assert not check.ok and "0 of 3" in check.detail


@pytest.mark.parametrize("selves, ok, advisory", [(0, False, True), (1, True, False),
                                                 (2, False, False)])
def test_exactly_one_self(mem, selves, ok, advisory):
    handle(mem, ADA)
    for i in range(selves):
        handle(mem, f"+1613555{i:04d}", is_self=1)
    resolve(mem)
    if selves > 1:
        # two self people can only happen if the collapse breaks; simulate it
        mem.execute("UPDATE persons SET is_self = 1 WHERE is_self = 0")
    check = findings(mem)["you are exactly one person"]
    assert check.ok is ok and check.advisory is advisory


def test_anonymous_high_volume_is_flagged_for_naming(mem):
    handle(mem, ADA)
    talk(mem, ADA, verify.HIGH_VOLUME)
    resolve(mem)
    check = findings(mem)["anonymous people worth naming"]
    assert not check.ok and check.advisory and "overrides.toml" in check.fix


def test_naming_someone_clears_the_flag(mem):
    handle(mem, ADA)
    talk(mem, ADA, verify.HIGH_VOLUME)
    resolve(mem, overrides=Overrides(names={f"tel:{ADA}": "Ada"}))
    assert findings(mem)["anonymous people worth naming"].ok


def test_service_you_reply_to_is_flagged(mem):
    handle(mem, SHORTCODE)
    talk(mem, SHORTCODE, verify.REPLIES_TO_A_SERVICE, from_me=1)
    resolve(mem)
    check = findings(mem)["services you talk back to"]
    assert not check.ok and check.advisory


def test_one_way_service_traffic_is_not_flagged(mem):
    handle(mem, SHORTCODE)
    talk(mem, SHORTCODE, 50)          # received only, as a 2FA sender behaves
    resolve(mem)
    assert findings(mem)["services you talk back to"].ok


def test_unclassified_handles_are_surfaced(mem):
    handle(mem, "99999999")
    talk(mem, "99999999", 4)
    resolve(mem)
    check = findings(mem)["unclassified handles"]
    assert not check.ok and "4 message" in check.detail


def test_two_contacts_with_one_name_are_flagged(mem, tmp_path):
    book = ContactsDB(tmp_path / "book.abcddb")
    first = book.contact("uid-1", first="Ada", last="Lovelace")
    book.phone(first, ADA)
    second = book.contact("uid-2", first="Ada", last="Lovelace")
    book.phone(second, BOB)
    handle(mem, ADA)
    handle(mem, BOB)
    resolve(mem, [book.done()])
    check = findings(mem)["one name, two people"]
    assert not check.ok and "[[merge]]" in check.fix


def test_merging_the_duplicate_clears_the_flag(mem, tmp_path):
    book = ContactsDB(tmp_path / "book.abcddb")
    first = book.contact("uid-1", first="Ada", last="Lovelace")
    book.phone(first, ADA)
    second = book.contact("uid-2", first="Ada", last="Lovelace")
    book.phone(second, BOB)
    handle(mem, ADA)
    handle(mem, BOB)
    resolve(mem, [book.done()], Overrides(merges=[[f"tel:{ADA}", f"tel:{BOB}"]]))
    assert findings(mem)["one name, two people"].ok


def test_a_relationship_missing_your_side_is_flagged(mem):
    """They wrote plenty, your replies lost their recipient: shape unknown."""
    handle(mem, ADA)
    talk(mem, ADA, 25)
    add_lost_sent(mem, ts=T0 + 5)
    resolve(mem)
    flagged = findings(mem)["relationships missing your side"]
    assert not flagged.ok and flagged.advisory
    assert "1 person" in flagged.detail


def test_a_conversation_you_answered_is_not_flagged(mem):
    handle(mem, ADA)
    talk(mem, ADA, 25)
    talk(mem, ADA, 5, from_me=1)
    add_lost_sent(mem, ts=T0 + 5)
    resolve(mem)
    assert findings(mem)["relationships missing your side"].ok


def test_someone_who_barely_wrote_is_not_flagged(mem):
    """A lopsided handful of messages is not evidence of anything."""
    handle(mem, ADA)
    talk(mem, ADA, 3)
    add_lost_sent(mem, ts=T0 + 5)
    resolve(mem)
    assert findings(mem)["relationships missing your side"].ok


def test_miscounted_reciprocity_fails_the_invariant(mem):
    handle(mem, ADA)
    talk(mem, ADA, 4)
    resolve(mem)
    assert findings(mem)["reciprocity counts the real messages"].ok
    mem.execute("UPDATE person_reciprocity SET direct_received = direct_received + 1")
    broken = findings(mem)["reciprocity counts the real messages"]
    assert not broken.ok and not broken.advisory


def test_merged_handles_busy_in_the_same_week_are_flagged(mem):
    """Legitimate for two devices, and exactly what a wrong merge looks like."""
    handle(mem, ADA)
    handle(mem, BOB)
    talk(mem, ADA, 8, week=1)
    talk(mem, BOB, 8, week=1)
    resolve(mem, overrides=Overrides(merges=[[f"tel:{ADA}", f"tel:{BOB}"]]))
    check = findings(mem)["merged handles active at once"]
    assert not check.ok and check.advisory


def test_handles_used_in_different_periods_are_not_flagged(mem):
    handle(mem, ADA)
    handle(mem, BOB)
    talk(mem, ADA, 8, week=1)
    talk(mem, BOB, 8, week=40)
    resolve(mem, overrides=Overrides(merges=[[f"tel:{ADA}", f"tel:{BOB}"]]))
    assert findings(mem)["merged handles active at once"].ok


def test_messaging_yourself_is_advisory_only(mem):
    handle(mem, ADA, is_self=1)
    talk(mem, ADA, 3)
    resolve(mem)
    check = findings(mem)["your own handles are not counterparts"]
    assert not check.ok and check.advisory
    assert verify.report(list(findings(mem).values()), verify.coverage(mem)), \
        "an advisory must not fail the run"


def test_coverage_numbers(mem):
    handle(mem, ADA)
    handle(mem, BOB)
    talk(mem, ADA, 30)
    talk(mem, BOB, 10)
    resolve(mem, overrides=Overrides(names={f"tel:{ADA}": "Ada"}))
    stats = verify.coverage(mem)
    assert stats["messages"] == 40
    assert stats["with_named_people"] == 30
    assert stats["named_share"] == 0.75 and stats["top20_share"] == 1.0


def test_a_failed_invariant_fails_the_run(mem, capsys):
    """`verify` is a gate: a broken invariant must exit non-zero, not just print."""
    handle(mem, ADA)
    talk(mem, ADA, 3)
    resolve(mem)
    mem.execute("DELETE FROM person_handles")
    assert verify.report(verify.run_checks(mem), verify.coverage(mem)) is False
    assert "Invariants FAILED" in capsys.readouterr().out


def test_reviews_alone_do_not_fail_the_run(mem, capsys):
    handle(mem, ADA)
    talk(mem, ADA, verify.HIGH_VOLUME)
    resolve(mem)
    assert verify.report(verify.run_checks(mem), verify.coverage(mem)) is True
    out = capsys.readouterr().out
    assert "review" in out and "Invariants passed." in out
