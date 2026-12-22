"""Made-up histories of many shapes (conscience/demo/variety.py), and the script
that runs the pipeline on them (scripts/variety.py)."""

import json
import re
import sqlite3
import sys
from contextlib import closing
from io import StringIO
from pathlib import Path

import phonenumbers
import pytest

from conscience.demo import variety

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import variety as runner  # noqa: E402  (scripts/variety.py)

SMALL = {name: variety.scaled(p, 0.05) for name, p in variety.PROFILES.items()}


def written(tmp_path, name, profile=None):
    folder = tmp_path / name
    made = variety.build(folder, profile or SMALL[name])
    return folder, made


def rows(folder, sql):
    with closing(sqlite3.connect(folder / "snapshots" / "chat.db")) as conn:
        return conn.execute(sql).fetchall()


def test_the_same_profile_writes_the_same_history(tmp_path):
    a, _ = written(tmp_path, "typical")
    b = tmp_path / "again"
    variety.build(b, SMALL["typical"])
    sha = lambda f: json.loads((f / "snapshots" / "manifest.json").read_text())["chat_db"]["sha256"]
    assert sha(a) == sha(b)


@pytest.mark.parametrize("name", ["typical", "international", "many-sources"])
def test_every_number_is_one_kept_for_fiction_and_still_valid(tmp_path, name):
    folder, _ = written(tmp_path, name)
    handles = [h for (h,) in rows(folder, "SELECT id FROM handle")]
    phones = [h for h in handles if h.startswith("+")]
    assert phones and all(re.fullmatch(r"\+1\d{3}5550\d{3}|\+442079460\d{3}", h) for h in phones)
    assert all(phonenumbers.is_valid_number(phonenumbers.parse(h)) for h in phones)
    assert all(h.endswith("@example.com") for h in handles if "@" in h)


def test_each_profile_writes_what_it_says(tmp_path):
    seconds, made = written(tmp_path, "all-seconds")
    assert made["in_seconds"] == made["messages"] > 0
    assert max(d for (d,) in rows(seconds, "SELECT date FROM message")) < 10**11      # seconds, not ns
    lost, made = written(tmp_path, "unlinked")
    assert made["unlinked"] > 0
    assert rows(lost, "SELECT count(*) FROM message m WHERE NOT EXISTS"
                      " (SELECT 1 FROM chat_message_join j WHERE j.message_id = m.ROWID)")[0][0] == made["unlinked"]
    groups, _ = written(tmp_path, "groups-only")
    assert rows(groups, "SELECT DISTINCT style FROM chat") == [(43,)]
    sources, _ = written(tmp_path, "many-sources")
    assert len(list((sources / "snapshots" / "contacts").glob("*.abcddb"))) == 3
    none, _ = written(tmp_path, "no-contacts")
    assert not list((none / "snapshots" / "contacts").glob("*.abcddb"))
    empty, made = written(tmp_path, "empty")
    assert made["rows"] == 0


def test_the_edge_cases_get_through_the_pipeline(tmp_path):
    out = StringIO()
    code = runner.main(["--small", "--dir", str(tmp_path), "--profiles", "empty", "tiny", "all-seconds",
                        "--steps", "ingest", "resolve", "graph", "shape", "verify"], out=out)
    assert code == 0, out.getvalue()
    assert "3 of 3 profiles passed every step" in out.getvalue()


def test_a_failed_step_stops_the_profile_and_says_why(tmp_path, monkeypatch):
    real = runner.run_step
    def failing(step, folder, logs=None):
        r = real(step, folder, logs)
        if step == "resolve":
            r["log"].write_text("resolve: something went wrong\n")
            r["exit"] = 1
        return r
    monkeypatch.setattr(runner, "run_step", failing)
    out = StringIO()
    code = runner.main(["--small", "--dir", str(tmp_path), "--profiles", "tiny",
                        "--steps", "ingest", "resolve", "graph"], out=out)
    text = out.getvalue()
    assert code == 1 and "| resolve | 1 |" in text and "| graph |" not in text
    assert "something went wrong" in text and "failed: tiny" in text


@pytest.mark.parametrize("name", ["runs #2", "what?", "100%41"])
def test_counts_are_read_from_a_folder_whose_name_means_something_in_a_uri(tmp_path, name):
    """SQLite cut the path at "#" or "?": the counts were lost, and an empty file
    was left where the shorter path pointed."""
    folder = tmp_path / name
    folder.mkdir()
    with closing(sqlite3.connect(folder / "memory.db")) as conn:
        conn.execute("CREATE TABLE messages (id)")
        conn.execute("INSERT INTO messages VALUES (1)")
        conn.commit()
    assert runner.counts(folder)["messages"] == 1
    assert [p.name for p in tmp_path.iterdir()] == [name]


# -- the script never writes over real data ----------------------------------

def someones(folder):
    """A folder of real-looking data that no made-up-history tool wrote."""
    (folder / "snapshots").mkdir(parents=True)
    for name in ("memory.db", "snapshots/chat.db"):
        (folder / name).write_text("someone's")
    return folder


def untouched(folder):
    return all((folder / n).read_text() == "someone's" for n in ("memory.db", "snapshots/chat.db"))


def test_the_script_refuses_a_profile_folder_it_did_not_make(tmp_path, capsys):
    someones(tmp_path / "typical")
    code = runner.main(["--small", "--dir", str(tmp_path), "--profiles", "tiny", "typical",
                        "--steps", "ingest"], out=StringIO())
    assert code == 2 and "did not make" in capsys.readouterr().err
    assert untouched(tmp_path / "typical")
    assert not (tmp_path / "tiny").exists()                     # checked before anything is written


def test_the_script_refuses_the_real_data_folder(tmp_path, monkeypatch, capsys):
    real = tmp_path / "real"
    monkeypatch.setenv("CONSCIENCE_DATA_DIR", str(real))
    assert runner.main(["--small", "--dir", str(real), "--profiles", "tiny"], out=StringIO()) == 2
    assert not real.exists()
    someones(tmp_path / "tiny")
    (tmp_path / "tiny" / variety.MARKER).write_text("")           # even with the marker
    monkeypatch.setenv("CONSCIENCE_DATA_DIR", str(tmp_path / "tiny"))
    assert runner.main(["--small", "--dir", str(tmp_path), "--profiles", "tiny"], out=StringIO()) == 2
    assert untouched(tmp_path / "tiny")
    assert capsys.readouterr().err.count("real data folder") == 2


def test_the_script_reruns_over_its_own_folders(tmp_path):
    args = ["--small", "--dir", str(tmp_path), "--profiles", "tiny", "--steps", "ingest"]
    assert runner.main(args, out=StringIO()) == 0
    assert runner.main(args, out=StringIO()) == 0


def test_the_builders_refuse_a_folder_they_did_not_make(tmp_path):
    from conscience.demo import history

    for build in (lambda f: variety.build(f, SMALL["tiny"]), history.build):
        folder = someones(tmp_path / f"f{id(build)}")
        with pytest.raises(history.NotADemoFolder, match="did not make"):
            build(folder)
        assert untouched(folder)
