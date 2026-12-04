"""M6: check the narrations. Counts only.

Two of the invariants below are also enforced by the database itself — a
claim cannot be stored without a citation, or citing a message its prompt did
not show. They are checked here as well because this is where a failure is
reported, and because a check that could never fail is worth confirming,
cheaply, still cannot.

Whether a sentence is *true* of the messages it cites is not checked here.
That is M7's question, and the reason it exists.
"""

import sqlite3

from conscience.graph.verify import report  # noqa: F401  (one printer for M3–M6)
from conscience.narrate import prompt as prompts
from conscience.narrate.llm import OPTIONS
from conscience.narrate.parse import one_sentence
from conscience.resolve.verify import Finding, _q


def _has(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


def check_every_claim_is_cited(conn) -> Finding:
    bare = _q(conn, """SELECT count(*) FROM claims WHERE NOT json_valid(cited_message_ids)
        OR json_type(cited_message_ids) != 'array' OR json_array_length(cited_message_ids) = 0""")
    total = _q(conn, "SELECT count(*) FROM claims")
    paragraphs = sum(not one_sentence(text) for (text,) in conn.execute("SELECT text FROM claims"))
    return Finding("every sentence kept carries a citation", not bare and not paragraphs,
                   f"all {total:,}" if not (bare or paragraphs) else
                   f"{bare:,} without one, {paragraphs:,} containing multiple or ambiguous sentences",
                   "An uncited sentence must never be stored: re-run `conscience narrate`")


def check_citations_were_shown(conn) -> Finding:
    unshown = _q(conn, """SELECT count(*) FROM claims c, json_each(c.cited_message_ids) j
        WHERE j.type != 'integer' OR NOT EXISTS (
                          SELECT 1 FROM narration_messages nm WHERE nm.person_id = c.person_id
                          AND nm.chat_kind = c.chat_kind AND nm.message_id = j.value)""")
    return Finding("every citation is a message the model was shown", not unshown,
                   "all of them" if not unshown else f"{unshown:,} citations to unshown messages",
                   "Re-run `conscience narrate`")


def check_prompts_show_only_the_relationship(conn) -> Finding:
    """A narration about one person may only have been shown their conversation:
    their direct messages, or group windows they wrote in."""
    foreign = _q(conn, """SELECT count(*) FROM narration_messages nm WHERE NOT (
        (nm.chat_kind = 'direct' AND EXISTS (
            SELECT 1 FROM person_messages pm WHERE pm.message_id = nm.message_id
              AND pm.person_id = nm.person_id AND pm.chat_kind = 'direct'))
        OR (nm.chat_kind = 'group' AND EXISTS (
            SELECT 1 FROM window_messages wm JOIN window_messages theirs
              ON theirs.window_id = wm.window_id
            JOIN person_messages pm ON pm.message_id = theirs.message_id
              AND pm.person_id = nm.person_id AND pm.chat_kind = 'group'
            WHERE wm.message_id = nm.message_id)))""")
    return Finding("each narration was shown only its own relationship", not foreign,
                   "all of them" if not foreign else f"{foreign:,} messages from elsewhere",
                   "A message from another conversation would put words in someone's mouth")


def check_every_claim_names_its_prompt_and_model(conn) -> Finding:
    known = ", ".join(f"'{v}'" for v in prompts.VERSIONS)
    unknown = _q(conn, f"SELECT count(*) FROM claims WHERE prompt_version NOT IN ({known})")
    mismatched = _q(conn, """SELECT count(*) FROM claims c JOIN narrations n
        USING (person_id, chat_kind)
        WHERE c.model != n.model OR c.prompt_version != n.prompt_version""")
    ok = not unknown and not mismatched
    return Finding("every sentence names the prompt version and model behind it", ok,
                   "all of them" if ok else f"{unknown:,} unknown versions, {mismatched:,} mismatched",
                   "M7's numbers must be attributable to one prompt and one model")


def check_the_record_adds_up(conn) -> Finding:
    """What each narration says it kept and tried is what is stored."""
    off = _q(conn, """SELECT count(*) FROM narrations n WHERE
        n.accepted != (SELECT count(*) FROM claims c
                       WHERE c.person_id = n.person_id AND c.chat_kind = n.chat_kind)
        OR n.attempts != (SELECT count(*) FROM narration_attempts a
                          WHERE a.person_id = n.person_id AND a.chat_kind = n.chat_kind)
        OR n.shown != (SELECT count(*) FROM narration_messages m
                       WHERE m.person_id = n.person_id AND m.chat_kind = n.chat_kind)
        OR n.accepted != (SELECT a.accepted FROM narration_attempts a WHERE a.person_id =
                          n.person_id AND a.chat_kind = n.chat_kind AND a.attempt = n.chosen)""")
    return Finding("each narration's counts match what is stored", not off,
                   "all of them" if not off else f"{off:,} that do not",
                   "Re-run `conscience narrate`")


def review_out_of_date(conn) -> Finding:
    """Narrations whose prompt would differ now — M5 picked again since."""
    stale = 0
    for person_id, kind, digest in conn.execute(
            "SELECT person_id, chat_kind, prompt_digest FROM narrations"):
        now = prompts.build(conn, person_id, kind) if _has(conn, "selections") else None
        stale += now is None or now.digest != digest
    unasked = _q(conn, """SELECT count(*) FROM (SELECT DISTINCT person_id, chat_kind
        FROM selections) s WHERE NOT EXISTS (SELECT 1 FROM narrations n
        WHERE n.person_id = s.person_id AND n.chat_kind = s.chat_kind)""") \
        if _has(conn, "selections") else 0
    ok = not stale and not unasked
    return Finding("narrations up to date with M5's picks", ok,
                   "all of them" if ok else f"{stale:,} out of date, {unasked:,} not yet narrated",
                   "Run `uv run python -m conscience narrate`: it asks only where something changed",
                   advisory=True)


def review_prompts_that_may_not_have_fit(conn) -> Finding:
    close = _q(conn, f"""SELECT count(*) FROM narration_attempts
        WHERE prompt_tokens >= {OPTIONS['num_ctx'] - OPTIONS['num_predict']}""")
    return Finding("every prompt fitted the model's context", not close,
                   "all of them" if not close else f"{close:,} came close enough to be cut",
                   f"Ollama cuts an over-long prompt silently: raise num_ctx in narrate/llm.py",
                   advisory=True)


def review_nothing_kept(conn) -> Finding:
    empty = _q(conn, "SELECT count(*) FROM narrations WHERE accepted = 0")
    return Finding("every narration kept at least one sentence", not empty,
                   "all of them" if not empty else f"{empty:,} with every sentence rejected",
                   "Not an error — the model could not cite what it wrote; M7 counts these",
                   advisory=True)


INVARIANTS = [check_every_claim_is_cited, check_citations_were_shown,
              check_prompts_show_only_the_relationship,
              check_every_claim_names_its_prompt_and_model, check_the_record_adds_up]
REVIEWS = [review_out_of_date, review_prompts_that_may_not_have_fit, review_nothing_kept]


def run_checks(conn: sqlite3.Connection) -> list[Finding]:
    if not _has(conn, "narrations"):
        return [Finding("narrations written", False, "not yet",
                        "Run `uv run python -m conscience narrate` (needs the local model)",
                        advisory=True)]
    return [check(conn) for check in INVARIANTS + REVIEWS]
