"""M2.6: merge candidates are proposals with evidence, never automatic merges."""

import json

import pytest

from conscience.db import open_memory, open_snapshot
from conscience.ingest.pipeline import ingest
from conscience.resolve.contacts import load_contacts
from conscience.resolve.handles import resolve_handles
from conscience.resolve.overrides import Overrides
from conscience.resolve.people import build_people
from conscience.resolve.suggest import DAY, Profile, _profiles, report, score_pair, suggest_merges
from conscience.sources.imessage import IMessageSource, STYLE_DIRECT, STYLE_GROUP
from conscience.demo.chatdb import ChatDB, ns

YEAR = 365 * 86_400
T2023 = 1_700_000_000                 # Nov 2023
T2024 = T2023 + YEAR                  # Nov 2024

EMAIL = "someone@icloud.com"
PHONE = "+16135550123"
FRIEND_A, FRIEND_B, FRIEND_C = "+16135550201", "+16135550202", "+16135550203"


class World:
    """A synthetic history, resolved end to end."""

    def __init__(self, tmp_path):
        self.db = ChatDB(tmp_path / "chat.db")
        self.tmp = tmp_path
        self.ids = {}
        self.next_chat = 1

    def person(self, raw):
        if raw not in self.ids:
            self.ids[raw] = len(self.ids) + 1
            self.db.handle(self.ids[raw], raw)
        return self.ids[raw]

    def group(self, members, name="group"):
        chat = self.next_chat
        self.next_chat += 1
        self.db.chat(chat, STYLE_GROUP, [self.person(m) for m in members],
                     identifier=f"chat{chat}", name=name)
        return chat

    def direct(self, member):
        chat = self.next_chat
        self.next_chat += 1
        self.db.chat(chat, STYLE_DIRECT, [self.person(member)], identifier=member)
        return chat

    def talk(self, chat, sender, start, count, group=False):
        for i in range(count):
            self.db.message(chat=chat, date=ns(start + i * 3600), handle=self.person(sender),
                            text=f"m{i}", roomname=f"chat{chat}" if group else None)

    def resolve(self, overrides=None):
        mem = open_memory(self.tmp / "memory.db")
        ingest(IMessageSource(open_snapshot(self.db.done())), mem)
        resolve_handles(mem, default_region="CA")
        load_contacts(mem, [], region="CA")
        build_people(mem, overrides)
        self.mem = mem
        return suggest_merges(mem)


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_shared_social_circle_and_handoff_make_a_candidate(world):
    """The email handle goes quiet in one circle; a phone handle appears in it."""
    old = world.group([EMAIL, FRIEND_A, FRIEND_B], "old crew")
    new = world.group([PHONE, FRIEND_A, FRIEND_B], "same crew, new number")
    world.talk(old, EMAIL, T2023, 60, group=True)
    world.talk(new, PHONE, T2023 + 100 * 86_400, 60, group=True)   # switched ~3 months later

    suggestions = world.resolve()
    assert len(suggestions) == 1
    top = suggestions[0]
    assert (top.email_key, top.candidate_key) == (f"mailto:{EMAIL}", f"tel:{PHONE}")
    assert any("social circle" in e for e in top.evidence)
    assert any("does not overlap" in e for e in top.evidence)
    assert top.score >= 3


def test_people_active_in_the_same_group_are_never_proposed(world):
    """Two handles posting in one chat in the same period are two people.

    Everything else here points the other way — shared circle, heavy traffic —
    so only the disqualifier can keep them apart.
    """
    shared = world.group([EMAIL, PHONE, FRIEND_A, FRIEND_B])
    world.talk(shared, EMAIL, T2023, 60, group=True)
    world.talk(shared, PHONE, T2023 + 86_400, 60, group=True)   # same period
    assert world.resolve() == []


def test_handle_switch_inside_one_group_is_evidence(world):
    """Same chat, but one stops exactly when the other starts."""
    chat = world.group([EMAIL, PHONE, FRIEND_A])
    world.talk(chat, EMAIL, T2023, 30, group=True)
    world.talk(chat, PHONE, T2023 + 100 * 86_400, 30, group=True)

    suggestions = world.resolve()
    assert len(suggestions) == 1
    assert any("handoff across" in e for e in suggestions[0].evidence)


def test_a_gap_too_long_to_be_a_switch_is_not_counted(world):
    """A year apart is a coincidence, not a handle switch — the circle still counts."""
    old = world.group([EMAIL, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 60, group=True)
    world.talk(new, PHONE, T2024, 60, group=True)
    suggestions = world.resolve()
    assert len(suggestions) == 1
    assert not any("does not overlap" in e for e in suggestions[0].evidence)


def test_timing_alone_is_not_enough(world):
    """Unrelated people also stop and start; timing without a shared circle proves nothing.

    The gap here is well inside the handoff window and both handles are busy,
    which would score 2 if timing counted on its own.
    """
    a = world.direct(EMAIL)
    b = world.direct(PHONE)
    world.talk(a, EMAIL, T2023, 60)
    world.talk(b, PHONE, T2023 + 30 * 86_400, 60)
    assert world.resolve() == [], "no shared circle, no candidate"


def test_quiet_handles_are_left_alone(world):
    """Below a handful of messages any pattern is noise."""
    old = world.group([EMAIL, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 3, group=True)
    world.talk(new, PHONE, T2024, 3, group=True)
    assert world.resolve() == []


def test_named_contacts_are_not_candidates(world, tmp_path):
    """An email Contacts already resolved needs no suggestion."""
    from conscience.demo.contactsdb import ContactsDB

    old = world.group([EMAIL, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 60, group=True)
    world.talk(new, PHONE, T2024, 60, group=True)

    book = ContactsDB(tmp_path / "book.abcddb")
    pk = book.contact("uid-1", first="Known", last="Person")
    book.email(pk, EMAIL)

    mem = open_memory(tmp_path / "memory.db")
    ingest(IMessageSource(open_snapshot(world.db.done())), mem)
    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [book.done()], region="CA")
    build_people(mem)
    assert suggest_merges(mem) == []


def test_suggestions_are_stored_and_nothing_is_merged(world):
    old = world.group([EMAIL, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 60, group=True)
    world.talk(new, PHONE, T2024, 60, group=True)
    suggestions = world.resolve()

    stored = world.mem.execute(
        "SELECT email_key, candidate_key, evidence_message_ids FROM merge_suggestions"
    ).fetchall()
    assert [(r[0], r[1]) for r in stored] == [
        (s.email_key, s.candidate_key) for s in suggestions
    ]
    valid_ids = {r[0] for r in world.mem.execute("SELECT id FROM messages")}
    for row, suggestion in zip(stored, suggestions):
        persisted_ids = json.loads(row[2])
        assert persisted_ids == suggestion.evidence_message_ids
        assert persisted_ids and set(persisted_ids) <= valid_ids

    email_person = world.mem.execute(
        "SELECT person_id FROM person_handles WHERE key = ?", (f"mailto:{EMAIL}",)).fetchone()[0]
    phone_person = world.mem.execute(
        "SELECT person_id FROM person_handles WHERE key = ?", (f"tel:{PHONE}",)).fetchone()[0]
    assert email_person != phone_person, "a suggestion must never merge anything by itself"

    summary = report(world.mem, suggestions)
    assert summary["with_candidates"] == 1 and summary["suggestions"] == 1


def test_rerun_replaces_previous_suggestions(world):
    old = world.group([EMAIL, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 60, group=True)
    world.talk(new, PHONE, T2024, 60, group=True)
    world.resolve()
    suggest_merges(world.mem)
    assert world.mem.execute("SELECT count(*) FROM merge_suggestions").fetchone()[0] == 1


def test_every_unresolved_email_handle_gets_a_profile(world):
    other_email = "other@icloud.com"
    old = world.group([EMAIL, other_email, FRIEND_A, FRIEND_B])
    new = world.group([PHONE, FRIEND_A, FRIEND_B])
    world.talk(old, EMAIL, T2023, 10, group=True)
    world.talk(old, other_email, T2023 + 10 * 3600, 10, group=True)
    world.talk(new, PHONE, T2023 + 30 * 86_400, 20, group=True)

    suggestions = world.resolve(Overrides(merges=[[
        f"mailto:{EMAIL}", f"mailto:{other_email}",
    ]]))

    assert {s.email_key for s in suggestions} == {
        f"mailto:{EMAIL}", f"mailto:{other_email}",
    }
    assert report(world.mem, suggestions)["unnamed_email_handles"] == 2


def test_organizations_are_excluded_from_social_circles(world):
    chat = world.group([EMAIL, "VERIFY", FRIEND_A])
    world.talk(chat, EMAIL, T2023, 10, group=True)
    world.resolve()

    email = next(p for p in _profiles(world.mem) if p.key == f"mailto:{EMAIL}")
    kinds = dict(world.mem.execute("SELECT id, kind FROM persons"))
    assert email.circle
    assert {kinds[person_id] for person_id in email.circle} == {"person"}


def test_candidate_ids_do_not_reduce_social_circle_overlap():
    email = Profile(
        1, "mailto:someone@example.com", "email", None,
        messages=10, first_ts=0, last_ts=100, circle={2, 3},
    )
    phone = Profile(
        2, "tel:+16135550123", "phone", None,
        messages=10, first_ts=0, last_ts=100, circle={1, 3},
    )

    score, evidence = score_pair(email, phone, {})

    assert score == 2
    assert any("same social circle: 100%" in item for item in evidence)


def test_email_already_merged_with_phone_is_not_suggested(world):
    chat = world.group([EMAIL, PHONE, FRIEND_A])
    world.talk(chat, EMAIL, T2023, 10, group=True)
    world.talk(chat, PHONE, T2023 + 30 * 86_400, 10, group=True)

    suggestions = world.resolve(Overrides(merges=[[
        f"mailto:{EMAIL}", f"tel:{PHONE}",
    ]]))

    assert suggestions == []
    assert report(world.mem, suggestions)["unnamed_email_handles"] == 0


def test_same_group_handoff_beyond_max_gap_is_not_evidence():
    email = Profile(1, "mailto:e@example.com", "email", None, messages=10,
                    first_ts=0, last_ts=10, group_chats={1})
    phone = Profile(2, "tel:+16135550123", "phone", None, messages=10,
                    first_ts=200 * DAY, last_ts=200 * DAY + 10, group_chats={1})
    windows = {(1, 1): (0, 10), (2, 1): (200 * DAY, 200 * DAY + 10)}

    assert score_pair(email, phone, windows) == (0, [])


def test_same_group_handoff_score_is_capped_across_chats():
    email = Profile(1, "mailto:e@example.com", "email", None, messages=10,
                    first_ts=0, last_ts=10, group_chats={1, 2})
    phone = Profile(2, "tel:+16135550123", "phone", None, messages=10,
                    first_ts=10 * DAY, last_ts=10 * DAY + 10, group_chats={1, 2})
    windows = {
        (1, 1): (0, 10), (2, 1): (10 * DAY, 10 * DAY + 10),
        (1, 2): (0, 10), (2, 2): (10 * DAY, 10 * DAY + 10),
    }

    score, evidence = score_pair(email, phone, windows)

    assert score == 3
    assert evidence.count(
        "handoff across 2 shared group chat(s), closest activity 10 days apart"
    ) == 1


def test_missing_group_window_does_not_disqualify_circle_evidence():
    email = Profile(1, "mailto:e@example.com", "email", None, messages=10,
                    first_ts=0, last_ts=100, group_chats={1}, circle={2, 3})
    phone = Profile(2, "tel:+16135550123", "phone", None, messages=10,
                    first_ts=0, last_ts=100, group_chats={1}, circle={1, 3})

    score, evidence = score_pair(email, phone, {(1, 1): (0, 100)})

    assert score == 2
    assert any("100%" in item for item in evidence)
