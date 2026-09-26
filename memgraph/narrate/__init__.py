"""M6: a local model narrates a relationship, and cannot state anything uncited.

The model is shown the windows M5 picked, as numbered messages, and must end
every sentence with the numbers of the messages behind it. What it writes is
parsed, not trusted: a sentence without a citation, or citing a number it was
never shown, is rejected and counted — never repaired, because a citation
added after the fact would record a source the model did not use.
"""

import sqlite3

# Children first. Claims quote message ids (M1) and name people (M2), so
# rebuilding either removes them. M4's and M5's rebuilds do not: a claim is
# tied to the prompt it was asked with, which it keeps, so it stays true to
# what the model was shown; `narrate` notices a changed selection and asks
# again, and `verify` says when that is due.
NARRATE_OBJECTS = [
    ("table", "claims"),
    ("table", "claim_rejections"),
    ("table", "narration_attempts"),
    ("table", "narration_messages"),
    ("table", "narrations"),
]


def drop_narrate(conn: sqlite3.Connection) -> None:
    for kind, name in NARRATE_OBJECTS:
        conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
