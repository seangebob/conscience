"""Preflight checks: can this machine run the pipeline, and is the data ready?

Every check reports a fix, so a failure says what to do next rather than just
what went wrong.
"""

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from conscience import netguard
from conscience.db import (CHAT_DB, CONTACTS_DIR, DATA_DIR, MEMORY_DB, OVERRIDES, SNAPSHOT_DIR,
                         file_sha256,
                         synced_location)

MESSAGES_DIR = Path(os.environ.get("CONSCIENCE_MESSAGES_DIR", Path.home() / "Library/Messages"))
ADDRESSBOOK_DIR = Path(
    os.environ.get("CONSCIENCE_ADDRESSBOOK_DIR", Path.home() / "Library/Application Support/AddressBook")
)
FDA_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"


def _parse_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    fix: str = ""
    advisory: bool = False  # reported, but does not hold the pipeline back


def responsible_app(pid: int | None = None) -> str:
    """The .app bundle TCC attributes this process to — the one to grant access.

    Walks up the process tree to the outermost .app, since a shell started by
    VS Code is granted access through VS Code, not through itself.
    """
    return responsible_process(pid)[0]


def responsible_process(pid: int | None = None) -> tuple[str, int | None]:
    """The app `responsible_app` names, and its process id when it was found."""
    pid = pid if pid is not None else os.getppid()
    app, app_pid = "", None
    for _ in range(24):  # bounded: pid 1 ends the walk, but never loop forever
        try:
            out = subprocess.run(
                ["ps", "-o", "ppid=,comm=", "-p", str(pid)],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
        except (subprocess.SubprocessError, OSError):
            break
        if not out:
            break
        ppid, _, comm = out.partition(" ")
        if ".app/" in comm:
            app = comm[: comm.index(".app/") + 4].split("/")[-1][: -len(".app")]
            app_pid = pid
        try:
            pid = int(ppid)
        except ValueError:
            break
        if pid <= 1:
            break
    if not app and os.environ.get("TERM_PROGRAM") == "vscode":
        app = "Visual Studio Code"
    return (app or "your terminal app"), app_pid


def process_started(pid: int) -> float | None:
    """When a process started, in seconds since the epoch; None if it can't be read."""
    try:
        out = subprocess.run(["/bin/ps", "-o", "lstart=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5, env={**os.environ, "LC_ALL": "C"}).stdout
        return datetime.strptime(" ".join(out.split()), "%a %b %d %H:%M:%S %Y").timestamp()
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def check_offline() -> Check:
    from conscience import failures

    ok = os.environ.get("UV_OFFLINE", "").lower() in ("1", "true")
    failure = failures.not_offline()
    return Check("uv kept offline", ok, "UV_OFFLINE=1" if ok else failure.message, failure.fix,
                 advisory=True)


def check_data_dir_local() -> Check:
    where = synced_location(DATA_DIR) or synced_location(MEMORY_DB)
    return Check(
        "Data dir is not cloud-synced",
        where is None,
        str(DATA_DIR) if where is None else where,
        "Set CONSCIENCE_DATA_DIR to a local path, e.g. ~/Library/Application Support/conscience",
    )


def check_sqlite() -> Check:
    path = shutil.which("sqlite3")
    return Check(
        "sqlite3 CLI",
        bool(path),
        path or "not found",
        "Install the Xcode command line tools: xcode-select --install",
    )


def _readable_db(path: Path) -> tuple[bool, str]:
    if not path.exists():
        return False, f"{path} does not exist"
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        conn.execute("SELECT 1").fetchone()
        conn.close()
        return True, str(path)
    except sqlite3.Error as e:
        return False, f"{path}: {e}"
    except OSError as e:  # PermissionError surfaces here for the directory
        return False, f"{path}: {e}"


def check_messages_access(app: str) -> Check:
    from conscience import failures

    if no_messages_database():        # nothing to grant access to: say what `start` says
        none = failures.no_messages(str(MESSAGES_DIR))
        return Check("Messages database readable", False, none.message, none.fix)
    try:
        ok, detail = _readable_db(MESSAGES_DIR / "chat.db")
    except PermissionError as e:
        ok, detail = False, str(e)
    return Check(
        "Messages database readable",
        ok,
        detail,
        f'Grant Full Disk Access to "{app}", then QUIT AND REOPEN it (a restart is required):\n'
        f"       open '{FDA_PANE}'",
    )


def contacts_dbs() -> list[Path]:
    """Candidate Contacts databases: one per account, plus a top-level one.

    A path can be discoverable while still being unreadable, so callers must
    open each one rather than trusting that it exists.
    """
    found = []
    try:
        top = ADDRESSBOOK_DIR / "AddressBook-v22.abcddb"
        if top.exists():
            found.append(top)
        found.extend(sorted((ADDRESSBOOK_DIR / "Sources").glob("*/AddressBook-v22.abcddb")))
    except OSError:
        pass
    return found


def _listed(folder: Path) -> list[Path]:
    """What a folder holds, nothing if it isn't there. PermissionError if it can't be listed."""
    try:
        return list(folder.iterdir())
    except (FileNotFoundError, NotADirectoryError):
        return []


def no_messages_database() -> bool:
    """True only when the Messages folder was listed, or isn't there, and holds no chat.db."""
    try:
        return all(path.name != "chat.db" for path in _listed(MESSAGES_DIR))
    except OSError:
        return False


def no_contacts_database() -> bool:
    """True only when every folder that could hold one was listed and none does.

    Without Full Disk Access the folders can't be listed, and `contacts_dbs` finds
    nothing in them either: that is not known to be empty, so it is False.
    """
    try:
        _listed(ADDRESSBOOK_DIR)
        for account in _listed(ADDRESSBOOK_DIR / "Sources"):
            _listed(account)
    except OSError:
        return False
    return not contacts_dbs()


def check_contacts_access() -> Check:
    from conscience import failures

    candidates = contacts_dbs()
    readable = [p for p in candidates if _readable_db(p)[0]]
    if readable:
        detail = f"{len(readable)} of {len(candidates)} database(s) readable"
    elif candidates:
        detail = f"found {len(candidates)} database(s) under {ADDRESSBOOK_DIR}, none readable"
    else:
        detail = f"no Contacts databases found under {ADDRESSBOOK_DIR}"
    return Check(
        "Contacts databases readable",
        bool(readable),
        detail,
        failures.no_contacts().fix if not candidates and no_contacts_database() else
        "Covered by the same Full Disk Access grant as above (the separate "
        "Contacts permission governs the Contacts API, not these files).\n"
        "       Without it, M2 has no names and the graph shows raw phone numbers.",
    )


def check_snapshot() -> Check:
    manifest_path = SNAPSHOT_DIR / "manifest.json"
    if not manifest_path.exists():
        return Check("Snapshot present", False, f"no snapshot at {SNAPSHOT_DIR}",
                     "Run ./scripts/snapshot.sh")
    try:
        manifest = json.loads(manifest_path.read_text())
        rows = manifest["chat_db"]["message_rows"]
        created = manifest["created_at"]
    except (ValueError, KeyError) as e:
        return Check("Snapshot present", False, f"manifest unreadable: {e}",
                     "Re-run ./scripts/snapshot.sh")
    if not CHAT_DB.exists():
        return Check("Snapshot present", False, "manifest exists but chat.db is missing",
                     "Re-run ./scripts/snapshot.sh")
    contacts = len(list(CONTACTS_DIR.glob("*.abcddb"))) if CONTACTS_DIR.is_dir() else 0
    return Check("Snapshot present", True,
                 f"{rows:,} messages, {contacts} contacts db(s), taken {created}")


def check_snapshot_fresh() -> Check:
    """Is the live data newer than what the snapshot actually copied?

    Compared against the source mtimes recorded in the manifest, not against
    the snapshot's creation time: both are truncated to whole seconds, so a
    fresh snapshot would otherwise look stale within its own first second.
    """
    from conscience import failures

    manifest_path = SNAPSHOT_DIR / "manifest.json"
    if not manifest_path.exists():
        return Check("Snapshot up to date", False, "no snapshot yet", "Run ./scripts/snapshot.sh")
    try:
        manifest = json.loads(manifest_path.read_text())
        created = _parse_utc(manifest["created_at"])
        recorded = [
            _parse_utc(v)
            for v in (manifest["chat_db"].get("source_mtime"),
                      manifest["chat_db"].get("source_wal_mtime"))
            if v
        ]
    except (ValueError, KeyError, OSError) as e:
        return Check("Snapshot up to date", False, f"manifest unreadable: {e}",
                     "Re-run ./scripts/snapshot.sh")

    live = MESSAGES_DIR / "chat.db"
    try:
        live_mtimes = [
            datetime.fromtimestamp(int(p.stat().st_mtime), timezone.utc)
            for p in (live, live.with_name("chat.db-wal")) if p.exists()
        ]
    except OSError as e:
        return Check("Snapshot up to date", True, f"live data not readable; cannot compare ({e})")
    if not live_mtimes:
        return Check("Snapshot up to date", True, "live data not readable; cannot compare")

    baseline = max(recorded) if recorded else created
    stale = max(live_mtimes) > baseline
    age = datetime.now(timezone.utc) - created
    # Advisory: Messages writes to chat.db constantly (new messages, read
    # receipts, sync bookkeeping), so a working setup is "stale" most of the
    # time. An old snapshot is still a valid one to build on.
    return Check("Snapshot up to date", not stale,
                 f"snapshot is {age.days}d old; live data is "
                 + ("newer" if stale else "not newer"),
                 failures.copy_stale().fix,
                 advisory=True)


def check_memory_db_current() -> Check:
    """Is memory.db built from the snapshot that is on disk now?

    Re-snapshotting without re-ingesting leaves every later number describing
    older data, and nothing else would say so: the tables are present, the
    queries succeed, the answers are quietly out of date.
    """
    manifest_path = SNAPSHOT_DIR / "manifest.json"
    if not MEMORY_DB.exists():
        return Check("memory.db matches the snapshot", False, "not built yet",
                     "Run `python -m conscience ingest`", advisory=True)
    if not manifest_path.exists():
        return Check("memory.db matches the snapshot", True, "no manifest to compare against")
    try:
        expected = json.loads(manifest_path.read_text())["chat_db"]["sha256"]
    except (ValueError, KeyError) as e:
        return Check("memory.db matches the snapshot", True, f"manifest unreadable ({e})")
    try:
        conn = sqlite3.connect(f"{MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT snapshot_sha256 FROM ingest_runs ORDER BY rowid DESC LIMIT 1").fetchone()
        conn.close()
    except sqlite3.Error:
        return Check("memory.db matches the snapshot", False, "no ingest recorded",
                     "Run `python -m conscience ingest`", advisory=True)
    if row is None or row[0] is None:
        return Check("memory.db matches the snapshot", False, "no ingest recorded",
                     "Run `python -m conscience ingest`", advisory=True)
    # The bytes on disk, not the manifest's word for them: the manifest and
    # ingest_runs can agree while chat.db itself has been changed since.
    try:
        actual = file_sha256(CHAT_DB)
    except OSError as e:
        return Check("memory.db matches the snapshot", False, f"snapshot unreadable ({e})",
                     "Take a snapshot: ./scripts/snapshot.sh")
    if actual != expected:
        return Check("memory.db matches the snapshot", False,
                     f"the snapshot on disk is {actual[:12]}, its manifest says {expected[:12]}:"
                     " it was changed after it was taken",
                     "Take a fresh snapshot (./scripts/snapshot.sh), then ingest")
    if row[0] != actual:
        return Check("memory.db matches the snapshot", False,
                     f"built from snapshot {row[0][:12]}, on disk is {actual[:12]}",
                     "Re-run `python -m conscience ingest` (then `resolve`): every number "
                     "downstream currently describes the older snapshot")
    return Check("memory.db matches the snapshot", True, f"snapshot {actual[:12]}")


def check_snapshot_readonly() -> Check:
    if not CHAT_DB.exists():
        return Check("Snapshot is write-protected", False, "no snapshot yet",
                     "Run ./scripts/snapshot.sh")
    writable = os.access(CHAT_DB, os.W_OK)
    return Check("Snapshot is write-protected", not writable,
                 "read-only" if not writable else f"{CHAT_DB} is writable",
                 "Re-run ./scripts/snapshot.sh; it chmods the snapshot read-only")


def check_resolution_current() -> Check:
    """Contacts and corrections can change without a single message changing."""
    from conscience.resolve.state import fingerprints

    name = "Resolution matches Contacts and overrides"
    fix = "Run `python -m conscience resolve`, then rebuild graph, shapes and retrieval"
    if not MEMORY_DB.exists():
        return Check(name, False, "not resolved yet", fix, advisory=True)
    try:
        with closing(sqlite3.connect(f"{MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)) as conn:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "resolution_inputs" not in tables:
                return Check(name, False, "no resolution input fingerprints recorded", fix,
                             advisory="persons" not in tables)
            row = conn.execute("SELECT contacts_sha256, overrides_sha256 FROM resolution_inputs"
                               " WHERE id = 1").fetchone()
        current = fingerprints(CONTACTS_DIR, OVERRIDES)
    except (sqlite3.Error, OSError) as error:
        return Check(name, False, f"cannot verify resolution inputs ({type(error).__name__})", fix)
    if row is None:
        return Check(name, False, "no resolution inputs recorded", fix)
    changed = [label for label, old, new in zip(("Contacts", "overrides"), row, current) if old != new]
    return Check(name, not changed,
                 ", ".join(changed) + " changed since resolve" if changed else "input hashes match", fix)


def check_snapshot_schema() -> Check:
    """The snapshot must expose what the reader needs, before M1 depends on it.

    The requirement list comes from the source itself, so this check cannot
    pass a database that ingestion would then fail on.
    """
    from conscience.sources.imessage import REQUIRED_SCHEMA, missing_schema

    if not CHAT_DB.exists():
        return Check("Snapshot schema usable by M1", False, "no snapshot yet",
                     "Run ./scripts/snapshot.sh")
    try:
        conn = sqlite3.connect(f"{CHAT_DB.resolve().as_uri()}?mode=ro", uri=True)
        missing = missing_schema(conn)
        conn.close()
    except sqlite3.Error as e:
        return Check("Snapshot schema usable by M1", False, str(e), "Re-run ./scripts/snapshot.sh")
    columns = sum(len(c) for c in REQUIRED_SCHEMA.values())
    return Check(
        "Snapshot schema usable by M1",
        not missing,
        "missing " + ", ".join(missing) if missing else
        f"{len(REQUIRED_SCHEMA)} tables and {columns} columns present",
        "This macOS version stores messages differently than the reader expects; "
        "the ingestion queries need adjusting before M1 can run.",
    )


def check_netguard() -> Check:
    """Prove the guard blocks the outside world and still allows loopback."""
    if not netguard.is_installed():
        return Check("Network guard active", False, "not installed",
                     "Run via `python -m conscience`, which installs it at startup")
    try:
        socket.getaddrinfo("example.com", 443)
        return Check("Network guard active", False, "DNS lookup was NOT blocked",
                     "conscience/netguard.py is not taking effect")
    except netguard.NetworkBlocked:
        pass
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            with socket.create_connection(s.getsockname(), timeout=2):
                pass
        except netguard.NetworkBlocked:
            return Check("Network guard active", False, "loopback was blocked",
                         "Loopback must stay open for the local model server (M6)")
    return Check("Network guard active", True, "outside blocked, loopback allowed")


def check_embedding_model() -> Check:
    """M5's model: fetched once beforehand, because the pipeline never downloads.

    Advisory — nothing before M5 needs it — but it is checked against its
    pinned hashes, not just found, since a different file would make every
    cached vector disagree with the ones computed after it.
    """
    from conscience.retrieve import model

    found = model.problems()
    if found:
        return Check("Embedding model (M5)", False, "; ".join(found),
                     f"Run `{model.FETCH}` once — the one setup step that downloads",
                     advisory=True)
    return Check("Embedding model (M5)", True, f"{model.MODEL_ID}, hashes match")


def check_local_model() -> Check:
    """M6's model, served by Ollama on this machine and pinned to one build.

    Advisory: nothing before M6 needs it, and installing it is the owner's
    call. Asking the server which models it has is a loopback request, which
    the network guard allows. But a server that answers and is not confirmed
    private fails: that is the privacy promise, not a setup step.
    """
    from conscience.narrate import llm

    try:
        llm.Ollama()
    except llm.NotPrivate as error:
        return Check("Local language model is private", False, error.reason, error.fix)
    except llm.ModelUnavailable as error:
        return Check("Local language model (M6)", False, str(error).split("\n")[0],
                     f"Set it up once — the only step that downloads: {llm.SETUP}",
                     advisory=True)
    return Check("Local language model (M6)", True, f"{llm.MODEL_ID} on this machine")


def run_checks() -> list[Check]:
    app = responsible_app()
    return [
        check_sqlite(),
        check_offline(),
        check_netguard(),
        check_data_dir_local(),
        check_messages_access(app),
        check_contacts_access(),
        check_snapshot(),
        check_snapshot_schema(),
        check_snapshot_readonly(),
        check_snapshot_fresh(),
        check_memory_db_current(),
        check_resolution_current(),
        check_embedding_model(),
        check_local_model(),
    ]


def report(checks: list[Check], stream=None) -> bool:
    # Resolved at call time: a module-level default would bind a stale stdout.
    stream = stream if stream is not None else sys.stdout
    for c in checks:
        status = "ok  " if c.ok else ("warn" if c.advisory else "FAIL")
        print(f"{status}  {c.name}: {c.detail}", file=stream)
    failures = [c for c in checks if not c.ok and not c.advisory]
    warnings = [c for c in checks if not c.ok and c.advisory]
    if failures or warnings:
        print("\nNext steps:", file=stream)
        for c in failures + warnings:
            if c.fix:
                print(f"  - {c.name}\n       {c.fix}", file=stream)
    if not failures:
        print("\nAll required checks passed."
              + (" Warnings above are advisory." if warnings else ""), file=stream)
    return not failures
