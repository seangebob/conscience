"""M3.2: find the places people mention, and throw most of them away.

spaCy's English model is trained on news: capitalised, well-punctuated, written
by people who expected to be read by strangers. Text messages here average 26
characters and are often lowercase. So the model's raw output is a starting
list of guesses, not a list of places, and the work in this module is mostly
the filtering.

Every rejection is kept with its reason rather than dropped silently. A filter
you cannot inspect is a filter you cannot tune, and the only honest way to pick
a threshold is to look at what it removed.

Nothing here prints message text. `memgraph places` does, and it is meant to be
run by the owner, because judging whether a place is real means reading it.
"""

import json
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

MODEL = "en_core_web_sm"
# GPE is a country/city/state, LOC a non-political region, FAC a building or
# airport. ORG is excluded on purpose: it catches every brand and app people
# mention, and a venue wrongly tagged ORG costs less than that flood.
PLACE_LABELS = ("GPE", "LOC", "FAC")

MIN_MENTIONS = 3        # below this, one typo becomes a place
MIN_LENGTH = 3          # "NY" survives as a known exception, "hi" must not
EVIDENCE_SAMPLE = 20

# Two-letter places worth keeping despite MIN_LENGTH.
SHORT_ALLOWED = {"ny", "la", "sf", "dc", "uk", "us", "eu"}


@dataclass
class Candidate:
    """One string the model called a place at least once."""

    name: str
    labels: Counter = field(default_factory=Counter)      # place labels only
    other_labels: Counter = field(default_factory=Counter)  # PERSON, ORG, ...
    mentions: int = 0
    capitalized: int = 0
    messages: set[int] = field(default_factory=set)
    people: set[int] = field(default_factory=set)
    first_ts: int | None = None
    last_ts: int | None = None

    @property
    def label(self) -> str:
        return self.labels.most_common(1)[0][0] if self.labels else ""

    def seen(self, ts: int) -> None:
        self.first_ts = ts if self.first_ts is None else min(self.first_ts, ts)
        self.last_ts = ts if self.last_ts is None else max(self.last_ts, ts)


def load_model(name: str = MODEL):
    """The pipeline without the parts NER does not need — about 3x faster."""
    import spacy

    return spacy.load(name, exclude=["tagger", "parser", "attribute_ruler", "lemmatizer"])


def normalize(text: str) -> str:
    """One spelling per place, so 'Toronto' and 'toronto' are one candidate."""
    return " ".join(text.split()).strip(" .,!?;:'\"").casefold()


def rejection(c: Candidate) -> str | None:
    """Why this candidate is not a place — or None if it survives.

    Order matters: the first reason is the one reported, so the cheapest and
    most conclusive checks come first.
    """
    if len(c.name) < MIN_LENGTH and c.name not in SHORT_ALLOWED:
        return "too_short"
    if c.name.isdigit():
        return "numeric"
    # A string the model calls a person more often than a place is a name.
    people = c.other_labels.get("PERSON", 0)
    if people > c.mentions:
        return "mostly_a_person"
    if sum(c.other_labels.values()) > c.mentions:
        return "ambiguous"
    # Capitalisation is the strongest signal the model itself relies on. A
    # string never once written with a capital is almost always a common word.
    if c.capitalized == 0:
        return "never_capitalized"
    if c.mentions < MIN_MENTIONS:
        return "too_rare"
    return None


def extract(rows, nlp=None, batch_size: int = 256) -> dict[str, Candidate]:
    """Run the model over (message_id, text, ts, person_id) rows.

    `person_id` may be None: a group message you sent belongs to no one person.
    """
    nlp = nlp or load_model()
    candidates: dict[str, Candidate] = {}
    others: dict[str, Counter] = defaultdict(Counter)
    rows = list(rows)
    for (message_id, _, ts, person_id), doc in zip(
        rows, nlp.pipe((text for _, text, _, _ in rows), batch_size=batch_size)
    ):
        for ent in doc.ents:
            name = normalize(ent.text)
            if not name:
                continue
            if ent.label_ not in PLACE_LABELS:
                others[name][ent.label_] += 1
                continue
            c = candidates.setdefault(name, Candidate(name))
            c.labels[ent.label_] += 1
            c.mentions += 1
            c.capitalized += ent.text[0].isupper()
            c.messages.add(message_id)
            if person_id is not None:
                c.people.add(person_id)
            c.seen(ts)
    for name, counts in others.items():
        if name in candidates:
            candidates[name].other_labels.update(counts)
    return candidates


SCHEMA = [
    """CREATE TABLE place_candidates (
        name         TEXT PRIMARY KEY,
        label        TEXT NOT NULL,      -- the place label it was given most often
        mentions     INTEGER NOT NULL,
        messages     INTEGER NOT NULL,
        people       INTEGER NOT NULL,   -- how many people mentioned it
        capitalized  INTEGER NOT NULL,   -- mentions written with a capital
        first_ts     INTEGER NOT NULL,
        last_ts      INTEGER NOT NULL,
        kept         INTEGER NOT NULL CHECK (kept IN (0, 1)),
        rejected_for TEXT,               -- NULL when kept
        evidence     TEXT NOT NULL,      -- JSON message ids, sampled
        CHECK ((kept = 1) = (rejected_for IS NULL))
    )""",
    "CREATE INDEX place_candidates_kept ON place_candidates (kept, mentions)",
]


def _rows(conn: sqlite3.Connection):
    """Every message with text, and which person it was with, oldest first."""
    return conn.execute(
        "SELECT m.id, m.text, m.ts_unix, pm.person_id FROM messages m"
        " LEFT JOIN person_messages pm ON pm.message_id = m.id"
        " WHERE m.text IS NOT NULL AND m.text != ''"
        " ORDER BY m.ts_unix, m.id")


def extract_places(conn: sqlite3.Connection, nlp=None, *,
                   manage_transaction: bool = True) -> dict:
    """Rebuild place_candidates from the message text. The slow step in M3."""
    from memgraph.graph.build import sample

    candidates = extract(_rows(conn).fetchall(), nlp=nlp)
    verdicts = {name: rejection(c) for name, c in candidates.items()}
    counts: Counter = Counter(why or "kept" for why in verdicts.values())
    # Distinct messages behind the survivors: summing each candidate's own
    # count would double every message that names two places.
    covered = set().union(*(candidates[n].messages for n, why in verdicts.items()
                            if why is None), set())
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DROP TABLE IF EXISTS place_candidates")
        for stmt in SCHEMA:
            conn.execute(stmt)
        for name, c in candidates.items():
            why = verdicts[name]
            conn.execute(
                "INSERT INTO place_candidates (name, label, mentions, messages, people,"
                " capitalized, first_ts, last_ts, kept, rejected_for, evidence)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (c.name, c.label, c.mentions, len(c.messages), len(c.people), c.capitalized,
                 c.first_ts, c.last_ts, int(why is None), why,
                 json.dumps(sample(sorted(c.messages), EVIDENCE_SAMPLE))))
        if manage_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if manage_transaction:
            conn.execute("ROLLBACK")
        raise
    return _report(conn, counts, len(candidates), len(covered))


def _report(conn: sqlite3.Connection, counts: Counter, total: int, covered: int) -> dict:
    q = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "texts_read": q("SELECT count(*) FROM messages WHERE text IS NOT NULL AND text != ''"),
        "candidates": total,
        "kept": counts["kept"],
        "rejected": {reason: n for reason, n in sorted(counts.items()) if reason != "kept"},
        "kept_mentions": q("SELECT coalesce(sum(mentions), 0) FROM place_candidates WHERE kept = 1"),
        "kept_messages": covered,
    }


def format_report(report: dict) -> str:
    lines = [
        f"messages read              {report['texts_read']:>6,}",
        f"place candidates           {report['candidates']:>6,}   (before filtering)",
        f"kept                       {report['kept']:>6,}"
        f"   ({report['kept_mentions']:,} mentions across"
        f" {report['kept_messages']:,} messages)",
        "dropped:",
    ]
    for reason, n in sorted(report["rejected"].items(), key=lambda kv: -kv[1]):
        lines.append(f"  {reason:<24} {n:>6,}")
    lines.append("\nPrecision is not a count — read them: `uv run python -m memgraph places`")
    return "\n".join(lines)
