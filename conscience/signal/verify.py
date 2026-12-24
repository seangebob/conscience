"""M4.3: check the series and shapes before anyone reads a story into them.

Same split as M2.8 and M3.4: an invariant is a fact the data must satisfy, and
a review is a judgement call handed to the owner. Counts only — a relationship
is named here only by how many there are.

The honest test of M4 is not in this file. Whether a shape matches what the
owner remembers can only be judged by the owner (`conscience shape --list`).
These checks make sure that when they judge it, they are judging the detector
and not a bookkeeping error underneath it.
"""

import sqlite3

from conscience.db import sql_values
from conscience.graph.verify import report  # noqa: F401  (one printer for M3 and M4)
from conscience.resolve.verify import Finding, _q
from conscience.signal.changepoints import MIN_QUIET
from conscience.signal.frequency import corpus_span
from conscience.signal.shapes import DIRECTION_DEPENDENT

BUSY = 5   # changepoints in one relationship before it is worth a second look


def _has(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


# --- invariants -----------------------------------------------------------------

def check_every_relationship_has_a_shape(conn) -> Finding:
    unshaped = _q(conn, """SELECT count(*) FROM relationships r WHERE r.eligible = 1
        AND NOT EXISTS (SELECT 1 FROM shapes s
                        WHERE s.person_id = r.person_id AND s.chat_kind = r.chat_kind)""")
    stray = _q(conn, """SELECT count(*) FROM shapes s JOIN relationships r
        USING (person_id, chat_kind) WHERE r.eligible = 0""")
    return Finding("every eligible relationship has a shape", unshaped == stray == 0,
                   "all shaped, none beyond the gate" if not (unshaped or stray)
                   else f"{unshaped} unshaped, {stray} shaped despite failing the gate",
                   "Re-run `conscience shape`")


def check_series_are_zero_filled(conn) -> Finding:
    """Every series covers every week of the corpus. The gaps are the signal.

    The expected span comes from the messages' own timestamps, never from the
    table being checked: counting the weeks present in `relationship_weeks`
    would shrink to match if every series lost its empty weeks at once, and
    the check would pass the exact failure it exists to catch.
    """
    span = corpus_span(conn)
    weeks = span[1] + 1 if span else 0
    short = _q(conn, f"""SELECT count(*) FROM (
        SELECT count(*) n, min(week) lo, max(week) hi FROM relationship_weeks
        GROUP BY person_id, chat_kind)
        WHERE n != {weeks} OR lo != 0 OR hi != {weeks} - 1""")
    return Finding("every series spans the whole corpus", short == 0,
                   f"all {weeks} weeks, empty ones included" if not short
                   else f"{short} series with missing weeks",
                   "A series missing its empty weeks hides exactly the silences M4 reads")


def check_series_match_m2(conn) -> Finding:
    """The weekly counts add up to the messages M2 attributed, no more and no fewer."""
    # Each side counted in one pass: asked per relationship, SQLite reads every
    # message each time. No rows at all is a count of 0, not a NULL that
    # compares as neither equal nor different.
    off = _q(conn, """WITH said AS MATERIALIZED (
            SELECT person_id, chat_kind, count(*) AS n FROM person_messages GROUP BY 1, 2),
        weekly AS MATERIALIZED (
            SELECT person_id, chat_kind, sum(messages) AS n FROM relationship_weeks GROUP BY 1, 2)
        SELECT count(*) FROM relationships r
        LEFT JOIN said USING (person_id, chat_kind) LEFT JOIN weekly USING (person_id, chat_kind)
        WHERE r.messages != coalesce(said.n, 0) OR (r.eligible = 1 AND r.messages != coalesce(weekly.n, 0))""")
    return Finding("series count M2's messages", off == 0,
                   "every week's counts add up" if not off
                   else f"{off} relationship(s) whose counts disagree with M2")


def check_brackets_are_true(conn) -> Finding:
    """Each change cites the nearest message on either side of it, of that
    relationship — and a missing one really means nothing was said. Messages
    sent in the same second go by id.

    Worked out here from the messages, not with the builder's code: every
    change is compared with every message of its relationship, in one pass."""
    changes: dict[tuple, list] = {}
    for person_id, kind, date, last_before, first_after in conn.execute(
            "SELECT person_id, chat_kind, week_start, last_before, first_after FROM changepoints"):
        changes.setdefault((person_id, kind), []).append([date, None, None, last_before, first_after])
    for person_id, kind, ts, message_id in conn.execute(
            "SELECT person_id, chat_kind, ts_unix, message_id FROM person_messages") if changes else ():
        said = (ts, message_id)
        for change in changes.get((person_id, kind), ()):
            if ts < change[0]:
                if change[1] is None or said > change[1]:
                    change[1] = said
            elif change[2] is None or said < change[2]:
                change[2] = said
    wrong = sum((before and before[1], after and after[1]) != (last_before, first_after)
                for found in changes.values()
                for _, before, after, last_before, first_after in found)
    return Finding("changepoints are bracketed truthfully", wrong == 0,
                   "every bracket checks out" if not wrong
                   else f"{wrong} changepoint(s) not citing the nearest message, or citing none when one exists",
                   "A bracket is how a change gets checked against the conversation")


def check_shapes_agree_with_their_pattern(conn) -> Finding:
    """A shape is read off its on/off pattern; the two must not contradict."""
    # 'on' never occurs inside 'off', so counting it counts "on" segments. A new
    # relationship can have gone briefly quiet since (off-on-off), and a steady
    # one can have short silences at either end — but never two "on" stretches.
    ons = "(length(s.pattern) - length(replace(s.pattern, 'on', ''))) / 2"
    bad = _q(conn, f"""SELECT count(*) FROM shapes s WHERE
           (s.shape = 'faded' AND s.pattern NOT LIKE '%off')
        OR (s.shape = 'new' AND (s.pattern NOT LIKE 'off-%' OR {ons} < 1))
        OR (s.shape = 'reawakened' AND s.pattern NOT LIKE '%on-off-%on%')
        OR (s.shape = 'steady' AND {ons} > 1)
        OR (SELECT count(*) FROM changepoints c WHERE c.person_id = s.person_id
            AND c.chat_kind = s.chat_kind)
           != length(s.pattern) - length(replace(s.pattern, '-', ''))""")
    return Finding("shapes agree with their patterns", bad == 0,
                   "consistent" if not bad else f"{bad} shape(s) contradicting their own pattern")


def check_direction_never_assumed(conn) -> Finding:
    """Where M2 lost your side, nothing downstream may say who went quiet."""
    drift = _q(conn, """SELECT count(*) FROM shapes s JOIN relationships r
        USING (person_id, chat_kind) WHERE s.direction_known IS NOT r.direction_known""")
    claimed = _q(conn, f"""SELECT count(*) FROM shapes WHERE direction_known = 0
        AND shape IN {sql_values(DIRECTION_DEPENDENT) if DIRECTION_DEPENDENT else "(NULL)"}""")
    unknown = _q(conn, "SELECT count(*) FROM shapes WHERE direction_known = 0")
    return Finding("no shape assumes a lost direction", drift == claimed == 0,
                   f"{unknown} shaped from volume alone, none claiming direction"
                   if not (drift or claimed)
                   else f"{drift} carried wrongly, {claimed} claiming a direction M2 lost")


# --- reviews --------------------------------------------------------------------

def review_busy_relationships(conn) -> Finding:
    n = _q(conn, f"""SELECT count(*) FROM (SELECT 1 FROM changepoints
        GROUP BY person_id, chat_kind HAVING count(*) >= {BUSY})""")
    return Finding("relationships split many times", n == 0,
                   f"{n} with {BUSY}+ changepoints",
                   "Could be a relationship with many chapters, or one story cut into pieces. "
                   "`conscience shape --person NAME` shows where the cuts fell",
                   advisory=True)


def review_faded_with_recent_contact(conn) -> Finding:
    n = _q(conn, f"""SELECT count(*) FROM shapes s WHERE s.shape = 'faded' AND EXISTS (
        SELECT 1 FROM relationship_weeks w WHERE w.person_id = s.person_id
        AND w.chat_kind = s.chat_kind AND w.messages > 0
        AND w.week >= s.weeks_analysed - {MIN_QUIET} AND w.week < s.weeks_analysed)""")
    return Finding("faded, but not silent", n == 0,
                   f"{n} called faded despite a message in the last {MIN_QUIET} weeks",
                   "One brief exchange in a dormant relationship is not a revival; "
                   "you may disagree, and that is what the spot-check is for",
                   advisory=True)


INVARIANTS = [check_every_relationship_has_a_shape, check_series_are_zero_filled,
              check_series_match_m2, check_brackets_are_true,
              check_shapes_agree_with_their_pattern, check_direction_never_assumed]
REVIEWS = [review_busy_relationships, review_faded_with_recent_contact]


def run_checks(conn: sqlite3.Connection) -> list[Finding]:
    if not _has(conn, "shapes"):
        return [Finding("relationship shapes built", False, "not built yet",
                        "Run `uv run python -m conscience shape`", advisory=True)]
    return [check(conn) for check in INVARIANTS + REVIEWS]
