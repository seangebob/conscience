"""Grounding handoff regressions for changed evidence and missing judges."""

from conscience.ground import checks, gold
from conscience.ground.evidence import claims
from conscience.narrate.generate import narrate
from conscience.retrieve.select import build_selections
from scripts import review_run
from tests.fixtures.fake_embedder import FakeEmbedder
from tests.fixtures.story import FAKE, story
from tests.test_narrate import FakeLLM


def prepare(conn):
    build_selections(conn, model_id=FAKE)
    narrate(conn, FakeLLM())


def test_a_label_requires_review_after_the_cited_text_changes(story):
    prepare(story)
    claim = claims(story)[0]
    gold.ensure(story)
    story.execute("INSERT INTO gold_labels VALUES (?, 'supported', 'fixture')", (claim.key,))
    assert gold.counts(story)["labelled"] == 1

    story.execute(
        """UPDATE messages SET text = 'Different evidence in the same source row.'
        WHERE id = (SELECT message_id FROM narration_messages
                    WHERE person_id = ? AND chat_kind = ? AND number = ?)""",
        (claim.person_id, claim.chat_kind, claim.cited[0].number),
    )

    assert gold.counts(story)["labelled"] == 0


def test_the_review_export_counts_no_questions_without_a_judge(story):
    prepare(story)
    checks.ground(story, FakeEmbedder())

    _, counts = review_run.render(story, show_verdicts=False)

    assert counts["sentences"] > 0
    assert counts["questions"] == 0
