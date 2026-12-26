# M3.3: the owner decides what a name means, and the answer outlives a rebuild.

import io
import stat

import pytest

from conscience import __main__ as cli
from conscience import db
from conscience.graph import ask, build, choices, choose, gazetteer, locate, verify
from tests.fixtures.memdb import T0, add_message
from tests.test_locate import ENTRIES, mem  # noqa: F401  (a fixture)

ONTARIO, ENGLAND = 6058560, 2643743
PLACES = [*ENTRIES,
          gazetteer.Entry(6093943, "region", "Ontario", 49.25, -84.5, "CA", "08", 14_000_000, ()),
          gazetteer.Entry(6251999, "country", "Canada", 60.1, -113.6, "CA", "", 41_000_000, ())]


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "PLACE_CHOICES", tmp_path / "places.toml")
    monkeypatch.setattr(gazetteer, "load", lambda: PLACES)
    # Whatever the scoring would say: these tests are about the owner's answers.
    monkeypatch.setattr(choose, "choose", lambda name, options, known: (None, [
        choose.Ranked(e, 0.0, ()) for e in sorted(options, key=lambda e: -e.population)]))
    return tmp_path


@pytest.fixture
def london(mem):  # noqa: F811
    # Toronto, and a London that could be two places.
    mem.execute("INSERT INTO place_candidates SELECT 'london', label, mentions, messages, people,"
                " capitalized, prepositional, occurrences, first_ts, last_ts, kept, rejected_for"
                " FROM place_candidates")
    message = add_message(mem, sender="+16135550123", counterpart="+16135550123", ts=T0 + 50,
                          text="x" * 200 + " moving to London in june " + "y" * 200)
    mem.execute("INSERT INTO place_mentions VALUES ('london', ?)", (message,))
    build.build_graph(mem, entries=PLACES)
    return mem


def status(conn, name="london"):
    return tuple(conn.execute("SELECT status, geonameid, chosen_by FROM place_coords"
                              " WHERE place = ?", (name,)).fetchone())


def answers(*given):
    left = list(given)

    def read(_prompt):
        if not left:
            raise EOFError
        return left.pop(0)
    return read


# --- the file -------------------------------------------------------------------------------

def test_choices_are_kept_exactly_and_only_for_the_owner(folder):
    assert choices.load() == {}
    choices.save('st. "john\'s"\\', 6324729)
    choices.save("odd\x7fname", 7)
    choices.save("münchen", None)
    choices.save("münchen", 2867714)
    choices.save("eu", None)
    assert choices.load() == {'st. "john\'s"\\': 6324729, "münchen": 2867714, "eu": None,
                              "odd\x7fname": 7}
    choices.forget("eu")
    choices.forget("never there")
    assert "eu" not in choices.load()
    assert stat.S_IMODE(db.PLACE_CHOICES.stat().st_mode) == 0o600
    assert [p.name for p in folder.glob("places.toml*")] == ["places.toml"]


@pytest.mark.parametrize("text", ["london = ", 'london = "ontario"', "london = true", "london = -1",
                                  "[places]\nlondon = 1"])
def test_a_file_that_cannot_be_read_is_an_error_and_is_left_alone(text):
    db.PLACE_CHOICES.write_text(text)
    for act in (choices.load, lambda: choices.save("paris", 1), lambda: choices.forget("london")):
        with pytest.raises(choices.ChoicesError, match="delete the file"):
            act()
    assert db.PLACE_CHOICES.read_text() == text


# --- the lookup -----------------------------------------------------------------------------

def test_a_choice_places_the_name_and_outlives_a_rebuild(london):
    assert status(london) == ("ambiguous", None, None)
    choices.save("london", ONTARIO)
    assert locate.waiting(london)
    locate.look_up_again(london)
    assert status(london) == ("placed", ONTARIO, "owner") and not locate.waiting(london)
    build.build_graph(london, entries=PLACES)
    assert status(london) == ("placed", ONTARIO, "owner")


def test_none_of_these_keeps_it_off_the_map_with_that_reason(london):
    choices.save("london", None)
    counts = locate.look_up_again(london)
    assert status(london) == ("set_aside", None, None)
    assert "none of the places" in "\n".join(locate.format_counts(counts))


def test_a_choice_wins_over_a_name_that_was_certain(london):
    choices.save("toronto", ENGLAND)
    locate.look_up_again(london)
    assert status(london, "toronto") == ("placed", ENGLAND, "owner")


def test_a_choice_the_list_no_longer_has_is_asked_again(london):
    choices.save("london", 999)
    locate.look_up_again(london)
    assert status(london)[0] == "ambiguous" and not locate.waiting(london)


def test_the_owner_s_choices_are_evidence_and_guesses_are_not(london, monkeypatch):
    seen = []
    monkeypatch.setattr(choose, "evidence", lambda conn, index, placed: seen.append(dict(placed)))
    locate.look_up_again(london)
    choices.save("london", ONTARIO)
    locate.look_up_again(london)
    assert [set(s) for s in seen] == [{"toronto"}, {"toronto", "london"}]


def test_evidence_that_settles_a_name_places_it(london, monkeypatch):
    monkeypatch.setattr(choose, "choose", lambda name, options, known: (
        options[0], [choose.Ranked(e, 0.0, ()) for e in options]))
    locate.look_up_again(london)
    assert status(london)[0] == "placed" and status(london)[2] == "evidence"


def test_the_places_command_says_which_ones_were_worked_out(london, monkeypatch, capsys):
    monkeypatch.setattr("conscience.db.open_memory", lambda path: london)
    monkeypatch.setattr(choose, "choose", lambda name, options, known: (
        options[0], [choose.Ranked(e, 0.0, ()) for e in options]))
    locate.look_up_again(london)
    assert cli.cmd_places(40, False) == 0
    printed = capsys.readouterr().out
    assert "London, United Kingdom  (worked out)" in printed and "places --change NAME" in printed
    choices.save("london", ONTARIO)
    locate.look_up_again(london)
    cli.cmd_places(40, False)
    assert "London, Ontario, Canada  (you chose)" in capsys.readouterr().out


def test_a_place_it_is_only_another_name_for_is_offered_but_not_weighed(london, monkeypatch):
    weighed = []
    plain = choose.choose
    monkeypatch.setattr(choose, "choose", lambda name, options, known: (
        weighed.extend(options), plain(name, options, known))[1])
    monkeypatch.setattr(gazetteer, "load", lambda: [
        *PLACES, gazetteer.Entry(1, "city", "Greater London", 40.0, -80.0, "US", "OH", 30_000, ("London",))])
    locate.look_up_again(london)
    offered = london.execute("SELECT geonameid, score FROM place_options WHERE place = 'london'"
                             " ORDER BY rank").fetchall()
    assert tuple(offered[-1]) == (1, None) and len(offered) == 3
    assert 1 not in {e.geonameid for e in weighed}


def test_choosing_never_makes_resolve_out_of_date(folder):
    from conscience.resolve.state import fingerprints

    before = fingerprints(folder / "none", folder / "overrides.toml")
    choices.save("london", ONTARIO)
    assert fingerprints(folder / "none", folder / "overrides.toml") == before


def test_a_new_list_or_a_new_choice_is_said_by_verify(london):
    named = lambda: {f.name: f for f in verify.run_checks(london)}[  # noqa: E731
        "every place has a position or a reason"]
    assert named().ok
    choices.save("london", ONTARIO)
    assert named().advisory and "--locate" in named().fix
    locate.look_up_again(london)
    assert named().ok
    london.execute("UPDATE place_lookup SET list = 'an older one'")
    assert not named().ok


# --- the questions --------------------------------------------------------------------------

def test_the_session_shows_each_place_and_saves_the_answer(london):
    out = io.StringIO()
    assert ask.session(london, read=answers("9", "2"), out=out) == 1
    shown = out.getvalue()
    assert "2. London, Ontario, Canada (city, 380,000 people)" in shown
    assert "moving to London in june" in shown and "x" * 100 not in shown
    assert "Type a number from 1 to 2" in shown
    assert choices.load() == {"london": ONTARIO}


@pytest.mark.parametrize("given, kept", [(("n",), {"london": None}), (("",), {}), (("q",), {}), ((), {})])
def test_none_later_and_stop(london, given, kept):
    assert ask.session(london, read=answers(*given), out=io.StringIO()) == len(kept)
    assert choices.load() == kept


@pytest.fixture
def many(london, monkeypatch):
    # 17 places called London, as the list has 17 Belmonts. The largest is first: ids 1 to 17.
    entries = [e for e in PLACES if e.name != "London"] + [
        gazetteer.Entry(i, "city", "London", 0.0, i * 5.0, "US", f"A{i}", 1_000_000 - i, ())
        for i in range(1, 18)]
    monkeypatch.setattr(gazetteer, "load", lambda: entries)
    locate.look_up_again(london)
    return london, entries


@pytest.mark.parametrize("asked", ["session", "change"])
@pytest.mark.parametrize("given, chosen", [(("m", "9"), 9), (("m", "m", "17"), 17), (("m", "3"), 3)])
def test_a_place_past_the_first_screen_can_be_chosen_and_outlives_a_rebuild(many, asked, given, chosen):
    conn, entries = many
    out, read = io.StringIO(), answers(*given)
    assert (ask.session(conn, read=read, out=out) if asked == "session" else
            ask.change(conn, "london", read=read, out=out)) == 1
    assert "m. show more (9 left)" in out.getvalue() and "\n  9. London" in out.getvalue()
    build.build_graph(conn, entries=entries)
    assert status(conn) == ("placed", chosen, "owner")
    build.build_graph(conn, entries=entries)
    assert status(conn) == ("placed", chosen, "owner")


def test_only_what_has_been_shown_can_be_chosen(many):
    out = io.StringIO()
    assert ask.session(many[0], read=answers("9", "q"), out=out) == 0
    assert "Type a number from 1 to 8, m, n, Enter or q." in out.getvalue()
    assert choices.load() == {}


def test_more_is_offered_only_while_there_is_more(many):
    out, prompts, left = io.StringIO(), [], ["m", "m", "m", "q"]
    ask.session(many[0], read=lambda prompt: (prompts.append(prompt), left.pop(0))[1], out=out)
    assert ["/m/" in p for p in prompts] == [True, True, False, False]
    assert out.getvalue().count("show more") == 2
    assert "Type a number from 1 to 17, n, Enter or q." in out.getvalue()


def test_with_nothing_unclear_it_says_so(london):
    choices.save("london", ONTARIO)
    locate.look_up_again(london)
    out = io.StringIO()
    assert ask.session(london, read=answers(), out=out) == 0
    assert "No place names are waiting" in out.getvalue()


def test_a_decided_name_can_be_changed(london):
    choices.save("london", ONTARIO)
    locate.look_up_again(london)
    assert ask.change(london, " London ", read=answers("1"), out=io.StringIO()) == 1
    assert choices.load() == {"london": ENGLAND}
    out = io.StringIO()
    assert ask.change(london, "nowhere", read=answers(), out=out) == 0
    assert "isn't one of your places" in out.getvalue()


def test_the_command_looks_the_places_up_again(london, monkeypatch, capsys):
    monkeypatch.setattr("conscience.db.open_memory", lambda path: london)
    monkeypatch.setattr("builtins.input", answers("2"))
    assert cli.cmd_choose_places() == 0
    assert status(london) == ("placed", ONTARIO, "owner")
    assert "places on the map               2" in capsys.readouterr().out
