"""scripts/field_report.py: the pipeline on your own snapshot, and a report that
is safe to share because it says nothing about anyone in it."""

import sqlite3
import sys
from contextlib import closing
from io import StringIO
from pathlib import Path

from conscience.demo import variety

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import field_report  # noqa: E402


def written(tmp_path, name):
    folder = tmp_path / name
    variety.build(folder, variety.scaled(variety.PROFILES[name], 0.05))
    return folder, None


def rows(folder, sql):
    with closing(sqlite3.connect(folder / "snapshots" / "chat.db")) as conn:
        return conn.execute(sql).fetchall()


def _report(monkeypatch, folder):
    monkeypatch.setattr(field_report, "DATA_DIR", folder)
    monkeypatch.setattr(field_report, "CHAT_DB", folder / "snapshots" / "chat.db")
    monkeypatch.setattr(field_report, "STEPS", ["ingest", "resolve", "graph", "visual", "verify"])
    out = StringIO()
    return field_report.main([], out=out), out.getvalue()


def test_the_field_report_shows_counts_and_nothing_about_anyone(tmp_path, monkeypatch):
    folder, _ = written(tmp_path, "typical")
    code, text = _report(monkeypatch, folder)
    assert code == 0, text
    assert "| ingest | 0 |" in text and "| verify | 0 |" in text and "messages " in text
    secret = [h for (h,) in rows(folder, "SELECT id FROM handle")]
    secret += variety.FIRST + variety.LAST + variety.ENGLISH
    leaked = [s for s in secret if s in text]
    assert not leaked
    assert str(Path.home()) not in text and str(tmp_path) not in text


HANDLE, NAME = "+16135550142", "Ada Lovelace"


def _failing_with(log_text):
    def failing(step, data_dir, logs):
        log = logs / f"{step}.txt"
        log.write_text(log_text)
        return {"step": step, "exit": 1, "seconds": 0.0, "MB": 1.0, "log": log}
    return failing


def test_a_failed_report_names_the_error_and_place_but_never_its_message(tmp_path, monkeypatch):
    folder, _ = written(tmp_path, "tiny")
    home = str(Path.home())
    repo_file = ROOT / "conscience" / "resolve" / "people.py"
    log = (f"resolved handles for {NAME}\n"
           "Traceback (most recent call last):\n"
           f'  File "{repo_file}", line 120, in build_people\n'
           f'    raise OverridesError(f"conflicting name overrides for {{keys}}")\n'
           f'  File "{home}/.venv/lib/python3.13/site-packages/phonenumbers/util.py", line 9, in parse\n'
           f'  File "{home}/secret-folder/helper.py", line 3, in helper\n'
           f"conscience.resolve.overrides.OverridesError: conflicting name overrides for tel:{HANDLE}\n"
           f"  {NAME} appears twice\n")
    monkeypatch.setattr(field_report, "run_step", _failing_with(log))
    code, text = _report(monkeypatch, folder)
    assert code == 1 and "`ingest` failed" in text
    assert "error: conscience.resolve.overrides.OverridesError (message left out)" in text
    assert "at conscience/resolve/people.py:120 in build_people" in text
    assert "at phonenumbers/util.py:9 in parse" in text and "at helper.py:3 in helper" in text
    for leak in (HANDLE, NAME, "conflicting", "secret-folder", home, str(tmp_path)):
        assert leak not in text, leak
    kept = folder / "field-report-ingest.log"                       # the full log, for the owner
    assert kept.read_text() == log and (kept.stat().st_mode & 0o777) == 0o600
    assert "as field-report-ingest.log in your data folder" in text


def test_a_failure_without_a_traceback_shows_none_of_its_output(tmp_path, monkeypatch):
    folder, _ = written(tmp_path, "tiny")
    monkeypatch.setattr(field_report, "run_step",
                        _failing_with(f"conscience: overrides.toml: unknown key tel:{HANDLE}\n"))
    code, text = _report(monkeypatch, folder)
    assert code == 1 and "no Python traceback" in text and HANDLE not in text


def test_the_last_of_chained_tracebacks_is_the_one_reported():
    log = ("Traceback (most recent call last):\n  File \"a.py\", line 1, in first\nKeyError: 'tel:x'\n\n"
           "During handling of the above exception, another exception occurred:\n\n"
           "Traceback (most recent call last):\n  File \"b.py\", line 2, in second\nValueError\n")
    assert field_report.failure_summary(log) == ["error: ValueError (message left out)", "  at b.py:2 in second"]


def test_the_report_asks_for_a_snapshot_first(tmp_path, monkeypatch):
    code, _ = _report(monkeypatch, tmp_path / "nothing")
    assert code == 2
