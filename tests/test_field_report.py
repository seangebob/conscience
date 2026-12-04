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


def test_a_failed_report_shows_the_error_with_the_home_folder_hidden(tmp_path, monkeypatch):
    folder, _ = written(tmp_path, "tiny")
    home = str(Path.home())
    def failing(step, data_dir, logs):
        log = logs / f"{step}.txt"
        log.write_text(f'Traceback:\n  File "{home}/projects/conscience/x.py", line 1\nValueError: boom\n')
        return {"step": step, "exit": 1, "seconds": 0.0, "MB": 1.0, "log": log}
    monkeypatch.setattr(field_report, "run_step", failing)
    code, text = _report(monkeypatch, folder)
    assert code == 1 and "`ingest` failed" in text and "ValueError: boom" in text
    assert home not in text and '"~/projects/conscience/x.py"' in text


def test_the_report_asks_for_a_snapshot_first(tmp_path, monkeypatch):
    code, _ = _report(monkeypatch, tmp_path / "nothing")
    assert code == 2
