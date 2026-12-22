"""scripts/review_run.py: every prompt, sentence and judge question, in one private file."""

import importlib.util
import io
import stat
from pathlib import Path

import pytest

from conscience.ground import judge as judges
from conscience.ground.checks import ground
from conscience.ground.evidence import claims
from conscience.narrate.generate import narrate
from conscience.narrate.prompt import SYSTEM, build
from conscience.retrieve.select import build_selections
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import FAKE, story  # noqa: F401  (story is a fixture)
from tests.test_ground import FakeJudge, label
from tests.test_narrate import CLEAN, FakeLLM

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "review_run.py"
spec = importlib.util.spec_from_file_location("review_run", SCRIPT)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


@pytest.fixture
def judged(story, tmp_path):
    build_selections(story, model_id=FAKE)
    # The first attempt writes an uncited line, so the narration is asked again
    # and the refused line has to appear in the file.
    narrate(story, FakeLLM(["You grew very close.\n" + CLEAN, CLEAN, CLEAN, CLEAN, CLEAN]))
    ground(story, FakeEmbedder(), FakeJudge(default="no"))
    story.commit()
    return story


def run(conn, *argv):
    db = Path(conn.execute("PRAGMA database_list").fetchone()[2])
    out = io.StringIO()
    code = review.main(list(argv), db=db, out=out)
    return code, out.getvalue(), db.parent / "review.md"


def test_every_prompt_sentence_refusal_and_question_is_in_the_file(judged):
    code, printed, path = run(judged)
    assert code == 0
    text = path.read_text()
    assert SYSTEM in text and judges.SYSTEM in text
    for pid, kind in judged.execute("SELECT person_id, chat_kind FROM narrations"):
        assert build(judged, pid, kind).user in text
    assert text.count("(exactly as sent)") == 2
    for c in claims(judged):
        assert c.text in text and judges.question(c) in text
    assert "(attempt 1, not one cited statement) You grew very close." in text or \
        "(attempt 1, no citation) You grew very close." in text
    assert "2 prompts, 4 kept sentences, 1 refused lines, 4 judge questions" in printed


def test_nothing_personal_is_printed_and_the_file_is_owner_only(judged):
    _, printed, path = run(judged)
    for c in claims(judged):
        assert c.text not in printed
    assert "dinner" not in printed
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_judges_answers_stay_hidden_until_every_sentence_is_labelled(judged):
    label(judged, ["y", "n", "y", "q"])
    _, printed, path = run(judged)
    text = path.read_text()
    assert "judge: **" not in text and "verdict **" not in text
    assert "3 of 4 sentences are labelled" in text
    # Your own answers are there all along; only the judge's wait.
    assert text.count("your label **y — the messages show it**") == 2
    assert text.count("your label **n — they do not**") == 1
    assert text.count("your label: none yet") == 1
    assert "hidden until labelling is done (3 of 4 labelled)" in printed

    label(judged, ["n"])
    _, printed, path = run(judged)
    text = path.read_text()
    assert text.count("judge: **no**") == 4 and "your label **y — the messages show it**" in text
    assert "your label: none yet" not in text
    assert "judge's answers: shown" in printed


def test_show_verdicts_reveals_them_early(judged):
    _, _, path = run(judged, "--show-verdicts")
    assert path.read_text().count("judge: **no**") == 4


def test_a_prompt_that_changed_since_narration_says_so(judged):
    judged.execute("UPDATE messages SET text = 'rewritten' WHERE id = (SELECT message_id FROM"
                   " narration_messages WHERE number = 1 LIMIT 1)")
    judged.commit()
    _, _, path = run(judged)
    assert "it has CHANGED since it was narrated" in path.read_text()


def test_it_writes_where_it_is_told_and_never_into_a_synced_folder(judged, tmp_path, monkeypatch):
    import conscience.db

    target = tmp_path / "elsewhere" / "mine.md"
    target.parent.mkdir()
    run(judged, "--out", str(target))
    assert target.exists()

    monkeypatch.setattr(conscience.db, "synced_location", lambda p: "iCloud Drive")
    monkeypatch.setattr(review, "ensure_local", conscience.db.ensure_local)
    with pytest.raises(conscience.db.SyncedLocationError):
        run(judged, "--out", str(target))


def test_it_opens_the_database_read_only(judged):
    db = Path(judged.execute("PRAGMA database_list").fetchone()[2])
    before = db.read_bytes()
    run(judged)
    assert db.read_bytes() == before


def test_before_narration_it_says_what_to_run(story):
    story.commit()
    code, printed, _ = run(story)
    assert code == 1 and "conscience narrate" in printed


def test_its_connection_cannot_write(judged, monkeypatch):
    import sqlite3

    def tries_to_write(conn, show):
        conn.execute("DELETE FROM claims")
        return "", {}

    monkeypatch.setattr(review, "render", tries_to_write)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        run(judged)


def test_without_a_judge_it_counts_no_questions(story):
    build_selections(story, model_id=FAKE)
    narrate(story, FakeLLM())
    ground(story, FakeEmbedder())
    _, counts = review.render(story, show_verdicts=False)
    assert counts["sentences"] > 0 and counts["questions"] == 0


def test_the_hint_opens_the_file_without_the_optional_code_command(judged):
    _, printed, path = run(judged)
    assert f'open -a "Visual Studio Code" "{path}"' in printed and "`code " not in printed


def test_a_label_on_changed_messages_is_marked_to_give_again(judged):
    label(judged, ["y", "y", "y", "y"])
    judged.execute("UPDATE messages SET text = 'edited after the fact' WHERE id IN"
                   " (SELECT message_id FROM narration_messages WHERE number = 1)")
    narrate(judged, FakeLLM())
    ground(judged, FakeEmbedder(), FakeJudge(default="no"))
    text, counts = review.render(judged, show_verdicts=False)
    again = text.count("your label: to give again")
    assert again > 0 and counts["labelled"] == counts["total"] - again


def test_a_label_counts_for_the_sentence_it_was_given_on_only(judged):
    """Two sentences share a key and show different messages; only the second
    is labelled. The file counts that one label once, not for both, and the
    first stays unlabelled."""
    from conscience.ground import gold
    from tests.test_ground import _give_on, _twins

    first, second = _twins(judged)
    ground(judged, FakeEmbedder(), FakeJudge(default="no"))
    judged.execute("DELETE FROM gold_labels") if judged.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'gold_labels'").fetchone() else None
    _give_on(judged, second, "supported")
    text, counts = review.render(judged, show_verdicts=False)
    assert counts["labelled"] == 1 and not counts["revealed"]
    assert list(gold.matching(judged)) == [(second.person_id, second.chat_kind, second.position)]


def test_the_file_waits_on_exactly_what_labelling_asks(judged):
    """What --label still asks and what the file counts as unlabelled agree:
    verdicts show when, and only when, there is nothing left to ask."""
    from conscience.ground import gold
    from tests.test_ground import _twins

    first, second = _twins(judged)
    ground(judged, FakeEmbedder(), FakeJudge(default="no"))
    asked = len(gold.pending(judged))
    label(judged, ["y"] * (asked - 1))                        # all but the last showing
    text, counts = review.render(judged, show_verdicts=False)
    assert len(gold.pending(judged)) == 1 and not counts["revealed"]
    label(judged, ["y"])
    text, counts = review.render(judged, show_verdicts=False)
    assert gold.pending(judged) == [] and counts["revealed"]
