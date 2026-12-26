"""M6: the prompt, the parser, and the rule that nothing uncited is ever kept."""

import io
import os

import pytest

from conscience.narrate.parse import MALFORMED, PREAMBLE, UNCITED, UNKNOWN, Sentence, parse
from conscience.narrate.prompt import MAX_CHARS, PROMPT_VERSION, VERSIONS, build, wording_hash
from conscience.retrieve.select import build_selections
from tests.fixtures.story import ADA, BOB, FAKE, story  # noqa: F401  (story is a fixture)


# --- the parser ------------------------------------------------------------------

def reasons(output, shown=10):
    return [r.reason for r in parse(output, shown)[1]]


def test_a_cited_sentence_is_kept_with_its_numbers():
    accepted, rejected = parse("You and Ada planned a trip to the lake. [3, 5]", 10)
    assert accepted == [Sentence("You and Ada planned a trip to the lake.", (3, 5))]
    assert rejected == []


def test_numbers_are_read_however_they_are_spaced_and_kept_once():
    accepted, _ = parse("You met for dinner twice. [ 7,2 ,7]", 10)
    assert accepted[0].numbers == (2, 7)


def test_a_full_stop_after_the_citation_is_tolerated():
    accepted, _ = parse("You talked about the move. [4].", 10)
    assert accepted[0].text == "You talked about the move."


@pytest.mark.parametrize("marker", ["- ", "* ", "• ", "1. ", "2) "])
def test_a_bullet_or_list_number_is_layout_not_a_claim(marker):
    accepted, _ = parse(f"{marker}You planned the trip together. [1]", 10)
    assert accepted[0].text == "You planned the trip together."


def test_a_sentence_without_a_citation_is_rejected_not_repaired():
    assert reasons("You clearly grew closer over the summer.") == [UNCITED]


@pytest.mark.parametrize("line", [
    "You planned dinner together. You bought a house together. [1]",
    "You planned dinner together.You bought a house together. [1]",
    "You planned dinner together! you bought a house together. [1]",
    "You planned dinner together? You bought a house together. [1]",
    "You planned dinner together。You bought a house together。 [1]",
    'You said "Dinner is ready." Then you left. [1]',
])
def test_a_paragraph_cannot_share_one_final_citation(line):
    assert reasons(line) == [MALFORMED]


@pytest.mark.parametrize("text", [
    "You discussed the 3.5 hour drive.",
    "You arranged to meet Dr. Ada on Friday.",
    "You considered several options, e.g. dinner or a walk.",
    "You planned dinner together!",
    "You planned dinner together",
])
def test_single_statements_keep_decimals_titles_and_normal_endings(text):
    accepted, rejected = parse(f"{text} [1]", 1)
    assert accepted == [Sentence(text, (1,))]
    assert rejected == []


def test_a_heading_is_told_apart_from_an_uncited_claim():
    assert reasons("Here is the summary:") == [PREAMBLE]


@pytest.mark.parametrize("line", [
    "You met in March. [0]",            # numbering starts at 1
    "You met in March. [11]",           # only 10 were shown
    "You met in March. [2, 11]",        # one bad number sinks the sentence
])
def test_citing_a_number_that_was_not_shown_rejects_the_whole_sentence(line):
    assert reasons(line) == [UNKNOWN]


@pytest.mark.parametrize("line", [
    "You met [1] and talked for hours. [2]",    # a citation inside the sentence
    "You met and talked. [1] [2]",              # two groups
    "You met and talked. [one]",                # not numbers
    "You met and talked. []",                   # empty
    "[3] you: see you at the lake",             # a copied input line
    "Yes indeed. [3]",                          # not a statement
    "You met and talked. [1",                   # cut off mid-citation
])
def test_anything_but_one_citation_ending_a_statement_is_malformed(line):
    assert reasons(line) == [MALFORMED]


def test_every_line_is_accounted_for_in_order():
    output = "Summary:\n\nYou planned a trip together. [1]\nYou argued about money.\n" \
             "You moved in March last year. [99]\nYou went to the lake together. [2, 3]\n"
    accepted, rejected = parse(output, 10)
    assert [s.numbers for s in accepted] == [(1,), (2, 3)]
    assert [r.reason for r in rejected] == [PREAMBLE, UNCITED, UNKNOWN]


# --- the prompt ------------------------------------------------------------------

def test_the_wording_cannot_change_without_a_new_version():
    """M7's numbers are attributed to a prompt version. If the text could drift
    under a version, they would be attributed to nothing."""
    assert VERSIONS[PROMPT_VERSION] == wording_hash(), (
        "The prompt's wording changed: add a new version to VERSIONS and use it.")


def test_every_recorded_version_has_a_distinct_hash():
    assert len(set(VERSIONS.values())) == len(VERSIONS)


def test_messages_are_numbered_from_one_in_the_order_they_happened(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    p = build(story, ada, "direct")
    assert p.shown == len(p.message_ids) > 0
    times = [story.execute("SELECT ts_unix FROM messages WHERE id = ?", (m,)).fetchone()[0]
             for m in p.message_ids]
    assert times == sorted(times)
    for n, message_id in enumerate(p.message_ids, 1):
        text = story.execute("SELECT text FROM messages WHERE id = ?", (message_id,)).fetchone()[0]
        assert f"[{n}] " in p.user and text in p.user
    picked = {m for (m,) in story.execute(
        "SELECT wm.message_id FROM selections s JOIN window_messages wm ON wm.window_id = s.window_id"
        " WHERE s.person_id = ? AND s.chat_kind = 'direct'", (ada,))}
    assert set(p.message_ids) == picked


def test_the_prompt_holds_messages_and_nothing_derived_from_them(story):
    """No shape, no moment labels: every fact the model sees is a message."""
    build_selections(story, model_id=FAKE)
    p = build(story, person(story, ADA), "direct")
    for derived in ("faded", "went quiet", "busiest", "earliest", "changepoint", "shape"):
        assert derived not in p.user.lower()


def test_speakers_are_you_them_and_named_others(story):
    build_selections(story, model_id=FAKE)
    direct = build(story, person(story, ADA), "direct").user
    assert "] you: " in direct and "] them: " in direct      # Ada has no contact name
    group = build(story, person(story, BOB), "group").user
    assert "group chat" in group and "] them: " in group and "] you: " in group


def test_a_long_message_is_cut_and_says_so(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    first = build(story, ada, "direct").message_ids[0]
    story.execute("UPDATE messages SET text = ? WHERE id = ?", ("word " * 200, first))
    line = next(l for l in build(story, ada, "direct").user.splitlines() if l.startswith("[1] "))
    assert line.endswith("…") and len(line.split(": ", 1)[1]) == MAX_CHARS


def test_what_was_asked_decides_the_digest(story):
    build_selections(story, model_id=FAKE)
    ada = person(story, ADA)
    before = build(story, ada, "direct").digest
    assert build(story, ada, "direct").digest == before
    story.execute("UPDATE messages SET text = 'changed' WHERE id = ?",
                  (build(story, ada, "direct").message_ids[0],))
    assert build(story, ada, "direct").digest != before


def test_a_relationship_with_nothing_selected_has_no_prompt(story):
    build_selections(story, model_id=FAKE)
    assert build(story, person(story, ADA), "group") is None      # too few to have a shape


def person(conn, raw):
    return conn.execute("SELECT person_id FROM person_handles WHERE key = ?",
                        (f"tel:{raw}",)).fetchone()[0]


# --- asking, retrying, keeping ------------------------------------------------------

import json  # noqa: E402
import sqlite3  # noqa: E402
import socketserver  # noqa: E402
import threading  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402

from conscience.narrate import generate, llm  # noqa: E402
from conscience.narrate import verify as verify_narrate  # noqa: E402
from conscience.narrate.generate import ATTEMPTS, SEED, narrate  # noqa: E402
from conscience.narrate.llm import Reply  # noqa: E402

CLEAN = "You and them talked about dinner plans downtown. [1, 2]\nYou made plans for the weekend. [3]"


class FakeLLM:
    """Scripted answers; records every question. Never a real model."""
    model_id = "fake-llm@test"

    def __init__(self, replies=(), *, fail_after=None):
        self.replies = list(replies)
        self.calls: list[tuple[str, int]] = []
        self.fail_after = fail_after

    def generate(self, system, user, *, seed):
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise KeyboardInterrupt("interrupted")
        self.calls.append((user, seed))
        text = self.replies.pop(0) if self.replies else CLEAN
        return Reply(text, "stop", 120, 40, 0.01)


@pytest.fixture
def selected(story):
    build_selections(story, model_id=FAKE)
    return story


def claims(conn, raw=None, kind="direct"):
    sql = "SELECT text, cited_message_ids FROM claims"
    args = ()
    if raw:
        sql += " WHERE person_id = ? AND chat_kind = ?"
        args = (person(conn, raw), kind)
    return [(t, json.loads(c)) for t, c in conn.execute(sql + " ORDER BY person_id, position", args)]


def test_a_clean_answer_is_kept_and_cites_the_messages_its_numbers_showed(selected):
    report = narrate(selected, FakeLLM())
    assert report["narrated"] == 2 and report["claims"] == 4 and report["attempts"] == 2
    shown = build(selected, person(selected, ADA), "direct").message_ids
    assert claims(selected, ADA) == [
        ("You and them talked about dinner plans downtown.", [shown[0], shown[1]]),
        ("You made plans for the weekend.", [shown[2]])]


def test_an_uncited_answer_is_asked_again_with_the_next_seed(selected):
    fake = FakeLLM(["You grew very close that year.", CLEAN] + [CLEAN] * 3)
    narrate(selected, fake)
    first = [seed for user, seed in fake.calls if user == fake.calls[0][0]]
    assert first == [SEED, SEED + 1]
    rejected = selected.execute("SELECT attempt, reason FROM claim_rejections").fetchall()
    assert [tuple(r) for r in rejected] == [(0, "uncited")]


def test_after_every_attempt_fails_the_best_is_kept_and_nothing_uncited(selected):
    fake = FakeLLM(["You grew close.",
                    "You planned a lake trip. [1]\nYou grew closer.",
                    "You planned a lake trip. [1]\nYou talked about the move. [2]\nYou argued about money. [99]"]
                   + [CLEAN] * 3)
    narrate(selected, fake)
    ada = person(selected, ADA)
    row = selected.execute("SELECT attempts, chosen, accepted FROM narrations"
                           " WHERE person_id = ? AND chat_kind = 'direct'", (ada,)).fetchone()
    assert tuple(row) == (ATTEMPTS, 2, 2)
    assert [t for t, _ in claims(selected, ADA)] == [
        "You planned a lake trip.", "You talked about the move."]
    reasons = [r for (r,) in selected.execute(
        "SELECT reason FROM claim_rejections WHERE person_id = ? ORDER BY attempt, line_number",
        (ada,))]
    assert reasons == ["uncited", "uncited", "unknown_citation"]   # every attempt's, not just the kept one's


def test_the_best_attempt_is_kept_even_when_it_came_first(selected):
    fake = FakeLLM(["You planned a lake trip. [1]\nYou talked about the move. [2]\nYou grew close.",
                    "You grew close.",
                    "You planned a lake trip. [1]\nYou grew close."] + [CLEAN] * 3)
    narrate(selected, fake)
    row = selected.execute("SELECT chosen, accepted FROM narrations WHERE person_id = ?"
                           " AND chat_kind = 'direct'", (person(selected, ADA),)).fetchone()
    assert tuple(row) == (0, 2)


def test_when_nothing_can_be_cited_the_narration_records_that(selected):
    narrate(selected, FakeLLM(["You grew close."] * ATTEMPTS + [CLEAN] * 3))
    ada = person(selected, ADA)
    row = selected.execute("SELECT attempts, accepted FROM narrations WHERE person_id = ?"
                           " AND chat_kind = 'direct'", (ada,)).fetchone()
    assert tuple(row) == (ATTEMPTS, 0) and claims(selected, ADA) == []


def test_a_heading_alone_does_not_cost_a_retry(selected):
    fake = FakeLLM(["Summary:\n" + CLEAN] + [CLEAN] * 3)
    narrate(selected, fake)
    assert len(fake.calls) == 2      # one per relationship


# --- the database refuses what the parser would ------------------------------------

def test_the_database_refuses_a_claim_without_a_citation(selected):
    narrate(selected, FakeLLM())
    with pytest.raises(sqlite3.IntegrityError):
        selected.execute("UPDATE claims SET cited_message_ids = '[]' WHERE position = 0")


@pytest.mark.parametrize("raw", ['[null]', '[true]', '[false]', '["1"]', '[1.0]', '[[]]', '[{}]'])
@pytest.mark.parametrize("operation", ["insert", "update"])
def test_citation_elements_must_be_message_id_integers(selected, raw, operation):
    narrate(selected, FakeLLM())
    row = selected.execute("SELECT * FROM claims LIMIT 1").fetchone()
    with pytest.raises(sqlite3.IntegrityError, match="claim cites"):
        if operation == "update":
            selected.execute("UPDATE claims SET cited_message_ids = ? WHERE id = ?", (raw, row["id"]))
        else:
            selected.execute(
                "INSERT INTO claims (person_id, chat_kind, position, text, cited_message_ids, model,"
                " prompt_version) VALUES (?, ?, 99, ?, ?, ?, ?)",
                (row["person_id"], row["chat_kind"], row["text"], raw, row["model"], row["prompt_version"]))


def test_older_trigger_definitions_are_replaced_and_invalid_cached_claims_rebuilt(selected):
    narrate(selected, FakeLLM())
    # Stand in for an older database whose UPDATE trigger allowed JSON null.
    selected.execute("DROP TRIGGER claims_stay_cited_to_what_was_shown")
    selected.execute("CREATE TRIGGER claims_stay_cited_to_what_was_shown BEFORE UPDATE ON claims"
                     " BEGIN SELECT 1; END")
    selected.execute("UPDATE claims SET cited_message_ids = '[null]' WHERE id ="
                     " (SELECT min(id) FROM claims)")
    assert not verify_narrate.check_citations_were_shown(selected).ok
    again = FakeLLM()
    report = narrate(selected, again)
    assert report["narrated"] == 1 and report["reused"] == 1
    assert verify_narrate.check_citations_were_shown(selected).ok
    with pytest.raises(sqlite3.IntegrityError, match="claim cites"):
        selected.execute("UPDATE claims SET cited_message_ids = '[null]' WHERE position = 0")


def test_the_database_refuses_a_claim_citing_what_was_not_shown(selected):
    narrate(selected, FakeLLM())
    unshown = selected.execute("SELECT max(id) FROM messages WHERE id NOT IN"
                               " (SELECT message_id FROM narration_messages)").fetchone()[0]
    ada = person(selected, ADA)
    with pytest.raises(sqlite3.IntegrityError, match="did not show"):
        selected.execute("INSERT INTO claims (person_id, chat_kind, position, text,"
                         " cited_message_ids, model, prompt_version) VALUES"
                         " (?, 'direct', 9, 'x', ?, 'm', 'narrate-1')", (ada, f"[{unshown}]"))
    with pytest.raises(sqlite3.IntegrityError, match="did not show"):
        selected.execute("UPDATE claims SET cited_message_ids = ? WHERE position = 0",
                         (f"[{unshown}]",))


# --- asking only where something changed ---------------------------------------------

def test_a_second_run_asks_nothing(selected):
    narrate(selected, FakeLLM())
    again = FakeLLM()
    report = narrate(selected, again)
    assert again.calls == [] and report["reused"] == 2 and report["narrated"] == 0


def test_a_changed_message_is_asked_about_again_and_only_there(selected):
    narrate(selected, FakeLLM())
    first = build(selected, person(selected, ADA), "direct").message_ids[0]
    selected.execute("UPDATE messages SET text = 'we moved the dinner to saturday' WHERE id = ?",
                     (first,))
    again = FakeLLM()
    narrate(selected, again)
    assert len(again.calls) == 1 and "saturday" in again.calls[0][0]


def test_previously_cached_paragraphs_are_flagged_and_regenerated(selected):
    narrate(selected, FakeLLM())
    ada = person(selected, ADA)
    selected.execute("UPDATE claims SET text = 'You planned dinner. You bought a house.'"
                     " WHERE person_id = ? AND position = 0", (ada,))
    assert not verify_narrate.check_every_claim_is_cited(selected).ok
    again = FakeLLM()
    report = narrate(selected, again)
    assert report["narrated"] == 1 and report["reused"] == 1
    assert len(again.calls) == 1
    assert verify_narrate.check_every_claim_is_cited(selected).ok


def test_another_model_is_asked_everything_again(selected):
    narrate(selected, FakeLLM())

    class Newer(FakeLLM):
        model_id = "fake-llm@newer"

    newer = Newer()
    assert narrate(selected, newer)["narrated"] == 2
    assert {m for (m,) in selected.execute("SELECT DISTINCT model FROM claims")} == {newer.model_id}


def test_a_relationship_no_longer_selected_loses_its_narration(selected):
    narrate(selected, FakeLLM())
    selected.execute("DELETE FROM selections WHERE chat_kind = 'group'")
    report = narrate(selected, FakeLLM())
    assert report["removed"] == 1
    assert selected.execute("SELECT count(*) FROM narrations").fetchone()[0] == 1
    assert selected.execute("SELECT count(*) FROM claims WHERE chat_kind = 'group'").fetchone()[0] == 0


def test_an_interrupted_run_keeps_what_it_finished(selected):
    with pytest.raises(KeyboardInterrupt):
        narrate(selected, FakeLLM(fail_after=1))
    assert selected.execute("SELECT count(*) FROM narrations").fetchone()[0] == 1
    rest = FakeLLM()
    assert narrate(selected, rest)["narrated"] == 1 and len(rest.calls) == 1


def tables(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_rebuilding_m4_or_m5_keeps_narrations_and_m1_or_m2_removes_them(selected):
    from conscience.ingest.pipeline import SCHEMA as M1_SCHEMA
    from conscience.signal.frequency import build_series
    from conscience.signal.shapes import build_shapes
    from tests.fixtures.story import resolve

    narrate(selected, FakeLLM())
    build_series(selected)
    build_shapes(selected)
    build_selections(selected, model_id=FAKE)
    assert selected.execute("SELECT count(*) FROM claims").fetchone()[0] == 4
    resolve(selected)                          # M2 again: must not trip a foreign key
    assert not tables(selected) & {"claims", "narrations"}
    for stmt in M1_SCHEMA:                     # and M1, with nothing there to trip on
        selected.execute(stmt)


def test_the_model_is_asked_to_be_steady_and_given_room():
    assert llm.OPTIONS["temperature"] <= 0.3
    assert llm.OPTIONS["num_ctx"] >= 8192 and llm.OPTIONS["num_predict"] <= 1024


# --- the real client, against a stand-in server on this machine -----------------------

class _Ollama(BaseHTTPRequestHandler):
    tags = {"models": []}
    chats: list = []

    def do_GET(self):
        self._send(self.tags if self.path == "/api/tags" else {})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).chats.append(body)
        self._send({"message": {"content": "You planned a trip together. [1]"},
                    "done_reason": "stop", "prompt_eval_count": 321, "eval_count": 12})

    def _send(self, payload):
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class _Server(HTTPServer):
    def server_bind(self):
        # HTTPServer looks up its own name by reverse DNS, which on macOS can
        # hang for half a minute. Nothing here needs the name.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


@pytest.fixture
def stand_in():
    """A stand-in server, in this process: answering like Ollama, but not `ollama serve`."""
    _Ollama.tags = {"models": [{"name": llm.MODEL, "digest": llm.DIGEST}]}
    _Ollama.chats = []
    httpd = _Server(("127.0.0.1", 0), _Ollama)
    thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.02},
                              daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


@pytest.fixture
def server(stand_in, monkeypatch):
    """The stand-in, taken as private: these tests are about what is asked of it."""
    _Ollama.confirmed = []
    monkeypatch.setattr(llm, "confirm_private", _Ollama.confirmed.append)
    return stand_in


def test_the_client_asks_the_pinned_model_with_the_pinned_options(server):
    reply = llm.Ollama(server).generate("system text", "user text", seed=7)
    assert _Ollama.confirmed == [server] * 2      # confirmed private at the start, and for the request
    assert reply == Reply("You planned a trip together. [1]", "stop", 321, 12, reply.seconds)
    sent, = _Ollama.chats
    assert sent["model"] == llm.MODEL and sent["stream"] is False
    assert sent["think"] is False       # reasoning out loud ate the whole answer budget
    assert sent["options"] == {**llm.OPTIONS, "seed": 7}
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]


def test_another_build_of_the_model_is_refused(server):
    _Ollama.tags = {"models": [{"name": llm.MODEL, "digest": "0" * 64}]}
    with pytest.raises(llm.ModelUnavailable, match="not the pinned"):
        llm.Ollama(server)


def test_a_model_not_pulled_says_how_to_pull_it(server):
    _Ollama.tags = {"models": [{"name": "llama3.1:8b", "digest": "1" * 64}]}
    with pytest.raises(llm.ModelUnavailable, match=f"ollama pull {llm.MODEL}"):
        llm.Ollama(server)


def test_no_server_says_how_to_set_one_up():
    import socket

    with socket.socket() as s:        # a port nothing is listening on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(llm.ModelUnavailable, match="brew install ollama"):
        llm.Ollama(f"http://127.0.0.1:{port}")


def test_a_server_off_this_machine_is_refused_before_anything_is_sent():
    with pytest.raises(llm.ModelUnavailable, match="not on this machine"):
        llm.Ollama("http://192.168.1.20:11434")


def test_a_configured_proxy_is_never_used_for_the_local_model(server, monkeypatch):
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HTTP_PROXY", "http://10.255.255.1:9")
    monkeypatch.setenv("http_proxy", "http://10.255.255.1:9")
    llm.Ollama(server).generate("s", "u", seed=1)      # the guard would block a proxy hop
    assert len(_Ollama.chats) == 1


# --- only a server confirmed private is used -----------------------------------------

ME = os.getuid()
APP_PARENT = "/Applications/Ollama.app/Contents/MacOS/Ollama"


def own(**changes) -> llm.Listener:
    """The owner's own `ollama serve`, started as setup says."""
    return llm.Listener(**{"pid": 4242, "uid": ME, "executable": "ollama",
                           "command": "ollama serve", "parent": "-zsh",
                           "environment": " TERM=xterm-256color OLLAMA_NO_CLOUD=1 HOME=/Users/o",
                           **changes})


def test_the_owners_own_ollama_serve_with_its_cloud_off_is_private():
    assert llm.private_problem([own()], ME) is None
    # The `ollama` on PATH may be the app's own program, linked from /usr/local/bin:
    # run by the owner from a terminal, it is still the owner's server.
    linked = own(executable="/usr/local/bin/ollama", command="/usr/local/bin/ollama serve")
    assert llm.private_problem([linked], ME) is None
    assert llm.private_problem([own(environment=" OLLAMA_NO_CLOUD=true")], ME) is None


@pytest.mark.parametrize("listener, says", [
    # As found on 2026-12-22: the app's server, cloud on.
    (own(parent=APP_PARENT, environment=" OLLAMA_NO_CLOUD=0"), "the Ollama app's"),
    # The app checks for updates on its own, whatever its server was started with.
    (own(parent=APP_PARENT), "the Ollama app's"),
    (own(environment=" TERM=xterm-256color HOME=/Users/o"), "without OLLAMA_NO_CLOUD=1"),
    (own(environment=" MY_OLLAMA_NO_CLOUD=1"), "without OLLAMA_NO_CLOUD=1"),
    (own(environment=" OLLAMA_NO_CLOUD=0"), "OLLAMA_NO_CLOUD=0, not 1"),
    (own(environment=" OLLAMA_NO_CLOUD="), "OLLAMA_NO_CLOUD=, not 1"),
    (own(uid=ME + 1, environment=""), "belongs to another user"),
    (own(executable="python3", command="python3 -m http.server 11434"), "is not `ollama serve`"),
    (own(command="ollama runner --model x"), "is not `ollama serve`"),
], ids=["app, cloud on", "app, cloud off", "no variable", "another variable", "set to 0",
        "set empty", "another user", "not ollama", "not serve"])
def test_a_server_not_confirmed_private_is_refused_with_what_to_do(listener, says):
    reason, fix = llm.private_problem([listener], ME)
    assert says in reason
    assert "OLLAMA_NO_CLOUD=1 ollama serve" in fix
    if listener.parent == APP_PARENT:
        assert "pkill -x Ollama" in fix           # `quit app "Ollama"` was refused once


def test_every_process_on_the_port_must_be_private():
    assert llm.private_problem([own(), own(pid=5, environment="")], ME)[0].startswith(
        "the Ollama server (pid 5)")


def test_a_server_whose_process_cannot_be_found_is_not_taken_as_private():
    reason, _ = llm.private_problem([], ME)
    assert "nothing confirms it is private" in reason


def test_the_listener_is_read_from_lsof_and_ps(monkeypatch):
    """Recorded output, shaped as macOS prints it: lsof -F gives a p line and a
    u line per process; ps -E puts the environment after the command."""
    asked = []
    out = {
        ("lsof",): "p25385\nu501\nf3\nf4\np777\nu0\nf5\n",
        ("comm=", "25385"): "/Applications/Ollama.app/Contents/Resources/ollama\n",
        ("command=", "25385"): "/Applications/Ollama.app/Contents/Resources/ollama serve\n",
        ("-E", "25385"): ("/Applications/Ollama.app/Contents/Resources/ollama serve"
                          " OLLAMA_NO_CLOUD=0 HOME=/Users/o\n"),
        ("ppid=", "25385"): "  25380\n",
        ("comm=", "25380"): APP_PARENT + "\n",
        ("comm=", "777"): "ollama\n",
        ("command=", "777"): "ollama serve\n",
        ("-E", "777"): "ollama serve\n",          # another user's: nothing after the command
        ("ppid=", "777"): "1\n",
        ("comm=", "1"): "/sbin/launchd\n",
    }

    def run(*argv):
        asked.append(argv)
        if argv[0] == llm.LSOF:
            assert "-iTCP:11434" in argv and "-nP" in argv     # no DNS, no port names
            return out[("lsof",)]
        assert argv[0] == llm.PS
        key = ("-E" if "-E" in argv else argv[argv.index("-o") + 1], argv[-1])
        return out[key]

    monkeypatch.setattr(llm, "_run", run)
    app, other = llm.listeners(11434)
    assert app == llm.Listener(25385, 501, "/Applications/Ollama.app/Contents/Resources/ollama",
                               "/Applications/Ollama.app/Contents/Resources/ollama serve",
                               APP_PARENT, " OLLAMA_NO_CLOUD=0 HOME=/Users/o")
    assert (other.uid, other.environment, other.parent) == (0, "", "/sbin/launchd")
    assert all(a[0] in (llm.LSOF, llm.PS) for a in asked)


def test_the_real_check_refuses_the_stand_in_and_sends_it_nothing(stand_in):
    """No patching: lsof and ps find this test process on the port, which is
    not `ollama serve`, so nothing is ever asked of it."""
    with pytest.raises(llm.NotPrivate, match=f"pid {os.getpid()}, .*is not `ollama serve`"):
        llm.Ollama(stand_in)
    assert _Ollama.chats == []


def test_a_server_that_takes_the_port_mid_run_is_sent_nothing(stand_in, monkeypatch):
    """A run lasts minutes. The owner's server was there when it started; by the
    next request something else (here, this test process) has the port."""
    real = llm.listeners
    monkeypatch.setattr(llm, "listeners", lambda port: [own()])
    model = llm.Ollama(stand_in)
    model.generate("system", "the first prompt", seed=1)
    monkeypatch.setattr(llm, "listeners", real)
    with pytest.raises(llm.NotPrivate):
        model.generate("system", "the second prompt", seed=2)
    assert len(_Ollama.chats) == 1


@pytest.mark.parametrize("models", [[], [{"name": llm.MODEL, "digest": "another build"}]],
                         ids=["model missing", "another build"])
def test_not_private_is_said_before_anything_about_the_model(stand_in, monkeypatch, models):
    """Told only to pull the model, the owner would pull it into the wrong server."""
    from conscience import doctor

    _Ollama.tags = {"models": models}
    monkeypatch.setattr(llm, "HOST", stand_in)
    with pytest.raises(llm.NotPrivate):
        llm.Ollama()
    assert not doctor.check_local_model().advisory


def test_narrate_refuses_a_server_not_confirmed_private_before_sending(stand_in, monkeypatch,
                                                                     capsys):
    from conscience.__main__ import main

    monkeypatch.setattr(llm, "HOST", stand_in)
    assert main(["narrate"]) == 1
    err = capsys.readouterr().err
    assert "refusing the local model server" in err and "nothing of yours was sent" in err
    assert _Ollama.chats == []


def test_doctor_fails_not_warns_on_a_server_not_confirmed_private(stand_in, monkeypatch):
    from conscience import doctor

    monkeypatch.setattr(llm, "HOST", stand_in)
    check = doctor.check_local_model()
    assert (check.ok, check.advisory) == (False, False)
    assert "is not `ollama serve`" in check.detail
    assert "OLLAMA_NO_CLOUD=1 ollama serve" in check.fix
    assert not doctor.report([check], stream=io.StringIO())


# --- the checks catch what they claim to -----------------------------------------------

def failing(conn):
    return {f.name for f in verify_narrate.run_checks(conn) if not f.ok and not f.advisory}


def test_a_clean_narration_passes_every_check(selected):
    narrate(selected, FakeLLM())
    assert failing(selected) == set()
    advisories = {f.name for f in verify_narrate.run_checks(selected) if not f.ok}
    assert advisories == set()


def test_a_citation_smuggled_past_the_database_is_caught(selected):
    narrate(selected, FakeLLM())
    unshown = selected.execute("SELECT max(id) FROM messages WHERE id NOT IN"
                               " (SELECT message_id FROM narration_messages)").fetchone()[0]
    selected.execute("DROP TRIGGER claims_stay_cited_to_what_was_shown")
    selected.execute("UPDATE claims SET cited_message_ids = ? WHERE position = 0", (f"[{unshown}]",))
    assert "every citation is a message the model was shown" in failing(selected)


def test_an_uncited_claim_smuggled_past_the_database_is_caught(selected):
    narrate(selected, FakeLLM())
    selected.execute("PRAGMA ignore_check_constraints = ON")
    selected.execute("UPDATE claims SET cited_message_ids = '[]' WHERE position = 0")
    assert "every sentence kept carries a citation" in failing(selected)


def test_a_prompt_that_showed_another_conversation_is_caught(selected):
    narrate(selected, FakeLLM())
    bob_message = selected.execute(
        "SELECT message_id FROM narration_messages WHERE chat_kind = 'group' LIMIT 1").fetchone()[0]
    selected.execute("UPDATE narration_messages SET message_id = ? WHERE chat_kind = 'direct'"
                     " AND number = 1", (bob_message,))
    assert "each narration was shown only its own relationship" in failing(selected)


def test_an_unknown_prompt_version_is_caught(selected):
    narrate(selected, FakeLLM())
    selected.execute("UPDATE claims SET prompt_version = 'narrate-0' WHERE position = 0")
    assert "every sentence names the prompt version and model behind it" in failing(selected)


def test_a_version_no_prompt_ever_had_is_caught_even_when_consistent(selected):
    narrate(selected, FakeLLM())
    selected.execute("PRAGMA ignore_check_constraints = ON")
    selected.execute("UPDATE narrations SET prompt_version = 'narrate-0'")
    selected.execute("UPDATE claims SET prompt_version = 'narrate-0'")
    assert failing(selected) == {"every sentence names the prompt version and model behind it"}


def test_a_record_that_does_not_add_up_is_caught(selected):
    narrate(selected, FakeLLM())
    selected.execute("DELETE FROM claims WHERE position = 1")
    assert "each narration's counts match what is stored" in failing(selected)


def test_a_narration_older_than_the_picks_is_flagged_not_failed(selected):
    narrate(selected, FakeLLM())
    first = build(selected, person(selected, ADA), "direct").message_ids[0]
    selected.execute("UPDATE messages SET text = 'edited later' WHERE id = ?", (first,))
    stale = [f for f in verify_narrate.run_checks(selected) if not f.ok]
    assert [(f.name, f.advisory) for f in stale] == [("narrations up to date with M5's picks", True)]


# --- the command ------------------------------------------------------------------

def test_narrate_without_the_model_says_how_to_set_it_up(tmp_path, monkeypatch, capsys):
    import socket

    from conscience.__main__ import main

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{port}")
    assert main(["narrate"]) == 1
    assert "brew install ollama" in capsys.readouterr().err


def test_narrate_prints_counts_and_never_what_was_written(selected, tmp_path, monkeypatch, capsys):
    import conscience.db
    from conscience.__main__ import main

    selected.commit()
    secret = "You and them discussed the secretword plan. [1]"
    monkeypatch.setattr(llm, "Ollama", lambda: FakeLLM([secret] * 4))
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["narrate"]) == 0
    out = capsys.readouterr()
    assert "sentences kept" in out.out and "every sentence kept carries a citation" in out.out
    assert "secretword" not in out.out + out.err and "dinner" not in out.out
    assert main(["verify"]) in (0, 1)
    assert "Narration (M6):" in capsys.readouterr().out


# --- the owner's view ----------------------------------------------------------------

def shown_for(conn, query):
    import io

    from conscience.narrate.display import show_person

    out = io.StringIO()
    return show_person(conn, query, out), out.getvalue()


def test_each_sentence_is_shown_over_the_messages_it_cites(selected):
    shown = build(selected, person(selected, ADA), "direct").message_ids
    last = len(shown)          # its message id is far from its number, unlike the first few
    answer = f"You planned dinner downtown together. [1, {last}]\nYou grew very close."
    narrate(selected, FakeLLM([answer] * 3))
    found, text = shown_for(selected, "6135550123")
    assert found == 1
    lines = text.splitlines()
    at = lines.index("  You planned dinner downtown together.")
    first, final = (selected.execute("SELECT text FROM messages WHERE id = ?", (m,)).fetchone()[0]
                    for m in (shown[0], shown[-1]))
    assert shown[-1] != last
    assert lines[at + 1].startswith("      [1] ") and first[:40] in lines[at + 1]
    assert lines[at + 2].startswith(f"      [{last}] ") and final[:40] in lines[at + 2]
    assert "on attempt 1 of 3" in text
    assert "Written, and not kept:" in text and "(attempt 2, no citation) \"You grew very close.\"" in text


def test_a_person_never_narrated_says_why(selected):
    narrate(selected, FakeLLM())
    ada = person(selected, ADA)
    for table in ("claims", "claim_rejections", "narration_attempts", "narration_messages",
                  "narrations"):
        selected.execute(f"DELETE FROM {table} WHERE person_id = ?", (ada,))
    found, text = shown_for(selected, "6135550123")
    assert found == 1 and "Not narrated." in text


def test_narrate_person_needs_no_model(selected, tmp_path, monkeypatch, capsys):
    import socket

    import conscience.db
    from conscience.__main__ import main

    narrate(selected, FakeLLM())
    selected.commit()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(llm, "HOST", f"http://127.0.0.1:{port}")     # no server there
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["narrate", "--person", "6135550123"]) == 0
    assert "sentence(s) kept" in capsys.readouterr().out


def test_narrate_person_before_narrating_says_what_to_run(selected, tmp_path, monkeypatch, capsys):
    import conscience.db
    from conscience.__main__ import main

    selected.execute("CREATE TABLE nodes (x)")      # `graph` has run
    selected.commit()
    monkeypatch.setattr(conscience.db, "MEMORY_DB", tmp_path / "memory.db")
    assert main(["narrate", "--person", "6135550123"]) == 1
    assert "conscience narrate" in capsys.readouterr().err


def test_a_judge_trial_can_turn_thinking_on_and_give_it_room(server):
    llm.Ollama(server).generate("system text", "user text", seed=7, think=True, num_predict=4096)
    sent = _Ollama.chats[-1]
    assert sent["think"] is True and sent["options"]["num_predict"] == 4096
    assert {k: v for k, v in sent["options"].items() if k != "num_predict"} == \
        {**{k: v for k, v in llm.OPTIONS.items() if k != "num_predict"}, "seed": 7}


def test_the_setup_hint_starts_ollama_with_its_cloud_features_off():
    """With its defaults Ollama's server reaches ollama.com; the hint must not lead there."""
    assert "OLLAMA_NO_CLOUD=1 ollama serve" in llm.SETUP and llm.MODEL in llm.SETUP
    assert "brew services" not in llm.SETUP


def test_only_a_narration_that_kept_nothing_is_asked_again(selected):
    """One relationship narrated, the other's every attempt came back empty:
    the next run asks the empty one again — at most ATTEMPTS times, each
    recorded — and reuses the one that kept its sentences."""
    rels = selected.execute("SELECT DISTINCT person_id, chat_kind FROM selections"
                            " ORDER BY 1, 2").fetchall()
    assert len(rels) == 2
    first = narrate(selected, FakeLLM([CLEAN] + [""] * ATTEMPTS))
    assert first["narrated"] == 2
    empty = tuple(rels[1])
    kept = lambda: selected.execute(  # noqa: E731
        "SELECT accepted, attempts FROM narrations WHERE person_id = ? AND chat_kind = ?",
        empty).fetchone()
    assert tuple(kept()) == (0, ATTEMPTS)

    still = FakeLLM([""] * (ATTEMPTS * 2))
    second = narrate(selected, still)
    assert (second["reused"], second["narrated"]) == (1, 1)
    assert len(still.calls) == ATTEMPTS                  # the limit holds, per run
    assert tuple(kept()) == (0, ATTEMPTS)
    assert selected.execute("SELECT count(*) FROM narration_attempts WHERE person_id = ?"
                            " AND chat_kind = ?", empty).fetchone()[0] == ATTEMPTS

    third = FakeLLM()
    narrate(selected, third)
    assert len(third.calls) == 1 and kept()[0] > 0
    fourth = FakeLLM()
    narrate(selected, fourth)
    assert fourth.calls == []                            # both kept sentences: both reused


def test_a_slower_empty_retry_keeps_what_a_faster_run_saved(selected):
    """Two runs retry the same empty narration. The faster one saves its
    sentences while the slower one is still asking; the slower one, empty
    again, must not overwrite them."""
    from conscience.db import open_memory

    narrate(selected, FakeLLM([CLEAN] + [""] * ATTEMPTS))
    empty = tuple(selected.execute("SELECT DISTINCT person_id, chat_kind FROM selections"
                                   " ORDER BY 1, 2").fetchall()[1])
    path = selected.execute("PRAGMA database_list").fetchone()[2]

    class Slower(FakeLLM):
        def generate(self, system, user, *, seed):
            if not self.calls:                           # meanwhile, a faster run finishes
                other = open_memory(path)
                narrate(other, FakeLLM())
                other.close()
            return super().generate(system, user, seed=seed)

    saved = lambda: [tuple(r) for r in selected.execute(  # noqa: E731
        "SELECT position, text FROM claims WHERE person_id = ? AND chat_kind = ?"
        " ORDER BY position", empty)]
    slow = Slower([""] * ATTEMPTS)
    narrate(selected, slow)
    assert len(slow.calls) == ATTEMPTS
    assert saved(), "the faster run's sentences were overwritten by an empty retry"


def test_a_retry_whose_prompt_changed_meanwhile_keeps_the_newer_narration(selected):
    """A retry of an empty narration waits on the model; meanwhile a message in
    its prompt is edited and another run narrates the new prompt. The retry,
    empty again and asked about the old prompt, must keep the newer one (#17)."""
    from conscience.db import open_memory

    narrate(selected, FakeLLM([CLEAN] + [""] * ATTEMPTS))
    empty = tuple(selected.execute("SELECT DISTINCT person_id, chat_kind FROM selections"
                                   " ORDER BY 1, 2").fetchall()[1])
    path = selected.execute("PRAGMA database_list").fetchone()[2]

    class Slower(FakeLLM):
        def generate(self, system, user, *, seed):
            if not self.calls:
                other = open_memory(path)
                other.execute(
                    "UPDATE messages SET text = 'we moved it to saturday' WHERE id ="
                    " (SELECT message_id FROM narration_messages WHERE person_id = ?"
                    " AND chat_kind = ? AND number = 1)", empty)
                other.commit()
                narrate(other, FakeLLM())                  # the newer prompt, narrated
                other.close()
            return super().generate(system, user, seed=seed)

    slow = Slower([""] * ATTEMPTS)
    r = narrate(selected, slow)
    assert len(slow.calls) == ATTEMPTS
    digest = selected.execute("SELECT prompt_digest FROM narrations WHERE person_id = ?"
                              " AND chat_kind = ?", empty).fetchone()[0]
    assert digest == build(selected, *empty).digest       # the newer prompt's narration
    assert selected.execute("SELECT count(*) FROM claims WHERE person_id = ? AND chat_kind = ?",
                            empty).fetchone()[0] > 0
    assert r["outdated"] == 1
    assert "not kept                      1   (their messages changed" in generate.format_report(r)

