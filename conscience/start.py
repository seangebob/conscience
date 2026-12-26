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
import time
from pathlib import Path

from conscience import db, doctor, failures, unfinished

BUILD = ("ingest", "resolve", "graph", "shape", "retrieve")
SUMMARIES = ("narrate", "ground")
PIPELINE = BUILD + SUMMARIES
SNAPSHOT_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "snapshot.sh"

MIN_MACOS = 14
SUMMARY_RAM_GB = 16
BASE_SPACE = 400 * 2**20          # the models, the environment and an empty build
SPACE_PER_MESSAGE = 4 * 2**10     # the snapshot and memory.db, measured on the owner's history
# When `start` last opened the Full Disk Access pane: so the next run can tell an app
# not restarted since from one restarted that still has no access (the wrong app).
ASKED = ".access-asked"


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
        raise Stop(str(failures.intel(platform.machine())))
    version = platform.mac_ver()[0]
    major = int(version.split(".")[0]) if version.split(".")[0].isdigit() else 0
    if major < MIN_MACOS:
        raise Stop(str(failures.old_macos(version, MIN_MACOS)))
    if not offline():
        raise Stop(str(failures.not_offline()))
    local = doctor.check_data_dir_local()
    if not local.ok:
        raise Stop(f"{local.detail}\n  {local.fix}")
    model = doctor.check_embedding_model()
    if not model.ok:
        raise Stop(f"The embedding model is not set up ({model.detail}).\n  {model.fix}")


def offline() -> bool:
    return os.environ.get("UV_OFFLINE", "").lower() in ("1", "true")


def is_demo() -> bool:
    from conscience.demo.history import MARKER

    return (db.DATA_DIR / MARKER).exists()


def access(open_pane=None) -> str | None:
    """Full Disk Access can't be asked for: open the pane, say what to switch on, stop.

    A Mac with no Contacts database has nothing more to unlock, so it goes on and
    returns that warning. One with no Messages database has nothing to build from:
    it stops, and says that. Run again without access, it says which of two things
    went wrong: the app has been running since before the pane was opened (not
    restarted), or it started after and still has none (switched on for another app)."""
    app, pid = doctor.responsible_process()
    asked = db.DATA_DIR / ASKED
    messages, contacts = doctor.check_messages_access(app), doctor.check_contacts_access()
    if messages.ok and (contacts.ok or doctor.no_contacts_database()):
        asked.unlink(missing_ok=True)
        return None if contacts.ok else str(failures.no_contacts())
    if doctor.no_messages_database():
        raise Stop(str(failures.no_messages(str(doctor.MESSAGES_DIR))))
    began = doctor.process_started(pid) if pid else None
    when = _asked_at(asked)
    if when is None or began is None:
        failure = failures.no_access(app)
    elif began < when:
        failure = failures.not_restarted(app)
    else:
        failure = failures.wrong_app(app)
    if failure.key != "not-restarted":        # switched on already: the pane would be noise
        (open_pane or _open_pane)()
        # Every time it opens, not only the first: the next run compares with this one.
        db.DATA_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
        asked.write_text(f"{time.time():.0f}\n")
    raise Stop(str(failure))


def _asked_at(path: Path) -> float | None:
    try:
        return float(path.read_text().strip())
    except (OSError, ValueError):
        return None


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
    """None when narrate and ground can run; otherwise why not, and what to do."""
    from conscience.narrate import llm

    if no_narrate:
        return "left out, as asked (--no-narrate)."
    try:
        llm.Ollama()
    except llm.NotPrivate as error:
        return f"{error.reason[:1].upper()}{error.reason[1:]}. {error.fix}."
    except llm.ModelUnavailable as error:
        return " ".join(str(error).split())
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


# A layer that is there but out of date, and what changed under it.
STALE = {"ingest": "Your copy of Messages", "resolve": "Contacts, or your corrections in overrides.toml,"}


def run_step(step: str) -> int:
    from conscience import __main__ as cli

    return {"ingest": cli.cmd_ingest, "resolve": lambda: cli.cmd_resolve(None),
            "graph": lambda: cli.cmd_graph(True),
            "shape": lambda: cli.cmd_shape(False, None, 40), "retrieve": cli.cmd_retrieve,
            "narrate": lambda: cli.cmd_narrate(warn_memory=False),   # said already
            "ground": cli.cmd_ground}[step]()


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
    from conscience.__main__ import BUILDS

    out = out or sys.stdout
    try:
        preflight()
        demo = is_demo()
        say(f"conscience start: data folder {db.DATA_DIR}"
            + (" (a made-up history)" if demo else ""), out)
        problem = summaries_problem(no_narrate)
        ram = ram_gb()
        if problem is None and ram and ram < SUMMARY_RAM_GB:
            say(f"  {failures.little_memory(ram, SUMMARY_RAM_GB)}", out)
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
            warning = access(open_pane)
            if warning:
                say(f"  {warning}", out)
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
            say(f"  {failures.copy_stale()}", out)

        ran: set[str] = set()
        for step in BUILD:
            if current(step, ran):
                say(f"\n== {step}: current, skipped", out)
                continue
            if (step in STALE and not ran and present(BUILDS[step])
                    and step not in unfinished.steps()):    # failed last time: nothing changed
                say(f"\n  {failures.build_stale(STALE[step])}", out)
            say(f"\n== {step}", out)
            code = cli.tracked(step, lambda: run_step(step))
            if code != 0:
                say(f"\nconscience start: `{step}` failed (exit {code}). What was built before"
                    " it is kept; run `uv run python -m conscience start` again once it is"
                    " fixed.", out)
                return code
            ran.add(step)
            if step == "ingest":
                messages = count("SELECT count(*) FROM messages")
                if messages < failures.LITTLE_HISTORY:
                    say(f"\n  {failures.little_history(messages)}", out)
        failed = None
        if problem is not None:
            say(f"\n== narrate, ground: skipped. {problem}", out)
        else:
            for step in SUMMARIES:
                say(f"\n== {step}", out)
                why = summary_step(step)
                if why is None:
                    ran.add(step)
                    continue
                failed = step
                say(f"\n  {failures.summary_failed(step, why)}", out)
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
