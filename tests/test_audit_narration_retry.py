"""An empty narration should be recoverable with the same model and prompt."""

from conscience.narrate.generate import ATTEMPTS, narrate
from conscience.retrieve.select import build_selections
from tests.fixtures.story import FAKE, story
from tests.test_narrate import FakeLLM


def test_a_second_run_retries_empty_narrations(story):
    build_selections(story, model_id=FAKE)
    relationships = story.execute(
        "SELECT count(*) FROM (SELECT DISTINCT person_id, chat_kind FROM selections)"
    ).fetchone()[0]
    assert relationships
    before = narrate(story, FakeLLM([""] * (ATTEMPTS * relationships)))
    assert before["claims"] == 0

    model = FakeLLM()
    after = narrate(story, model)

    assert model.calls
    assert after["claims"] > 0
