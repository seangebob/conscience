"""M6.2: ask, parse, retry, and keep only what is cited.

Each relationship is asked up to three times, each attempt with its own fixed
seed. An attempt is clean when it has sentences and every line it wrote is a
cited sentence (a stray heading aside); the first clean one ends the asking.
If none is, the attempt with the most accepted sentences is kept. Either way
only its accepted sentences become claims. Nothing is repaired, and every
attempt's rejected lines are recorded with their reasons — the rate at which
the model writes what it cannot cite is a finding for M7, and keeping only
the winning attempt's rejections would hide it.

"Every stored sentence cites a message it was shown" does not rest on the
parser alone. The database refuses a claim with no citation (a CHECK) and a
claim citing a message its prompt did not show (a trigger), so no future code
path can store one either.

Narrations are kept across runs, keyed by exactly what was asked: the prompt
version, its text, and the model. A re-run only asks where one of those
changed, and each relationship is committed as it finishes, so an interrupted
run keeps what it finished — the same bargain as M5's embedding cache.
"""

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from conscience.db import sql_values
from conscience.narrate import prompt as prompts
from conscience.narrate.parse import PREAMBLE, REASONS, Rejected, Sentence, one_sentence, parse

ATTEMPTS = 3
SEED = 1729          # attempt n asks with SEED + n: reproducible, and each retry differs

SCHEMA = [
    f"""CREATE TABLE IF NOT EXISTS narrations (
        person_id       INTEGER NOT NULL REFERENCES persons(id),
        chat_kind       TEXT NOT NULL,
        prompt_version  TEXT NOT NULL CHECK (prompt_version IN {sql_values(prompts.VERSIONS)}),
        model           TEXT NOT NULL,
        prompt_digest   TEXT NOT NULL,       -- exactly what was asked: the cache key
        shown           INTEGER NOT NULL,    -- messages in the prompt
        attempts        INTEGER NOT NULL CHECK (attempts > 0),
        chosen          INTEGER NOT NULL,    -- the attempt whose sentences were kept
        accepted        INTEGER NOT NULL,    -- claims kept, all from `chosen`
        created_at      TEXT NOT NULL,
        PRIMARY KEY (person_id, chat_kind),
        CHECK (chosen < attempts)
    )""",
    # What the prompt numbered: number n showed message_id, as `speaker: text`
    # under the date heading `day`. Claims may cite these and nothing else, and
    # M7 checks them against this, not against the messages as they read now.
    # (speaker, text and day are NULL only in rows narrated before they were
    # kept; narrate fills them in when it next finds that prompt unchanged.)
    """CREATE TABLE IF NOT EXISTS narration_messages (
        person_id  INTEGER NOT NULL,
        chat_kind  TEXT NOT NULL,
        number     INTEGER NOT NULL CHECK (number > 0),
        message_id INTEGER NOT NULL REFERENCES messages(id),
        speaker    TEXT,
        text       TEXT,
        day        TEXT,
        PRIMARY KEY (person_id, chat_kind, number),
        UNIQUE (person_id, chat_kind, message_id),
        FOREIGN KEY (person_id, chat_kind) REFERENCES narrations (person_id, chat_kind)
    )""",
    """CREATE TABLE IF NOT EXISTS narration_attempts (
        person_id     INTEGER NOT NULL,
        chat_kind     TEXT NOT NULL,
        attempt       INTEGER NOT NULL,
        seed          INTEGER NOT NULL,
        done_reason   TEXT NOT NULL,
        prompt_tokens INTEGER NOT NULL,
        output_tokens INTEGER NOT NULL,
        seconds       REAL NOT NULL,
        accepted      INTEGER NOT NULL,
        rejected      INTEGER NOT NULL,
        PRIMARY KEY (person_id, chat_kind, attempt),
        FOREIGN KEY (person_id, chat_kind) REFERENCES narrations (person_id, chat_kind)
    )""",
    """CREATE TABLE IF NOT EXISTS claims (
        id                INTEGER PRIMARY KEY,
        person_id         INTEGER NOT NULL,
        chat_kind         TEXT NOT NULL,
        position          INTEGER NOT NULL,      -- order in the narration, from 0
        text              TEXT NOT NULL,
        cited_message_ids TEXT NOT NULL,         -- JSON array of message ids
        model             TEXT NOT NULL,
        prompt_version    TEXT NOT NULL,
        UNIQUE (person_id, chat_kind, position),
        FOREIGN KEY (person_id, chat_kind) REFERENCES narrations (person_id, chat_kind),
        CHECK (json_valid(cited_message_ids) AND json_type(cited_message_ids) = 'array'
               AND json_array_length(cited_message_ids) > 0)
    )""",
    # The database's own refusal, whatever code tries: a claim may cite only
    # messages its prompt showed.
    "DROP TRIGGER IF EXISTS claims_cite_only_what_was_shown",
    """CREATE TRIGGER claims_cite_only_what_was_shown
        BEFORE INSERT ON claims
        WHEN EXISTS (SELECT 1 FROM json_each(NEW.cited_message_ids) j
                     WHERE j.type != 'integer' OR NOT EXISTS (
                         SELECT 1 FROM narration_messages
                         WHERE person_id = NEW.person_id AND chat_kind = NEW.chat_kind
                           AND message_id = j.value))
        BEGIN SELECT RAISE(ABORT, 'claim cites a message its prompt did not show'); END""",
    "DROP TRIGGER IF EXISTS claims_stay_cited_to_what_was_shown",
    """CREATE TRIGGER claims_stay_cited_to_what_was_shown
        BEFORE UPDATE ON claims
        WHEN EXISTS (SELECT 1 FROM json_each(NEW.cited_message_ids) j
                     WHERE j.type != 'integer' OR NOT EXISTS (
                         SELECT 1 FROM narration_messages
                         WHERE person_id = NEW.person_id AND chat_kind = NEW.chat_kind
                           AND message_id = j.value))
        BEGIN SELECT RAISE(ABORT, 'claim cites a message its prompt did not show'); END""",
    f"""CREATE TABLE IF NOT EXISTS claim_rejections (
        person_id   INTEGER NOT NULL,
        chat_kind   TEXT NOT NULL,
        attempt     INTEGER NOT NULL,
        line_number INTEGER NOT NULL,
        text        TEXT NOT NULL,
        reason      TEXT NOT NULL CHECK (reason IN {sql_values(REASONS)}),
        PRIMARY KEY (person_id, chat_kind, attempt, line_number),
        FOREIGN KEY (person_id, chat_kind) REFERENCES narrations (person_id, chat_kind)
    )""",
]

# Children first, for replacing one relationship's narration.
_CHILDREN = ("claims", "claim_rejections", "narration_attempts", "narration_messages")
SHOWN_COLUMNS = ("speaker", "text", "day")


def _keep_what_was_shown(conn: sqlite3.Connection) -> None:
    """A narration_messages table from before the shown lines were kept gets
    their columns, empty until narrate next finds that prompt unchanged."""
    have = {row[1] for row in conn.execute("PRAGMA table_info(narration_messages)")}
    for column in SHOWN_COLUMNS:
        if column not in have:
            conn.execute(f"ALTER TABLE narration_messages ADD COLUMN {column} TEXT")


@dataclass
class Attempt:
    number: int
    seed: int
    reply: object
    accepted: list[Sentence]
    rejected: list[Rejected]

    @property
    def clean(self) -> bool:
        return bool(self.accepted) and all(r.reason == PREAMBLE for r in self.rejected)

    @property
    def failures(self) -> int:
        return sum(r.reason != PREAMBLE for r in self.rejected)


@dataclass
class Narration:
    prompt: prompts.Prompt
    attempts: list[Attempt] = field(default_factory=list)

    @property
    def chosen(self) -> Attempt:
        return max(self.attempts, key=lambda a: (len(a.accepted), -a.failures, -a.number))


def ask(llm, prompt: prompts.Prompt) -> Narration:
    """Ask until an attempt is clean, at most ATTEMPTS times. Touches no database."""
    narration = Narration(prompt)
    for n in range(ATTEMPTS):
        reply = llm.generate(prompt.system, prompt.user, seed=SEED + n)
        accepted, rejected = parse(reply.text, prompt.shown)
        narration.attempts.append(Attempt(n, SEED + n, reply, accepted, rejected))
        if narration.attempts[-1].clean:
            break
    return narration


def _store(conn: sqlite3.Connection, narration: Narration, model: str) -> None:
    p = narration.prompt
    key = (p.person_id, p.chat_kind)
    for table in _CHILDREN + ("narrations",):
        conn.execute(f"DELETE FROM {table} WHERE person_id = ? AND chat_kind = ?", key)
    chosen = narration.chosen
    conn.execute(
        "INSERT INTO narrations (person_id, chat_kind, prompt_version, model, prompt_digest,"
        " shown, attempts, chosen, accepted, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (*key, p.version, model, p.digest, p.shown, len(narration.attempts), chosen.number,
         len(chosen.accepted), datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
    conn.executemany(
        "INSERT INTO narration_messages (person_id, chat_kind, number, message_id, speaker,"
        " text, day) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(*key, n, m, *line) for n, (m, line) in enumerate(zip(p.message_ids, p.lines, strict=True), 1)])
    for a in narration.attempts:
        conn.execute(
            "INSERT INTO narration_attempts (person_id, chat_kind, attempt, seed, done_reason,"
            " prompt_tokens, output_tokens, seconds, accepted, rejected)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (*key, a.number, a.seed, a.reply.done_reason, a.reply.prompt_tokens,
             a.reply.output_tokens, round(a.reply.seconds, 3), len(a.accepted), len(a.rejected)))
        conn.executemany(
            "INSERT INTO claim_rejections (person_id, chat_kind, attempt, line_number, text,"
            " reason) VALUES (?, ?, ?, ?, ?, ?)",
            [(*key, a.number, i, r.line, r.reason) for i, r in enumerate(a.rejected)])
    conn.executemany(
        "INSERT INTO claims (person_id, chat_kind, position, text, cited_message_ids, model,"
        " prompt_version) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(*key, i, s.text, json.dumps([p.message_ids[n - 1] for n in s.numbers]), model,
          p.version) for i, s in enumerate(chosen.accepted)])


def narrate(conn: sqlite3.Connection, llm, *, progress=None) -> dict:
    """Narrate every relationship M5 selected for, asking only where something changed."""
    conn.isolation_level = None
    counts: Counter = Counter()

    # A relationship M5 no longer selects has nothing current to be narrated from.
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Replace older trigger definitions atomically, even on an existing DB.
        for stmt in SCHEMA:
            conn.execute(stmt)
        _keep_what_was_shown(conn)
        selected = conn.execute(
            "SELECT DISTINCT person_id, chat_kind FROM selections ORDER BY 1, 2").fetchall()
        gone = conn.execute(
            "SELECT person_id, chat_kind FROM narrations WHERE (person_id, chat_kind) NOT IN"
            " (SELECT DISTINCT person_id, chat_kind FROM selections)").fetchall()
        for key in gone:
            for table in _CHILDREN + ("narrations",):
                conn.execute(f"DELETE FROM {table} WHERE person_id = ? AND chat_kind = ?",
                             tuple(key))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    counts["removed"] = len(gone)

    for i, (person_id, kind) in enumerate(selected):
        p = prompts.build(conn, person_id, kind)
        stored = conn.execute(
            "SELECT prompt_digest, model FROM narrations WHERE person_id = ? AND chat_kind = ?",
            (person_id, kind)).fetchone()
        current_statements = _cached_claims_valid(conn, p)
        if stored and tuple(stored) == (p.digest, llm.model_id) and current_statements:
            # The same prompt, word for word: what it shows now is what it showed
            # then, so a row narrated before the lines were kept can have them.
            conn.executemany(
                "UPDATE narration_messages SET speaker = ?, text = ?, day = ? WHERE"
                " person_id = ? AND chat_kind = ? AND number = ? AND message_id = ?"
                " AND text IS NULL",
                [(*line, person_id, kind, n, m)
                 for n, (m, line) in enumerate(zip(p.message_ids, p.lines, strict=True), 1)])
            counts["reused"] += 1
            continue
        if progress:
            progress(i + 1, len(selected))
        narration = ask(llm, p)
        conn.execute("BEGIN IMMEDIATE")
        try:
            # Asking takes minutes. Should the messages have changed meanwhile,
            # this answers a prompt that is no longer the one they give: it is
            # not kept, and whatever is saved (newer, or the last) stands.
            # Should another run have saved a narration of this same prompt and
            # model, one that kept sentences stands: this one, perhaps empty,
            # must not overwrite it.
            now = prompts.build(conn, person_id, kind)
            outdated = now is None or now.digest != p.digest
            theirs = not outdated and _usable_narration(conn, p, llm.model_id)
            if not (outdated or theirs):
                _store(conn, narration, llm.model_id)
            conn.execute("COMMIT")
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        if outdated:
            counts["outdated"] += 1
            continue
        if theirs:
            counts["reused"] += 1
            continue
        counts["narrated"] += 1
        counts["attempts"] += len(narration.attempts)
        counts["retried"] += len(narration.attempts) > 1
        counts["seconds"] += sum(a.reply.seconds for a in narration.attempts)
    return report(conn, counts, len(selected))


def _usable_narration(conn: sqlite3.Connection, prompt: prompts.Prompt, model: str) -> bool:
    """A stored narration of exactly this prompt, by this model, worth reusing."""
    stored = conn.execute(
        "SELECT prompt_digest, model FROM narrations WHERE person_id = ? AND chat_kind = ?",
        (prompt.person_id, prompt.chat_kind)).fetchone()
    return bool(stored and tuple(stored) == (prompt.digest, model)
                and _cached_claims_valid(conn, prompt))


def _cached_claims_valid(conn: sqlite3.Connection, prompt: prompts.Prompt) -> bool:
    """Whether the stored narration is worth reusing: it kept at least one
    sentence, and each cites only what this prompt shows. A narration that kept
    none (every attempt refused, or a bad reply from the server) is asked again
    on the next run rather than reused forever; each run still makes at most
    ATTEMPTS attempts, and their refusals are recorded as always."""
    allowed = set(prompt.message_ids)
    kept = 0
    for text, raw in conn.execute(
            "SELECT text, cited_message_ids FROM claims WHERE person_id = ? AND chat_kind = ?",
            (prompt.person_id, prompt.chat_kind)):
        citations = json.loads(raw)
        if (not one_sentence(text) or not isinstance(citations, list) or not citations
                or any(type(mid) is not int or mid not in allowed for mid in citations)):
            return False
        kept += 1
    return kept > 0


def report(conn: sqlite3.Connection, counts: Counter, selected: int) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "selected": selected,
        "narrated": counts["narrated"],
        "reused": counts["reused"],
        "outdated": counts["outdated"],
        "removed": counts["removed"],
        "attempts": counts["attempts"],
        "retried": counts["retried"],
        "seconds": counts["seconds"],
        "claims": q("SELECT count(*) FROM claims"),
        "empty": q("SELECT count(*) FROM narrations WHERE accepted = 0"),
        "lines": q("SELECT coalesce(sum(accepted + rejected), 0) FROM narration_attempts"),
        "rejected": dict(conn.execute(
            "SELECT reason, count(*) FROM claim_rejections GROUP BY reason ORDER BY 2 DESC")),
    }


def format_report(r: dict) -> str:
    lines = [
        f"relationships narrated     {r['narrated']:>6,}   of {r['selected']:,} selected"
        + (f" ({r['reused']:,} unchanged since last time, not asked again)" if r["reused"] else ""),
    ]
    if r.get("outdated"):
        lines.append(f"  not kept                 {r['outdated']:>6,}   (their messages changed while"
                     " the model was asked: run `conscience narrate` again)")
    if r["narrated"]:
        lines.append(f"  attempts                 {r['attempts']:>6,}   ({r['retried']:,} needed a retry;"
                     f" {r['seconds']:.0f}s asking)")
    lines += [
        f"sentences kept             {r['claims']:>6,}   every one citing messages its prompt showed",
        f"lines the model wrote      {r['lines']:>6,}   across every attempt",
    ]
    names = {"uncited": "no citation", "unknown_citation": "cited a number not shown",
             "malformed": "not one cited statement", "preamble": "a heading, not a claim"}
    for reason, n in r["rejected"].items():
        lines.append(f"  rejected: {names.get(reason, reason):<24} {n:>4,}")
    if r["empty"]:
        lines.append(f"narrations with nothing kept {r['empty']:>4,}   (every sentence failed its citation)")
    if r["removed"]:
        lines.append(f"narrations removed         {r['removed']:>6,}   (no longer selected by M5)")
    return "\n".join(lines)
