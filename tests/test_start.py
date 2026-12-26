# `conscience start`, run on made-up histories. No test reaches the live Messages or Contacts.

import http.client
import json
import shutil
import sqlite3
import subprocess
import sys

import pytest

from conscience import __main__ as cli
from conscience import db as memdb
from conscience import doctor, failures, start, visual
from conscience.demo import history
from conscience.narrate import llm
from conscience.retrieve import model
from tests.test_demo import StandInModel


@pytest.fixture(autouse=True)
def _needs_the_embedding_model():
    if model.problems():
        pytest.skip(f"embedding model not fetched: run {model.FETCH}")


def point_at(folder, monkeypatch):
    # Points every path at `folder`, and the live ones at empty folders, so no test can reach the
    # owner's data.
    for name, env in (("MESSAGES_DIR", "CONSCIENCE_MESSAGES_DIR"),
                      ("ADDRESSBOOK_DIR", "CONSCIENCE_ADDRESSBOOK_DIR")):
        empty = folder.parent / f"no-live-{name.lower()}"
        empty.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(doctor, name, empty)
        monkeypatch.setenv(env, str(empty))
    snap = folder / "snapshots"
    paths = {"DATA_DIR": folder, "SNAPSHOT_DIR": snap, "CHAT_DB": snap / "chat.db",
             "CONTACTS_DIR": snap / "contacts", "MEMORY_DB": folder / "memory.db",
             "OVERRIDES": folder / "overrides.toml"}
    for name, value in paths.items():
        monkeypatch.setattr(memdb, name, value)
        monkeypatch.setattr(doctor, name, value)
    monkeypatch.setenv("CONSCIENCE_DATA_DIR", str(folder))
    monkeypatch.setenv("UV_OFFLINE", "1")


def no_model(*_args, **_kwargs):
    raise llm.ModelUnavailable(str(failures.model_not_running(llm.HOST, llm.SETUP)))


@pytest.fixture
def demo(tmp_path, monkeypatch):
    folder = tmp_path / "demo"
    history.build(folder)
    point_at(folder, monkeypatch)
    monkeypatch.setattr(llm, "Ollama", no_model)
    return folder


def run(capsys, **kw) -> tuple[int, str]:
    code = start.start(open_page=False, open_pane=lambda: pytest.fail("no pane to open"), **kw)
    captured = capsys.readouterr()
    return code, captured.out + captured.err


def private_words(folder) -> set[str]:
    # Every name, handle and message text in the history: none may be printed.
    conn = sqlite3.connect(folder / "memory.db")
    words = {name for (name,) in conn.execute("SELECT name FROM persons WHERE name IS NOT NULL")}
    words |= {key for (key,) in conn.execute("SELECT key FROM person_handles")}
    words |= {text for (text,) in conn.execute(
        "SELECT text FROM messages WHERE length(text) >= 12")}
    conn.close()
    return words


def test_start_builds_the_page_and_prints_counts_only(demo, capsys):
    code, out = run(capsys)
    assert code == 0, out
    for step in start.BUILD:
        assert f"== {step}\n" in out
    assert (demo / "visual" / "index.html").exists()
    assert "conscience start: done (built: ingest, resolve, graph, shape, retrieve)." in out
    words = private_words(demo)
    assert len(words) > 100                       # names, handles and texts to look for
    leaked = sorted(w for w in words if w in out)
    assert not leaked, f"printed {len(leaked)} names, handles or messages"


def test_a_second_run_builds_nothing(demo, capsys):
    assert run(capsys)[0] == 0
    code, out = run(capsys)
    assert code == 0
    for step in start.BUILD:
        assert f"== {step}: current, skipped" in out
    assert "nothing rebuilt: everything was current" in out


def test_without_the_model_only_the_summaries_are_skipped(demo, capsys):
    code, out = run(capsys)
    assert code == 0
    assert "== narrate\n" not in out and "== ground\n" not in out
    assert "== narrate, ground: skipped. No local model server is answering" in out
    assert "OLLAMA_NO_CLOUD=1 ollama serve" in out
    assert (demo / "visual" / "index.html").exists()


def test_with_the_model_ready_it_writes_the_summaries(demo, monkeypatch, capsys):
    monkeypatch.setattr(llm, "Ollama", StandInModel)
    code, out = run(capsys)
    assert code == 0, out
    assert "== narrate\n" in out and "== ground\n" in out
    conn = sqlite3.connect(demo / "memory.db")
    assert conn.execute("SELECT count(*) FROM narrations").fetchone()[0] > 0
    assert not run(capsys, no_narrate=True)[1].count("== narrate\n")


def test_a_server_not_confirmed_private_skips_the_summaries_and_says_why(demo, monkeypatch,
                                                                       capsys):
    def not_private():
        raise llm.NotPrivate("the server on the model's port is the Ollama app's (pid 9)",
                             llm.QUIT_APP)

    monkeypatch.setattr(llm, "Ollama", not_private)
    code, out = run(capsys)
    assert code == 0
    assert "the Ollama app's (pid 9)" in out and "pkill -x Ollama" in out
    assert "== narrate\n" not in out


def test_changed_contacts_rebuild_from_resolve_up_not_ingest(demo, capsys):
    assert run(capsys)[0] == 0
    (demo / "overrides.toml").write_text("# a correction, as the owner would add one\n")
    code, out = run(capsys)
    assert code == 0, out
    assert "== ingest: current, skipped" in out
    for step in ("resolve", "graph", "shape", "retrieve"):
        assert f"== {step}\n" in out


def test_a_failing_step_stops_the_run_and_keeps_what_was_built(demo, monkeypatch, capsys):
    real = start.run_step
    monkeypatch.setattr(start, "run_step", lambda step: 3 if step == "graph" else real(step))
    code, out = run(capsys)
    assert code == 3
    assert "`graph` failed (exit 3)" in out
    assert "== shape" not in out and not (demo / "visual").exists()
    assert "== ingest: current, skipped" in run(capsys)[1]   # what was built is kept


@pytest.mark.parametrize("change, says", [
    (("delenv", "UV_OFFLINE"), "export UV_OFFLINE=1"),
    (("machine", "x86_64"), "Apple Silicon"),
    (("mac_ver", "13.6"), "macOS 14 or later"),
], ids=["UV_OFFLINE unset", "Intel", "macOS 13"])
def test_preflight_stops_before_anything_runs(demo, monkeypatch, capsys, change, says):
    kind, value = change
    if kind == "delenv":
        monkeypatch.delenv(value)
    elif kind == "machine":
        monkeypatch.setattr(start.platform, "machine", lambda: value)
    else:
        monkeypatch.setattr(start.platform, "mac_ver", lambda: (value, ("", "", ""), "arm64"))
    code, out = run(capsys)
    assert code == 1 and says in out
    assert not (demo / "memory.db").exists()


# --- a folder that is not a demo's: access, then the copy ------------------------------------

@pytest.fixture
def live(tmp_path, monkeypatch):
    # A made-up history laid out as macOS keeps the real one, and an empty data folder.
    made = tmp_path / "made"
    history.build(made)
    messages, book = tmp_path / "Messages", tmp_path / "AddressBook"
    messages.mkdir()
    book.mkdir()
    shutil.copy(made / "snapshots" / "chat.db", messages / "chat.db")
    shutil.copy(made / "snapshots" / "contacts" / "main.abcddb", book / "AddressBook-v22.abcddb")
    for path in (messages / "chat.db", book / "AddressBook-v22.abcddb"):
        path.chmod(0o600)
    data = tmp_path / "data"
    point_at(data, monkeypatch)
    monkeypatch.setattr(doctor, "MESSAGES_DIR", messages)
    monkeypatch.setattr(doctor, "ADDRESSBOOK_DIR", book)
    monkeypatch.setenv("CONSCIENCE_MESSAGES_DIR", str(messages))
    monkeypatch.setenv("CONSCIENCE_ADDRESSBOOK_DIR", str(book))
    monkeypatch.setattr(llm, "Ollama", no_model)
    return data, messages


def test_without_access_it_opens_the_pane_says_what_to_do_and_runs_nothing(live, capsys):
    data, messages = live
    (messages / "chat.db").chmod(0o000)          # as without Full Disk Access
    opened = []
    try:
        code = start.start(open_page=False, open_pane=lambda: opened.append(1))
    finally:
        (messages / "chat.db").chmod(0o600)
    out = capsys.readouterr().out
    assert code == 1 and opened == [1]
    assert f'Switch on "{doctor.responsible_app()}"' in out and "Quit & Reopen" in out
    assert "conscience start` again" in out
    assert not (data / "snapshots").exists() and not (data / "memory.db").exists()


def test_with_access_it_copies_the_messages_then_builds(live, capsys):
    data, _ = live
    code, out = run(capsys)
    assert code == 0, out
    assert "== copying your messages and contacts (read-only)" in out
    assert (data / "snapshots" / "manifest.json").exists()
    assert "Copy of your messages: 1,674 messages" in out
    code, out = run(capsys)                       # a copy there: not taken again
    assert "== copying" not in out and "nothing rebuilt" in out
    code, out = run(capsys, refresh=True)         # unless asked
    assert "== copying" in out


def test_a_demo_folder_is_never_copied_into(demo, capsys):
    # The live Messages is the owner's: its copy must never land in a made-up history.
    code, out = run(capsys, refresh=True)
    assert code == 0
    assert "== copying" not in out and "no messages to copy again" in out


def test_another_data_folder_runs_in_a_process_of_its_own(demo):
    assert run_cli_once(demo)[0] == 0
    code, out = run_cli_once(demo)
    assert code == 0 and "nothing rebuilt" in out


def run_cli_once(folder) -> tuple[int, str]:
    done = subprocess.run([sys.executable, "-m", "conscience", "start", "--data-dir", str(folder),
                           "--no-narrate", "--no-open"], capture_output=True, text=True,
                          timeout=300)
    return done.returncode, done.stdout + done.stderr


# --- a step that wrote its output and then failed ----------------------------------------------

def test_ingest_that_fails_its_coverage_check_is_not_skipped_next_time(demo, monkeypatch, capsys):
    # `ingest` commits before it checks, so a failed run leaves the same tables as a good one.
    from conscience.ingest import pipeline

    real = pipeline.ingest
    monkeypatch.setattr(pipeline, "ingest",
                        lambda *a, **kw: {**real(*a, **kw), "text_coverage": 0.5})
    assert run(capsys)[0] == 1
    assert start.present("messages") and doctor.check_memory_db_current().ok
    code, out = run(capsys)                       # still failing: still stopped by it
    assert code == 1 and "== ingest\n" in out and "`ingest` failed" in out
    assert "== resolve" not in out
    monkeypatch.setattr(pipeline, "ingest", real)
    code, out = run(capsys)
    assert code == 0 and "== ingest\n" in out, out
    assert "nothing rebuilt" in run(capsys)[1]    # and once it has passed, it is current


@pytest.mark.parametrize("how", ["returns an error", "is interrupted"])
@pytest.mark.parametrize("step", start.BUILD)
def test_a_step_that_writes_its_output_and_then_fails_runs_again(demo, monkeypatch, capsys,
                                                                 step, how):
    real = start.run_step

    def fails_after_writing(name):
        code = real(name)
        if name != step:
            return code
        if how == "is interrupted":
            raise KeyboardInterrupt
        return 1

    monkeypatch.setattr(start, "run_step", fails_after_writing)
    if how == "is interrupted":
        with pytest.raises(KeyboardInterrupt):
            run(capsys)
        capsys.readouterr()
    else:
        assert run(capsys)[0] == 1
    assert start.present(cli.BUILDS[step])        # its output is there, and is not trusted
    monkeypatch.setattr(start, "run_step", real)
    code, out = run(capsys)
    assert code == 0 and f"== {step}\n" in out, out
    for earlier in cli.REQUIRES[step]:
        assert f"== {earlier}: current, skipped" in out


def test_a_step_run_by_hand_that_failed_is_not_skipped_either(demo, monkeypatch, capsys):
    from conscience.signal import verify

    assert run(capsys)[0] == 0
    real = verify.report
    monkeypatch.setattr(verify, "report", lambda findings: False)
    assert cli.main(["shape"]) == 1
    monkeypatch.setattr(verify, "report", real)
    out = run(capsys)[1]
    assert "== graph: current, skipped" in out and "== shape\n" in out and "== retrieve\n" in out


def test_a_layer_rebuilt_by_hand_leaves_what_was_built_on_it_to_rebuild(demo, capsys):
    # `graph` does not clear the picks made from the last graph.
    assert run(capsys)[0] == 0
    assert cli.main(["graph"]) == 0
    assert start.present("windows")
    out = run(capsys)[1]
    assert "== graph: current, skipped" in out and "== retrieve\n" in out


def test_a_history_built_before_failures_were_recorded_is_not_rebuilt(demo, capsys):
    # Rebuilding clears the summaries, which take hours: no record is not a failure.
    assert run(capsys)[0] == 0
    conn = sqlite3.connect(demo / "memory.db")
    conn.execute("DROP TABLE IF EXISTS unfinished_steps")
    conn.commit()
    conn.close()
    assert "nothing rebuilt" in run(capsys)[1]


# --- no Contacts database --------------------------------------------------------------------

@pytest.mark.parametrize("folder", ["empty", "missing", "accounts without one"])
def test_with_no_contacts_database_it_warns_and_builds(live, capsys, folder):
    # There is nothing Full Disk Access would unlock: asking for it again would never end.
    data, _ = live
    book = doctor.ADDRESSBOOK_DIR
    (book / "AddressBook-v22.abcddb").unlink()
    if folder == "missing":
        book.rmdir()
    elif folder == "accounts without one":
        (book / "Sources" / "an-account").mkdir(parents=True)
    code, out = run(capsys)                       # `run` fails the test if the pane opens
    assert code == 0, out
    assert "No Contacts database on this Mac" in out and "names may be missing" in out
    assert "Full Disk Access" not in out
    assert (data / "visual" / "index.html").exists()


@pytest.mark.parametrize("locked", ["database", "folder", "accounts", "one account"])
def test_contacts_that_are_there_but_locked_still_ask_for_access(live, capsys, locked):
    # A folder that can't be listed looks empty: that is not the same as having no Contacts.
    data, _ = live
    book = doctor.ADDRESSBOOK_DIR
    path = {"database": book / "AddressBook-v22.abcddb", "folder": book,
            "accounts": book / "Sources", "one account": book / "Sources" / "an-account"}[locked]
    if locked in ("accounts", "one account"):
        (book / "Sources" / "an-account").mkdir(parents=True)
        (book / "AddressBook-v22.abcddb").rename(
            book / "Sources" / "an-account" / "AddressBook-v22.abcddb")
    mode = path.stat().st_mode
    path.chmod(0o000)
    opened = []
    try:
        code = start.start(open_page=False, open_pane=lambda: opened.append(1))
    finally:
        path.chmod(mode)
    out = capsys.readouterr().out
    assert code == 1 and opened == [1] and "Full Disk Access" in out
    assert not (data / "snapshots").exists()


# --- a summary step that fails: the page is still written ------------------------------------

def model_that_fails(error, after: int, on_judge: bool = False):
    # The stand-in model, until `after` answers have been given; then `error`.
    from conscience.ground import judge

    class Fails(StandInModel):
        answered = 0

        def generate(self, system, user, *, seed, **kw):
            if (system == judge.SYSTEM) == on_judge:
                if Fails.answered == after:
                    raise error
                Fails.answered += 1
            return super().generate(system, user, seed=seed, **kw)
    return Fails


@pytest.mark.parametrize("error, says", [
    (llm.NotPrivate("no process of yours is listening on the model's port", "Start it again"),
     "no process of yours is listening"),
    (ConnectionResetError(54, "Connection reset by peer"), "Connection reset by peer"),
    (http.client.IncompleteRead(b"PARTIAL REPLY"), "IncompleteRead"),
    (json.JSONDecodeError("Expecting value", "PARTIAL REPLY", 0), "JSONDecodeError"),
], ids=["server gone", "reset", "cut off", "not JSON"])
def test_a_model_that_dies_partway_leaves_the_page_and_says_so(demo, monkeypatch, capsys,
                                                               error, says):
    monkeypatch.setattr(llm, "Ollama", model_that_fails(error, after=2))
    code, out = run(capsys)
    assert code == 0, out
    assert says in out and "PARTIAL REPLY" not in out
    assert "`narrate` failed" in out and "conscience start` again" in out
    assert "== ground\n" not in out
    assert "done, without all the summaries" in out
    assert (demo / "visual" / "index.html").exists()
    conn = sqlite3.connect(demo / "memory.db")
    assert conn.execute("SELECT count(*) FROM narrations").fetchone()[0] == 2     # kept
    conn.close()
    monkeypatch.setattr(llm, "Ollama", StandInModel)
    code, out = run(capsys)                       # and the next run finishes them
    assert code == 0 and "== retrieve: current, skipped" in out and "== ground\n" in out
    assert "without all the summaries" not in out


def test_a_judge_that_dies_leaves_the_page_and_says_the_sentences_are_unchecked(
        demo, monkeypatch, capsys):
    monkeypatch.setattr(llm, "Ollama",
                        model_that_fails(TimeoutError("timed out"), after=0, on_judge=True))
    code, out = run(capsys)
    assert code == 0, out
    assert "`ground` failed" in out and "not been checked" in out
    assert (demo / "visual" / "index.html").exists()


def test_a_summary_step_that_returns_an_error_leaves_the_page_too(demo, monkeypatch, capsys):
    monkeypatch.setattr(llm, "Ollama", StandInModel)
    real = start.run_step
    monkeypatch.setattr(start, "run_step", lambda step: 1 if step == "narrate" else real(step))
    code, out = run(capsys)
    assert code == 0 and "`narrate` failed" in out
    assert (demo / "visual" / "index.html").exists()


def test_a_blocked_connection_during_a_summary_still_stops_the_run(demo, monkeypatch, capsys):
    # Something tried to reach outside this Mac: never a detail beside a finished page.
    from conscience.netguard import NetworkBlocked

    monkeypatch.setattr(llm, "Ollama", model_that_fails(NetworkBlocked("example.com"), after=0))
    with pytest.raises(NetworkBlocked):
        run(capsys)
    assert not (demo / "visual").exists()


# --- no Messages database -------------------------------------------------------------------

@pytest.mark.parametrize("folder", ["empty", "missing"])
def test_with_no_messages_database_it_says_so_and_does_not_ask_for_access(live, capsys, folder):
    data, messages = live
    (messages / "chat.db").unlink()
    if folder == "missing":
        messages.rmdir()
    code, out = run(capsys)                       # `run` fails the test if the pane opens
    assert code == 1
    assert "no Messages history on this Mac" in out and "Open Messages" in out
    assert "Switch on" not in out
    assert not (data / "snapshots").exists()


def test_a_messages_folder_that_cannot_be_listed_still_asks_for_access(live, capsys):
    # As macOS leaves it without Full Disk Access: whether chat.db is there can't be known.
    _, messages = live
    messages.chmod(0o000)
    opened = []
    try:
        code = start.start(open_page=False, open_pane=lambda: opened.append(1))
    finally:
        messages.chmod(0o700)
    out = capsys.readouterr().out
    assert code == 1 and opened == [1] and "Switch on" in out


def test_a_list_fetched_after_the_graph_is_used_without_rebuilding_it(demo, monkeypatch, capsys):
    from conscience.graph import gazetteer

    assert run(capsys)[0] == 0
    entry = gazetteer.Entry(6167865, "city", "Toronto", 43.7, -79.42, "CA", "08", 2_600_000, ())
    monkeypatch.setattr(gazetteer, "problems", lambda: [])
    monkeypatch.setattr(gazetteer, "load", lambda: [entry])
    code, out = run(capsys)
    assert code == 0 and "== graph: current, skipped" in out
    assert "places on the map               1" in out and "toronto" not in out.lower()
    assert "== places" not in run(capsys)[1]         # once is enough


def test_a_summary_step_run_by_hand_counts_as_finished(demo, monkeypatch, capsys):
    from conscience import unfinished

    monkeypatch.setattr(llm, "Ollama", StandInModel)
    monkeypatch.setattr("conscience.netguard.install", lambda: None)
    for step in (*start.BUILD, "narrate"):
        assert cli.main([step]) == 0, step
    assert unfinished.steps() == {"ground"}           # its sentences are new
    assert cli.main(["ground"]) == 0
    assert unfinished.steps() == set()
    monkeypatch.setattr(llm, "Ollama", no_model)
    assert cli.main(["narrate"]) == 1                 # never began, so nothing was spoiled
    assert unfinished.steps() == set()
    capsys.readouterr()


# --- the message explorer ----------------------------------------------------------------------

def test_start_keeps_the_message_explorer_and_never_adds_it(demo, capsys):
    page = demo / "visual"
    assert run(capsys)[0] == 0 and not visual.has_explorer(page)
    assert cli.cmd_visual(False, messages=True) == 0
    chunks = sorted(p.name for p in page.glob("messages-*.js"))
    assert run(capsys)[0] == 0
    assert chunks and visual.has_explorer(page)
    assert sorted(p.name for p in page.glob("messages-*.js")) == chunks


def test_start_never_adds_the_messages_on_a_damaged_index(demo, capsys):
    page = demo / "visual"
    assert run(capsys)[0] == 0
    disabled = (page / "messages.js").read_bytes()
    for damaged in (b"", disabled.replace(b"\n", b"\r\n"), disabled[:-3], b"window.CONSCIENCE_MESSAGES = {"):
        (page / "messages.js").write_bytes(damaged)
        assert run(capsys)[0] == 0
        assert not list(page.glob("messages-*.js")), damaged
        assert (page / "messages.js").read_bytes() == disabled
