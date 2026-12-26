"""`conscience start`: from nothing to an open page, picking up where it stopped.

One command for someone who is not the owner: check the Mac, ask for access
(and stop there, since macOS applies it only after a restart), copy the
messages, build each layer that is not already current, write the summaries
if the local model is ready and private, and open the page. Run twice, it
builds nothing the second time. The summaries are optional: if they fail
partway, it says so and still opens the page.

It prints counts only, like every step it runs. Its own lines name the app
that needs access and the data folder, never a person or a message.

A layer counts as current when its table is there, its last run succeeded, and
nothing below it was rebuilt since; `ingest` and `resolve` also compare their
inputs, as `doctor` does. The table alone is not enough: a step can write it and
then fail its own checks (conscience/unfinished.py).
"""

import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from conscience import db, doctor, unfinished

BUILD = ("ingest", "resolve", "graph", "shape", "retrieve")
SUMMARIES = ("narrate", "ground")
PIPELINE = BUILD + SUMMARIES
SNAPSHOT_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "snapshot.sh"

MIN_MACOS = 14
SUMMARY_RAM_GB = 16
BASE_SPACE = 400 * 2**20          # the models, the environment and an empty build
SPACE_PER_MESSAGE = 4 * 2**10     # the snapshot and memory.db, measured on the owner's history


class Stop(Exception):
    """Something to do before `start` can go on: printed as it is, then exit 1."""


def say(line: str = "", out=None) -> None:
    print(line, file=out or sys.stdout, flush=True)


# --- the Mac ----------------------------------------------------------------------------

def ram_gb() -> float:
    try:
        return int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True,
                                  text=True, timeout=5).stdout) / 2**30
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


def preflight() -> None:
    """Stop on what no later step can work around."""
    if platform.machine() != "arm64":
        raise Stop("conscience needs a Mac with Apple Silicon: ONNX Runtime has no build for"
                   f" Intel macOS (this Python reports {platform.machine()}). If this is an"
                   " Apple Silicon Mac, the Python running it is an Intel build, under Rosetta.")
    version = platform.mac_ver()[0]
    major = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 0
    if major < MIN_MACOS:
        raise Stop(f"conscience needs macOS {MIN_MACOS} or later; this Mac has"
                   f" {version or 'an unknown version'}.")
    if os.environ.get("UV_OFFLINE", "").lower() not in ("1", "true"):
        raise Stop("Set UV_OFFLINE=1 first, or uv may connect to check its downloads:\n"
                   "  export UV_OFFLINE=1\n  uv run python -m conscience start")
    local = doctor.check_data_dir_local()
    if not local.ok:
        raise Stop(f"{local.detail}\n  {local.fix}")
    model = doctor.check_embedding_model()
    if not model.ok:
        raise Stop(f"The embedding model is not set up ({model.detail}).\n  {model.fix}")


def is_demo() -> bool:
    from conscience.demo.history import MARKER

    return (db.DATA_DIR / MARKER).exists()


def access(open_pane=None, out=None) -> None:
    """Full Disk Access can't be asked for: open the pane, say what to switch on, stop.

    A Mac with no Contacts database has nothing more to unlock, so it goes on without.
    One with no Messages database has nothing to build from: it stops, and says that."""
    app = doctor.responsible_app()
    messages, contacts = doctor.check_messages_access(app), doctor.check_contacts_access()
    if messages.ok and contacts.ok:
        return
    if messages.ok and doctor.no_contacts_database():
        say("  No Contacts database on this Mac: names may be missing, and people shown by"
            " phone number or email.", out)
        return
    if doctor.no_messages_database():
        raise Stop(
            f"There is no Messages history on this Mac: no chat.db in {doctor.MESSAGES_DIR}."
            " Full Disk Access is not what is missing.\n"
            "  Open Messages, sign in, and let your conversations arrive. Then run"
            " `uv run python -m conscience start` again.")
    (open_pane or _open_pane)()
    raise Stop(
        f'conscience needs Full Disk Access to read Messages and Contacts.'
        f' System Settings is open at Privacy & Security › Full Disk Access.\n'
        f'  1. Switch on "{app}".\n'
        f'  2. Choose Quit & Reopen when macOS asks (or quit {app} with ⌘Q and open it again):'
        f' macOS gives access only to an app started after it was switched on.\n'
        f'  3. Run `uv run python -m conscience start` again.')


def _open_pane() -> None:
    subprocess.run(["open", doctor.FDA_PANE], check=False)


def space() -> None:
    messages = 0
    try:
        conn = sqlite3.connect(f"{(doctor.MESSAGES_DIR / 'chat.db').resolve().as_uri()}?mode=ro",
                               uri=True)
        messages = conn.execute("SELECT count(*) FROM message").fetchone()[0]
        conn.close()
    except sqlite3.Error:
        pass
    need = BASE_SPACE + SPACE_PER_MESSAGE * messages
    folder = db.DATA_DIR
    while not folder.exists():
        folder = folder.parent
    free = shutil.disk_usage(folder).free
    if free < need:
        raise Stop(f"Not enough free disk space: about {need / 2**30:.1f} GB is needed for"
                   f" {messages:,} messages, and {free / 2**30:.1f} GB is free.")


# --- the summaries ---------------------------------------------------------------------

def summaries_problem(no_narrate: bool) -> str | None:
    """None when narrate and ground can run; otherwise one line on why not, and what to do."""
    from conscience.narrate import llm

    if no_narrate:
        return "skipped, as asked (--no-narrate)"
    try:
        llm.Ollama()
    except llm.NotPrivate as error:
        return f"not written — {error.reason}. {error.fix}"
    except llm.ModelUnavailable as error:
        return ("not written — the local model is not ready: " + str(error).split("\n")[0].rstrip(".")
                + f". To have them: {llm.SETUP} (docs/setup.md, step 9)")
    return None


# --- the build --------------------------------------------------------------------------

def present(table: str) -> bool:
    if not db.MEMORY_DB.exists():
        return False
    try:
        conn = sqlite3.connect(f"{db.MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)
        found = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
                             (table,)).fetchone()
        if found and table in ("messages", "persons"):
            found = conn.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
        conn.close()
        return bool(found)
    except sqlite3.Error:
        return False


def current(step: str, ran: set[str]) -> bool:
    from conscience.__main__ import BUILDS, REQUIRES

    if any(earlier in ran for earlier in REQUIRES[step]) or not present(BUILDS[step]):
        return False
    if step in unfinished.steps():
        return False                  # it wrote its table, and then failed or was stopped
    if step == "ingest":
        return doctor.check_memory_db_current().ok
    if step == "resolve":
        return doctor.check_resolution_current().ok
    return True


def count(sql: str) -> int:
    try:
        conn = sqlite3.connect(f"{db.MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)
        n = conn.execute(sql).fetchone()[0]
        conn.close()
        return n
    except sqlite3.Error:
        return 0


def run_step(step: str) -> int:
    from conscience import __main__ as cli

    return {"ingest": cli.cmd_ingest, "resolve": lambda: cli.cmd_resolve(None),
            "graph": lambda: cli.cmd_graph(True),
            "shape": lambda: cli.cmd_shape(False, None, 40), "retrieve": cli.cmd_retrieve,
            "narrate": cli.cmd_narrate, "ground": cli.cmd_ground}[step]()


def summary_step(step: str) -> str | None:
    """Run `narrate` or `ground`: None if it worked, otherwise why not. The page doesn't
    need them, so whatever the model or its server does, `start` goes on to write it."""
    from conscience import __main__ as cli
    from conscience.narrate.llm import ModelUnavailable
    from conscience.netguard import NetworkBlocked

    try:
        code = cli.tracked(step, lambda: run_step(step))
    except NetworkBlocked:
        raise                         # an attempt to leave this Mac is never a detail
    except (ModelUnavailable, OSError) as error:
        return f"{type(error).__name__}: {error}"
    except Exception as error:
        # Only its kind: what it says could quote a reply, or a message.
        return type(error).__name__
    return None if code == 0 else f"exit {code}"


def start(*, no_narrate: bool = False, refresh: bool = False, open_page: bool = True,
          out=None, open_pane=None) -> int:
    from conscience import __main__ as cli

    out = out or sys.stdout
    try:
        preflight()
        demo = is_demo()
        say(f"conscience start: data folder {db.DATA_DIR}"
            + (" (a made-up history)" if demo else ""), out)
        problem = summaries_problem(no_narrate)
        ram = ram_gb()
        if problem is None and ram and ram < SUMMARY_RAM_GB:
            say(f"  This Mac has {ram:.0f} GB of memory; summaries need about {SUMMARY_RAM_GB} GB"
                " and may fail.", out)
        say("  Summaries: " + ("will be written by the local model on this Mac" if problem is None
                               else problem), out)

        # Access and the copy. A made-up history needs neither: it is its own snapshot.
        snapshot = doctor.check_snapshot()
        if demo:
            if not snapshot.ok:
                raise Stop(f"This made-up history has no snapshot: {snapshot.detail}."
                           " Run `uv run python scripts/demo.py --build-only` first.")
            if refresh:
                say("  A made-up history: there are no messages to copy again.", out)
        else:
            access(open_pane, out)
            if refresh or not snapshot.ok:
                space()
                say("\n== copying your messages and contacts (read-only)", out)
                env = {**os.environ, "CONSCIENCE_DATA_DIR": str(db.DATA_DIR)}
                done = subprocess.run(["bash", str(SNAPSHOT_SCRIPT)], env=env)
                if done.returncode != 0:
                    raise Stop("Copying the messages failed (above). Nothing was built.")
                snapshot = doctor.check_snapshot()
        say(f"  Copy of your messages: {snapshot.detail}", out)
        fresh = doctor.check_snapshot_fresh()
        if not demo and not fresh.ok:
            say("  Messages has changed since this copy was taken:"
                " `conscience start --refresh` takes a new one.", out)

        ran: set[str] = set()
        for step in BUILD:
            if current(step, ran):
                say(f"\n== {step}: current, skipped", out)
                continue
            say(f"\n== {step}", out)
            code = cli.tracked(step, lambda: run_step(step))
            if code != 0:
                say(f"\nconscience start: `{step}` failed (exit {code}). What was built before"
                    " it is kept; run `uv run python -m conscience start` again once it is"
                    " fixed.", out)
                return code
            ran.add(step)
        failed = None
        if problem is not None:
            say(f"\n== narrate, ground: {problem}", out)
        else:
            for step in SUMMARIES:
                say(f"\n== {step}", out)
                why = summary_step(step)
                if why is None:
                    ran.add(step)
                    continue
                failed = step
                left = ("Summaries already written are kept; any new ones have not been checked."
                        if step == "narrate" else
                        "The summaries are written, but have not been checked.")
                say(f"\n  `{step}` failed ({why}). {left} The page doesn't need them. To finish"
                    " them, run `uv run python -m conscience start` again with the local model"
                    " running.", out)
                break

        suggestions = count("SELECT count(*) FROM merge_suggestions")
        if suggestions:
            say(f"\n  {suggestions:,} possible matches between phone numbers and emails"
                " to confirm: `uv run python -m conscience suggestions` shows them (it shows"
                " handles: run it yourself).", out)
        say("\n== visual", out)
        code = cli.cmd_visual(open_page)
        if code == 0:
            built = "nothing rebuilt: everything was current" if not ran else (
                "built: " + ", ".join(s for s in PIPELINE if s in ran))
            say("\nconscience start: done" + (", without all the summaries" if failed else "")
                + f" ({built}).", out)
        return code
    except Stop as stop:
        say(f"\nconscience start: {stop}", out)
        return 1
