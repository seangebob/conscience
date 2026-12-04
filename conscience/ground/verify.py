"""M7: check the checks. Counts only.

A verdict is only worth reporting if it is the verdict its own inputs give:
the similarity stored beside it, the judge's answer, and the cut of the
run that made it. And it must be about the sentence as it now reads — a check
of a sentence since rewritten would report on text nobody can see.
"""

import sqlite3

from conscience.graph.verify import report  # noqa: F401  (one printer for M3–M7)
from conscience.ground import judge as judges
from conscience.ground.checks import verdict
from conscience.ground.evidence import claims as load_claims
from conscience.resolve.verify import Finding, _q


def _claims(conn, found):
    """The sentences run_checks loaded once for every check, or load them."""
    return load_claims(conn) if found is None else found


def _has(conn, name: str) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


def check_verdicts_follow_from_their_inputs(conn, found=None) -> Finding:
    (low,) = conn.execute(
        "SELECT low FROM ground_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    wrong = sum(verdict(s, j, low) != (v, t) for s, j, t, v in conn.execute(
        "SELECT similarity, judge, tier, verdict FROM claim_checks"))
    return Finding("every verdict follows from its similarity, judge and cut", not wrong,
                   "all of them" if not wrong else f"{wrong:,} that do not",
                   "Re-run `uv run python -m conscience ground`")


def check_checks_are_of_the_sentence_as_it_reads(conn, found=None) -> Finding:
    now = {(c.person_id, c.chat_kind, c.position): c.key for c in _claims(conn, found)}
    stale = sum(now.get((p, k, pos)) != key for p, k, pos, key in conn.execute(
        "SELECT person_id, chat_kind, position, claim_key FROM claim_checks"))
    return Finding("every check is of the sentence and sources as they now are", not stale,
                   "all of them" if not stale else f"{stale:,} of a sentence since changed",
                   "Re-run `uv run python -m conscience ground`")


def check_the_run_adds_up(conn, found=None) -> Finding:
    stored = _q(conn, "SELECT claims FROM ground_runs ORDER BY rowid DESC LIMIT 1")
    runs = _q(conn, "SELECT count(*) FROM ground_runs")
    rows = _q(conn, "SELECT count(*) FROM claim_checks")
    # Rows can only fall below the run's count: `narrate` replacing claims takes
    # their checks with them. More rows than the run made cannot happen honestly.
    ok = runs == 1 and rows <= stored
    return Finding("one run recorded, and no check it did not make", ok,
                   f"{rows:,} checks from a run of {stored:,}" if ok else
                   f"{runs:,} runs recorded, {rows:,} checks against {stored:,} made",
                   "Re-run `uv run python -m conscience ground`")


def check_judge_answers_are_the_judges(conn, found=None) -> Finding:
    """Each stored answer is the one the run's judge gave this sentence — or, if
    the run asked no judge, there is none."""
    model, version = conn.execute(
        "SELECT judge_model, judge_version FROM ground_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    stored = {(p, k, pos): j for p, k, pos, j in conn.execute(
        "SELECT person_id, chat_kind, position, judge FROM claim_checks")}
    if model is None:
        wrong = sum(j is not None for j in stored.values())
    else:
        cached = {(r[0], r[1]): r[2] for r in conn.execute(
            "SELECT claim_key, evidence_hash, answer FROM judgements WHERE model = ?"
            " AND version = ?", (model, version))} if _has(conn, "judgements") else {}
        wrong = sum(stored[where] != cached.get((c.key, judges.evidence_hash(c)))
                    for c in _claims(conn, found)
                    if (where := (c.person_id, c.chat_kind, c.position)) in stored)
    return Finding("every judge's answer is the one it gave", not wrong,
                   "all of them" if not wrong else f"{wrong:,} that are not",
                   "Re-run `uv run python -m conscience ground`")


def review_every_sentence_checked(conn, found=None) -> Finding:
    unchecked = _q(conn, """SELECT count(*) FROM claims c WHERE NOT EXISTS (
        SELECT 1 FROM claim_checks k WHERE k.person_id = c.person_id
          AND k.chat_kind = c.chat_kind AND k.position = c.position)""")
    return Finding("every sentence kept has been checked", not unchecked,
                   "all of them" if not unchecked else f"{unchecked:,} not yet",
                   "`narrate` wrote since the last check: run `uv run python -m conscience ground`",
                   advisory=True)


def review_calibration_current(conn, found=None) -> Finding:
    """The fit is the one today's labels give. Labelling after `ground` is normal,
    so a mismatch is a nudge to re-run, not a fault."""
    from conscience.ground import calibrate, gold
    from conscience.ground.checks import labelled

    run = conn.execute("SELECT calibrated, low, agreement FROM ground_runs"
                       " ORDER BY rowid DESC LIMIT 1").fetchone()
    found = _claims(conn, found)
    stored = {(p, k, pos): (s, j) for p, k, pos, s, j in conn.execute(
        "SELECT person_id, chat_kind, position, similarity, judge FROM claim_checks")}
    found = [c for c in found if (c.person_id, c.chat_kind, c.position) in stored]
    at = [stored[(c.person_id, c.chat_kind, c.position)] for c in found]
    rows = labelled(found, [s for s, _ in at],
                    {(c.person_id, c.chat_kind, c.position): j for c, (_, j) in zip(found, at)},
                    gold.matching(conn, found))
    fit = calibrate.fit(rows) if len(rows) >= gold.MINIMUM else None
    now = (1, fit.low, fit.agreement) if fit else (0,)
    ok = tuple(run[:3] if fit else run[:1]) == now
    return Finding("the cut is the one your labels give now", ok,
                   ("fitted to your labels" if fit else "not fitted: too few labels yet")
                   if ok else "your labels changed since the last run",
                   "Re-run `uv run python -m conscience ground` to fit and score again",
                   advisory=True)


def review_enough_labels(conn, found=None) -> Finding:
    from conscience.ground import gold

    have = gold.counts(conn, _claims(conn, found))["labelled"]
    return Finding("enough of your labels to calibrate the verifier", have >= gold.MINIMUM,
                   f"{have:,} of the {gold.MINIMUM} needed",
                   "Label sentences yourself (shows text): `uv run python -m conscience ground --label`",
                   advisory=True)


INVARIANTS = [check_verdicts_follow_from_their_inputs,
              check_checks_are_of_the_sentence_as_it_reads, check_the_run_adds_up,
              check_judge_answers_are_the_judges]
REVIEWS = [review_every_sentence_checked, review_enough_labels, review_calibration_current]


def run_checks(conn: sqlite3.Connection) -> list[Finding]:
    if not _has(conn, "claims"):
        return [Finding("sentences checked", False, "nothing to check yet",
                        "Run `conscience narrate` (needs the local model), then `conscience ground`",
                        advisory=True)]
    if not _has(conn, "claim_checks"):
        return [Finding("sentences checked", False, "not yet",
                        "Run `uv run python -m conscience ground`", advisory=True)]
    found = load_claims(conn)                  # once, for every check below
    return [check(conn, found) for check in INVARIANTS + REVIEWS]
