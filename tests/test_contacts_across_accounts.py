"""One person's Contacts cards in more than one account: proposed, never merged on a guess.

Contacts combines cards across databases only by their unique ID; someone
saved in both iCloud and Google has two. Cards that share a handle look like
one person when they carry the same name and kind and each comes from a
different account. Even then two people with one name can share a family
number, so `resolve` never combines them: it counts them, `conscience
suggestions` lists them, and the owner confirms one with [[merge]].
"""

import io
import tomllib
from contextlib import redirect_stdout

from conscience.demo.contactsdb import ContactsDB
from conscience.resolve.overrides import parse
from conscience.resolve.people import _one_person_cards, build_people, cards_to_confirm, format_report
from tests.fixtures.memdb import add_handle
from tests.test_people import ADA, BOB, mem, people, person_of, resolve_all  # noqa: F401

ADA_EMAIL = "ada@example.com"
ADA_TEL, ADA_MAIL = f"tel:{ADA}", f"mailto:{ADA_EMAIL}"


def card(path, uid, phone=None, email=None, **name):
    book = ContactsDB(path)
    pk = book.contact(uid, **name)
    if phone:
        book.phone(pk, phone)
    if email:
        book.email(pk, email)
    return book.done()


def named(conn, key):
    return conn.execute("SELECT p.name, p.contact_id FROM persons p JOIN person_handles ph"
                        " ON ph.person_id = p.id WHERE ph.key = ?", (key,)).fetchone()


def ada_in_two_accounts(mem, tmp_path, name="Ada"):
    icloud = card(tmp_path / "icloud.abcddb", "uid-icloud", ADA, ADA_EMAIL, first=name, last="Lovelace")
    google = card(tmp_path / "google.abcddb", "uid-google", ADA, first=name, last="Lovelace")
    for h in (ADA, ADA_EMAIL):
        add_handle(mem, h)
    return resolve_all(mem, [icloud, google])


def test_the_same_name_in_two_accounts_is_proposed_not_merged(mem, tmp_path):
    report = ada_in_two_accounts(mem, tmp_path)
    assert tuple(named(mem, ADA_TEL)) == (None, None)                 # nothing merged on a guess
    assert person_of(mem, ADA_TEL) != person_of(mem, ADA_MAIL)
    assert report["contact_cards_to_confirm"] == 1 and report["shared_contact_keys"] == 1
    assert cards_to_confirm(mem) == [("Ada Lovelace", sorted([ADA_TEL, ADA_MAIL]))]
    assert "one person, to confirm     1" in format_report(report)


def test_two_people_with_one_name_in_two_accounts_stay_apart(mem, tmp_path):
    # A parent in iCloud and a child in Google, both named Ada, on the family landline.
    parent = card(tmp_path / "icloud.abcddb", "uid-parent", ADA, "parent@example.com", first="Ada")
    child = card(tmp_path / "google.abcddb", "uid-child", ADA, "child@example.com", first="Ada")
    for h in (ADA, "parent@example.com", "child@example.com"):
        add_handle(mem, h)
    resolve_all(mem, [parent, child])
    ids = {person_of(mem, k) for k in (ADA_TEL, "mailto:parent@example.com", "mailto:child@example.com")}
    assert len(ids) == 3


def printed_suggestions(mem, monkeypatch) -> str:
    import conscience.db
    from conscience import __main__ as cli
    from conscience.resolve.suggest import suggest_merges

    suggest_merges(mem)                                    # as `resolve` does
    monkeypatch.setattr(conscience.db, "open_memory", lambda _path: mem)
    out = io.StringIO()
    with redirect_stdout(out):
        assert cli.cmd_suggestions(False) == 0
    return out.getvalue()


def as_the_owner_would_paste(printed: str) -> str:
    """Every [[merge]] block, then every name line under one [name] table."""
    merges, names = [], []
    for part in printed.split(" If the same, add\n")[1:]:
        part = part.split("\n\n", 1)[0]
        block, _, name = part.rpartition("under [name]:\n")
        names.append(name.strip().splitlines()[0])
        if "[[merge]]" in block:
            merges.append("\n".join(line.strip() for line in block.splitlines()
                                    if line.strip() and line.strip() != "and"))
    return "\n\n".join(merges) + "\n\n[name]\n" + "\n".join(names) + "\n"


def apply_suggestions(mem, monkeypatch):
    toml = as_the_owner_would_paste(printed_suggestions(mem, monkeypatch))
    return build_people(mem, parse(tomllib.loads(toml)))


def test_the_suggestion_once_pasted_names_the_person(mem, tmp_path, monkeypatch):
    ada_in_two_accounts(mem, tmp_path, name='Ada "the Countess"')       # quotes survive TOML
    report = apply_suggestions(mem, monkeypatch)
    assert person_of(mem, ADA_TEL) == person_of(mem, ADA_MAIL)
    assert named(mem, ADA_TEL)[0] == 'Ada "the Countess" Lovelace'
    assert (report["people"], report["named"]) == (1, 1)
    assert report["contact_cards_to_confirm"] == 0 and cards_to_confirm(mem) == []   # confirmed


def test_a_name_without_the_merge_is_still_to_confirm(mem, tmp_path):
    ada_in_two_accounts(mem, tmp_path)
    report = build_people(mem, parse(tomllib.loads(f'[name]\n"{ADA_TEL}" = "Ada Lovelace"\n')))
    assert named(mem, ADA_TEL)[0] == "Ada Lovelace"
    assert report["contact_cards_to_confirm"] == 1 and len(cards_to_confirm(mem)) == 1


def test_cards_with_only_the_shared_number_get_a_name_not_a_merge(mem, tmp_path, monkeypatch):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, first="Ada")
    add_handle(mem, ADA)
    resolve_all(mem, [a, b])
    assert "[[merge]]" not in printed_suggestions(mem, monkeypatch)   # overrides refuse a one-key merge
    report = apply_suggestions(mem, monkeypatch)
    assert named(mem, ADA_TEL)[0] == "Ada" and report["named"] == 1


def test_cards_sharing_every_handle_are_named_once_merged(mem, tmp_path, monkeypatch):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, ADA_EMAIL, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Ada")
    for h in (ADA, ADA_EMAIL):
        add_handle(mem, h)
    resolve_all(mem, [a, b])
    report = apply_suggestions(mem, monkeypatch)
    assert person_of(mem, ADA_TEL) == person_of(mem, ADA_MAIL)
    assert named(mem, ADA_MAIL)[0] == "Ada" and (report["people"], report["named"]) == (1, 1)


def test_names_are_compared_ignoring_case_and_spacing(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada", last="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, first=" ada ", last="LOVELACE")
    add_handle(mem, ADA)
    assert resolve_all(mem, [a, b])["contact_cards_to_confirm"] == 1


def test_different_names_on_one_number_are_not_proposed(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada", last="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, first="Ada")         # a shorter name is a different name
    add_handle(mem, ADA)
    report = resolve_all(mem, [a, b])
    assert report["contact_cards_to_confirm"] == 0 and report["shared_contact_keys"] == 1
    assert cards_to_confirm(mem) == []


def test_a_card_without_a_name_is_not_proposed(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA)
    add_handle(mem, ADA)
    assert resolve_all(mem, [a, b])["contact_cards_to_confirm"] == 0


def test_two_cards_without_names_are_not_proposed(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, "first@example.com")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, "second@example.com")
    add_handle(mem, ADA)
    assert resolve_all(mem, [a, b])["contact_cards_to_confirm"] == 0


def test_a_person_and_an_organization_are_not_proposed(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, organization="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, last="Lovelace")
    add_handle(mem, ADA)
    assert resolve_all(mem, [a, b])["contact_cards_to_confirm"] == 0


def test_same_named_cards_in_one_account_are_not_proposed(mem, tmp_path):
    book = ContactsDB(tmp_path / "icloud.abcddb")
    for uid, mobile in (("uid-senior", BOB), ("uid-junior", "(613) 555-0199")):
        pk = book.contact(uid, first="Ada", last="Lovelace")
        book.phone(pk, ADA)
        book.phone(pk, mobile)
    path = book.done()
    for h in (ADA, BOB, "(613) 555-0199"):
        add_handle(mem, h)
    report = resolve_all(mem, [path])
    assert person_of(mem, f"tel:{BOB}") != person_of(mem, "tel:+16135550199")
    assert report["contact_cards_to_confirm"] == 0 and report["shared_contact_keys"] == 1


def test_a_group_reaching_two_cards_in_one_account_is_not_proposed(mem, tmp_path):
    # Two same-named cards in iCloud, each sharing a different number with one
    # Google card that has both: which of them is the Google card?
    book = ContactsDB(tmp_path / "icloud.abcddb")
    for uid, handle in (("uid-1", ADA), ("uid-2", BOB)):
        book.phone(book.contact(uid, first="Ada"), handle)
    icloud = book.done()
    book = ContactsDB(tmp_path / "google.abcddb")
    pk = book.contact("uid-g", first="Ada")
    book.phone(pk, ADA)
    book.phone(pk, BOB)
    google = book.done()
    for h in (ADA, BOB):
        add_handle(mem, h)
    assert resolve_all(mem, [icloud, google])["contact_cards_to_confirm"] == 0


def test_a_third_card_with_another_name_still_leaves_two_to_confirm(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, ADA_EMAIL, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Ada")
    c = card(tmp_path / "c.abcddb", "uid-c", ADA, first="Bob")
    add_handle(mem, ADA)
    add_handle(mem, ADA_EMAIL)
    report = resolve_all(mem, [a, b, c])
    assert report["contact_cards_to_confirm"] == 1 and report["shared_contact_keys"] == 2
    assert tuple(named(mem, ADA_MAIL)) == (None, None)


def test_cards_chaining_through_different_handles_are_one_proposal(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Ada")
    c = card(tmp_path / "c.abcddb", "uid-c", None, ADA_EMAIL, first="Ada")
    for h in (ADA, ADA_EMAIL):
        add_handle(mem, h)
    report = resolve_all(mem, [a, b, c])
    assert report["contact_cards_to_confirm"] == 1
    assert cards_to_confirm(mem) == [("Ada", sorted([ADA_TEL, ADA_MAIL]))]


def test_your_own_cards_are_not_proposed(mem, tmp_path):
    # Overrides cannot merge into your own identity, so there is nothing to confirm.
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Me")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Me")
    add_handle(mem, ADA, is_self=1)
    add_handle(mem, ADA_EMAIL)
    report = resolve_all(mem, [a, b])
    assert report["contact_cards_to_confirm"] == 0 and cards_to_confirm(mem) == []
    assert [p["is_self"] for p in people(mem).values()].count(1) == 1


def test_unrelated_people_are_not_proposed(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", BOB, first="Ada")         # same name, nothing shared
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    report = resolve_all(mem, [a, b])
    assert person_of(mem, ADA_TEL) != person_of(mem, f"tel:{BOB}")
    assert report["contact_cards_to_confirm"] == 0


def test_the_rule_on_its_own():
    by_key = {"k1": {1, 2}, "k2": {2, 3}, "k3": {4, 5}, "k4": {6}}
    names = {1: "Ada", 2: "ada", 3: "Ada", 4: "Ada", 5: "Bob", 6: None}
    kinds = dict.fromkeys(names, "person")
    sources = {c: frozenset({f"db{c}"}) for c in names}
    assert _one_person_cards(by_key, names, kinds, sources) == {1: 1, 2: 1, 3: 1, 4: 4, 5: 5, 6: 6}


def test_the_rule_needs_each_card_in_a_different_account():
    by_key = {"k1": {1, 2}, "k2": {2, 3}}
    names = dict.fromkeys((1, 2, 3), "Ada")
    kinds = dict.fromkeys(names, "person")
    apart = {1: frozenset({"a"}), 2: frozenset({"b"}), 3: frozenset({"c"})}
    assert _one_person_cards(by_key, names, kinds, apart) == {1: 1, 2: 1, 3: 1}
    one_account_twice = {**apart, 3: frozenset({"a"})}           # 1 and 3 both in account a
    assert _one_person_cards(by_key, names, kinds, one_account_twice) == {1: 1, 2: 2, 3: 3}
    unknown = {**apart, 3: frozenset()}
    assert _one_person_cards(by_key, names, kinds, unknown) == {1: 1, 2: 2, 3: 3}
