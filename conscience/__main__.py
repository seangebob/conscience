# Entry point. Everything runs under the network guard. `python -m conscience --help` lists the
# commands.

import argparse
import json
import os
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from conscience import doctor, failures, netguard
from conscience.db import SyncedLocationError
from conscience.narrate import llm
from conscience.narrate.llm import ModelUnavailable
from conscience.graph.choices import ChoicesError
from conscience.graph.gazetteer import PlacesMissing
from conscience.ground import ClaimsChanged
from conscience.resolve.overrides import OverridesError
from conscience.retrieve.model import ModelMissing


NEXT_STEP = {
    "ingest": "No ingested messages found. Run `uv run python -m conscience ingest` first.",
    "resolve": "No resolved people found. Run `uv run python -m conscience resolve` first.",
    "graph": "No graph built. Run `uv run python -m conscience graph` first — `resolve` and"
             " `ingest` clear it, because it is built from what they produce.",
    "shape": "No relationship shapes built. Run `uv run python -m conscience shape` first —"
             " `resolve` and `ingest` clear them, because they are built from what those produce.",
    "retrieve": "No conversation windows built. Run `uv run python -m conscience retrieve` first —"
                " `resolve` and `ingest` clear them, because they are built from what those"
                " produce. Embeddings are kept, so the rebuild is quick.",
    "narrate": "No narrations yet. Run `uv run python -m conscience narrate` — it needs the local"
               " model, and `resolve` and `ingest` clear what it wrote.",
    "ground": "No sentences checked yet. Run `uv run python -m conscience ground` —"
              " `resolve` and `ingest` clear the checks, and `narrate` replaces what they checked.",
}


# What each step needs first, and a table that proves it ran. `graph` and `shape` are siblings.
REQUIRES = {"ingest": (), "resolve": ("ingest",), "graph": ("ingest", "resolve"),
            "shape": ("ingest", "resolve"),
            # Windows need only M2; picking from them reads M3's places and M4's changes.
            "retrieve": ("ingest", "resolve", "graph", "shape"),
            "narrate": ("ingest", "resolve", "graph", "shape", "retrieve"),
            "ground": ("ingest", "resolve", "graph", "shape", "retrieve", "narrate")}
BUILDS = {"ingest": "messages", "resolve": "persons", "graph": "nodes", "shape": "shapes",
          "retrieve": "windows", "narrate": "narrations",
          "ground": "claim_checks"}


def tracked(step: str, run) -> int:
    # Runs one build step, recorded as unfinished until it succeeds, so `start` never trusts what a
    # failed one left.
    from conscience import unfinished

    return unfinished.track(step, run, [s for s in REQUIRES if step in REQUIRES[s]])


def first_missing(step: str) -> str:
    # The earliest of `step`'s prerequisites that has not run, else `step`. Read-only.
    from conscience.db import MEMORY_DB

    try:
        conn = sqlite3.connect(f"{MEMORY_DB.resolve().as_uri()}?mode=ro", uri=True)
        present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
        conn.close()
    except sqlite3.Error:
        present = set()
    for earlier in REQUIRES[step]:
        if BUILDS[earlier] not in present:
            return earlier
    return step


def missing_step(error: str) -> str | None:
    # The command that builds the table an error says is missing.
    import re

    from conscience.graph import ALL_OBJECTS as GRAPH
    from conscience.ground import GROUND_OBJECTS
    from conscience.narrate import NARRATE_OBJECTS
    from conscience.resolve import M2_OBJECTS
    from conscience.retrieve import RETRIEVE_OBJECTS
    from conscience.signal import SIGNAL_OBJECTS

    found = re.search(r"no such table: (?:\w+\.)?(\w+)", error)
    if not found:
        return None   # a missing column: an older schema, left to the caller
    table = found.group(1)
    if table in {name for _, name in GROUND_OBJECTS}:
        return "ground"
    if table in {name for _, name in NARRATE_OBJECTS}:
        return "narrate"
    if table in {name for _, name in RETRIEVE_OBJECTS}:
        return "retrieve"
    if table in {name for _, name in SIGNAL_OBJECTS}:
        return "shape"
    if table in {name for _, name in GRAPH}:
        return "graph"
    if table in {name for _, name in M2_OBJECTS}:
        return "resolve"
    return "ingest"


def cmd_start(args) -> int:
    from conscience import db
    from conscience.start import start

    folder = args.data_dir.expanduser().resolve() if args.data_dir else None
    if folder and folder != db.DATA_DIR.expanduser().resolve():
        # The data folder is read once, at import, so another folder needs its own process.
        argv = ["start"] + [flag for flag, on in (("--refresh", args.refresh),
                                                  ("--no-narrate", args.no_narrate),
                                                  ("--no-open", args.no_open)) if on]
        return subprocess.run([sys.executable, "-m", "conscience", *argv],
                              env={**os.environ, "CONSCIENCE_DATA_DIR": str(folder)}).returncode
    return start(no_narrate=args.no_narrate, refresh=args.refresh, open_page=not args.no_open)


def cmd_ingest() -> int:
    from conscience.db import (CHAT_DB, MEMORY_DB, SNAPSHOT_DIR, file_sha256, open_memory,
                             open_snapshot)
    from conscience.ingest.pipeline import format_report, ingest
    from conscience.sources.imessage import IMessageSource

    # Record the hash of the bytes read, not the manifest's: a snapshot changed after it was taken
    # is refused.
    manifest = SNAPSHOT_DIR / "manifest.json"
    expected = json.loads(manifest.read_text())["chat_db"]["sha256"] if manifest.exists() else None
    if not CHAT_DB.exists():
        open_snapshot(CHAT_DB)                    # says how to take one
    before = file_sha256(CHAT_DB)                 # hashed before it is opened: checked again after
    if expected is not None and before != expected:
        print(f"conscience: the snapshot on disk ({before[:12]}) is not the one its manifest"
              f" describes ({expected[:12]}): it was changed after it was taken. Take a"
              " fresh one with ./scripts/snapshot.sh, then ingest.", file=sys.stderr)
        return 1
    mem = open_memory(MEMORY_DB)
    report = ingest(IMessageSource(open_snapshot(CHAT_DB)), mem, snapshot_sha256=before)
    if file_sha256(CHAT_DB) != before:
        # Replaced or written while being read: nothing vouches for what was read.
        mem.execute("UPDATE ingest_runs SET snapshot_sha256 = NULL"
                    " WHERE rowid = (SELECT max(rowid) FROM ingest_runs)")
        mem.commit()
        print("conscience: the snapshot changed while it was being read, so this ingest is not"
              " recorded as being of any snapshot. Run `conscience ingest` again.", file=sys.stderr)
        return 1
    print(format_report(report))
    print(f"\nwrote {MEMORY_DB}")
    coverage = report.get("text_coverage")
    return 0 if coverage is None or coverage >= 0.98 else 1


def cmd_resolve(region: str | None) -> int:
    from conscience.db import CONTACTS_DIR, MEMORY_DB, OVERRIDES, open_memory
    from conscience.resolve import contacts as contacts_step
    from conscience.resolve import handles as handles_step
    from conscience.resolve import people as people_step
    from conscience.resolve import overrides as overrides_step
    from conscience.resolve import suggest as suggest_step
    from conscience.resolve import state as resolution_state

    # Parse owner input before touching the last valid resolved state.
    inputs = resolution_state.fingerprints(CONTACTS_DIR, OVERRIDES)
    corrections = overrides_step.load(OVERRIDES)
    mem = open_memory(MEMORY_DB)
    mem.isolation_level = None
    mem.execute("BEGIN IMMEDIATE")
    try:
        handle_report = handles_step.resolve_handles(
            mem, default_region=region, manage_transaction=False)
        region_used = region or handle_report["region_used"]
        contact_report = contacts_step.load_contacts(
            mem, contacts_step.contact_db_paths(CONTACTS_DIR), region_used,
            manage_transaction=False)
        people_report = people_step.build_people(
            mem, corrections, manage_transaction=False)
        suggestions = suggest_step.suggest_merges(mem, manage_transaction=False)
        suggestion_report = suggest_step.report(mem, suggestions)
        if resolution_state.fingerprints(CONTACTS_DIR, OVERRIDES) != inputs:
            raise OSError("Contacts snapshots or overrides changed during resolution; re-run `conscience resolve`")
        resolution_state.record(mem, inputs)
        mem.execute("COMMIT")
    except BaseException:
        mem.execute("ROLLBACK")
        raise

    print(handles_step.format_report(handle_report))
    print()
    print(contacts_step.format_report(contact_report))
    print()
    print(people_step.format_report(people_report))
    print()
    print(suggest_step.format_report(suggestion_report))
    return 0 if handle_report["classified"] == handle_report["handles"] else 1


def verify_layers():
    # Each layer's checks, in build order: what `verify` and `report` run.
    from conscience.graph import verify as graph
    from conscience.ground import verify as ground
    from conscience.narrate import verify as narrate
    from conscience.resolve import verify as resolve
    from conscience.retrieve import verify as retrieve
    from conscience.signal import verify as signal

    return [("People (M2)", resolve), ("Graph (M3)", graph), ("Relationship shapes (M4)", signal),
            ("Retrieval (M5)", retrieve), ("Narration (M6)", narrate), ("Groundedness (M7)", ground)]


def cmd_verify() -> int:
    from conscience.db import MEMORY_DB, open_memory
    from conscience.resolve.verify import coverage

    mem = open_memory(MEMORY_DB)
    (_, people), *rest = verify_layers()
    passed = [people.report(people.run_checks(mem), coverage(mem))]
    for title, layer in rest:
        print(f"\n{title}:")
        passed.append(layer.report(layer.run_checks(mem)))
    return 0 if all(passed) else 1


def cmd_graph(extract: bool) -> int:
    from conscience.db import MEMORY_DB, open_memory
    from conscience.graph import build, ner
    from conscience.graph import verify as verify_graph

    mem = open_memory(MEMORY_DB)
    if extract:
        print(ner.format_report(ner.extract_places(mem)))
        print()
    elif not mem.execute("SELECT 1 FROM sqlite_master WHERE name = 'place_candidates'").fetchone():
        print("conscience: no extracted places — `resolve` clears them, because they quote"
              " message ids and are filtered against your contact names.\n"
              "          Run without --no-places.", file=sys.stderr)
        return 1
    print(build.format_report(build.build_graph(mem)))
    print()
    return 0 if verify_graph.report(verify_graph.run_checks(mem)) else 1


def cmd_shape(show_list: bool, person: str | None, n: int) -> int:
    # Builds and prints counts — unless asked to show, which prints names.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.signal import display, frequency, shapes
    from conscience.signal import verify as verify_signal

    mem = open_memory(MEMORY_DB)
    if show_list or person:
        # Read what was built; never rebuild on the way to showing it.
        mem.execute("SELECT 1 FROM shapes LIMIT 1")
        if person:
            return 0 if display.show_person(mem, person) else 1
        display.show_list(mem, n)   # nothing eligible is an answer, not an error
        return 0
    print(frequency.format_report(frequency.build_series(mem)))
    print()
    print(shapes.format_report(shapes.build_shapes(mem)))
    print()
    return 0 if verify_signal.report(verify_signal.run_checks(mem)) else 1


def cmd_retrieve(person: str | None = None) -> int:
    # Windows, embeddings and picks. Prints counts only, unless asked for one person's messages.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.retrieve import display, embed, select, windows
    from conscience.retrieve import verify as verify_retrieve
    from conscience.retrieve.run import Interrupted, PicksFailed, retrieve

    if person:
        # Read what was built; never rebuild, or load the model, to show it.
        mem = open_memory(MEMORY_DB)
        mem.execute("SELECT 1 FROM selections LIMIT 1")
        return 0 if display.show_person(mem, person) else 1

    # Loaded first, so a missing model costs nothing.
    embedder = embed.Embedder()
    mem = open_memory(MEMORY_DB)
    # The last windows and picks stand until the new ones are complete (run.py).
    try:
        built, embedded, picked, findings = retrieve(mem, embedder)
    except PicksFailed as error:
        verify_retrieve.report(error.findings)
        print(f"conscience: {error}", file=sys.stderr)
        return 1
    except (Interrupted, embed.BadVector) as error:
        print(f"conscience: {error}", file=sys.stderr)
        return 1
    print(windows.format_report(built))
    print()
    print(embed.format_report(embedded))
    print()
    print(select.format_report(picked))
    print()
    # Checked before the picks were kept (run.py); shown here.
    return 0 if verify_retrieve.report(findings) else 1


def cmd_narrate(person: str | None = None, *, warn_memory: bool = True) -> int:
    # Ask the local model about every selected relationship. Counts only, unless asked for one
    # person's.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.narrate import display, generate, llm
    from conscience.narrate import verify as verify_narrate

    if person:
        # Read what was written; never ask the model to show it.
        mem = open_memory(MEMORY_DB)
        mem.execute("SELECT 1 FROM narrations LIMIT 1")
        return 0 if display.show_person(mem, person) else 1

    model = llm.Ollama()     # checked before anything is asked
    from conscience.start import SUMMARY_RAM_GB, ram_gb

    ram = ram_gb()
    if warn_memory and ram and ram < SUMMARY_RAM_GB:
        print(f"conscience: {failures.little_memory(ram, SUMMARY_RAM_GB)}", file=sys.stderr)
    mem = open_memory(MEMORY_DB)
    tick = lambda i, n: print(f"  asking about relationship {i} of {n}…",  # noqa: E731
                              file=sys.stderr, flush=True)
    print(generate.format_report(generate.narrate(mem, model, progress=tick)))
    print()
    return 0 if verify_narrate.report(verify_narrate.run_checks(mem)) else 1


def cmd_ground(label: bool = False, examples: bool = False, n: int = 5,
               labelled: bool = False, only: str | None = None,
               require_model: bool = False) -> int:
    # Check every kept sentence against its cited messages. With no model only tier 1 runs, unless
    # `require_model`.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.ground import checks, gold
    from conscience.ground import verify as verify_ground
    from conscience.narrate import llm
    from conscience.retrieve.embed import Embedder

    mem = open_memory(MEMORY_DB)
    mem.execute("SELECT 1 FROM claims LIMIT 1")     # nothing to check: say which step first
    if label:
        gold.session(mem)                          # needs no model, and asks none
        return 0
    if labelled:
        gold.review(mem, only=only)                # neither does going back over them
        return 0
    if examples:
        from conscience.ground import display

        mem.execute("SELECT 1 FROM claim_checks LIMIT 1")
        display.show_examples(mem, n)
        return 0
    try:
        judge = llm.Ollama()
    except llm.NotPrivate:
        raise                        # a privacy failure stops it; it is never worked around
    except ModelUnavailable as error:
        if require_model:
            raise
        # Tier 1 still runs; everything above its cut is reported undecided, not guessed.
        print(f"conscience: tier 2 not asked — {error}", file=sys.stderr)
        judge = None
    tick = lambda i, n: print(f"  asking the judge about sentence {i} of {n}…",  # noqa: E731
                              file=sys.stderr, flush=True)
    print(checks.format_report(checks.ground(mem, Embedder(), judge, progress=tick)))
    print()
    return 0 if verify_ground.report(verify_ground.run_checks(mem)) else 1


def cmd_visual(open_it: bool, messages: bool = False) -> int:
    # Write the page into the data folder. Counts only: the page itself shows text.
    from conscience import visual
    from conscience.db import DATA_DIR, MEMORY_DB, ensure_local, open_memory

    folder = DATA_DIR / "visual"
    ensure_local(folder.parent)
    print(visual.format_report(visual.write(open_memory(MEMORY_DB), folder, messages), folder))
    if open_it:
        subprocess.run(["open", str(folder / "index.html")], check=False)
    return 0


def cmd_locate() -> int:
    # Counts only.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.graph import locate

    print("\n".join(locate.format_counts(locate.look_up_again(open_memory(MEMORY_DB)))))
    return 0


def cmd_choose_places(name: str | None = None) -> int:
    # Shows message text, so it is for your own terminal. With a name, asks about that one.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.graph import ask, locate

    mem = open_memory(MEMORY_DB)
    if locate.waiting(mem):
        locate.look_up_again(mem)        # ask from the current list, and what was chosen already
    decided = ask.change(mem, name) if name else ask.session(mem)
    if decided:
        print()
        print("\n".join(locate.format_counts(locate.look_up_again(mem))))
    return 0


def cmd_places(n: int, rejected: bool) -> int:
    # Prints text pulled out of your messages, so it is for your own terminal.
    from conscience.db import MEMORY_DB, open_memory
    from conscience.graph.ner import MIN_MENTIONS

    mem = open_memory(MEMORY_DB)
    where = "" if rejected else " WHERE kept = 1"
    rows = mem.execute(
        "SELECT name, label, mentions, messages, people, capitalized, first_ts, last_ts,"
        f" rejected_for FROM place_candidates{where}"
        " ORDER BY kept DESC, mentions DESC, name LIMIT ?", (n,)).fetchall()
    if not rows:
        print("No places extracted yet. Run `uv run python -m conscience graph` first.")
        return 1
    day = lambda ts: datetime.fromtimestamp(ts).strftime("%Y-%m-%d")  # noqa: E731
    where_is = {}
    tables = {t for (t,) in mem.execute("SELECT name FROM sqlite_master")}
    if {"place_coords", "place_options"} <= tables:
        how = {"evidence": "  (worked out)", "owner": "  (you chose)"}
        where_is = {place: (described or f"{lat:.2f}, {lon:.2f}") + how.get(chosen_by, "")
                    if lat is not None else status.replace("_", " ")
                    for place, status, lat, lon, chosen_by, described in mem.execute(
                        "SELECT c.place, c.status, c.lat, c.lon, c.chosen_by, o.described"
                        " FROM place_coords c LEFT JOIN place_options o"
                        " ON o.place = c.place AND o.geonameid = c.geonameid")}
    print(f"{'place':<28} {'kind':<5} {'says':>5} {'msgs':>5} {'who':>4}  {'span':<22}  on the map")
    for name, label, mentions, messages, people, caps, first, last, why in rows:
        note = f"  [dropped: {why}]" if why else f"  {where_is.get(name, 'not looked up')}"
        print(f"{name[:28]:<28} {label:<5} {mentions:>5} {messages:>5} {people:>4}  "
              f"{day(first)}..{day(last)}{note}")
    kept = mem.execute("SELECT count(*) FROM place_candidates WHERE kept = 1").fetchone()[0]
    print(f"\n{kept} place(s) kept: {MIN_MENTIONS}+ mentions, written with a capital at least"
          " once, used at least once as somewhere you go, not a name in your contacts,"
          " and not an ordinary word.")
    if any("(worked out)" in where for where in where_is.values()):
        print("(worked out): the name could be more than one place, and this one fits best. If it is"
              " wrong: `uv run python -m conscience places --change NAME`.")
    print("Is each one a real location? The bar for M3.2 is 70%. "
          "Add --rejected to see what the filter threw away, and why.")
    return 0


def cmd_suggestions(write: bool) -> int:
    # Shows handles, so it is for the owner's own terminal.
    import json
    import os

    from conscience.db import MEMORY_DB, OVERRIDES, open_memory
    from conscience.resolve.overrides import TEMPLATE
    from conscience.resolve.people import cards_to_confirm

    mem = open_memory(MEMORY_DB)
    rows = mem.execute(
        "SELECT s.email_key, s.candidate_key, s.score, s.evidence,"
        " s.evidence_message_ids, p.name"
        " FROM merge_suggestions s"
        " LEFT JOIN person_handles ph ON ph.key = s.candidate_key"
        " LEFT JOIN persons p ON p.id = ph.person_id"
        " ORDER BY s.score DESC, s.email_key").fetchall()
    same_person = cards_to_confirm(mem)
    if not rows and not same_person:
        print("No merge candidates. Every handle stands on its own.")
    for email_key, candidate_key, score, evidence, evidence_message_ids, name in rows:
        print(f"\n  {email_key}\n    might be  {candidate_key}"
              + (f"  ({name})" if name else "  (no name in Contacts)")
              + f"   [score {score}]")
        for line in json.loads(evidence):
            print(f"      - {line}")
        message_ids = json.loads(evidence_message_ids)
        print("      - supporting messages: " + ", ".join(map(str, message_ids)))
    for name, keys in same_person:
        # A handle on two cards is anonymous, so always give the name; merge only if there are
        # several handles.
        print(f"\n  {name}: cards in more than one Contacts account share a handle."
              "\n  The same person, or two people with one name? If the same, add")
        if len(keys) > 1:
            print("    [[merge]]\n    keys = [" + ", ".join(json.dumps(k) for k in keys) + "]"
                  "\n    note = " + json.dumps(f"{name}: one person in several Contacts accounts"))
            print("  and")
        print("  under [name]:\n    " + json.dumps(keys[0]) + " = " + json.dumps(name))
    print("\nThese are candidates, not conclusions. Confirm one by adding it to")
    print(f"  {OVERRIDES}")
    if write:
        if OVERRIDES.exists():
            print(f"\nNot overwriting the existing {OVERRIDES}")
        else:
            OVERRIDES.parent.mkdir(parents=True, exist_ok=True)
            with open(OVERRIDES, "x", opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
                out.write(TEMPLATE)
            print(f"\nWrote a starting template to {OVERRIDES}")
    return 0


def cmd_people(n: int) -> int:
    # Shows names and handles, so it is for the owner's own terminal.
    from conscience.db import MEMORY_DB, open_memory

    mem = open_memory(MEMORY_DB)
    rows = mem.execute(
        "SELECT p.id, p.name, p.kind, p.is_self,"
        "       (SELECT group_concat(key, ', ') FROM person_handles WHERE person_id = p.id) keys,"
        "       count(pm.message_id) msgs,"
        "       sum(pm.chat_kind = 'direct') direct,"
        "       min(date(pm.ts_unix, 'unixepoch')) first, max(date(pm.ts_unix, 'unixepoch')) last"
        " FROM persons p LEFT JOIN person_messages pm ON pm.person_id = p.id"
        " WHERE p.kind = 'person' AND p.is_self = 0"
        " GROUP BY p.id ORDER BY msgs DESC LIMIT ?", (n,)).fetchall()
    print(f"Top {len(rows)} people by message volume. Check: one row per human, nobody merged wrongly.\n")
    print(f"{'#':>3}  {'messages':>8} {'direct':>7}  {'first':10} {'last':10}  who")
    for i, (pid, name, kind, is_self, keys, msgs, direct, first, last) in enumerate(rows, 1):
        who = name or "(not in Contacts)"
        print(f"{i:>3}  {msgs:>8,} {direct or 0:>7}  {first or '-':10} {last or '-':10}  {who}")
        print(f"{'':>3}  {'':>8} {'':>7}  {'':10} {'':10}  {keys}")
    return 0


def cmd_spot_check(n: int, seed: int | None) -> int:
    from conscience.db import MEMORY_DB, open_memory
    from conscience.ingest.pipeline import spot_check

    print("Compare each line against the Messages app: same day, time, and text.\n")
    for r in spot_check(open_memory(MEMORY_DB), n, seed):
        local = datetime.fromtimestamp(r["ts_unix"]).astimezone().strftime("%Y-%m-%d %H:%M %Z")
        who = "me" if r["is_from_me"] else r["sender"]
        where = r["chat_name"] or (f"direct with {r['counterpart']}" if r["chat_kind"] == "direct" else "group")
        text = r["text"].replace("\n", " ")
        print(f"#{r['id']:<6} {local}  [{where}]  {who}: {text[:70]}{'…' if len(text) > 70 else ''}")
    return 0


def _trace() -> None:
    # For `report`, which says where a step failed: the traceback goes to its private log.
    if os.environ.get("CONSCIENCE_TRACEBACK"):
        import traceback

        traceback.print_exc()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="conscience")
    sub = parser.add_subparsers(dest="command", required=True)
    st = sub.add_parser("start", help="from nothing to an open page: access, copy, build, summaries"
                                      " (counts only)")
    st.add_argument("--refresh", action="store_true",
                    help="take a new copy of your messages, even if there is one")
    st.add_argument("--no-narrate", action="store_true",
                    help="build and open the page without writing summaries")
    st.add_argument("--no-open", action="store_true", help="write the page but don't open it")
    st.add_argument("--data-dir", type=Path, metavar="PATH",
                    help="use this data folder (default: ~/Library/Application Support/conscience)")
    d = sub.add_parser("doctor", help="check prerequisites and snapshot state")
    d.add_argument("--open-settings", action="store_true",
                   help="open the Full Disk Access settings pane")
    sub.add_parser("ingest", help="M1: build memory.db messages from the snapshot")
    r = sub.add_parser("resolve", help="M2: normalize and classify handles")
    r.add_argument("--region", default=None,
                   help="ISO country for phone numbers written in local form "
                        "(default: the region most handles carry)")
    sub.add_parser("verify", help="check every layer's invariants, M2 to M7 (counts only)")
    rp = sub.add_parser("report", help="a report to send if you are testing: counts and check"
                                       " results, no names or text")
    rp.add_argument("--rebuild", action="store_true",
                    help="run every step again, to time them (clears the summaries)")
    rp.add_argument("--with-model", action="store_true",
                    help="also write and check the summaries (needs the local model)")
    gr = sub.add_parser("graph", help="M3: build people, places and evidence-bearing edges")
    gr.add_argument("--no-places", action="store_true",
                    help="skip the slow place extraction and keep the existing one")
    sh = sub.add_parser("shape", help="M4: how each relationship's pace changed (counts only)")
    sh.add_argument("--list", action="store_true", dest="show_list",
                    help="each relationship's shape, for you to judge (shows names)")
    sh.add_argument("--person", metavar="NAME",
                    help="one person in detail, changes dated and bracketed (shows message text)")
    sh.add_argument("-n", type=int, default=40)
    rt = sub.add_parser("retrieve", help="M5: windows, embeddings, and the moments picked (counts only)")
    rt.add_argument("--person", metavar="NAME",
                    help="the windows picked for one person, for you to judge (shows message text)")
    nr = sub.add_parser("narrate", help="M6: cited narration of each relationship by a local model")
    nr.add_argument("--person", metavar="NAME",
                    help="what the model wrote about one person, each sentence with its sources"
                         " (shows message text)")
    gd = sub.add_parser("ground", help="M7: check each narrated sentence against its sources (counts only)")
    gd.add_argument("--label", action="store_true",
                    help="label sentences yourself, blind to the verifier (shows message text)")
    gd.add_argument("--labelled", action="store_true",
                    help="go back over your labels: keep, change or delete each (shows text)")
    gd.add_argument("--only", choices=["y", "n"],
                    help="with --labelled: only the labels you gave this answer")
    gd.add_argument("--examples", action="store_true",
                    help="what the verifier caught, and where it disagrees with you (shows text)")
    gd.add_argument("-n", type=int, default=5)
    gd.add_argument("--require-model", action="store_true",
                    help="fail without the pinned model, rather than check by similarity alone")
    vi = sub.add_parser("visual", help="M8: write the graph and timeline page (it shows message text)")
    vi.add_argument("--open", action="store_true", help="open it in your browser, from disk")
    vi.add_argument("--messages", action="store_true",
                    help="also write every message, to search and read in the page (your whole"
                         " history, in the data folder)")
    pl = sub.add_parser("places", help="extracted places for you to judge (shows message text)")
    pl.add_argument("-n", type=int, default=40)
    pl.add_argument("--rejected", action="store_true", help="also show what the filter dropped")
    pl.add_argument("--locate", action="store_true",
                    help="look every place up in the place list again (counts only)")
    pl.add_argument("--ambiguous", action="store_true",
                    help="decide which place each unclear name means (shows message text)")
    pl.add_argument("--change", metavar="NAME", help="decide one place again (shows message text)")
    g = sub.add_parser("suggestions", help="merge candidates for handles Contacts cannot link")
    g.add_argument("--write", action="store_true", help="write an overrides template if none exists")
    ppl = sub.add_parser("people", help="who you talk to, most messages first")
    ppl.add_argument("-n", type=int, default=20)
    s = sub.add_parser("spot-check", help="print sample messages to verify against the Messages app")
    s.add_argument("-n", type=int, default=10)
    s.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)

    netguard.install()  # every code path in this process is offline from here on

    import platform

    if platform.machine() != "arm64":
        print(f"conscience: {failures.intel(platform.machine())}", file=sys.stderr)
        return 1

    if args.command == "doctor":
        if args.open_settings:
            subprocess.run(["open", doctor.FDA_PANE], check=False)
        return 0 if doctor.report(doctor.run_checks()) else 1
    try:
        if args.command == "start":
            return cmd_start(args)
        if args.command == "ingest":
            return tracked("ingest", cmd_ingest)
        if args.command == "resolve":
            return tracked("resolve", lambda: cmd_resolve(args.region))
        if args.command == "verify":
            return cmd_verify()
        if args.command == "report":
            from conscience.report import report

            return report(rebuild=args.rebuild, with_model=args.with_model)
        if args.command == "graph":
            return tracked("graph", lambda: cmd_graph(not args.no_places))
        if args.command == "shape":
            shape = lambda: cmd_shape(args.show_list, args.person, args.n)  # noqa: E731
            # Showing what was built is not building it.
            return shape() if args.show_list or args.person else tracked("shape", shape)
        if args.command == "retrieve":
            return cmd_retrieve(args.person) if args.person else tracked("retrieve", cmd_retrieve)
        if args.command == "narrate":
            if args.person:
                return cmd_narrate(args.person)
            llm.Ollama()        # no model, nothing touched: what is there is still finished
            return tracked("narrate", cmd_narrate)
        if args.command == "ground":
            if args.label or args.labelled or args.examples:
                return cmd_ground(args.label, args.examples, args.n, args.labelled, args.only)
            if args.require_model:
                llm.Ollama()
            return tracked("ground", lambda: cmd_ground(require_model=args.require_model))
        if args.command == "visual":
            return cmd_visual(args.open, args.messages)
        if args.command == "places":
            if args.ambiguous or args.change:
                return cmd_choose_places(args.change)
            return cmd_locate() if args.locate else cmd_places(args.n, args.rejected)
        if args.command == "suggestions":
            return cmd_suggestions(args.write)
        if args.command == "people":
            return cmd_people(args.n)
        if args.command == "spot-check":
            return cmd_spot_check(args.n, args.seed)
    except netguard.NetworkBlocked as error:
        _trace()
        print(f"conscience: {failures.network_blocked(str(error))}", file=sys.stderr)
        return 1
    except (OSError, json.JSONDecodeError, sqlite3.Error, SyncedLocationError,
            OverridesError, ModelMissing, PlacesMissing, ChoicesError, ModelUnavailable, ClaimsChanged) as error:
        _trace()
        if (isinstance(error, sqlite3.OperationalError)
                and any(text in str(error) for text in ("no such table", "no such column"))):
            step = missing_step(str(error)) or (
                "resolve" if args.command in ("people", "suggestions", "verify", "graph", "places")
                else "ingest")
            detail = NEXT_STEP[first_missing(step)]
        else:
            detail = str(error)
        print(f"conscience: {detail}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
