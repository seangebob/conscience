"""M3.2: find the places people mention, and throw most of them away.

spaCy's English model is trained on news: capitalised, well-punctuated, written
by people who expected to be read by strangers. Text messages here average 26
characters and are often lowercase. So the model's raw output is a starting
list of guesses, not a list of places, and the work in this module is mostly
the filtering.

Every rejection is kept with its reason rather than dropped silently. A filter
you cannot inspect is a filter you cannot tune, and the only honest way to pick
a threshold is to look at what it removed.

Nothing here prints message text. `conscience places` does, and it is meant to be
run by the owner, because judging whether a place is real means reading it.
"""

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from conscience.retrieve import drop_selections

MODEL = "en_core_web_sm"
# GPE is a country/city/state, LOC a non-political region, FAC a building or
# airport. ORG is excluded on purpose: it catches every brand and app people
# mention, and a venue wrongly tagged ORG costs less than that flood.
PLACE_LABELS = ("GPE", "LOC", "FAC")

MIN_MENTIONS = 3        # below this, one typo becomes a place
MIN_LENGTH = 3          # "NY" survives as a known exception, "hi" must not
MIN_PLACE_RATE = 0.25   # how often the word is a place, out of every time it is written

# Two-letter places worth keeping despite MIN_LENGTH. The rules below still
# apply to them: "us" is on this list and is still thrown out as a pronoun.
SHORT_ALLOWED = {"ny", "la", "sf", "dc", "uk", "us", "eu"}

# A place is usually somewhere you went, not something that happened. These are
# the words that put a noun in a location: "in Toronto", "at the airport".
# "angelica said" and "tell jordan" never read like that.
PLACE_PREPOSITIONS = frozenset({
    "in", "at", "to", "from", "near", "around", "outside", "inside", "by",
    "toward", "towards", "via", "through", "into", "onto", "past", "across",
})


@dataclass
class Candidate:
    """One string the model called a place at least once."""

    name: str
    labels: Counter = field(default_factory=Counter)      # place labels only
    other_labels: Counter = field(default_factory=Counter)  # PERSON, ORG, ...
    mentions: int = 0
    capitalized: int = 0
    prepositional: int = 0      # mentions that read like a location
    occurrences: int = 0        # times the word is written at all, place or not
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


def rejection(c: Candidate, known_names: frozenset[str] = frozenset()) -> str | None:
    """Why this candidate is not a place — or None if it survives.

    Order matters: the first reason is the one reported, so the checks that
    settle the question outright come before the ones that are a threshold.
    """
    from spacy.lang.en.stop_words import STOP_WORDS

    if len(c.name) < MIN_LENGTH and c.name not in SHORT_ALLOWED:
        return "too_short"
    if c.name.isdigit():
        return "numeric"
    # Someone in your own address book. The model has no idea who you know.
    if any(word in known_names for word in c.name.split()):
        return "a_contact_name"
    # An ordinary English word the model happened to tag. Two tests, because
    # the corpus catches what the stop list misses: a word written 112 times
    # and called a place 6 of them is a word, not a place.
    if c.name in STOP_WORDS:
        return "common_word"
    if c.occurrences and c.mentions / max(c.occurrences, c.mentions) < MIN_PLACE_RATE:
        return "common_word"
    # A string the model calls a person more often than a place is a name.
    if c.other_labels.get("PERSON", 0) > c.mentions:
        return "mostly_a_person"
    if sum(c.other_labels.values()) > c.mentions:
        return "ambiguous"
    # Capitalisation is the strongest signal the model itself relies on. A
    # string never once written with a capital is almost always a common word.
    if c.capitalized == 0:
        return "never_capitalized"
    # Never once used as somewhere you go. This is the filter that separates a
    # first name the model mistook for a country from an actual country.
    if c.prepositional == 0:
        return "no_place_context"
    if c.mentions < MIN_MENTIONS:
        return "too_rare"
    return None


def contact_names(conn: sqlite3.Connection) -> frozenset[str]:
    """Every word in a name you have written down, as its own token.

    Contacts is the only list of people this machine can consult offline, and
    a first name the model reads as a country is the single most common way
    junk gets into the graph.
    """
    words = set()
    for table in ("contacts", "persons"):
        try:
            rows = conn.execute(f"SELECT name FROM {table} WHERE name IS NOT NULL")
        except sqlite3.OperationalError:
            continue
        for (name,) in rows:
            words.update(w for w in (normalize(part) for part in name.split())
                         if len(w) >= MIN_LENGTH)
    return frozenset(words)


def extract(rows, nlp=None, batch_size: int = 256) -> dict[str, Candidate]:
    """Run the model over (message_id, text, ts, person_id) rows.

    `person_id` may be None: a group message you sent belongs to no one person.
    """
    nlp = nlp or load_model()
    candidates: dict[str, Candidate] = {}
    others: dict[str, Counter] = defaultdict(Counter)
    written = Counter()      # every word in the corpus, place or not
    rows = list(rows)
    for (message_id, _, ts, person_id), doc in zip(
        rows, nlp.pipe((text for _, text, _, _ in rows), batch_size=batch_size)
    ):
        written.update(token.text.casefold() for token in doc if token.is_alpha)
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
            before = doc[ent.start - 1].text.casefold() if ent.start else ""
            c.prepositional += before in PLACE_PREPOSITIONS
            c.messages.add(message_id)
            if person_id is not None:
                c.people.add(person_id)
            c.seen(ts)
    for name, c in candidates.items():
        c.other_labels.update(others.get(name, ()))
        # Multi-word names are not counted as single tokens; leaving the count
        # at zero makes the frequency test abstain rather than guess.
        c.occurrences = written[name] if " " not in name else 0
    return candidates


SCHEMA = [
    """CREATE TABLE place_candidates (
        name         TEXT PRIMARY KEY,
        label        TEXT NOT NULL,      -- the place label it was given most often
        mentions     INTEGER NOT NULL,
        messages     INTEGER NOT NULL,
        people       INTEGER NOT NULL,   -- people whose conversations it came up in
        capitalized  INTEGER NOT NULL,   -- mentions written with a capital
        prepositional INTEGER NOT NULL,  -- mentions that read like "in <place>"
        occurrences  INTEGER NOT NULL,   -- times the word is written at all
        first_ts     INTEGER NOT NULL,
        last_ts      INTEGER NOT NULL,
        kept         INTEGER NOT NULL CHECK (kept IN (0, 1)),
        rejected_for TEXT,               -- NULL when kept
        CHECK ((kept = 1) = (rejected_for IS NULL))
    )""",
    "CREATE INDEX place_candidates_kept ON place_candidates (kept, mentions)",
    # Which messages named it — all of them, not a sample. M3.3 attributes each
    # mention to whoever wrote it, and that cannot be done from a sample.
    """CREATE TABLE place_mentions (
        name       TEXT NOT NULL REFERENCES place_candidates(name),
        message_id INTEGER NOT NULL REFERENCES messages(id),
        PRIMARY KEY (name, message_id)
    )""",
    "CREATE INDEX place_mentions_message ON place_mentions (message_id)",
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
    known = contact_names(conn)
    candidates = extract(_rows(conn).fetchall(), nlp=nlp)
    verdicts = {name: rejection(c, known) for name, c in candidates.items()}
    counts: Counter = Counter(why or "kept" for why in verdicts.values())
    # Distinct messages behind the survivors: summing each candidate's own
    # count would double every message that names two places.
    covered = set().union(*(candidates[n].messages for n, why in verdicts.items()
                            if why is None), set())
    if manage_transaction:
        conn.isolation_level = None
        conn.execute("BEGIN IMMEDIATE")
    try:
        drop_selections(conn)   # M5 anchors windows to these places
        conn.execute("DROP TABLE IF EXISTS place_mentions")
        conn.execute("DROP TABLE IF EXISTS place_candidates")
        for stmt in SCHEMA:
            conn.execute(stmt)
        for name, c in candidates.items():
            why = verdicts[name]
            conn.execute(
                "INSERT INTO place_candidates (name, label, mentions, messages, people,"
                " capitalized, prepositional, occurrences, first_ts, last_ts, kept,"
                " rejected_for) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (c.name, c.label, c.mentions, len(c.messages), len(c.people), c.capitalized,
                 c.prepositional, c.occurrences,
                 c.first_ts, c.last_ts, int(why is None), why))
            conn.executemany(
                "INSERT INTO place_mentions (name, message_id) VALUES (?, ?)",
                [(c.name, m) for m in sorted(c.messages)])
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
    lines.append("\nPrecision is not a count — read them: `uv run python -m conscience places`")
    return "\n".join(lines)
