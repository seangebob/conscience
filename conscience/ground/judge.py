"""M7.2: tier 2 — ask the local model whether the cited messages show a sentence.

Tier 1 can tell a sentence that wandered off-topic from one that did not. It
cannot tell "you grew close" from "you drifted apart": both are about the same
thing, and sit close together. So every sentence is also put to the pinned
local model as a yes/no question: here are the messages it cites, here is the
sentence — do the messages show it is true? Which tier's answer counts for a
sentence is decided by its similarity (see checks.py), and calibrated against
the owner's labels in M7.4; asking about every sentence, not only the middle
band, is what lets the cut move without asking again.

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
from dataclasses import dataclass

from conscience.ground.evidence import Claim

# judge-2: the cited messages under the date headings the narrator saw. judge-1
# showed them undated, and rejected 53% of the sentences the owner accepted
# that mention a time, against 38% of those that do not.
JUDGE_VERSION = "judge-2"
RENDERING = "dated"      # part of what a version means, so part of its hash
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
    "judge-2": "b67d9402c670a1b3f381936df5a0687c2d886e209f093dc624b00b44964390b4",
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


def wording_hash(system: str = SYSTEM, user: str = USER, rendering: str | None = RENDERING) -> str:
    """The question's wording — and, from judge-2, how its messages are laid out,
    which changes what is asked as surely as a reworded sentence does."""
    text = f"{system}\x00{user}" + (f"\x00{rendering}" if rendering else "")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Question:
    """One way of asking the judge: wording, layout, and how it may answer.
    `ground` asks CURRENT; scripts/judge_trial.py compares others against the
    owner's labels before any replaces it."""
    version: str
    system: str
    user: str
    think: bool = False
    num_predict: int | None = None

    def ask(self, claim: Claim) -> str:
        return self.user.format(messages=claim.shown(), statement=claim.text)

    def generate_options(self) -> dict:
        return {"think": True, "num_predict": self.num_predict} if self.think else {}


CURRENT = Question(JUDGE_VERSION, SYSTEM, USER)


def question(claim: Claim, q: Question | None = None) -> str:
    return (q or CURRENT).ask(claim)


def evidence_hash(claim: Claim) -> str:
    """The cited messages as laid out — not the question's wording, which its
    version names — so every way of asking about one sentence shares a key."""
    return hashlib.sha256(claim.shown().encode("utf-8")).hexdigest()


def parse_answer(text: str) -> str:
    """`yes` or `no`, allowing only case, a full stop and stray quotes or spaces."""
    word = text.strip().strip("\"'`*").rstrip(".!").strip().lower()
    return word if word in ("yes", "no") else "unparsed"


def judge_all(conn: sqlite3.Connection, found: list[Claim], llm, *, progress=None,
              q: Question | None = None, prune: bool = True) -> dict:
    """Every claim's answer from `llm` to `q`, asking only what the cache does not
    hold. `prune` removes answers about sentences gone: only safe when `found`
    is every current sentence, so a trial over the labelled ones never prunes."""
    q = q or CURRENT                 # looked up now, not when this was defined
    conn.isolation_level = None
    for stmt in JUDGE_SCHEMA:
        conn.execute(stmt)
    answers, asked = {}, 0
    for i, claim in enumerate(found):
        cache = (claim.key, evidence_hash(claim), q.version, llm.model_id)
        row = conn.execute(
            "SELECT answer FROM judgements WHERE claim_key = ? AND evidence_hash = ?"
            " AND version = ? AND model = ?", cache).fetchone()
        if row is None:
            if progress:
                progress(i + 1, len(found))
            answer = parse_answer(llm.generate(q.system, q.ask(claim), seed=SEED,
                                               **q.generate_options()).text)
            conn.execute("INSERT INTO judgements (claim_key, evidence_hash, version, model,"
                         " answer) VALUES (?, ?, ?, ?, ?)", (*cache, answer))   # autocommit
            asked += 1
            row = (answer,)
        answers[(claim.person_id, claim.chat_kind, claim.position)] = row[0]
    return {"answers": answers, "asked": asked, "reused": len(found) - asked,
            "pruned": prune_gone(conn, found) if prune else 0}


def prune_gone(conn: sqlite3.Connection, found: list[Claim]) -> int:
    """Nothing about a sentence outlives it: answers about claims gone are
    removed. `found` must be every current sentence. ground calls this only
    once it knows the sentences did not change while it asked, inside the
    transaction that keeps its verdicts: a run that gives way to a newer one
    must not prune the newer one's answers."""
    live = {(c.key, evidence_hash(c)) for c in found}
    stale = [tuple(r) for r in conn.execute("SELECT claim_key, evidence_hash FROM judgements")
             if tuple(r) not in live]
    conn.executemany("DELETE FROM judgements WHERE claim_key = ? AND evidence_hash = ?", stale)
    return len(stale)
