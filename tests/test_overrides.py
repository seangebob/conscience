"""M2.7: the owner's corrections, applied after automatic resolution."""

import pytest

from memgraph.db import open_memory
from memgraph.resolve.contacts import load_contacts
from memgraph.resolve.handles import resolve_handles
from memgraph.resolve.overrides import Overrides, OverridesError, load, parse
from memgraph.resolve.people import build_people
from tests.fixtures.contactsdb import ContactsDB

ADA, BOB, CARL = "+16135550123", "+16135550124", "+16135550125"


def test_missing_file_is_not_an_error(tmp_path):
    assert load(tmp_path / "nope.toml").is_empty
    assert load(None).is_empty


def test_parses_every_section(tmp_path):
    path = tmp_path / "overrides.toml"
    path.write_text(f'''
[[merge]]
keys = ["tel:{ADA}", "mailto:ada@icloud.com"]
note = "she switched phones"

[separate]
keys = ["mailto:shared@example.com"]

[name]
"tel:{ADA}" = "Ada Lovelace"

[kind]
"raw:99999999" = "organization"
''')
    o = load(path)
    assert o.merges == [[f"tel:{ADA}", "mailto:ada@icloud.com"]]
    assert o.separate == ["mailto:shared@example.com"]
    assert o.names == {f"tel:{ADA}": "Ada Lovelace"}
    assert o.kinds == {"raw:99999999": "organization"}


@pytest.mark.parametrize("raw, message", [
    ({"merge": [{"note": "no keys"}]}, "needs a `keys` list"),
    ({"merge": [{"keys": ["tel:+1"]}]}, r"2\+ handle keys"),
    ({"merge": [{"keys": "tel:+1"}]}, r"2\+ handle keys"),
    ({"separate": "tel:+1"}, "must be a list"),
    ({"merge": [{"keys": ["a", "b"], "separate": ["c"]}]}, "unexpected field"),
    ({"name": ["tel:+1"]}, "table of key = value"),
    ({"kind": {"tel:+1": "friend"}}, "must be one of"),
    ({"merge": [{"keys": ["a", "b"]}], "separate": ["a"]}, "both merged and separated"),
    ({"names": {"tel:+1": "Ada"}}, "unexpected top-level"),
    ({"separate": {"keyz": ["tel:+1"]}}, r"\[separate\].*unexpected"),
    ({"merge": [{"keys": ["tel:+1", "tel:+1"]}]}, "distinct handle keys"),
    ({"name": {"tel:+1": ""}}, "non-empty string"),
])
def test_malformed_files_are_rejected_not_ignored(raw, message):
    with pytest.raises(OverridesError, match=message):
        parse(raw)


def test_broken_toml_names_the_file(tmp_path):
    path = tmp_path / "overrides.toml"
    path.write_text("[[merge]\nkeys = [")
    with pytest.raises(OverridesError, match="overrides.toml"):
        load(path)


# --- applied to people ------------------------------------------------------------

@pytest.fixture
def mem(tmp_path):
    conn = open_memory(tmp_path / "memory.db")
    conn.executescript("""
        CREATE TABLE handles (id INTEGER PRIMARY KEY, source TEXT, raw TEXT, region TEXT,
            transport TEXT, is_self INTEGER NOT NULL DEFAULT 0, UNIQUE (source, raw));
        CREATE TABLE messages (id INTEGER PRIMARY KEY, source TEXT NOT NULL, sender TEXT,
            counterpart TEXT, chat_kind TEXT DEFAULT 'direct', is_from_me INTEGER DEFAULT 0,
            ts_unix INTEGER DEFAULT 0);
    """)
    for raw in (ADA, BOB, CARL, "ada@icloud.com", "99999999"):
        conn.execute("INSERT INTO handles (source, raw, region) VALUES ('imessage_mac', ?, 'CA')",
                     (raw,))
    return conn


def resolve(conn, overrides=None):
    resolve_handles(conn, default_region="CA")
    load_contacts(conn, [], region="CA")
    return build_people(conn, overrides)


def person_of(conn, key):
    row = conn.execute("SELECT person_id FROM person_handles WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def test_merge_joins_two_people(mem):
    resolve(mem)
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, "mailto:ada@icloud.com")

    report = resolve(mem, Overrides(merges=[[f"tel:{ADA}", "mailto:ada@icloud.com"]]))
    assert person_of(mem, f"tel:{ADA}") == person_of(mem, "mailto:ada@icloud.com")
    assert report["overrides_applied"]["merges"] == 1
    assert report["multi_handle_people"] == 1


def test_merge_of_three_keys_makes_one_person(mem):
    resolve(mem, Overrides(merges=[[f"tel:{ADA}", f"tel:{BOB}", "mailto:ada@icloud.com"]]))
    ids = {person_of(mem, k) for k in (f"tel:{ADA}", f"tel:{BOB}", "mailto:ada@icloud.com")}
    assert len(ids) == 1


def test_separate_pulls_a_key_back_out(mem):
    merged = Overrides(merges=[[f"tel:{ADA}", "mailto:ada@icloud.com"]])
    resolve(mem, merged)
    report = resolve(mem, Overrides(merges=merged.merges, separate=[]))
    assert person_of(mem, f"tel:{ADA}") == person_of(mem, "mailto:ada@icloud.com")

    report = resolve(mem, Overrides(separate=["mailto:ada@icloud.com"]))
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, "mailto:ada@icloud.com")
    assert report["overrides_applied"]["separated"] == 0, "it was never merged to begin with"


def test_name_and_kind_overrides(mem):
    report = resolve(mem, Overrides(names={f"tel:{ADA}": "Ada Lovelace"},
                                    kinds={"raw:99999999": "organization"}))
    row = mem.execute("SELECT p.name, p.kind FROM persons p JOIN person_handles ph"
                      " ON ph.person_id = p.id WHERE ph.key = ?", (f"tel:{ADA}",)).fetchone()
    assert tuple(row) == ("Ada Lovelace", "person")
    kind = mem.execute("SELECT p.kind FROM persons p JOIN person_handles ph"
                       " ON ph.person_id = p.id WHERE ph.key = 'raw:99999999'").fetchone()[0]
    assert kind == "organization"
    assert report["organizations"] == 1


def test_typos_are_reported_not_silently_ignored(mem):
    report = resolve(mem, Overrides(names={"tel:+15550000000": "Nobody"}))
    assert report["overrides_applied"]["unknown_keys"] == ["tel:+15550000000"]


def test_rerunning_without_overrides_undoes_them(mem):
    resolve(mem, Overrides(merges=[[f"tel:{ADA}", "mailto:ada@icloud.com"]]))
    resolve(mem)
    assert person_of(mem, f"tel:{ADA}") != person_of(mem, "mailto:ada@icloud.com")


@pytest.mark.parametrize("keys", [
    [f"tel:{ADA}", f"tel:{BOB}"],
    [f"tel:{BOB}", f"tel:{ADA}"],
])
def test_merge_of_named_contacts_is_deterministic_and_reported(mem, tmp_path, keys):
    book = ContactsDB(tmp_path / "named.abcddb")
    ada = book.contact("uid-ada", first="Ada")
    bob = book.contact("uid-bob", first="Bob")
    book.phone(ada, ADA)
    book.phone(bob, BOB)
    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [book.done()], region="CA")

    report = build_people(mem, Overrides(merges=[keys]))

    row = mem.execute(
        "SELECT p.name, p.contact_id FROM persons p JOIN person_handles ph"
        " ON ph.person_id = p.id WHERE ph.key = ?", (f"tel:{ADA}",)
    ).fetchone()
    assert tuple(row) == ("Ada", 1)
    assert report["overrides_applied"]["contact_merges"] == [{
        "kept_contact_id": 1,
        "merged_contact_ids": [2],
    }]


def test_partial_merge_is_skipped_and_reported(mem):
    email = "mailto:ada@icloud.com"
    missing = "tel:+19999999999"

    report = resolve(mem, Overrides(merges=[[f"tel:{ADA}", email, missing]]))

    assert person_of(mem, f"tel:{ADA}") != person_of(mem, email)
    assert report["overrides_applied"]["merges"] == 0
    assert report["overrides_applied"]["incomplete_merges"] == [{
        "keys": [f"tel:{ADA}", email, missing],
        "missing": [missing],
    }]


@pytest.mark.parametrize("overrides, message", [
    (Overrides(merges=[[f"tel:{ADA}", f"tel:{ADA}"]]), "distinct handle keys"),
    (Overrides(names={f"tel:{ADA}": ""}), "non-empty string"),
    (Overrides(kinds={f"tel:{ADA}": "friend"}), "must be one of"),
])
def test_direct_overrides_are_validated(mem, overrides, message):
    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [], region="CA")
    with pytest.raises(OverridesError, match=message):
        build_people(mem, overrides)


@pytest.mark.parametrize("field", ["name", "kind"])
def test_conflicting_overrides_for_one_merged_person_are_rejected(mem, field):
    phone = f"tel:{ADA}"
    email = "mailto:ada@icloud.com"
    values = {phone: "First", email: "Second"}
    overrides = Overrides(
        merges=[[phone, email]],
        names=values if field == "name" else {},
        kinds={phone: "person", email: "organization"} if field == "kind" else {},
    )

    resolve_handles(mem, default_region="CA")
    load_contacts(mem, [], region="CA")
    with pytest.raises(OverridesError, match=f"conflicting {field} overrides"):
        build_people(mem, overrides)
