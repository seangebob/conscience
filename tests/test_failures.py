"""Every failure in the catalogue, met as a user would meet it, says its message.

docs/next-steps.md, section 5: each row has a test that triggers it and
asserts the message, and none reaches the user as a traceback. The access
tests run on a made-up history laid out as macOS keeps the real one; the
live Messages and Contacts are never reached (tests/test_start.py).
"""

import inspect
import os
import re
import socket
import time
from pathlib import Path

import pytest

from conscience import doctor, failures, start
from conscience.narrate import llm
from tests.test_demo import StandInModel
from tests.test_narrate import _Ollama, server, stand_in  # noqa: F401  (fixtures)
from tests.test_start import demo, live, run  # noqa: F401  (fixtures)

DOCS = Path(__file__).resolve().parents[1] / "docs" / "troubleshooting.md"


def catalogue() -> list[failures.Failure]:
    """Each function in the catalogue, called with stand-in arguments."""
    stand_ins = {str: "x", int: 1, float: 1.0}
    out = []
    for _, fn in inspect.getmembers(failures, inspect.isfunction):
        if fn.__module__ == failures.__name__ and inspect.signature(fn).return_annotation in (
                failures.Failure, "Failure"):
            args = [stand_ins[p.annotation if not isinstance(p.annotation, str) else
                              {"str": str, "int": int, "float": float}[p.annotation]]
                    for p in inspect.signature(fn).parameters.values()]
            out.append(fn(*args))
    return out


def test_every_failure_has_a_message_a_fix_and_a_place_in_the_docs():
    found = catalogue()
    assert len(found) == 16             # and two worded where they are detected: ELSEWHERE
    text = DOCS.read_text()
    for failure in found:
        assert failure.message and failure.fix
        assert f"(`{failure.key}`)" in text, f"{failure.key} is not in docs/troubleshooting.md"
    for key in failures.ELSEWHERE:
        assert f"(`{key}`)" in text
    keys = [f.key for f in found] + list(failures.ELSEWHERE)
    assert len(keys) == len(set(keys))
    documented = set(re.findall(r"\(`([a-z-]+)`\)", text))
    assert documented == set(keys), "docs/troubleshooting.md lists a failure the code doesn't"


# --- access ----------------------------------------------------------------------------

def without_access(live):
    data, messages = live
    (messages / "chat.db").chmod(0o000)
    return data, messages


@pytest.fixture
def no_access(live):
    data, messages = without_access(live)
    yield data
    (messages / "chat.db").chmod(0o600)


def run_without(capsys, monkeypatch, started):
    """Run start without access, as Terminal (pid 4242), started at `started`."""
    monkeypatch.setattr(doctor, "responsible_process", lambda pid=None: ("Terminal", 4242))
    monkeypatch.setattr(doctor, "process_started", lambda pid: started)
    opened = []
    code = start.start(open_page=False, open_pane=lambda: opened.append(1))
    return code, capsys.readouterr().out, opened


def test_no_access_opens_the_pane_and_says_switch_on_then_quit_and_reopen(no_access, capsys,
                                                                       monkeypatch):
    code, out, opened = run_without(capsys, monkeypatch, time.time() - 3600)
    assert code == 1 and opened == [1]
    assert failures.no_access("Terminal").fix in out
    assert (no_access / start.ASKED).exists()
    assert not (no_access / "snapshots").exists()


def test_access_switched_on_but_the_app_not_restarted_says_quit_it_fully(no_access, capsys,
                                                                       monkeypatch):
    run_without(capsys, monkeypatch, time.time() - 3600)        # asked: the pane opened
    code, out, opened = run_without(capsys, monkeypatch, time.time() - 3600)
    assert code == 1 and opened == []                            # it's on: no pane this time
    assert "has been running since before access was switched on" in out
    assert "Quit Terminal fully (⌘Q" in out


def test_access_given_to_another_app_names_the_one_conscience_runs_inside(no_access, capsys,
                                                                        monkeypatch):
    run_without(capsys, monkeypatch, time.time() - 3600)
    code, out, opened = run_without(capsys, monkeypatch, time.time() + 60)   # restarted since
    assert code == 1 and opened == [1]
    assert "Access goes to the app conscience runs inside: here that is Terminal" in out


def test_the_right_app_switched_on_after_the_wrong_one_still_needs_a_restart(no_access, capsys,
                                                                            monkeypatch):
    """The pane opened again for the wrong app: that is the time to compare with now."""
    run_without(capsys, monkeypatch, time.time() - 7200)
    (no_access / start.ASKED).write_text(f"{time.time() - 3600:.0f}\n")       # an hour ago
    restarted = time.time() - 1800
    _, out, opened = run_without(capsys, monkeypatch, restarted)
    assert opened == [1] and failures.wrong_app("Terminal").message in out
    code, out, opened = run_without(capsys, monkeypatch, restarted)           # not since
    assert code == 1 and opened == []
    assert failures.not_restarted("Terminal").message in out


def test_access_given_clears_what_was_asked(live, capsys, monkeypatch):
    data, messages = live
    (messages / "chat.db").chmod(0o000)
    run_without(capsys, monkeypatch, time.time() - 3600)
    (messages / "chat.db").chmod(0o600)
    assert run(capsys)[0] == 0
    assert not (data / start.ASKED).exists()


def test_no_contacts_database_says_names_may_be_missing_and_builds_anyway(live, capsys):
    data, _ = live
    # One switch covers both, so Messages readable and Contacts not means no Contacts
    # database: the Contacts app never opened on this Mac.
    (doctor.ADDRESSBOOK_DIR / "AddressBook-v22.abcddb").unlink()
    code, out = run(capsys)
    assert code == 0, out
    assert failures.no_contacts().message in out
    assert (data / "visual" / "index.html").exists()


def test_no_messages_history_says_so_and_does_not_ask_for_access(live, capsys):
    data, messages = live
    (messages / "chat.db").unlink()
    code, out = run(capsys)                       # `run` fails the test if the pane opens
    assert code == 1 and failures.no_messages(str(messages)).message in out
    check = doctor.check_messages_access("Terminal")       # and `doctor` gives the same advice
    said = failures.no_messages(str(messages))
    assert not check.ok and (check.detail, check.fix) == (said.message, said.fix)


# --- the copy and the build ------------------------------------------------------------

def test_a_stale_copy_says_how_to_take_a_new_one(live, capsys):
    assert run(capsys)[0] == 0
    chat = doctor.MESSAGES_DIR / "chat.db"
    later = time.time() + 120
    os.utime(chat, (later, later))                # Messages wrote after the copy
    code, out = run(capsys)
    assert code == 0 and failures.copy_stale().fix in out
    assert doctor.check_snapshot_fresh().fix == failures.copy_stale().fix


def test_a_stale_build_says_it_is_rebuilding(demo, capsys):
    assert run(capsys)[0] == 0
    (demo / "overrides.toml").write_text("# a correction\n")
    code, out = run(capsys)
    assert code == 0
    assert "Contacts, or your corrections in overrides.toml, changed since the last build" in out
    assert "Rebuilding from the current copy" in out


def test_a_step_run_again_after_failing_does_not_say_the_data_changed(demo, capsys, monkeypatch):
    from conscience import unfinished

    assert run(capsys)[0] == 0
    monkeypatch.setattr(unfinished, "steps", lambda: {"resolve"})
    code, out = run(capsys)
    assert code == 0 and "== resolve\n" in out
    assert "changed since the last build" not in out


def test_a_short_history_says_so_and_the_page_is_still_written(demo, capsys, monkeypatch):
    monkeypatch.setattr(failures, "LITTLE_HISTORY", 10_000)
    code, out = run(capsys)
    assert code == 0
    assert "messages: not enough history for many shapes or summaries yet" in out
    assert (demo / "visual" / "index.html").exists()


# --- the local model -------------------------------------------------------------------

def test_no_model_server_says_start_one_in_another_window():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(llm.ModelUnavailable) as caught:
        llm.Ollama(f"http://127.0.0.1:{port}")
    assert "No local model server is answering" in str(caught.value)
    assert "OLLAMA_NO_CLOUD=1 ollama serve" in str(caught.value)


def test_model_not_downloaded_says_pull_it_with_its_size(server):  # noqa: F811
    _Ollama.tags = {"models": [{"name": "llama3.1:8b", "digest": "1" * 64}]}
    with pytest.raises(llm.ModelUnavailable) as caught:
        llm.Ollama(server)
    assert f"`ollama pull {llm.MODEL}` (7.6 GB)" in str(caught.value)


def test_port_taken_by_something_else_names_it(stand_in):  # noqa: F811
    """No patching: lsof and ps find this test's own Python on the port."""
    with pytest.raises(llm.NotPrivate, match="something other than Ollama is using the model's"
                                             f" port: pid {os.getpid()}"):
        llm.Ollama(stand_in)


def test_a_summary_step_that_fails_still_leaves_the_page(demo, capsys, monkeypatch):
    from conscience import __main__ as cli

    monkeypatch.setattr(llm, "Ollama", StandInModel)
    monkeypatch.setattr(cli, "cmd_ground", lambda *a, **k: 1)
    code, out = run(capsys)
    assert code == 0
    assert "`ground` failed (exit 1). The summaries are written, but have not been checked." in out
    assert (demo / "visual" / "index.html").exists()


def test_little_memory_warns_before_the_summaries(demo, capsys, monkeypatch):
    monkeypatch.setattr(llm, "Ollama", StandInModel)
    monkeypatch.setattr(start, "ram_gb", lambda: 8.0)
    code, out = run(capsys)
    assert code == 0
    assert "This Mac has 8 GB of memory; summaries need about 16 GB" in out


def test_start_warns_of_little_memory_only_once(demo, capfd, monkeypatch):
    monkeypatch.setattr(llm, "Ollama", StandInModel)
    monkeypatch.setattr(start, "ram_gb", lambda: 8.0)
    assert start.start(open_page=False, open_pane=lambda: None) == 0
    said = capfd.readouterr()
    assert (said.out + said.err).count("This Mac has 8 GB of memory") == 1


# --- the Mac and the setup -------------------------------------------------------------

def test_an_intel_mac_is_told_before_any_step(monkeypatch, capsys):
    from conscience import __main__ as cli

    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    assert cli.main(["doctor"]) == 1
    err = capsys.readouterr().err
    assert "needs a Mac with Apple Silicon" in err and "Traceback" not in err


def test_old_macos_stops_start_with_how_to_update(demo, capsys, monkeypatch):
    monkeypatch.setattr(start.platform, "mac_ver", lambda: ("13.6", ("", "", ""), "arm64"))
    code, out = run(capsys)
    assert code == 1 and "needs macOS 14 or later; this Mac has 13.6" in out
    assert "Software Update" in out


def test_uv_offline_unset_is_said_by_start_and_by_doctor(demo, capsys, monkeypatch):
    monkeypatch.delenv("UV_OFFLINE")
    code, out = run(capsys)
    assert code == 1 and failures.not_offline().fix in out
    check = doctor.check_offline()
    assert (check.ok, check.advisory) == (False, True) and check.fix == failures.not_offline().fix


def test_a_blocked_connection_is_reported_as_a_bug_not_a_traceback(monkeypatch, capsys):
    from conscience import __main__ as cli

    def reaches_out():
        socket.create_connection(("example.com", 443), timeout=1)

    monkeypatch.setattr(cli, "cmd_ingest", reaches_out)
    assert cli.main(["ingest"]) == 1
    err = capsys.readouterr().err
    assert "the network guard stopped it: nothing was sent" in err
    assert "please report it" in err and "Traceback" not in err
