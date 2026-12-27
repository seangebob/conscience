# `conscience report`: what a tester can safely send. Counts, step results and check names only,
# never a name, handle, place or message text. Runs only what is missing or failed.

import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from conscience import db, doctor, start, unfinished, visual

ROOT = Path(__file__).resolve().parents[1]
FRAME = re.compile(r'^\s*File "(?P<path>[^"]+)", line (?P<line>\d+), in (?P<func>[\w<>.]+)\s*$')
ERROR = re.compile(r"^(?P<kind>[A-Za-z_][\w.]*)(:|$)")
LEFT_OUT = "(a line was left out: it held a word that is also a name in your data)"
READ_FIRST = ("conscience report: read this before you send it. It should hold only counts, step"
              " results and the names of checks. It is the only thing to send: never the page, a"
              " log or a database.")

COUNTS = {
    "messages": "SELECT count(*) FROM messages",
    "messages with no readable text": "SELECT count(*) FROM messages WHERE text IS NULL",
    # `ingest` fails below 98%, and nothing else in the report would say so.
    "text read, % (98 or more expected)":
        "SELECT round(100 * json_extract(report, '$.text_coverage'), 2) FROM ingest_runs"
        " ORDER BY rowid DESC LIMIT 1",
    "messages without a chat": "SELECT count(*) FROM messages WHERE chat_id IS NULL",
    "years from first to last":
        "SELECT CAST(round((max(ts_unix) - min(ts_unix)) / 31557600.0) AS INTEGER) FROM messages",
    "people": "SELECT count(*) FROM persons WHERE kind = 'person'",
    "people with a name": "SELECT count(*) FROM persons WHERE kind = 'person' AND name IS NOT NULL",
    "possible matches to confirm": "SELECT count(*) FROM merge_suggestions",
    "places": "SELECT count(*) FROM place_candidates WHERE kept = 1",
    "places on the map": "SELECT count(*) FROM place_coords WHERE status = 'placed'",
    "places that could be more than one":
        "SELECT count(*) FROM place_coords WHERE status = 'ambiguous'",
    "edges": "SELECT count(*) FROM edges",
    **{f"shapes, {shape}": f"SELECT count(*) FROM shapes WHERE shape = '{shape}'"
       for shape in ("steady", "faded", "new", "reawakened", "seasonal")},
    "windows": "SELECT count(*) FROM windows",
    "relationships summarized": "SELECT count(*) FROM narrations",
    "sentences kept": "SELECT count(*) FROM claims",
    "sentences refused": "SELECT count(*) FROM claim_rejections",
}


# --- running a step ------------------------------------------------------------------------

def run_step(step: str, folder: Path, logs: Path, extra: tuple[str, ...] = ()) -> dict:
    # One step in its own process: exit code, seconds and peak memory. Output goes to a log.
    env = {**os.environ, "CONSCIENCE_DATA_DIR": str(folder), "CONSCIENCE_TRACEBACK": "1"}
    log = logs / f"{step}.txt"
    log.parent.mkdir(exist_ok=True)
    began = time.perf_counter()
    with open(log, "w") as out:
        proc = subprocess.Popen([sys.executable, "-m", "conscience", step, *extra], env=env, cwd=ROOT,
                                stdout=out, stderr=subprocess.STDOUT)
        _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    peak = usage.ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)   # bytes on macOS, KB on Linux
    return {"step": step, "exit": proc.returncode, "seconds": time.perf_counter() - began,
            "MB": peak, "log": log}


def _code_path(path: str) -> str:
    # A traceback's file, relative to the repo or site-packages, else its name alone. Never a folder
    # of yours.
    if "site-packages/" in path:
        return path.split("site-packages/", 1)[1]
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except (ValueError, OSError):
        return Path(path).name


def failure_summary(log: str) -> list[str]:
    # The last traceback's error kind and frames only: its message could quote a handle or a name.
    lines = log.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("Traceback (most recent call last):")]
    if not starts:
        return ["no Python traceback; the step's own message is only in the full log"]
    frames, kind = [], None
    for line in lines[starts[-1] + 1:]:
        if m := FRAME.match(line):
            frames.append(f"{_code_path(m['path'])}:{m['line']} in {m['func']}")
        elif not line.startswith(" ") and (m := ERROR.match(line)):
            kind = m["kind"]
            break
    return [f"error: {kind or 'unknown'} (message left out)"] + [f"  at {f}" for f in frames[-8:]]


def keep_for_owner(log: Path, step: str) -> Path:
    # The full log, readable only by you, beside your data. It can hold names and message text, so
    # never in a synced folder: checked again here, since a step may have run for minutes.
    folder = db.DATA_DIR.resolve()
    db.ensure_local(folder)
    kept = folder / f"report-{step}.log"
    kept.unlink(missing_ok=True)
    fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(log.read_text(errors="replace"))
    except OSError:                               # a full disk: no part of it is left behind
        kept.unlink(missing_ok=True)
        raise
    return kept


# --- what it says --------------------------------------------------------------------------

def _output(*command: str) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10, cwd=ROOT)
        return done.stdout.strip() if done.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def machine() -> str:
    chip = _output("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string") or platform.machine()
    return (f"{chip}, {start.ram_gb():.0f} GB memory, macOS {platform.mac_ver()[0] or '?'},"
            f" Python {platform.python_version()},"
            f" conscience {_output('git', 'rev-parse', '--short', 'HEAD') or '?'}")


def _read() -> sqlite3.Connection:
    conn = sqlite3.connect(f"{db.MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def counts() -> list[str]:
    out = []
    with closing(_read()) as conn:
        for name, sql in COUNTS.items():
            try:
                n = conn.execute(sql).fetchone()[0]
            except sqlite3.Error:             # its step has not run
                n = None
            out.append(f"- {name}: {'-' if n is None else f'{n:,}'}")
    return out


def doctor_lines() -> tuple[list[str], bool]:
    # Check names only: a check's detail can hold a path or an error's text.
    checks = doctor.run_checks()
    failed = [c for c in checks if not c.ok and not c.advisory]
    warned = [c for c in checks if not c.ok and c.advisory]
    return ([f"{len(checks) - len(failed) - len(warned)} ok, {len(warned)} warnings,"
             f" {len(failed)} failed"]
            + [f"- FAIL: {c.name}" for c in failed] + [f"- warn: {c.name}" for c in warned],
            not failed)


def verify_lines(private: re.Pattern | None) -> tuple[list[str], bool]:
    # A finding's detail is written as counts, so it is shown, once screened.
    from conscience.__main__ import verify_layers

    lines, ok = [], True
    with closing(_read()) as conn:
        for title, layer in verify_layers():
            try:
                found = layer.run_checks(conn)
            except Exception as error:        # only its kind: its message could quote the data
                lines.append(f"- {title}: could not be checked ({type(error).__name__})")
                ok = False
                continue
            failed = [f for f in found if not f.ok and not f.advisory]
            review = [f for f in found if not f.ok and f.advisory]
            ok = ok and not failed
            lines.append(f"- {title}: {len(found) - len(failed) - len(review)} ok,"
                         f" {len(review)} to review, {len(failed)} failed")
            lines += [f"  - FAIL: {f.name}: {screened(f.detail, private)}" for f in failed]
            lines += [f"  - review: {f.name}: {screened(f.detail, private)}" for f in review]
    return lines, ok


# Where memory.db holds names, handles and places. A name's parts count too, since "Ada" gives away
# "Ada Lovelace"; a group's don't, since they are often ordinary words.
PRIVATE = (("persons", "name", True), ("contacts", "name", True), ("handles", "raw", False),
           ("person_handles", "key", False), ("contact_handles", "raw", False),
           ("chats", "name", False), ("chats", "identifier", False),
           ("place_candidates", "name", False))


def private_words() -> set[str]:
    # Every name, handle and place in memory.db, and your username.
    words = {Path.home().name}
    if db.MEMORY_DB.exists():
        with closing(_read()) as conn:
            built = {name for (name,) in conn.execute("SELECT name FROM sqlite_master")}
            for table, column, parts in PRIVATE:
                if table not in built:        # its step has not run; a wrong column still raises
                    continue
                for (value,) in conn.execute(f"SELECT {column} FROM {table}"):
                    if value:
                        words |= {value, value.split(":", 1)[-1]} | ({*value.split(), *re.findall(r"\w+", value)} if parts else set())
    return {w for w in words if len(w) >= (3 if w.isascii() else 2)}      # 王伟 is a whole name


def screened(line: str, private: re.Pattern | None) -> str:
    # The last safety net, for text not fixed here: a finding's detail, and where a step failed.
    return LEFT_OUT if private and private.search(line) else line


def _pattern(words: set[str]) -> re.Pattern | None:
    # Whole words, except in scripts that don't put spaces between them. Any case where the stored
    # word is all lowercase, as places are; otherwise as written, so "Will" doesn't match "will".
    if not words:
        return None

    def one(word: str) -> str:
        text = re.escape(word)
        text = rf"(?<!\w){text}(?!\w)" if word.isascii() else text
        return f"(?i:{text})" if word == word.lower() else text

    return re.compile("|".join(map(one, sorted(words))))


STALE_INPUTS = ("The summaries were not written: what they are made from is out of date. Run `uv run"
                " python -m conscience start` first, then this again.")


# --- the report ----------------------------------------------------------------------------

def _state(step: str) -> str:
    from conscience.__main__ import BUILDS

    if not start.present(BUILDS[step]):
        return "not built"
    if step in unfinished.steps():
        return "unfinished"
    return "current" if start.current(step, set()) else "out of date"


def _page_current() -> bool:
    # Against the database, not this run: an earlier run may have changed what the page should show.
    with closing(_read()) as conn:
        return visual.is_current(conn, db.DATA_DIR / "visual")


def _steps(rebuild: bool, with_model: bool, logs: Path, line) -> tuple[dict | None, bool]:
    # Prints a row for each step, running those it should. Returns the failed one, if any, and
    # whether the summaries asked for were held back, since they would be of out-of-date data.
    from conscience.__main__ import REQUIRES

    ran, failed, held_back = set(), None, False
    old = set()                               # not to be built on: out of date, or just failed
    for step in (*start.PIPELINE, "visual"):
        model_step = step in start.SUMMARIES
        if step == "visual":
            written = (db.DATA_DIR / "visual" / "index.html").exists()
            state = ("not built" if not written else
                     "out of date" if old or not _page_current() else "current")
            wanted = rebuild or not written
            blocked = failed and failed["step"] in start.BUILD       # it doesn't need the summaries
        else:
            state = _state(step)
            if state == "current" and old & set(REQUIRES[step]):
                state = "out of date"
            blocked = failed
            stale = model_step and not failed and bool(old & set(REQUIRES[step]))
            held_back = held_back or (with_model and stale)
            wanted = (with_model and not stale if model_step else
                      rebuild or state in ("not built", "unfinished") or bool(ran & set(REQUIRES[step])))
        if blocked or not wanted:
            if state == "out of date":
                old.add(step)
            line(f"| {step} | {'not finished' if state == 'unfinished' else state} | - | - |")
            continue
        # A page written with every message keeps them; one without is never given them.
        keep = step == "visual" and visual.has_explorer(db.DATA_DIR / "visual")
        r = run_step(step, db.DATA_DIR, logs, ("--messages",) if keep else ())
        line(f"| {step} | {'failed' if r['exit'] else 'passed'} | {r['seconds']:.1f} | {r['MB']:.0f} |")
        if r["exit"]:
            failed = failed or r
            old.add(step)
        else:
            ran.add(step)
            (db.DATA_DIR / f"report-{step}.log").unlink(missing_ok=True)     # it can hold names
    return failed, held_back


def report(*, rebuild: bool = False, with_model: bool = False, out=None) -> int:
    out = out or sys.stdout

    def line(text: str = "") -> None:
        print(text, file=out, flush=True)

    print(READ_FIRST + "\n", file=sys.stderr, flush=True)
    line("# conscience report")
    line()
    line(machine())
    line()
    failed, ok, private = None, True, None
    if not doctor.check_data_dir_local().ok:
        # Said without the path, which can hold your name.
        line("The data folder is in a cloud-synced folder, so no step was run and nothing was saved."
             " Next: set `CONSCIENCE_DATA_DIR` to a folder that isn't synced.")
        # Said, not deleted: it is the owner's. Not said if only memory.db is linked to one.
        if db.synced_location(db.DATA_DIR) and any(db.DATA_DIR.glob("report-*.log")):
            line("\nA log from an earlier report is in that folder, and may already have been uploaded."
                 " It may show names or message text: delete `report-*.log` there, and from the cloud"
                 " service's own trash.")
        ok = False
    elif not doctor.check_snapshot().ok:
        line("No copy of the messages yet, so no step was run. Next: `uv run python -m conscience"
             " start`.")
        ok = False
    else:
        logs = Path(tempfile.mkdtemp(prefix="conscience-report-"))
        try:
            line("| step | result | seconds | peak MB |")
            line("|---|---|---|---|")
            failed, held_back = _steps(rebuild, with_model, logs, line)
            if held_back:
                line(f"\n{STALE_INPUTS}")
            if failed:
                kept, why = None, ""
                try:
                    kept = keep_for_owner(failed["log"], failed["step"])
                except db.SyncedLocationError:
                    why = "your data folder is now in a cloud-synced folder"
                except OSError as error:          # only its kind: its message holds the path
                    why = f"it could not be saved in your data folder ({type(error).__name__})"
                line(f"\n`{failed['step']}` failed:\n")
                private = _pattern(private_words())
                for text in failure_summary(failed["log"].read_text(errors="replace")):
                    line("    " + screened(text, private))
                line("\nThe full log may show names or handles, so it is not in this report"
                     + (f": it is kept for you only, as {kept.name} in your data folder." if kept else
                        f". It was not kept: {why}."))
        finally:
            shutil.rmtree(logs, ignore_errors=True)
    if db.MEMORY_DB.exists():
        line("\n## Counts\n")
        for text in counts():
            line(text)
    found, doctor_ok = doctor_lines()
    line("\n## doctor\n")
    for text in found:
        line(text)
    if db.MEMORY_DB.exists():
        # Nothing is built after a failure is shown, so its pattern still holds.
        found, verify_ok = verify_lines(private or _pattern(private_words()))
        ok = ok and verify_ok
        line("\n## verify\n")
        for text in found:
            line(text)
    return 0 if ok and doctor_ok and not failed else 1
