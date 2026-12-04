"""One person's Contacts cards in more than one account become one named person.

Contacts combines cards across databases only by their unique ID; someone
saved in both iCloud and Google has two. Cards that share a handle are one
person when, and only when, they carry the same name and kind and each comes
from a different account. Anything else stays as it was: the shared handle is
left anonymous and reported.
"""

from conscience.demo.contactsdb import ContactsDB
from conscience.resolve.people import _one_person_cards, format_report
from tests.fixtures.memdb import add_handle
from tests.test_people import ADA, BOB, mem, people, person_of, resolve_all  # noqa: F401

ADA_EMAIL = "ada@example.com"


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


def test_the_same_person_in_two_accounts_is_one_named_person(mem, tmp_path):
    icloud = card(tmp_path / "icloud.abcddb", "uid-icloud", ADA, ADA_EMAIL, first="Ada", last="Lovelace")
    google = card(tmp_path / "google.abcddb", "uid-google", "(613) 555-0123", first="Ada", last="Lovelace")
    for h in (ADA, ADA_EMAIL):
        add_handle(mem, h)
    report = resolve_all(mem, [icloud, google])

    assert person_of(mem, f"tel:{ADA}") == person_of(mem, f"mailto:{ADA_EMAIL}")
    assert named(mem, f"tel:{ADA}")[0] == "Ada Lovelace"
    assert report["combined_contact_cards"] == 1 and report["shared_contact_keys"] == 0
    assert (report["people"], report["named"]) == (1, 1)
    assert "Contact cards combined          1" in format_report(report)


def test_names_are_compared_ignoring_case_and_spacing(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada", last="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, first=" ada ", last="LOVELACE")
    add_handle(mem, ADA)
    report = resolve_all(mem, [a, b])
    assert named(mem, f"tel:{ADA}")[0] is not None and report["combined_contact_cards"] == 1


def test_different_names_on_one_number_stay_anonymous(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada", last="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, first="Ada")         # a shorter name is a different name
    add_handle(mem, ADA)
    report = resolve_all(mem, [a, b])
    assert tuple(named(mem, f"tel:{ADA}")) == (None, None)
    assert report["combined_contact_cards"] == 0 and report["shared_contact_keys"] == 1


def test_a_card_without_a_name_is_not_combined(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA)
    add_handle(mem, ADA)
    report = resolve_all(mem, [a, b])
    assert tuple(named(mem, f"tel:{ADA}")) == (None, None) and report["combined_contact_cards"] == 0


def test_a_person_and_an_organization_are_not_combined(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, organization="Lovelace")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, last="Lovelace")
    add_handle(mem, ADA)
    report = resolve_all(mem, [a, b])
    assert report["combined_contact_cards"] == 0 and report["shared_contact_keys"] == 1


def test_a_third_card_with_another_name_keeps_the_number_ambiguous(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, ADA_EMAIL, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Ada")
    c = card(tmp_path / "c.abcddb", "uid-c", ADA, first="Bob")
    add_handle(mem, ADA)
    add_handle(mem, ADA_EMAIL)
    report = resolve_all(mem, [a, b, c])
    assert tuple(named(mem, f"tel:{ADA}")) == (None, None)        # Ada's two cards, or Bob's?
    assert named(mem, f"mailto:{ADA_EMAIL}")[0] == "Ada"            # only Ada's cards have the email
    assert report["combined_contact_cards"] == 1 and report["shared_contact_keys"] == 1


def test_cards_chain_through_different_handles(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Ada")
    c = card(tmp_path / "c.abcddb", "uid-c", None, ADA_EMAIL, first="Ada")
    for h in (ADA, ADA_EMAIL):
        add_handle(mem, h)
    report = resolve_all(mem, [a, b, c])
    assert person_of(mem, f"tel:{ADA}") == person_of(mem, f"mailto:{ADA_EMAIL}")
    assert report["combined_contact_cards"] == 2
    lowest = mem.execute("SELECT min(id) FROM contacts").fetchone()[0]
    assert named(mem, f"tel:{ADA}")[1] == lowest


def test_your_own_card_in_two_accounts_still_names_you(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Me")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, ADA_EMAIL, first="Me")
    add_handle(mem, ADA, is_self=1)
    add_handle(mem, ADA_EMAIL)
    resolve_all(mem, [a, b])
    selves = [p for p in people(mem).values() if p["is_self"]]
    assert selves == [{"name": "Me", "kind": "person", "is_self": 1}]
    assert person_of(mem, f"mailto:{ADA_EMAIL}") == person_of(mem, f"tel:{ADA}")   # on your card


def test_unrelated_people_are_untouched(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, first="Ada")
    b = card(tmp_path / "b.abcddb", "uid-b", BOB, first="Ada")         # same name, nothing shared
    add_handle(mem, ADA)
    add_handle(mem, BOB)
    report = resolve_all(mem, [a, b])
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, f"tel:{BOB}")
    assert report["combined_contact_cards"] == 0


def test_the_rule_on_its_own():
    by_key = {"k1": {1, 2}, "k2": {2, 3}, "k3": {4, 5}, "k4": {6}}
    names = {1: "Ada", 2: "ada", 3: "Ada", 4: "Ada", 5: "Bob", 6: None}
    kinds = dict.fromkeys(names, "person")
    sources = {c: frozenset({f"db{c}"}) for c in names}
    assert _one_person_cards(by_key, names, kinds, sources) == {1: 1, 2: 1, 3: 1, 4: 4, 5: 5, 6: 6}


def test_two_cards_without_names_are_not_combined(mem, tmp_path):
    a = card(tmp_path / "a.abcddb", "uid-a", ADA, "first@example.com")
    b = card(tmp_path / "b.abcddb", "uid-b", ADA, "second@example.com")
    for h in (ADA, "first@example.com", "second@example.com"):
        add_handle(mem, h)
    report = resolve_all(mem, [a, b])
    assert person_of(mem, "mailto:first@example.com") != person_of(mem, "mailto:second@example.com")
    assert report["combined_contact_cards"] == 0


def test_same_named_cards_in_one_account_stay_apart(mem, tmp_path):
    # A parent and child with the same name, both on the family landline.
    book = ContactsDB(tmp_path / "icloud.abcddb")
    for uid, mobile in (("uid-senior", BOB), ("uid-junior", "(613) 555-0199")):
        pk = book.contact(uid, first="Ada", last="Lovelace")
        book.phone(pk, ADA)
        book.phone(pk, mobile)
    path = book.done()
    for h in (ADA, BOB, "(613) 555-0199"):
        add_handle(mem, h)
    report = resolve_all(mem, [path])
    assert tuple(named(mem, f"tel:{ADA}")) == (None, None)
    assert person_of(mem, f"tel:{BOB}") != person_of(mem, "tel:+16135550199")
    assert report["combined_contact_cards"] == 0 and report["shared_contact_keys"] == 1


def test_a_group_reaching_two_cards_in_one_account_is_not_combined(mem, tmp_path):
    # Two same-named cards in iCloud, each sharing a different number with one
    # Google card that has both: which of them is the Google card? Nothing is combined.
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
    report = resolve_all(mem, [icloud, google])
    assert report["combined_contact_cards"] == 0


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
