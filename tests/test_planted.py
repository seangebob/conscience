"""M7 on known answers: the planted sentences, and how they are scored."""

import io
import sqlite3
import sys
from pathlib import Path

import pytest

from memgraph.demo import history, planted
from memgraph.ground.checks import verdict
from memgraph.narrate.llm import Reply
from tests.fixtures.fake_embedder import FakeEmbedder

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import planted as planted_script  # noqa: E402


class Truthful:
    """A judge that knows the answer: no to every planted falsehood, unless told otherwise."""
    model_id = "truthful@test"

    def __init__(self, wrong=()):
        self.false = {p.claim.text for p in planted.planted() if not p.shown}
        self.wrong, self.asked, self.systems = set(wrong), [], []

    def generate(self, system, user, *, seed, **_):
        self.asked.append(user)
        self.systems.append(system)
        said = max((p.claim.text for p in planted.planted() if p.claim.text in user), key=len)
        answer = "no" if said in self.false else "yes"
        if said in self.wrong:
            answer = "yes" if answer == "no" else "no"
        return Reply(answer, "stop", 10, 1, 0.0)


def test_every_case_is_on_one_scene_with_a_truth_and_named_falsehoods():
    for date, chat, true, false in planted.CASES:
        assert planted._scene(date, chat)
        assert true and false
        assert all(kind in planted.KINDS for kind, _ in false)
    found = planted.planted()
    assert {p.kind for p in found if not p.shown} == set(planted.KINDS)
    assert sum(p.shown for p in found) == len(planted.CASES)
    assert len({p.claim.key for p in found}) == len(found)


def test_a_planted_sentence_cites_its_whole_scene_as_the_prompt_shows_it():
    p = planted.planted()[0]
    date, chat, _, _ = planted.CASES[0]
    lines = planted._scene(date, chat)
    assert [(c.number, c.text) for c in p.claim.cited] == list(enumerate((t for _, t in lines), 1))
    assert [c.speaker for c in p.claim.cited] == [
        "you" if who == "me" else planted.NAMES[chat] for who, _ in lines]
    assert p.claim.shown().splitlines()[0] == p.claim.cited[0].day != ""


def test_a_missing_or_doubled_scene_is_an_error_not_a_guess(monkeypatch):
    with pytest.raises(KeyError):
        planted._scene("1999-01-01", "maya")
    monkeypatch.setattr(planted, "SCENES", history.SCENES + history.SCENES[:1])
    date, chat, _ = history.SCENES[0]
    with pytest.raises(KeyError):
        planted._scene(date, chat)


def test_the_cases_still_match_the_history_they_were_written_on():
    scenes = {(d, c) for d, c, _ in history.SCENES}
    assert {(d, c) for d, c, _, _ in planted.CASES} <= scenes


def rows(*spec):
    return [{"kind": k, "shown": k == "true", "similarity": s, "judge": j} for k, s, j in spec]


def test_score_counts_catches_by_kind_and_false_alarms():
    scored = planted.score(rows(("true", 0.9, "yes"), ("true", 0.5, "no"),
                                ("added", 0.9, "no"), ("opposite", 0.5, "no"),
                                ("opposite", 0.2, "yes"), ("wrong time", 0.5, "yes")),
                           low=0.3, high=0.6)
    judge = scored["judge alone"]
    assert judge["caught"] == (2, 4) and judge["false_alarms"] == (1, 2)
    assert judge["by_kind"]["opposite"] == (1, 2) and judge["by_kind"]["added"] == (1, 1)
    assert judge["balanced"] == pytest.approx((2 / 4 + 1 / 2) / 2)
    both = scored["both tiers"]
    # high similarity decides alone; the judge only between; low similarity rejects
    assert both["caught"] == (2, 4) and both["false_alarms"] == (1, 2)
    assert [verdict(s, j, 0.3, 0.6)[0] for s, j in [(0.9, "no"), (0.2, "yes")]] == [
        "supported", "unsupported"]
    sim = scored["similarity alone"]
    assert sim["caught"] == (1, 4) and sim["false_alarms"] == (0, 2)
    assert sim["balanced"] == pytest.approx((1 / 4 + 1) / 2)


def test_without_a_judge_only_similarity_and_both_tiers_are_scored():
    scored = planted.score(rows(("true", 0.9, None), ("added", 0.5, None)), low=0.3, high=0.6)
    assert set(scored) == {"similarity alone", "both tiers"}
    assert scored["both tiers"]["undecided"] == 1


def test_check_asks_the_judge_once_and_caches(tmp_path):
    found = planted.planted()
    judge = Truthful()
    cache = sqlite3.connect(tmp_path / "c.db")
    first = planted.check(found, FakeEmbedder(), judge, cache=cache)
    assert len(judge.asked) == len(found)
    assert [r["judge"] for r in first] == ["yes" if p.shown else "no" for p in found]
    again = planted.check(found, FakeEmbedder(), judge, cache=cache)
    assert len(judge.asked) == len(found) and again == first
    assert planted.score(first)["judge alone"]["caught"] == (len(found) - len(planted.CASES),) * 2


def test_the_script_prints_scores_and_lists_cases(tmp_path):
    out = io.StringIO()
    wrong = [planted.CASES[0][3][0][1]]                      # one falsehood it believes
    assert planted_script.main(["--cache", str(tmp_path / "c.db")], out=out,
                               embedder=FakeEmbedder(), model=Truthful(wrong)) == 0
    text = out.getvalue()
    n = sum(not p.shown for p in planted.planted())
    assert f"judge alone       caught {n - 1} of {n} false sentences" in text
    assert "added 6/7" in text.split("judge alone")[1]
    out = io.StringIO()
    assert planted_script.main(["--list"], out=out) == 0
    assert out.getvalue().count("FALSE") == n and planted.CASES[0][2] in out.getvalue()
    out = io.StringIO()
    assert planted_script.main(["--no-judge"], out=out, embedder=FakeEmbedder()) == 0
    assert "judge alone" not in out.getvalue() and "similarity alone" in out.getvalue()


def test_the_judge_is_asked_with_its_own_question():
    judge = Truthful()
    planted.check(planted.planted()[:1], FakeEmbedder(), judge)
    assert planted.planted()[0].claim.text in judge.asked[0]


def test_each_named_variant_is_asked_its_own_question(tmp_path):
    from memgraph.ground import trial
    judge = Truthful()
    assert planted_script.main(["--variants", "fair", "--cache", str(tmp_path / "c.db")],
                               out=io.StringIO(), embedder=FakeEmbedder(), model=judge) == 0
    assert set(judge.systems) == {trial.FAIR_SYSTEM}
