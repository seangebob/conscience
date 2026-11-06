"""M7.2: tier 2 — ask the local model whether the cited messages show a sentence.

Tier 1 can tell a sentence that wandered off-topic from one that did not. It
cannot tell "you grew close" from "you drifted apart": both are about the same
thing, and sit close together. So every sentence is also put to the pinned
local model as a yes/no question: here are the messages it cites, here is the
sentence — do the messages show it is true? Which tier's answer counts for a
sentence is decided by its similarity (see checks.py), and calibrated against
the owner's labels in M7.4; asking about every sentence, not only the middle
band, is what lets the thresholds move without asking again.

The answer is parsed like the narration is: `yes` or `no`, nothing else.
Anything else is recorded as `unparsed` and the sentence stays undecided —
never read as a lean one way. The wording is versioned and hashed like the
narration prompt's, so a number in the report always names the question that
produced it.

Answers are cached by what was asked — the sentence, the text of its sources,
the question's version, the model — never by an id, so a re-ingest asks
nothing again. Only the answer is kept, not the model's words, and answers
about sentences that no longer exist are removed.

One weakness is structural and stays visible rather than hidden: the judge is
the same model that wrote the sentence. The owner's labels are the check on
that, and the report gives the judge's agreement with them on its own.
"""

import hashlib
import sqlite3

from memgraph.ground.evidence import Claim

JUDGE_VERSION = "judge-1"
SEED = 7

SYSTEM = """\
You check statements against text messages. Answer with one word: yes or no.

Answer yes only if the messages show that the statement is true.
Answer no if they do not show it, show something different, or show the opposite.
Use only the messages, not what is likely or usual."""

USER = """\
Messages:
{messages}

Statement: {statement}

Do these messages show that the statement is true? Answer yes or no."""

VERSIONS = {
    "judge-1": "aa69b52c74e757b85816c6f2caf41a7ed3f2480d5669196168ab2f885506b400",
}

ANSWERS = ("yes", "no", "unparsed")

# Kept across every rebuild, like M5's embedding cache: keyed by content.
JUDGE_SCHEMA = [
    f"""CREATE TABLE IF NOT EXISTS judgements (
        claim_key     TEXT NOT NULL,      -- the sentence and its sources' own ids
        evidence_hash TEXT NOT NULL,      -- the sources' text as the judge read it
        version       TEXT NOT NULL,
        model         TEXT NOT NULL,
        answer        TEXT NOT NULL CHECK (answer IN ('yes', 'no', 'unparsed')),
        PRIMARY KEY (claim_key, evidence_hash, version, model)
    )""",
]
PERSISTENT = ("judgements",)


def wording_hash(system: str = SYSTEM, user: str = USER) -> str:
    return hashlib.sha256(f"{system}\x00{user}".encode("utf-8")).hexdigest()


def question(claim: Claim) -> str:
    messages = "\n".join(f"[{c.number}] {c.speaker}: {c.text}" for c in claim.cited)
    return USER.format(messages=messages, statement=claim.text)


def evidence_hash(claim: Claim) -> str:
    return hashlib.sha256(question(claim).encode("utf-8")).hexdigest()


def parse_answer(text: str) -> str:
    """`yes` or `no`, allowing only case, a full stop and stray quotes or spaces."""
    word = text.strip().strip("\"'`*").rstrip(".!").strip().lower()
    return word if word in ("yes", "no") else "unparsed"


def judge_all(conn: sqlite3.Connection, found: list[Claim], llm, *, progress=None) -> dict:
    """Every claim's answer from `llm`, asking only what the cache does not hold."""
    conn.isolation_level = None
    for stmt in JUDGE_SCHEMA:
        conn.execute(stmt)
    answers, asked = {}, 0
    for i, claim in enumerate(found):
        cache = (claim.key, evidence_hash(claim), JUDGE_VERSION, llm.model_id)
        row = conn.execute(
            "SELECT answer FROM judgements WHERE claim_key = ? AND evidence_hash = ?"
            " AND version = ? AND model = ?", cache).fetchone()
        if row is None:
            if progress:
                progress(i + 1, len(found))
            answer = parse_answer(llm.generate(SYSTEM, question(claim), seed=SEED).text)
            conn.execute("INSERT INTO judgements (claim_key, evidence_hash, version, model,"
                         " answer) VALUES (?, ?, ?, ?, ?)", (*cache, answer))   # autocommit
            asked += 1
            row = (answer,)
        answers[(claim.person_id, claim.chat_kind, claim.position)] = row[0]
    # Nothing about a sentence outlives it: answers about claims gone are removed.
    live = {(c.key, evidence_hash(c)) for c in found}
    stale = [r for r in conn.execute("SELECT claim_key, evidence_hash FROM judgements")
             if tuple(r) not in live]
    conn.executemany("DELETE FROM judgements WHERE claim_key = ? AND evidence_hash = ?", stale)
    return {"answers": answers, "asked": asked, "reused": len(found) - asked,
            "pruned": len(stale)}
