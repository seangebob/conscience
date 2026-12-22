"""M7.1: check every kept sentence against the messages it cites. Counts only.

Tier 1 is how close in meaning a sentence is to its cited messages: the cosine
between M5's embedding of the sentence and of those messages, rendered as the
narrator saw them. Far apart means the sentence talks about something its
sources do not; close together is necessary for support but not enough — "you
grew close" and "you drifted apart" sit near each other, since they are about
the same thing. So similarity can only reject, never accept:

    similarity <  LOW   unsupported
    otherwise           tier 2: a local model asked whether the messages show it

There was once a HIGH cut above which similarity called a sentence supported
on its own. On sentences planted with a known answer, every false one was on
topic, so that cut let through 30 of the 36 the judge had caught. Only the
judge can see a sentence that inverts its sources; it now decides everything
similarity does not reject.

When the local model is not installed, tier 2 is not asked and everything
above LOW stays `undecided` — counted as such, never guessed. LOW is
provisional until the owner's labels calibrate it; the report says so on
every line that depends on it.
"""

import hashlib
import json
import sqlite3
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from conscience.ground import GROUND_OBJECTS, ClaimsChanged
from conscience.ground import gold, judge as judges
from conscience.ground.evidence import Claim, claims as load_claims

# Provisional: where MiniLM's cosine tends to separate on-topic from off-topic
# short texts. Replaced by a value fitted to the owner's labels once there are
# enough of them; nothing reported with it is a measurement.
LOW = 0.30

BAR = 0.85                      # the milestone's: agreement with the owner, held out


def meets_bar(agreement: float, baseline: float) -> bool:
    """Whether a verifier passes: its held-out agreement with the owner reaches
    the milestone's 85%, and beats calling everything supported (`baseline`),
    which can score higher. The one statement of the rule: calibration, the
    report and the examples all ask here.

    `baseline` is the share of held-out labels that say "shown", so at 0 the
    verifier was never tested on a sentence the owner said is shown: calling
    everything unsupported would agree 100% and pass. At 1 it cannot beat it."""
    return agreement >= BAR and agreement > baseline > 0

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
    # One row per run: the cut and models every verdict above came from.
    """CREATE TABLE ground_runs (
        run_at        TEXT NOT NULL,
        embedder      TEXT NOT NULL,
        judge_model   TEXT,               -- NULL: tier 2 not asked
        judge_version TEXT,
        low           REAL NOT NULL,
        calibrated    INTEGER NOT NULL CHECK (calibrated IN (0, 1)),
        claims        INTEGER NOT NULL,
        -- Set when calibrated: the fit's halves and what it scored on the held-out one.
        fitted_on        INTEGER,
        tested_on        INTEGER,
        agreement        REAL,
        agreement_low    REAL,
        agreement_high   REAL,
        judge_alone      REAL,              -- balanced accuracy, held out
        similarity_alone REAL,              -- balanced accuracy, held out
        balanced         REAL,
        caught           INTEGER,           -- of `not_shown` held-out labels
        not_shown        INTEGER,
        false_alarms     INTEGER,           -- of `shown` held-out labels
        shown            INTEGER,
        baseline         REAL,              -- agreement of calling everything supported
        labels_fingerprint TEXT NOT NULL,   -- exactly which labels there were: a hash, no text
        CHECK (calibrated = (agreement IS NOT NULL))
    )""",
]


def verdict(similarity: float, judge: str | None, low: float) -> tuple[str, int]:
    """What a sentence is called, and which tier called it."""
    if similarity < low:
        return "unsupported", 1
    return {"yes": "supported", "no": "unsupported"}.get(judge, "undecided"), 2


def similarities(found: list[Claim], embedder) -> list[float]:
    """Cosine between each sentence and its cited messages. Unit vectors: a dot product."""
    if not found:
        return []
    vectors = np.asarray(embedder.encode([c.text for c in found] + [c.evidence for c in found]))
    n = len(found)
    return [float(np.clip(vectors[i] @ vectors[n + i], -1.0, 1.0)) for i in range(n)]


def verifier_passes(conn: sqlite3.Connection) -> bool | None:
    """Whether the last run's verifier met the bar: True, False, or None if not calibrated."""
    row = conn.execute("SELECT calibrated, agreement, baseline FROM ground_runs"
                       " ORDER BY rowid DESC LIMIT 1").fetchone()
    if not row or not row[0]:
        return None
    return meets_bar(row[1], row[2])


def labelled(found: list[Claim], scores: list[float], answers: dict, have: dict):
    """The current sentences the owner labelled, once per showing (the words and
    sources, with their messages shown one way: each its own answer), with what
    the verifier read of it. `have` is gold.matching(). The split goes by the
    words and sources alone, so every showing of a sentence falls on one side."""
    from conscience.ground.calibrate import Labelled

    rows = {}
    for claim, score in zip(found, scores):
        at = (claim.person_id, claim.chat_kind, claim.position)
        unit = (claim.key, judges.evidence_hash(claim))
        if at in have and unit not in rows:
            rows[unit] = Labelled(claim.key, round(score, 6), answers.get(at), have[at])
    return list(rows.values())


def _label_units(found: list[Claim], have: dict) -> dict[tuple[str, str], str]:
    """Each label that counts, by what it answers for: the sentence's key and the
    evidence shown with it. `have` is gold.matching()."""
    return {(c.key, judges.evidence_hash(c)): have[at] for c in found
            if (at := (c.person_id, c.chat_kind, c.position)) in have}


def labels_fingerprint(found: list[Claim], have: dict) -> str:
    """Exactly which labels these are: every sentence, what it was shown with, and
    the owner's answer. Made of hashes and answers, no text."""
    return hashlib.sha256(json.dumps(
        sorted([*unit, label] for unit, label in _label_units(found, have).items())
    ).encode("utf-8")).hexdigest()


def calibration_current(conn: sqlite3.Connection, found: list[Claim]) -> bool:
    """Whether the last run was calibrated to exactly the labels that count now.
    `found` is every sentence, checked or not. The labels are compared, not the
    scores they give: different labels can score the same. A run from before
    fingerprints cannot show which labels it used, so it is not current. A run
    that was not calibrated is current until there are labels enough to fit."""
    from conscience.ground import calibrate

    have = gold.matching(conn, found)
    (calibrated,) = conn.execute(
        "SELECT calibrated FROM ground_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    if not calibrated:
        units = _label_units(found, have)
        return len(units) < gold.MINIMUM or len({calibrate.held_out(k) for k, _ in units}) < 2
    if "labels_fingerprint" not in {c[1] for c in conn.execute("PRAGMA table_info(ground_runs)")}:
        return False
    (used,) = conn.execute(
        "SELECT labels_fingerprint FROM ground_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    return used == labels_fingerprint(found, have)


def generation(found: list[Claim]) -> str:
    """Which sentences, each with what it was shown and whether it is still
    current: what a run's verdicts, and the labels it fits to, are about."""
    return hashlib.sha256(json.dumps(
        [[c.person_id, c.chat_kind, c.position, c.key, c.shown(), c.current] for c in found],
        ensure_ascii=False).encode("utf-8")).hexdigest()


def ground(conn: sqlite3.Connection, embedder, judge=None, *, low: float = LOW,
           progress=None) -> dict:
    """Rebuild every check from the claims as they are now. `judge` is the local
    model for tier 2, or None to leave everything above the cut undecided. With enough of
    the owner's labels, the cut is fitted to them and `low` unused."""
    from conscience.ground import calibrate

    found = load_claims(conn)
    conn.isolation_level = None
    gold.record(conn, found)            # labels from before fingerprints: tied to what is shown now
    scores = similarities(found, embedder)
    # Not pruned yet: only once these sentences are known to be the current ones.
    asked = judges.judge_all(conn, found, judge, progress=progress, prune=False) \
        if judge else None
    answers = asked["answers"] if asked else {}
    labels_used = gold.matching(conn, found)     # exactly what the fit below is to
    rows_labelled = labelled(found, scores, answers, labels_used)
    fitted = calibrate.fit(rows_labelled) if len(rows_labelled) >= gold.MINIMUM else None
    if fitted:
        low = fitted.low
    conn.isolation_level = None
    conn.execute("BEGIN IMMEDIATE")
    try:
        # Asking the judge takes minutes: should the sentences have changed in
        # the meantime (narrate run alongside), these verdicts are about
        # sentences that are gone. The last run's result stands instead.
        if generation(load_claims(conn)) != generation(found):
            raise ClaimsChanged("the sentences changed while they were being checked (was"
                                " `conscience narrate` running?). The last check is kept:"
                                " run `conscience ground` again.")
        if gold.matching(conn, found) != labels_used:
            raise ClaimsChanged("your labels changed while the sentences were being checked"
                                " (labelling in another terminal?). The last check is kept:"
                                " run `conscience ground` again.")
        if asked:
            asked["pruned"] = judges.prune_gone(conn, found)
        for kind, name in GROUND_OBJECTS:
            conn.execute(f"DROP {kind.upper()} IF EXISTS {name}")
        for stmt in SCHEMA:
            conn.execute(stmt)
        rows = []
        for claim, score in zip(found, scores):
            answer = answers.get((claim.person_id, claim.chat_kind, claim.position))
            called, tier = verdict(round(score, 6), answer, low)
            rows.append((claim.person_id, claim.chat_kind, claim.position, claim.key,
                         round(score, 6), answer, tier, called))
        conn.executemany(
            "INSERT INTO claim_checks (person_id, chat_kind, position, claim_key, similarity,"
            " judge, tier, verdict) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
        f = fitted
        conn.execute(
            "INSERT INTO ground_runs (run_at, embedder, judge_model, judge_version, low,"
            " calibrated, claims, fitted_on, tested_on, agreement, agreement_low,"
            " agreement_high, judge_alone, similarity_alone, balanced, caught, not_shown,"
            " false_alarms, shown, baseline, labels_fingerprint)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), embedder.model_id,
             judge.model_id if judge else None, judges.CURRENT.version if judge else None,
             low, int(f is not None), len(rows),
             *((f.fitted_on, f.tested_on, f.agreement, *f.interval, f.judge_alone,
                f.similarity_alone, f.balanced, *f.caught, *f.false_alarms, f.baseline)
               if f else (None,) * 13), labels_fingerprint(found, labels_used)))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    r = report(conn, found)             # the sentences just checked: not read a third time
    if asked:
        r.update(asked=asked["asked"], reused=asked["reused"])
    return r


def report(conn: sqlite3.Connection, found: list[Claim] | None = None) -> dict:
    run = conn.execute("SELECT embedder, judge_model, low, calibrated, fitted_on,"
                       " tested_on, agreement, agreement_low, agreement_high, judge_alone,"
                       " similarity_alone, balanced, caught, not_shown, false_alarms, shown,"
                       " baseline FROM ground_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    by = Counter({(t, v): n for t, v, n in conn.execute(
        "SELECT tier, verdict, count(*) FROM claim_checks GROUP BY 1, 2")})
    scores = [s for (s,) in conn.execute("SELECT similarity FROM claim_checks ORDER BY 1")]
    return {
        "claims": len(scores),
        "narrations": conn.execute(
            "SELECT count(DISTINCT person_id || '/' || chat_kind) FROM claim_checks").fetchone()[0],
        "embedder": run[0], "judge_model": run[1], "low": run[2],
        "calibrated": bool(run[3]),
        "fit": dict(zip(("fitted_on", "tested_on", "agreement", "agreement_low",
                         "agreement_high", "judge_alone", "similarity_alone", "balanced",
                         "caught", "not_shown", "false_alarms", "shown", "baseline"), run[4:]))
               if run[3] else None,
        "m6": _m6(conn),
        "quantiles": [float(np.quantile(scores, q)) for q in (0.1, 0.5, 0.9)] if scores else [],
        "tier1_unsupported": by[(1, "unsupported")],
        "tier2_supported": by[(2, "supported")],
        "tier2_unsupported": by[(2, "unsupported")],
        "undecided": by[(2, "undecided")],
        "gold": gold.counts(conn, found),
    }


def _m6(conn) -> dict:
    """What happened before any check: the lines the narrator wrote that M6 refused."""
    lines = conn.execute(
        "SELECT coalesce(sum(accepted + rejected), 0) FROM narration_attempts").fetchone()[0]
    refused = conn.execute(
        "SELECT count(*) FROM claim_rejections WHERE reason IN ('uncited', 'unknown_citation',"
        " 'malformed')").fetchone()[0]
    headings = conn.execute(
        "SELECT count(*) FROM claim_rejections WHERE reason = 'preamble'").fetchone()[0]
    return {"lines": lines - headings, "refused": refused}


def pct(x: float) -> str:
    return f"{100 * x:.0f}%"


def format_report(r: dict) -> str:
    if not r["claims"]:
        return "No sentences to check: `conscience narrate` has kept none yet."
    tag = "" if r["calibrated"] else "   PROVISIONAL"
    lo, mid, hi = r["quantiles"]
    rest = r["tier2_supported"] + r["tier2_unsupported"] + r["undecided"]
    lines = [
        f"sentences checked          {r['claims']:>6,}   from {r['narrations']:,} narrations",
        f"  similarity to its sources  median {mid:.2f}   (10% below {lo:.2f}, 10% above {hi:.2f})",
        f"tier 1: unsupported        {r['tier1_unsupported']:>6,}   "
        + ("similarity switched off: no sentence is rejected on it" if r["low"] <= -1.0
           else f"similarity under {r['low']:.2f}{tag}"),
        f"the rest                   {rest:>6,}   for tier 2: similarity cannot show a sentence is true",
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
                 + (f"; {gold.MINIMUM} needed to calibrate: `conscience ground --label`"
                    if g["labelled"] < gold.MINIMUM else ""))
    if g.get("review"):
        lines.append(f"  to label again           {g['review']:>6,}   (their messages read"
                     " differently now: `conscience ground --label` asks them again)")
    if g["labelled"]:
        from conscience.ground.calibrate import wilson   # here, not above: it imports this module

        lo, hi = wilson(g["unsupported"], g["labelled"])
        lines.append(f"  BY YOUR OWN JUDGEMENT: {g['unsupported']:,} of {g['labelled']:,} sentences"
                     f" ({pct(g['unsupported'] / g['labelled'])}, 95% interval {pct(lo)}–{pct(hi)})"
                     " are not shown by the messages they cite"
                     + ("" if g["labelled"] >= r["claims"] else
                        f"; {r['claims'] - g['labelled']:,} not labelled yet"))
    if not r["calibrated"]:
        lines.append("\nThe cut is provisional, not fitted to your labels: no rate above"
                     " is a measurement yet.")
        return "\n".join(lines)

    f = r["fit"]
    unsupported = r["tier1_unsupported"] + r["tier2_unsupported"]
    m6 = r["m6"]
    from conscience.ground.calibrate import wilson   # here, not above: it imports this module
    beats = f["agreement"] > f["baseline"]          # for the wording; the verdict is meets_bar's
    meets = meets_bar(f["agreement"], f["baseline"])
    c_lo, c_hi = wilson(f["caught"], f["not_shown"])
    lines += [
        "",
        ("fitted to your labels: similarity switched off, the judge decides every sentence"
         " — no cut rejected only sentences you said are not shown"
         if r["low"] <= -1.0 else
         f"cut fitted to your labels: under {r['low']:.2f} unsupported, the judge decides the rest"),
        f"  fitted on {f['fitted_on']:,} of your labels; scored on the other {f['tested_on']:,},"
        " which it never saw"
        + ("" if r["gold"]["unsupported"] else
           "\n  arbitrary: none of your labels says \"not shown\", so there is nothing to tell apart"),
        f"agreement with you          {pct(f['agreement']):>5}   (95% interval"
        f" {pct(f['agreement_low'])}–{pct(f['agreement_high'])})",
        f"  calling everything supported would score {pct(f['baseline'])}"
        + ("" if beats else " — the verifier does NO BETTER than that"),
        f"  caught {f['caught']:,} of the {f['not_shown']:,} you said are not shown"
        + (f" ({pct(f['caught'] / f['not_shown'])}, 95% interval {pct(c_lo)}–{pct(c_hi)})"
           if f["not_shown"] else " — none in the held-out half, so catching is untested"),
        f"  flagged {f['false_alarms']:,} of the {f['shown']:,} you said are shown, by mistake"
        + ("" if f["shown"] else " — none in the held-out half, so accepting is untested"),
        # With one kind of label held out, "balanced" is only agreement on that
        # kind: printed as balanced accuracy it reads as a measurement it is not.
        (f"  balanced accuracy {pct(f['balanced'])}   similarity alone {pct(f['similarity_alone'])}"
         + ("" if f["judge_alone"] is None else f"   judge alone {pct(f['judge_alone'])}"))
        if f["not_shown"] and f["shown"] else
        "  balanced accuracy untested: the held-out half has only one kind of label",
        ("meets" if meets else "BELOW") + f" the {pct(BAR)} bar"
        + ("" if meets or f["agreement"] < BAR else
           ": above it only by calling things supported" if not beats else
           ": never tested on a sentence you said is shown"),
        "",
        # A verifier below the bar has not shown it can tell the two kinds apart,
        # so its count is not a rate of anything: say so rather than print it as one.
        (f"BY THE VERIFIER: {unsupported:,} of {r['claims']:,} sentences"
         f" ({pct(unsupported / r['claims'])}) are not shown by the messages they cite"
         + (f"; {r['undecided']:,} undecided" if r["undecided"] else ""))
        if meets else
        (f"BY THE VERIFIER: not a measurement. It is below the bar, so the {unsupported:,} of"
         f" {r['claims']:,} it flags say nothing about the sentences"
         + ("; your own rate above is the number" if r["gold"]["labelled"] else "")),
        f"  sentences scored          {r['claims']:>5,}   "
        + ("meets" if r["claims"] >= 100 else "BELOW") + " the 100 the milestone asks for",
    ]
    if m6["lines"]:
        lines.append(
            f"  before any check, the narrator wrote {m6['lines']:,} lines; {m6['refused']:,}"
            f" ({pct(m6['refused'] / m6['lines'])}) were refused for an uncited or unshown source")
    lines.append("  every sentence kept cites only messages its prompt showed (M6: enforced,"
                 " not measured)")
    return "\n".join(lines)
