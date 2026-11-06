"""M7.1: check every kept sentence against the messages it cites. Counts only.

Tier 1 is how close in meaning a sentence is to its cited messages: the cosine
between M5's embedding of the sentence and of those messages, rendered as the
narrator saw them. Far apart means the sentence talks about something its
sources do not; close together is necessary for support but not enough — "you
grew close" and "you drifted apart" sit near each other, since they are about
the same thing. So only the ends of the scale decide on their own:

    similarity <  LOW   unsupported
    similarity >= HIGH  supported
    in between          tier 2: a local model asked whether the messages show it

When the local model is not installed, tier 2 is not asked and the middle
stays `undecided` — counted as such, never guessed. LOW and HIGH are
provisional until the owner's labels calibrate them; the report says so on
every line that depends on them.
"""

import sqlite3
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from memgraph.ground import GROUND_OBJECTS
from memgraph.ground import gold, judge as judges
from memgraph.ground.evidence import Claim, claims as load_claims

# Provisional: where MiniLM's cosine tends to separate on-topic from off-topic
# short texts. Replaced by values fitted to the owner's labels once there are
# enough of them; nothing reported with these is a measurement.
LOW, HIGH = 0.30, 0.60

VERDICTS = ("supported", "unsupported", "undecided")
JUDGE_ANSWERS = ("yes", "no", "unparsed")

SCHEMA = [
    f"""CREATE TABLE claim_checks (
        person_id   INTEGER NOT NULL,
        chat_kind   TEXT NOT NULL,
        position    INTEGER NOT NULL,
        claim_key   TEXT NOT NULL,          -- stable across rebuilds: see evidence.py
        similarity  REAL NOT NULL CHECK (similarity BETWEEN -1.0001 AND 1.0001),
        judge       TEXT CHECK (judge IN ('yes', 'no', 'unparsed')),  -- NULL: not asked
        tier        INTEGER NOT NULL CHECK (tier IN (1, 2)),
        verdict     TEXT NOT NULL CHECK (verdict IN ('supported', 'unsupported', 'undecided')),
        PRIMARY KEY (person_id, chat_kind, position),
        -- A check goes with its sentence: when `narrate` asks again and replaces
        -- a relationship's claims, the old checks cannot be mistaken for theirs.
        FOREIGN KEY (person_id, chat_kind, position)
            REFERENCES claims (person_id, chat_kind, position) ON DELETE CASCADE
    )""",
    # One row per run: the thresholds and models every verdict above came from.
    """CREATE TABLE ground_runs (
        run_at        TEXT NOT NULL,
        embedder      TEXT NOT NULL,
        judge_model   TEXT,               -- NULL: tier 2 not asked
        judge_version TEXT,
        low           REAL NOT NULL,
        high          REAL NOT NULL,
        calibrated    INTEGER NOT NULL CHECK (calibrated IN (0, 1)),
        claims        INTEGER NOT NULL,
        CHECK (low <= high)
    )""",
]


def verdict(similarity: float, judge: str | None, low: float, high: float) -> tuple[str, int]:
    """What a sentence is called, and which tier called it."""
    if similarity < low:
        return "unsupported", 1
    if similarity >= high:
        return "supported", 1
    return {"yes": "supported", "no": "unsupported"}.get(judge, "undecided"), 2


def similarities(found: list[Claim], embedder) -> list[float]:
    """Cosine between each sentence and its cited messages. Unit vectors: a dot product."""
    if not found:
        return []
    vectors = np.asarray(embedder.encode([c.text for c in found] + [c.evidence for c in found]))
    n = len(found)
    return [float(np.clip(vectors[i] @ vectors[n + i], -1.0, 1.0)) for i in range(n)]


def ground(conn: sqlite3.Connection, embedder, judge=None, *, low: float = LOW,
           high: float = HIGH, progress=None) -> dict:
    """Rebuild every check from the claims as they are now. `judge` is the local
    model for tier 2, or None to leave the middle band undecided."""
    found = load_claims(conn)
    scores = similarities(found, embedder)
    asked = judges.judge_all(conn, found, judge, progress=progress) if judge else None
    answers = asked["answers"] if asked else {}
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        for kind, name in GROUND_OBJECTS:
            conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
        for stmt in SCHEMA:
            conn.execute(stmt)
        rows = []
        for claim, score in zip(found, scores):
            answer = answers.get((claim.person_id, claim.chat_kind, claim.position))
            called, tier = verdict(round(score, 6), answer, low, high)
            rows.append((claim.person_id, claim.chat_kind, claim.position, claim.key,
                         round(score, 6), answer, tier, called))
        conn.executemany(
            "INSERT INTO claim_checks (person_id, chat_kind, position, claim_key, similarity,"
            " judge, tier, verdict) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute(
            "INSERT INTO ground_runs (run_at, embedder, judge_model, judge_version, low, high,"
            " calibrated, claims) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), embedder.model_id,
             judge.model_id if judge else None, judges.JUDGE_VERSION if judge else None,
             low, high, len(rows)))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    r = report(conn)
    if asked:
        r.update(asked=asked["asked"], reused=asked["reused"])
    return r


def report(conn: sqlite3.Connection) -> dict:
    run = conn.execute("SELECT embedder, judge_model, low, high, calibrated FROM ground_runs"
                       " ORDER BY rowid DESC LIMIT 1").fetchone()
    by = Counter({(t, v): n for t, v, n in conn.execute(
        "SELECT tier, verdict, count(*) FROM claim_checks GROUP BY 1, 2")})
    scores = [s for (s,) in conn.execute("SELECT similarity FROM claim_checks ORDER BY 1")]
    return {
        "claims": len(scores),
        "narrations": conn.execute(
            "SELECT count(DISTINCT person_id || '/' || chat_kind) FROM claim_checks").fetchone()[0],
        "embedder": run[0], "judge_model": run[1], "low": run[2], "high": run[3],
        "calibrated": bool(run[4]),
        "quantiles": [float(np.quantile(scores, q)) for q in (0.1, 0.5, 0.9)] if scores else [],
        "tier1_supported": by[(1, "supported")],
        "tier1_unsupported": by[(1, "unsupported")],
        "tier2_supported": by[(2, "supported")],
        "tier2_unsupported": by[(2, "unsupported")],
        "undecided": by[(2, "undecided")],
        "gold": gold.counts(conn),
    }


def format_report(r: dict) -> str:
    if not r["claims"]:
        return "No sentences to check: `memgraph narrate` has kept none yet."
    tag = "" if r["calibrated"] else "   PROVISIONAL"
    lo, mid, hi = r["quantiles"]
    middle = r["tier2_supported"] + r["tier2_unsupported"] + r["undecided"]
    lines = [
        f"sentences checked          {r['claims']:>6,}   from {r['narrations']:,} narrations",
        f"  similarity to its sources  median {mid:.2f}   (10% below {lo:.2f}, 10% above {hi:.2f})",
        f"tier 1: supported          {r['tier1_supported']:>6,}   similarity {r['high']:.2f} or more{tag}",
        f"tier 1: unsupported        {r['tier1_unsupported']:>6,}   similarity under {r['low']:.2f}{tag}",
        f"in between                 {middle:>6,}   for tier 2",
    ]
    if r["judge_model"]:
        lines += [f"  tier 2: supported        {r['tier2_supported']:>6,}",
                  f"  tier 2: unsupported      {r['tier2_unsupported']:>6,}"]
        if "asked" in r:
            lines.append(f"judge ({r['judge_model']})   asked {r['asked']:,} now,"
                         f" {r['reused']:,} answers reused")
    if r["undecided"]:
        why = "the judge's answer was not yes or no" if r["judge_model"] else "tier 2 not asked"
        lines.append(f"  undecided                {r['undecided']:>6,}   ({why})")
    g = r["gold"]
    lines.append(f"your labels                {g['labelled']:>6,}   ({g['supported']:,} shown by their"
                 f" messages, {g['unsupported']:,} not)"
                 + (f"; {gold.MINIMUM} needed to calibrate: `memgraph ground --label`"
                    if g["labelled"] < gold.MINIMUM else ""))
    if not r["calibrated"]:
        lines.append("\nThe thresholds are provisional, not fitted to your labels: no rate above"
                     " is a measurement yet.")
    return "\n".join(lines)
