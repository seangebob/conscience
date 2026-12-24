"""M9: the made-up history, and every step of the pipeline run on it.

The demo is what the tests and a fresh clone run instead of anyone's messages, so
these tests hold it to what it promises: it is made up (fictional numbers
only), it is the same every time, it carries the two encoding problems the
real chat.db has, and each relationship reads as the shape it was written to
have. The whole pipeline then runs on it in this process — under the network
guard, with a hook that records any attempt to reach another machine.
"""

import os
import sqlite3
import sys

import pytest

from conscience import db as memdb
from conscience.demo import history
from conscience.retrieve import model

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "scripts"))
import demo as demo_script  # noqa: E402

EXPECTED_SHAPES = {("Mom", "direct"): "steady", ("Maya Chen", "direct"): "steady",
                   ("Theo Park", "direct"): "faded", ("Sam Okafor", "direct"): "reawakened",
                   ("Priya Nair", "direct"): "new", ("Jonah Weiss", "direct"): "seasonal"}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo")
    return folder, history.build(folder)


def snapshot(folder):
    conn = sqlite3.connect(folder / "snapshots" / "chat.db")
    conn.row_factory = sqlite3.Row
    return conn


# -- the history -------------------------------------------------------------

def test_every_handle_is_made_up(built):
    folder, _ = built
    for (ident,) in snapshot(folder).execute("SELECT id FROM handle"):
        assert (ident.startswith("+161355501") or ident.endswith("@example.com")
                or ident == history.CODES), ident


def test_the_same_seed_writes_the_same_history(built, tmp_path):
    folder, counts = built
    again = history.build(tmp_path)
    assert again == counts
    assert ((tmp_path / "snapshots" / "chat.db").read_bytes()
            == (folder / "snapshots" / "chat.db").read_bytes())
    other = history.build(tmp_path / "other", seed=8)
    assert other != counts


def test_it_carries_both_encoding_problems_and_tapbacks(built):
    folder, counts = built
    conn = snapshot(folder)
    seconds = conn.execute("SELECT count(*) FROM message WHERE date < 1e11"
                           " AND associated_message_type = 0").fetchone()[0]
    blob_only = conn.execute("SELECT count(*) FROM message WHERE text IS NULL"
                             " AND attributedBody IS NOT NULL").fetchone()[0]
    assert seconds == counts["in_seconds"] > 100
    assert blob_only == counts["in_blob"] > 100
    assert counts["tapbacks"] > 0
    assert counts["rows"] == counts["messages"] + counts["tapbacks"]


def test_the_manifest_matches_the_snapshot(built):
    import hashlib
    import json
    folder, counts = built
    manifest = json.loads((folder / "snapshots" / "manifest.json").read_text())
    assert manifest["chat_db"]["message_rows"] == counts["rows"]
    assert manifest["chat_db"]["sha256"] == hashlib.sha256(
        (folder / "snapshots" / "chat.db").read_bytes()).hexdigest()
    assert manifest["demo"] is True and (folder / history.MARKER).exists()


# -- the script never writes over real data ----------------------------------

def test_the_script_refuses_the_real_data_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("CONSCIENCE_DATA_DIR", str(tmp_path / "real"))
    for folder in (memdb.DEFAULT_DATA_DIR, tmp_path / "real"):
        with pytest.raises(demo_script.NotADemoFolder, match="real data folder"):
            demo_script.check_folder(folder)


def test_the_script_refuses_a_folder_it_did_not_make(tmp_path):
    (tmp_path / "memory.db").write_text("someone's")
    with pytest.raises(demo_script.NotADemoFolder, match="did not make"):
        demo_script.check_folder(tmp_path)
    assert demo_script.main(["--dir", str(tmp_path), "--build-only"]) == 2
    assert (tmp_path / "memory.db").read_text() == "someone's"


def test_the_script_rebuilds_its_own_folder(tmp_path):
    import io
    out = io.StringIO()
    folder = tmp_path / "demo"
    assert demo_script.main(["--dir", str(folder), "--build-only"], out=out) == 0
    assert demo_script.main(["--dir", str(folder), "--build-only"], out=out) == 0
    assert "made-up messages" in out.getvalue() and (folder / history.MARKER).exists()


def test_each_run_starts_from_the_snapshot_not_the_last_run(tmp_path):
    import io
    folder = tmp_path / "demo"
    assert demo_script.main(["--dir", str(folder), "--build-only"], out=io.StringIO()) == 0
    (folder / "memory.db").write_text("left over from the last run")
    assert demo_script.main(["--dir", str(folder), "--build-only"], out=io.StringIO()) == 0
    assert not (folder / "memory.db").exists()


# -- the whole pipeline, offline ---------------------------------------------

class StandInModel:
    """Answers like the local model, without one: a narration that cites the
    first two messages it was shown, and "yes" to every judge's question."""
    model_id = "stand-in@demo"

    def __init__(self, *_, **__):
        pass

    def generate(self, system, user, *, seed, **_):
        import re
        from conscience.ground import judge
        from conscience.narrate.llm import Reply
        if system == judge.SYSTEM:
            return Reply("yes", "stop", 50, 1, 0.0)
        shown = re.findall(r"^\s*\[(\d+)\]", user, flags=re.M)[:2]
        return Reply(f"You two kept in touch through these messages. [{', '.join(shown)}]",
                     "stop", 100, 20, 0.0)


LOCAL = ("127.0.0.1", "::1", "localhost")


@pytest.fixture
def offline_watch(monkeypatch):
    """Every attempt this process makes to reach another machine: the ones the
    guard stopped (each raises NetworkBlocked, even if the caller swallowed
    it), and any that got past it to a real socket call."""
    from conscience.netguard import NetworkBlocked
    seen, active = [], [True]
    real_init = NetworkBlocked.__init__

    def blocked(self, *args):
        seen.append(("blocked", args))
        real_init(self, *args)
    monkeypatch.setattr(NetworkBlocked, "__init__", blocked)

    def hook(event, args):
        if not active[0]:
            return
        if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
            address = args[1]
        elif event in ("socket.getaddrinfo", "socket.gethostbyname"):
            address = args
        else:
            return
        host = address[0] if isinstance(address, tuple) and address else address
        if isinstance(host, bytes):
            host = host.decode(errors="replace")
        if isinstance(host, str) and host not in LOCAL:
            seen.append((event, host))
    sys.addaudithook(hook)                 # cannot be removed: switched off instead
    yield seen
    active[0] = False


def test_the_watch_sees_an_attempt_even_when_it_is_swallowed(offline_watch):
    import socket
    try:
        socket.create_connection(("192.0.2.1", 443), timeout=1)   # TEST-NET: never routed
    except Exception:                      # swallowed, as careless code might
        pass
    assert offline_watch, "a blocked attempt went unrecorded"


def test_every_step_runs_on_the_demo_offline(tmp_path, monkeypatch, capsys, offline_watch):
    if model.problems():
        message = f"embedding model not fetched: run {model.FETCH}"
        if os.environ.get("CONSCIENCE_REQUIRE_MODEL"):
            pytest.fail(message)
        pytest.skip(message)
    from conscience import __main__ as cli
    from conscience.narrate import llm
    counts = history.build(tmp_path)
    snap = tmp_path / "snapshots"
    for name, value in {"DATA_DIR": tmp_path, "SNAPSHOT_DIR": snap, "CHAT_DB": snap / "chat.db",
                        "CONTACTS_DIR": snap / "contacts", "MEMORY_DB": tmp_path / "memory.db",
                        "OVERRIDES": tmp_path / "overrides.toml"}.items():
        monkeypatch.setattr(memdb, name, value)
    monkeypatch.setattr(llm, "Ollama", StandInModel)

    for step in ("ingest", "resolve", "graph", "shape", "retrieve", "narrate", "ground", "visual",
                 "verify"):
        argv = [step, "--messages"] if step == "visual" else [step]      # as the demo runs it
        assert cli.main(argv) == 0, f"{step} failed:\n{capsys.readouterr().out[-2000:]}"
    capsys.readouterr()

    mem = sqlite3.connect(tmp_path / "memory.db")
    q = lambda sql: mem.execute(sql).fetchall()  # noqa: E731
    # M1: every message, both date encodings read as the same calendar
    assert q("SELECT count(*) FROM messages") == [(counts["messages"],)]
    assert q("SELECT count(*) FROM messages WHERE text_source = 'attributedBody'") == [
        (counts["in_blob"],)]
    assert q("SELECT min(substr(ts_utc, 1, 4)), max(substr(ts_utc, 1, 4)) FROM messages") == [
        ("2023", "2025")]
    # M2: Maya's phone and email are one person; the landlord stays anonymous
    assert q("SELECT count(*) FROM person_handles ph JOIN persons p ON p.id = ph.person_id"
             " WHERE p.name = 'Maya Chen'") == [(2,)]
    assert q(f"SELECT count(*) > 20 FROM messages WHERE sender = '{history.MAYA_EMAIL}'") == [(1,)]
    assert q("SELECT count(*) FROM persons WHERE kind = 'person' AND name IS NULL"
             " AND is_self = 0") == [(1,)]
    # M3: the three cities, each said three times or more
    assert {n for (n,) in q("SELECT name FROM place_candidates WHERE kept = 1")} == {
        "toronto", "montreal", "vancouver"}
    # M4: each relationship reads as the shape it was written to have
    shapes = {(n, k): s for n, k, s in q("SELECT p.name, s.chat_kind, s.shape FROM shapes s"
                                         " JOIN persons p ON p.id = s.person_id")}
    assert {key: shapes.get(key) for key in EXPECTED_SHAPES} == EXPECTED_SHAPES
    # M5–M7: every shaped relationship picked, narrated, and every sentence checked
    shaped = q("SELECT count(*) FROM shapes")[0][0]
    assert q("SELECT count(DISTINCT person_id || chat_kind) FROM selections") == [(shaped,)]
    assert q("SELECT count(DISTINCT person_id || chat_kind) FROM claims") == [(shaped,)]
    assert q("SELECT count(*) FROM claim_checks") == q("SELECT count(*) FROM claims")
    # M8: the page, with every narrated sentence in it
    page = tmp_path / "visual"
    assert sorted(p.name for p in page.iterdir()) == ["app.js", "data.js", "explore.js", "index.html",
                                                      "messages-0000.js", "messages.js", "style.css"]
    json = __import__("json")
    data = json.loads((page / "data.js").read_text()[len("window.CONSCIENCE = "):].rstrip()[:-1])
    told = sum(len(s) for n in data["nodes"] for s in n["narration"].values())
    assert told == q("SELECT count(*) FROM claims")[0][0] > 0
    # and the explorer: every message, and every citation found among them
    index = json.loads((page / "messages.js").read_text()[len("window.CONSCIENCE_MESSAGES = "):].rstrip()[:-1])
    chunk = __import__("re").fullmatch(r'window\.CONSCIENCE_CHUNK\(0, "(\w+)", (.*)\);\n',
                                         (page / "messages-0000.js").read_text(), flags=16)   # re.DOTALL
    rows = json.loads(chunk[2])
    assert chunk[1] == index["generation"] == data["generation"]
    assert index["total"] == len(rows) == counts["messages"]
    cites = [c["id"] for n in data["nodes"] for s in n["narration"].values() for x in s for c in x["cites"]]
    assert cites and all(rows[index["cited"][str(i)]][0] == i for i in cites)
    # and nothing tried to leave the machine
    assert offline_watch == []


def fake_steps(monkeypatch, fail=None):
    """Stand in for each `python -m conscience STEP`, recording the steps; every
    other subprocess (the cloud-sync check's xattr) runs for real."""
    import subprocess
    real, ran = subprocess.run, []

    def run(cmd, **kw):
        if cmd[1:3] != ["-m", "conscience"]:
            return real(cmd, **kw)
        ran.append(" ".join(cmd[3:]))
        return subprocess.CompletedProcess(cmd, 3 if cmd[3] == fail else 0, "")
    monkeypatch.setattr(demo_script.subprocess, "run", run)
    return ran


def test_without_the_model_narrate_and_ground_are_skipped_and_said_to_be(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(demo_script, "model_ready", lambda: False)
    ran = fake_steps(monkeypatch)
    out = io.StringIO()
    assert demo_script.main(["--dir", str(tmp_path / "d")], out=out) == 0
    assert ran == ["ingest", "resolve", "graph", "shape", "retrieve", "visual --messages", "verify"]
    assert "=== narrate: skipped" in out.getvalue() and "=== ground: skipped" in out.getvalue()
    assert f"Open the page:  open '{tmp_path / 'd' / 'visual' / 'index.html'}'" in out.getvalue()


def test_require_model_fails_before_anything_runs_without_the_model(tmp_path, monkeypatch,
                                                                    capsys):
    """The recorded run must not skip narrate and ground: it fails before
    building or running anything instead."""
    import io
    monkeypatch.setattr(demo_script, "model_ready", lambda: False)
    ran = fake_steps(monkeypatch)
    out = io.StringIO()
    assert demo_script.main(["--require-model", "--dir", str(tmp_path / "d")], out=out) == 1
    assert ran == [] and not (tmp_path / "d").exists() and "skipped" not in out.getvalue()
    assert "pinned local model" in capsys.readouterr().err


def test_require_model_runs_narrate_and_ground_when_the_model_is_ready(tmp_path, monkeypatch):
    import io
    asked = []
    monkeypatch.setattr(demo_script, "model_ready", lambda: asked.append(1) or True)
    ran = fake_steps(monkeypatch)
    assert demo_script.main(["--require-model", "--dir", str(tmp_path / "d")],
                            out=io.StringIO()) == 0
    assert asked == [1]
    # ground is told to fail without the model too: it would otherwise fall back
    # to similarity alone if the model went away after this check
    flags = {"ground": " --require-model", "visual": " --messages"}
    assert ran == [s + flags.get(s, "") for s in demo_script.STEPS]


def test_require_model_needs_it_only_for_the_steps_that_use_it(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(demo_script, "model_ready", lambda: False)
    ran = fake_steps(monkeypatch)
    assert demo_script.main(["--require-model", "--dir", str(tmp_path / "d"), "--steps",
                             "ingest"], out=io.StringIO()) == 0
    assert ran == ["ingest"]


def test_build_only_never_asks_for_the_model(tmp_path, monkeypatch):
    """--build-only runs no step, so --require-model has nothing to require."""
    import io
    monkeypatch.setattr(demo_script, "model_ready", lambda: False)
    ran = fake_steps(monkeypatch)
    assert demo_script.main(["--require-model", "--build-only", "--dir", str(tmp_path / "d")],
                            out=io.StringIO()) == 0
    assert ran == [] and (tmp_path / "d" / history.MARKER).exists()


def test_no_open_hint_when_the_visual_was_not_asked_for(tmp_path, monkeypatch):
    import io
    fake_steps(monkeypatch)
    out = io.StringIO()
    assert demo_script.main(["--dir", str(tmp_path / "d"), "--steps", "ingest"], out=out) == 0
    assert "Open the page" not in out.getvalue()


def test_a_failing_step_stops_the_run(tmp_path, monkeypatch):
    import io
    monkeypatch.setattr(demo_script, "model_ready", lambda: True)
    ran = fake_steps(monkeypatch, fail="graph")
    assert demo_script.main(["--dir", str(tmp_path / "d")], out=io.StringIO()) == 3
    assert ran == ["ingest", "resolve", "graph"]
