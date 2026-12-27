# `conscience report`: what a tester can send. Made-up histories only.

import contextlib
import json
import re
import shutil
import sqlite3
from contextlib import closing
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

from conscience import __main__ as cli
from conscience import db as memdb
from conscience import doctor, report, start, unfinished, visual
from conscience.demo import history
from conscience.narrate import llm
from conscience.retrieve import model
from conscience.visual import explore
from tests.test_start import no_model, point_at, private_words

ROOT = Path(__file__).resolve().parents[1]
ROW = re.compile(r"^\| (\w+) \| ([a-z ]+) \| ([\d.]+|-) \| (\d+|-) \|$", re.M)
HANDLE, NAME = "+16135550142", "Ada Lovelace"


def results(text: str) -> dict[str, str]:
    return {step: result for step, result, _, _ in ROW.findall(text) if step != "step"}


def section(text: str, title: str) -> list[str]:
    return text.split(f"\n## {title}\n\n", 1)[1].split("\n\n## ", 1)[0].strip().splitlines()


def run(**options) -> tuple[int, str]:
    out = StringIO()
    return report.report(out=out, **options), out.getvalue()


@pytest.fixture(scope="module")
def first(tmp_path_factory):
    # One real report on a history nothing has been built from. The tests below work on copies.
    if model.problems():
        pytest.skip(f"embedding model not fetched: run {model.FETCH}")
    folder = tmp_path_factory.mktemp("report") / "demo"
    history.build(folder)
    aside = StringIO()
    with pytest.MonkeyPatch.context() as patch, contextlib.redirect_stderr(aside):
        point_at(folder, patch)
        patch.setattr(llm, "Ollama", no_model)
        code, text = run()
    return SimpleNamespace(folder=folder, code=code, text=text, aside=aside.getvalue())


def healthy():
    return [doctor.Check("All well", True, "fine")]


@pytest.fixture
def built(first, tmp_path, monkeypatch):
    # A copy of the built history, with a doctor that finds nothing wrong.
    folder = tmp_path / "demo"
    shutil.copytree(first.folder, folder)
    point_at(folder, monkeypatch)
    monkeypatch.setattr(llm, "Ollama", no_model)
    monkeypatch.setattr(doctor, "run_checks", healthy)
    return folder


@pytest.fixture
def ran(monkeypatch):
    # Records the steps asked for instead of running them.
    steps = []

    def record(step, folder, logs, extra=()):
        steps.append((step, tuple(extra)))
        log = logs / f"{step}.txt"
        log.write_text("")
        return {"step": step, "exit": 0, "seconds": 1.0, "MB": 1.0, "log": log}

    monkeypatch.setattr(report, "run_step", record)
    return steps


# --- the whole report ----------------------------------------------------------------------

def test_the_first_report_builds_what_is_missing(first):
    assert results(first.text) == {**dict.fromkeys(start.BUILD, "passed"), "narrate": "not built",
                                   "ground": "not built", "visual": "passed"}
    timed = {step: (seconds, mb) for step, _, seconds, mb in ROW.findall(first.text)}
    assert timed["narrate"] == ("-", "-") and "-" not in timed["graph"]
    assert (first.folder / "visual" / "index.html").exists()


def test_the_report_holds_nothing_about_anyone(first):
    words = private_words(first.folder)
    assert len(words) > 100                       # names, handles and texts to look for
    assert not [w for w in words if w in first.text]
    assert str(Path.home()) not in first.text and str(first.folder.parent) not in first.text
    assert report.LEFT_OUT not in first.text      # and it didn't need the safety net


def test_the_counts_are_the_database_s(first):
    lines = section(first.text, "Counts")
    with closing(sqlite3.connect(first.folder / "memory.db")) as conn:
        messages = conn.execute("SELECT count(*) FROM messages").fetchone()[0]
        places = conn.execute("SELECT count(*) FROM place_candidates WHERE kept = 1").fetchone()[0]
    assert f"- messages: {messages:,}" in lines and f"- places: {places}" in lines
    # Only the model's steps haven't run: any other "-" is a query that no longer fits the tables.
    assert {line for line in lines if line.endswith(": -")} == {
        "- relationships summarized: -", "- sentences kept: -", "- sentences refused: -"}


def test_too_little_text_read_can_be_seen(built, ran):
    # `ingest` fails on this without an error, and no layer's checks report it.
    said = "- text read, % (98 or more expected): "
    assert f"{said}100.0" in run()[1]
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("UPDATE ingest_runs SET report = json_set(report, '$.text_coverage', 0.9796)")
    assert f"{said}97.96" in run()[1]


def test_every_layer_is_checked(first):
    layers = [line for line in section(first.text, "verify") if not line.startswith(" ")]
    assert len(layers) == len(cli.verify_layers()) == 6
    assert all(re.fullmatch(r"- .+: \d+ ok, \d+ to review, 0 failed", line) for line in layers), layers


def test_the_reminder_to_read_it_is_not_part_of_what_is_pasted(first):
    assert "read this before you send it" in first.aside
    assert "before you send" not in first.text
    assert first.text.startswith("# conscience report\n")


# --- which steps run -----------------------------------------------------------------------

def test_a_second_report_runs_nothing(built, ran):
    code, text = run()
    assert code == 0 and ran == []
    assert results(text) == {**dict.fromkeys(start.BUILD, "current"), "narrate": "not built",
                             "ground": "not built", "visual": "current"}


def test_an_out_of_date_step_is_marked_and_not_run(built, ran):
    (built / "overrides.toml").write_text("# a correction, as the owner would add one\n")
    code, text = run()
    assert ran == [] and results(text) == {
        "ingest": "current", **dict.fromkeys(("resolve", "graph", "shape", "retrieve"), "out of date"),
        "narrate": "not built", "ground": "not built", "visual": "out of date"}
    assert code == 0                              # worth knowing, not a failure


def _new_copy(folder):
    # A newer copy of Messages than the one everything was built from.
    manifest = folder / "snapshots" / "manifest.json"
    (folder / "snapshots" / "chat.db").chmod(0o600)
    with closing(sqlite3.connect(folder / "snapshots" / "chat.db")) as conn, conn:
        conn.execute("CREATE TABLE written_since (x)")
    taken = json.loads(manifest.read_text())
    taken["chat_db"]["sha256"] = memdb.file_sha256(folder / "snapshots" / "chat.db")
    manifest.write_text(json.dumps(taken))


def test_a_new_copy_puts_everything_built_from_the_last_one_out_of_date(built, ran):
    _new_copy(built)
    text = run()[1]
    assert ran == []
    assert {results(text)[s] for s in (*start.BUILD, "visual")} == {"out of date"}


def test_an_unfinished_step_runs_again_with_those_built_on_it(built, ran):
    assert unfinished.track("shape", lambda: 1) == 1
    code, text = run()
    assert [step for step, _ in ran] == ["shape", "retrieve"]
    assert results(text)["graph"] == "current" and results(text)["shape"] == "passed"
    assert results(text)["visual"] == "current"      # these runs changed nothing it shows


def test_an_unfinished_model_step_is_said_and_left_alone(built, ran):
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("CREATE TABLE narrations (id INTEGER)")
    assert unfinished.track("narrate", lambda: 1) == 1
    assert results(run()[1])["narrate"] == "not finished"
    assert ran == []


def test_rebuild_runs_every_step_but_the_model_s(built, ran):
    run(rebuild=True)
    assert [step for step, _ in ran] == [*start.BUILD, "visual"]


def test_the_model_runs_only_when_asked(built, ran):
    run(with_model=True)
    assert [step for step, _ in ran] == list(start.SUMMARIES)


def _new_corrections(folder):
    (folder / "overrides.toml").write_text(f'[names]\n"tel:{HANDLE}" = "{NAME}"\n')


STALE_INPUTS = pytest.mark.parametrize("change", [_new_copy, _new_corrections])


@STALE_INPUTS
@pytest.mark.parametrize("summarized", [False, True])
def test_the_model_never_summarizes_what_is_out_of_date(built, ran, change, summarized):
    if summarized:
        with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
            conn.execute("CREATE TABLE narrations (id INTEGER)")
            conn.execute("CREATE TABLE claim_checks (id INTEGER)")
        for step in start.SUMMARIES:
            assert unfinished.track(step, lambda: 0) == 0
    change(built)
    _, text = run(with_model=True)
    assert ran == []
    assert results(text)["retrieve"] == "out of date"
    assert {results(text)[s] for s in start.SUMMARIES} == {"out of date" if summarized else "not built"}
    assert report.STALE_INPUTS in text and "conscience start`" in report.STALE_INPUTS


@STALE_INPUTS
def test_a_step_run_on_old_inputs_does_not_make_them_current(built, ran, change):
    # Shape and retrieve are run to finish them, but on people that are out of date.
    assert unfinished.track("shape", lambda: 1) == 1
    change(built)
    _, text = run(with_model=True)
    assert [step for step, _ in ran] == ["shape", "retrieve"] and report.STALE_INPUTS in text


@STALE_INPUTS
def test_the_model_runs_once_a_rebuild_has_brought_its_inputs_up_to_date(built, ran, change):
    change(built)
    _, text = run(rebuild=True, with_model=True)
    assert [step for step, _ in ran] == [*start.PIPELINE, "visual"]
    assert report.STALE_INPUTS not in text


def test_nothing_is_said_about_the_model_when_it_was_not_asked_for(built, ran):
    _new_corrections(built)
    assert report.STALE_INPUTS not in run()[1]


def test_the_page_is_never_given_every_message(first, built, ran):
    # The old field report wrote the whole history into the page.
    assert not list((first.folder / "visual").glob("messages-*.js"))
    shutil.rmtree(built / "visual")
    run()
    assert ran == [("visual", ())]


def test_a_page_with_every_message_is_left_as_its_owner_made_it(built, ran):
    chunk = built / "visual" / "messages-0001.js"
    chunk.write_text("theirs")
    run()
    assert chunk.read_text() == "theirs"


def change(folder, sql, *values):
    with closing(sqlite3.connect(folder / "memory.db")) as conn, conn:
        assert conn.execute(sql, values).rowcount > 0


def page(text) -> str:
    return results(text)["visual"]


def write_page(messages=False):
    with contextlib.redirect_stdout(StringIO()):
        assert cli.cmd_visual(False, messages=messages) == 0


def test_a_page_stays_out_of_date_until_it_is_written_again(built, monkeypatch):
    # The summaries run in one report. The next runs nothing, and must not call the old page current.
    def step(name, folder, logs, extra=()):
        if name == "narrate":
            change(folder, "UPDATE persons SET name = 'Someone Else' WHERE name = ?", somebody(folder))
        return _passing()(name, folder, logs, extra)

    monkeypatch.setattr(report, "run_step", step)
    assert page(run()[1]) == "current"
    assert page(run(with_model=True)[1]) == "out of date"
    assert page(run()[1]) == "out of date"
    assert page(run()[1]) == "out of date"
    write_page()
    assert page(run()[1]) == "current"


def test_rebuilding_a_step_with_the_same_result_leaves_the_page_current(built, ran):
    with contextlib.redirect_stdout(StringIO()):
        assert cli.main(["shape"]) == 0          # which clears `retrieve`, so the report runs that
    assert page(run()[1]) == "current" and ran == [("retrieve", ())]


@pytest.mark.parametrize("name, body", [("app.js", "// an older one"), ("data.js", ""), ("data.js", "theirs"),
                                        ("data.js", b"\xff"), ("data.js", "window.CONSCIENCE = [];"),
                                        ("data.js", "window.CONSCIENCE = {};"), ("messages.js", "")])
def test_an_older_or_damaged_page_is_out_of_date(built, ran, name, body):
    (built / "visual" / name).write_bytes(body if isinstance(body, bytes) else body.encode())
    assert page(run()[1]) == "out of date"


@pytest.fixture
def explorer(built, monkeypatch):
    # A page with every message, in several chunks.
    monkeypatch.setattr(explore, "CHUNK", 50)
    write_page(messages=True)
    folder = built / "visual"
    assert len(list(folder.glob("messages-*.js"))) > 2 and visual.has_explorer(folder)
    return folder


def old_generation(folder, names):
    # Puts back files from an export before this one, as an interrupted write leaves them.
    earlier = {name: (folder / name).read_bytes() for name in names}
    write_page(messages=True)
    for name, body in earlier.items():
        assert body != (folder / name).read_bytes()
        (folder / name).write_bytes(body)


FIRST, SECOND = "messages-0000.js", "messages-0001.js"
BROKEN = {
    "an empty chunk": lambda d: (d / SECOND).write_bytes(b""),
    "a cut-off chunk": lambda d: (d / SECOND).write_bytes((d / SECOND).read_bytes()[:-40]),
    "a missing chunk": lambda d: (d / SECOND).unlink(),
    "chunks swapped": lambda d: (d / SECOND).write_bytes((d / FIRST).read_bytes()),
    "a chunk from another export": lambda d: old_generation(d, [SECOND]),
    "an index from another export": lambda d: old_generation(d, ["messages.js"]),
    "data from another export": lambda d: old_generation(d, ["data.js"]),
    "a chunk left over": lambda d: (d / "messages-9999.js").write_bytes((d / FIRST).read_bytes()),
}


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN)
def test_a_broken_export_is_out_of_date_until_it_is_written_again(explorer, ran, broken):
    assert page(run()[1]) == "current"
    broken(explorer)
    assert page(run()[1]) == "out of date" and ran == []
    write_page(messages=True)
    assert page(run()[1]) == "current"


def test_messages_left_beside_a_page_without_them_are_out_of_date(built, ran):
    # The write was stopped before it took the earlier export's messages away.
    (built / "visual" / FIRST).write_text("theirs")
    assert page(run()[1]) == "out of date"


@pytest.mark.parametrize("messages, state", [(True, "out of date"), (False, "current")])
def test_a_changed_message_matters_only_to_a_page_that_holds_it(built, ran, messages, state):
    write_page(messages)
    assert page(run()[1]) == "current"
    change(built, "UPDATE messages SET text = 'reworded' WHERE id = (SELECT min(id) FROM messages"
                  " WHERE text IS NOT NULL)")
    assert page(run()[1]) == state


def page_with_messages(folder) -> list[str]:
    # The page as `conscience visual --messages` writes it. Returns its message files.
    with contextlib.redirect_stdout(StringIO()):
        assert cli.cmd_visual(False, messages=True) == 0
    return sorted(p.name for p in (folder / "visual").glob("messages-*.js"))


def test_rebuild_keeps_the_message_explorer(built, monkeypatch):
    chunks = page_with_messages(built)
    before = (built / "visual" / "messages.js").read_text()
    assert chunks
    real, made = report.run_step, _passing()
    monkeypatch.setattr(report, "run_step",
                        lambda step, *a: (real if step == "visual" else made)(step, *a))
    code, text = run(rebuild=True)
    assert results(text)["visual"] == "passed", text
    after = (built / "visual" / "messages.js").read_text()
    assert after != before and not visual.has_explorer(built / "elsewhere")
    assert visual.has_explorer(built / "visual")            # written again, with its messages
    assert sorted(p.name for p in (built / "visual").glob("messages-*.js")) == chunks


def test_rebuild_does_not_add_the_messages_to_a_page_without_them(built, ran):
    assert (built / "visual" / "messages.js").exists() and not visual.has_explorer(built / "visual")
    run(rebuild=True)
    assert ("visual", ()) in ran


HEAD = "window.CONSCIENCE_MESSAGES = "


def _index(**changes) -> str:
    index = {"chunk": 5000, "chunks": 1, "total": 2, "people": [], "conversations": [{"count": 2}],
             "cited": {}, "fold": {}, "generation": "0123456789abcdef"}
    index.update(changes)
    return HEAD + json.dumps({k: v for k, v in index.items() if v is not ...}) + ";\n"


# Everything that is not proof the owner asked for their messages in the page.
NOT_OPTED_IN = {
    "empty": "", "blank": "\n", "not a script": "theirs", "no value": HEAD + ";\n",
    "disabled": HEAD + "null;\n", "disabled, Windows line ending": HEAD + "null;\r\n",
    "disabled, no line ending": HEAD + "null;", "disabled, spaced": HEAD + " null ;\n",
    "false": HEAD + "false;\n", "a number": HEAD + "1;\n", "a list": HEAD + "[];\n",
    "an empty object": HEAD + "{};\n", "not UTF-8": b"\xff\xfe" + HEAD.encode(),
    "nested past reading": HEAD + "[" * 200_000 + ";\n",
    "cut off": _index()[:-20], "no semicolon": _index().rstrip(";\n"),
    "another variable": _index().replace("MESSAGES", "OTHER"),
    "no generation": _index(generation=...), "empty generation": _index(generation=""),
    "no conversations": _index(conversations=...), "bad conversations": _index(conversations=[1]),
    "counts disagree": _index(total=3), "total is text": _index(total="2"),
    "total is true": _index(total=True, conversations=[{"count": 1}]),
    "wrong number of chunks": _index(chunks=0), "chunk size of zero": _index(chunk=0),
    "a chunk is gone": _index(total=5001, chunks=2, conversations=[{"count": 5001}]),
}


def write_index(page, content) -> None:
    # Beside a chunk an earlier export left, which is no proof either.
    page.mkdir(exist_ok=True)
    (page / "messages-0000.js").write_text("left behind")
    (page / "messages.js").write_bytes(content if isinstance(content, bytes) else content.encode())


@pytest.mark.parametrize("content", NOT_OPTED_IN.values(), ids=NOT_OPTED_IN.keys())
def test_only_a_valid_index_counts_as_asking_for_the_messages(tmp_path, content):
    write_index(tmp_path, content)
    assert visual.has_explorer(tmp_path) is False


def test_a_valid_index_counts_and_a_missing_one_does_not(tmp_path):
    assert not visual.has_explorer(tmp_path) and not visual.has_explorer(tmp_path / "missing")
    for good in (_index(), _index().replace("\n", "\r\n"),
                 _index(total=0, chunks=0, conversations=[])):       # an empty history, asked for
        write_index(tmp_path, good)
        assert visual.has_explorer(tmp_path)
    (tmp_path / "messages-0000.js").unlink()
    write_index(tmp_path / "other", _index())
    (tmp_path / "other" / "messages-0000.js").unlink()               # the owner deleted them
    assert not visual.has_explorer(tmp_path / "other")


@pytest.mark.parametrize("kind", ["empty", "cut off", "disabled", "disabled, Windows line ending"])
def test_rebuild_never_adds_the_messages_on_a_damaged_index(built, monkeypatch, kind):
    write_index(built / "visual", NOT_OPTED_IN[kind])
    real, made = report.run_step, _passing()
    monkeypatch.setattr(report, "run_step",
                        lambda step, *a: (real if step == "visual" else made)(step, *a))
    assert results(run(rebuild=True)[1])["visual"] == "passed"
    assert not list((built / "visual").glob("messages-*.js"))
    assert (built / "visual" / "messages.js").read_text() == NOT_OPTED_IN["disabled"]


def test_a_page_written_again_without_its_messages_has_no_explorer(built):
    page_with_messages(built)
    assert visual.has_explorer(built / "visual")
    with contextlib.redirect_stdout(StringIO()):
        cli.cmd_visual(False)
    assert not visual.has_explorer(built / "visual")        # leaving the flag off still removes them


def test_without_a_copy_of_the_messages_no_step_runs(tmp_path, monkeypatch, ran):
    folder = tmp_path / "nothing"
    point_at(folder, monkeypatch)
    monkeypatch.setattr(doctor, "run_checks", healthy)
    code, text = run()
    assert code == 1 and ran == []
    assert "conscience start" in text and "\n## doctor\n" in text and "| ingest |" not in text
    assert not (folder / "memory.db").exists()


# --- what doctor and verify found ------------------------------------------------------------

def finding(ok, advisory=False, name="handles mapped", detail="3 of 9"):
    return SimpleNamespace(name=name, ok=ok, detail=detail, advisory=advisory)


def layer(monkeypatch, check):
    monkeypatch.setattr(cli, "verify_layers",
                        lambda: [("People (M2)", SimpleNamespace(run_checks=check))])


def test_doctor_is_reported_by_check_name_alone(monkeypatch):
    private = f"{Path.home()}/secret-folder/{NAME}"
    monkeypatch.setattr(doctor, "run_checks", lambda: [
        doctor.Check("First", True, private, private),
        doctor.Check("Second", False, private, private),
        doctor.Check("Third", False, private, private, advisory=True)])
    lines, ok = report.doctor_lines()
    assert lines == ["1 ok, 1 warnings, 1 failed", "- FAIL: Second", "- warn: Third"]
    assert not ok


@pytest.mark.parametrize("check, code", [
    (doctor.Check("A check", False, "x"), 1),
    (doctor.Check("A check", False, "x", advisory=True), 0),
], ids=["failure", "warning"])
def test_only_a_doctor_failure_fails_the_report(built, ran, monkeypatch, check, code):
    monkeypatch.setattr(doctor, "run_checks", lambda: [check])
    assert run()[0] == code


def test_a_healthy_mac_s_report_passes_with_the_real_doctor(first, tmp_path, monkeypatch):
    folder, messages, book = tmp_path / "demo", tmp_path / "Messages", tmp_path / "AddressBook"
    shutil.copytree(first.folder, folder)
    point_at(folder, monkeypatch)
    monkeypatch.setattr(llm, "Ollama", no_model)
    messages.mkdir()
    book.mkdir()
    shutil.copy(folder / "snapshots" / "chat.db", messages / "chat.db")
    shutil.copy(folder / "snapshots" / "contacts" / "main.abcddb", book / "AddressBook-v22.abcddb")
    (folder / "snapshots" / "chat.db").chmod(0o400)          # as scripts/snapshot.sh leaves it
    monkeypatch.setattr(doctor, "MESSAGES_DIR", messages)
    monkeypatch.setattr(doctor, "ADDRESSBOOK_DIR", book)
    code, text = run()
    assert code == 0, text
    assert not [line for line in section(text, "doctor") if "FAIL" in line]
    assert "- warn: Local language model (M6)" in text       # a warning, so still 0


@pytest.mark.parametrize("found, code, line", [
    (finding(False), 1, "  - FAIL: handles mapped: 3 of 9"),
    (finding(False, advisory=True), 0, "  - review: handles mapped: 3 of 9"),
], ids=["failure", "review"])
def test_only_a_verify_failure_fails_the_report(built, ran, monkeypatch, found, code, line):
    layer(monkeypatch, lambda conn: [finding(True), found])
    got, text = run()
    assert got == code and line in section(text, "verify")


def test_a_layer_that_cannot_be_checked_gives_only_the_kind_of_error(built, ran, monkeypatch):
    def broken(conn):
        raise ValueError(f"no such person: {NAME}")

    layer(monkeypatch, broken)
    code, text = run()
    assert code == 1 and "- People (M2): could not be checked (ValueError)" in text
    assert NAME not in text


# --- the safety net --------------------------------------------------------------------------

def somebody(folder) -> str:
    with closing(sqlite3.connect(folder / "memory.db")) as conn:
        return conn.execute("SELECT name FROM persons WHERE name LIKE '% %'").fetchone()[0]


def test_a_line_that_holds_a_name_is_left_out(built, ran, monkeypatch):
    name = somebody(built)
    layer(monkeypatch, lambda conn: [finding(False, detail=f"{name.split()[0]} is in two groups"),
                                     finding(False, name="another", detail="2 of 9")])
    _, text = run()
    assert f"  - FAIL: handles mapped: {report.LEFT_OUT}" in text and name.split()[0] not in text
    assert "  - FAIL: another: 2 of 9" in text    # only that line


def test_the_report_s_own_words_are_never_left_out(built, ran):
    # Macs come with a contact called "Apple Inc.", and the chip is an Apple one.
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("UPDATE persons SET name = 'Apple messages People' WHERE name = ?", (somebody(built),))
    _, text = run()
    assert report.machine() in text and "- messages: " in text and "- People (M2): " in text


def test_a_failure_s_place_is_screened_too(built, monkeypatch):
    first_name = somebody(built).split()[0]
    monkeypatch.setattr(report, "run_step", _failing_with(
        "Traceback (most recent call last):\n"
        f'  File "/somewhere/{first_name}.py", line 3, in helper\nValueError: x\n'))
    _, text = run(rebuild=True)
    assert f"    {report.LEFT_OUT}" in text and first_name not in text
    assert "error: ValueError (message left out)" in text


def test_a_failed_report_reads_the_names_once_and_screens_both_parts(built, monkeypatch):
    first_name, reads, real = somebody(built).split()[0], [], report.private_words
    monkeypatch.setattr(report, "private_words", lambda: reads.append(1) or real())
    monkeypatch.setattr(report, "run_step", _failing_with(
        "Traceback (most recent call last):\n"
        f'  File "/somewhere/{first_name}.py", line 3, in helper\nValueError: x\n'))
    layer(monkeypatch, lambda conn: [finding(False, detail=f"{first_name} is in two groups")])
    _, text = run(rebuild=True)
    assert len(reads) == 1 and first_name not in text
    assert f"    {report.LEFT_OUT}" in text and f"  - FAIL: handles mapped: {report.LEFT_OUT}" in text


def test_the_net_knows_every_name_handle_and_place(built):
    net = report._pattern(report.private_words())
    with closing(sqlite3.connect(built / "memory.db")) as conn:
        def column(sql):
            return [value for (value,) in conn.execute(sql) if value]
        names = column("SELECT name FROM persons") + column("SELECT name FROM contacts")
        names += column("SELECT name FROM chats")
        handles = column("SELECT raw FROM handles") + column("SELECT key FROM person_handles")
        places = column("SELECT name FROM place_candidates WHERE kept = 1")
    assert names and handles and places
    # Places are stored in lowercase; a message would show them capitalized.
    for word in (*names, *handles, *places, *(place.title() for place in places)):
        assert report.screened(f"found {word} here", net) == report.LEFT_OUT, word


def test_a_handle_that_no_person_has_is_in_the_net_too(built):
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("INSERT INTO handles (source, raw) SELECT source, ? FROM handles LIMIT 1", (HANDLE,))
    net = report._pattern(report.private_words())
    assert report.screened(f"from {HANDLE}", net) == report.LEFT_OUT


def test_a_two_character_name_is_in_the_net(built):
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("UPDATE persons SET name = '王伟' WHERE name = ?", (somebody(built),))
    net = report._pattern(report.private_words())
    for line in ("found 王伟 here", "昨天王伟说"):      # no spaces around a name in Chinese
        assert report.screened(line, net) == report.LEFT_OUT


@pytest.mark.parametrize("name, part", [("Weiss, Jonah", "Weiss"), ("Maya (work)", "work"),
                                        ("Mary-Jane O'Neil", "Neil"), ("Mary-Jane O'Neil", "Mary")])
def test_a_part_of_a_name_is_in_the_net_without_its_punctuation(built, name, part):
    with closing(sqlite3.connect(built / "memory.db")) as conn, conn:
        conn.execute("UPDATE persons SET name = ? WHERE name = ?", (name, somebody(built)))
    net = report._pattern(report.private_words())
    assert report.screened(f"found {part} here", net) == report.LEFT_OUT


def test_the_net_takes_whole_words_only():
    net = report._pattern({"Sam"})
    assert report.screened("Sam: 3", net) == report.LEFT_OUT
    for line in ("Samples: 3", "the same: 3"):
        assert report.screened(line, net) == line
    assert report.screened("anything", report._pattern(set())) == "anything"


def test_a_name_that_is_also_a_word_matches_only_as_written():
    net = report._pattern({"Will", "toronto"})
    assert report.screened("it will pass", net) == "it will pass"
    for line in ("Will: 3", "Toronto: 3", "toronto: 3"):       # places are stored in lowercase
        assert report.screened(line, net) == report.LEFT_OUT


# --- a step that fails -------------------------------------------------------------------------

def test_a_real_failure_names_the_error_and_place_but_never_its_message(built):
    # `resolve` refuses this file with a message that quotes the handle.
    (built / "overrides.toml").write_text(f'[name]\n"tel:{HANDLE}" = ""\n')
    code, text = run(rebuild=True)
    assert code == 1 and "`resolve` failed:" in text
    assert results(text)["ingest"] == "passed" and results(text)["resolve"] == "failed"
    assert "passed" not in [results(text)[s] for s in ("graph", "shape", "retrieve", "visual")]
    assert re.search(r"error: \S*OverridesError \(message left out\)", text)
    assert "at conscience/resolve/overrides.py:" in text
    assert HANDLE not in text and "non-empty string" not in text and str(built) not in text
    kept = built / "report-resolve.log"           # the full log, for the owner
    assert HANDLE in kept.read_text() and (kept.stat().st_mode & 0o777) == 0o600
    assert "as report-resolve.log in your data folder" in text


@pytest.fixture
def synced(first, tmp_path, monkeypatch):
    # The built history in a folder synced by its path alone, as Dropbox's is.
    folder = tmp_path / "Library" / "CloudStorage" / "Dropbox" / "demo"
    shutil.copytree(first.folder, folder)
    point_at(folder, monkeypatch)
    monkeypatch.setattr(llm, "Ollama", no_model)
    return folder


def _files(folder) -> dict:
    return {p: p.stat().st_mtime_ns for p in folder.rglob("*")}


@pytest.mark.parametrize("how", ["itself", "through a link", "memory.db is a link"])
def test_in_a_synced_folder_no_step_runs_and_nothing_is_written(synced, tmp_path, monkeypatch, ran, how):
    folder = synced
    if how == "through a link":
        folder = tmp_path / "looks-local"
        folder.symlink_to(synced)
    elif how == "memory.db is a link":
        folder = tmp_path / "local"
        shutil.copytree(synced, folder)
        (folder / "memory.db").unlink()
        (folder / "memory.db").symlink_to(synced / "memory.db")
    point_at(folder, monkeypatch)
    before = _files(synced), _files(folder)
    code, text = run(rebuild=True)
    assert code == 1 and ran == [] and "| ingest |" not in text
    assert "cloud-synced folder, so no step was run" in text and "CONSCIENCE_DATA_DIR" in text
    assert "- FAIL: Data dir is not cloud-synced" in section(text, "doctor")
    assert "Dropbox" not in text and str(tmp_path) not in text       # a path can hold a name
    assert (_files(synced), _files(folder)) == before


def test_an_old_log_in_a_synced_folder_is_pointed_out_and_left(synced, ran):
    assert "log from an earlier report" not in run()[1]
    old = synced / "report-resolve.log"
    old.write_text(NAME)
    code, text = run()
    assert code == 1 and "A log from an earlier report is in that folder" in text
    assert old.read_text() == NAME and NAME not in text and "Dropbox" not in text


def test_an_old_log_is_not_called_uploaded_when_only_the_database_is_linked(synced, tmp_path, monkeypatch, ran):
    folder = tmp_path / "local"
    shutil.copytree(synced, folder)
    (folder / "memory.db").unlink()
    (folder / "memory.db").symlink_to(synced / "memory.db")
    (folder / "report-resolve.log").write_text(NAME)
    point_at(folder, monkeypatch)
    code, text = run()
    assert code == 1 and ran == [] and "log from an earlier report" not in text


def test_a_log_is_never_saved_in_a_synced_folder(synced, tmp_path):
    log = tmp_path / "ingest.txt"
    log.write_text(NAME)
    old = synced / "report-ingest.log"
    old.write_text("an earlier one")
    with pytest.raises(memdb.SyncedLocationError):
        report.keep_for_owner(log, "ingest")
    assert old.read_text() == "an earlier one"


def test_a_folder_synced_while_a_step_runs_gets_no_log(built, tmp_path, monkeypatch):
    # Moved into Dropbox, with a link left behind, after the first check passed.
    moved = tmp_path / "Library" / "CloudStorage" / "Dropbox" / "demo"
    fails = _failing_with(f"{NAME}\nTraceback (most recent call last):\n  File \"a.py\", line 1, in f\nKeyError\n")

    def step(*args):
        moved.parent.mkdir(parents=True)
        shutil.move(built, moved)
        built.symlink_to(moved)
        return fails(*args)

    monkeypatch.setattr(report, "run_step", step)
    code, text = run(rebuild=True)
    assert code == 1 and "error: KeyError (message left out)" in text and "It was not kept" in text
    assert not list(moved.glob("report-*.log")) and NAME not in text and "Dropbox" not in text


@pytest.mark.parametrize("why, kind", [("read-only", "PermissionError"), ("moved away", "FileNotFoundError")])
def test_a_log_that_cannot_be_saved_does_not_lose_the_report(built, tmp_path, monkeypatch, why, kind):
    fails = _failing_with(f"{NAME}\nTraceback (most recent call last):\n  File \"a.py\", line 1, in f\nKeyError\n")

    def step(*args):
        built.chmod(0o500) if why == "read-only" else shutil.move(built, tmp_path / "elsewhere")
        return fails(*args)

    monkeypatch.setattr(report, "run_step", step)
    try:
        code, text = run(rebuild=True)
    finally:
        if built.exists():
            built.chmod(0o700)
    assert code == 1 and "error: KeyError (message left out)" in text and "\n## doctor\n" in text
    assert f"It was not kept: it could not be saved in your data folder ({kind})." in text
    assert NAME not in text and str(tmp_path) not in text


def test_a_log_cut_short_is_not_left_behind(built, tmp_path, monkeypatch):
    log = tmp_path / "ingest.txt"
    log.write_text(NAME)
    real = report.os.fdopen

    def full(fd, mode):
        f = real(fd, mode)
        f.write(NAME[:3])
        f.close()
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(report.os, "fdopen", full)
    with pytest.raises(OSError):
        report.keep_for_owner(log, "ingest")
    assert not (built / "report-ingest.log").exists()


def _failing_with(log_text):
    def failing(step, folder, logs, extra=()):
        log = logs / f"{step}.txt"
        log.write_text(log_text)
        return {"step": step, "exit": 1, "seconds": 0.0, "MB": 1.0, "log": log}
    return failing


def _passing():
    def passing(step, folder, logs, extra=()):
        log = logs / f"{step}.txt"
        log.write_text("")
        return {"step": step, "exit": 0, "seconds": 1.0, "MB": 1.0, "log": log}
    return passing


def test_a_step_that_passes_takes_its_old_log_away(built, ran):
    for step in ("resolve", "graph"):
        (built / f"report-{step}.log").write_text(NAME)
    assert unfinished.track("graph", lambda: 1) == 1
    run()
    assert not (built / "report-graph.log").exists()
    assert (built / "report-resolve.log").exists()        # not run, so nothing says it is fixed


def test_the_page_is_written_even_if_the_summaries_fail(built, monkeypatch):
    shutil.rmtree(built / "visual")
    real = report.run_step
    broken = _failing_with("no traceback\n")
    monkeypatch.setattr(report, "run_step", lambda step, *a: (broken if step == "narrate" else real)(step, *a))
    code, text = run(with_model=True)
    assert code == 1 and "`narrate` failed:" in text
    assert results(text)["ground"] == "not built" and results(text)["visual"] == "passed"
    assert (built / "visual" / "index.html").exists()


def test_a_failure_without_a_traceback_shows_none_of_its_output(built, monkeypatch):
    monkeypatch.setattr(report, "run_step", _failing_with(f"conscience: unknown key tel:{HANDLE}\n"))
    code, text = run(rebuild=True)
    assert code == 1 and "no Python traceback" in text and HANDLE not in text


def test_a_traceback_is_cut_down_to_its_kind_and_places():
    home = str(Path.home())
    log = (f"resolved handles for {NAME}\n"
           "Traceback (most recent call last):\n"
           f'  File "{ROOT}/conscience/resolve/people.py", line 120, in build_people\n'
           '    raise OverridesError(f"conflicting name overrides for {keys}")\n'
           f'  File "{home}/.venv/lib/python3.13/site-packages/phonenumbers/util.py", line 9, in parse\n'
           f'  File "{home}/secret-folder/helper.py", line 3, in helper\n'
           f"conscience.resolve.overrides.OverridesError: conflicting name overrides for tel:{HANDLE}\n"
           f"  {NAME} appears twice\n")
    assert report.failure_summary(log) == [
        "error: conscience.resolve.overrides.OverridesError (message left out)",
        "  at conscience/resolve/people.py:120 in build_people",
        "  at phonenumbers/util.py:9 in parse",
        "  at helper.py:3 in helper"]


def test_the_last_of_chained_tracebacks_is_the_one_reported():
    log = ("Traceback (most recent call last):\n  File \"a.py\", line 1, in first\nKeyError: 'tel:x'\n\n"
           "During handling of the above exception, another exception occurred:\n\n"
           "Traceback (most recent call last):\n  File \"b.py\", line 2, in second\nValueError\n")
    assert report.failure_summary(log) == ["error: ValueError (message left out)", "  at b.py:2 in second"]


# --- the command ---------------------------------------------------------------------------------

@pytest.mark.parametrize("flags, asked", [
    ([], {"rebuild": False, "with_model": False}),
    (["--rebuild"], {"rebuild": True, "with_model": False}),
    (["--with-model"], {"rebuild": False, "with_model": True}),
])
def test_the_command_passes_its_flags_on(monkeypatch, flags, asked):
    seen = []
    monkeypatch.setattr(report, "report", lambda **options: seen.append(options) or 0)
    assert cli.main(["report", *flags]) == 0
    assert seen == [asked]


def test_the_tests_never_point_at_the_real_folder(built):
    assert memdb.DATA_DIR == built


@pytest.mark.parametrize("locked", [False, True], ids=["no database", "locked database"])
def test_only_contacts_that_cannot_be_read_fail_the_report(built, ran, monkeypatch, locked):
    # The real Contacts check, on a folder of the test's own.
    book = doctor.ADDRESSBOOK_DIR
    assert book.parent == built.parent and not list(book.iterdir())
    if locked:
        (book / "AddressBook-v22.abcddb").touch(mode=0o000)
    monkeypatch.setattr(doctor, "run_checks", lambda: [doctor.check_contacts_access()])
    code, text = run()
    said = section(text, "doctor")
    if locked:
        assert code == 1 and "- FAIL: Contacts databases readable" in said
    else:
        assert code == 0 and "- warn: Contacts databases readable" in said
