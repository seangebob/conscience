"""M7: try other ways of asking the judge, scored against the owner's labels.

The judge has no threshold to fit — it answers yes or no — so it can be scored
against every label at once, not half of them. Each variant here is asked
about the labelled sentences only, its answers cached beside the others' (a
variant's name carries a hash of how it asks, so editing one cannot reuse an
old answer), and scored the way the report scores "judge alone": balanced
accuracy, how many of the owner's "not shown" sentences it said no to, and how
many of their "shown" ones it said no to by mistake.

Nothing here changes what `ground` asks. A variant that wins is promoted by
hand into judge.CURRENT, under a new version — the trial is the evidence for
that change, not the change.
"""

import hashlib
import time

from conscience.ground import gold
from conscience.ground.calibrate import NEVER_BELOW, Labelled, balanced, wilson
from conscience.ground.evidence import claims as load_claims
from conscience.ground.judge import CURRENT, SYSTEM, USER, Question, evidence_hash, judge_all

# Same wording, but allowed to reason before answering. Reasoning spends tokens
# first: 512 ran out before any answer in the narration probe, so it gets room.
THINK_TOKENS = 4096

# Reworded toward the owner's own standard: a fair summary is supported; only
# something added, misattributed, mistimed or inverted is not. judge-1/2's
# "only if the messages show that the statement is true" read as a demand for
# near-verbatim proof — it said no to 56 of the 122 sentences the owner accepted.
FAIR_SYSTEM = """\
You check whether a statement fairly sums up some text messages. Answer with one word: yes or no.

Answer yes if the messages back up what the statement says, even in other words, or when it sums up several messages together.
Answer no only if the statement says something the messages do not show: an added detail, the wrong person, the wrong time, or the opposite of what happened.
Use only the messages, not what is likely or usual."""


def _named(name: str, system: str, user: str, think: bool) -> str:
    h = hashlib.sha256(f"{system}\x00{user}\x00{think}".encode("utf-8")).hexdigest()[:8]
    return f"{name}@{h}"


VARIANTS = {
    "current": CURRENT,
    "think": Question(_named("judge-2-think", SYSTEM, USER, True), SYSTEM, USER,
                      think=True, num_predict=THINK_TOKENS),
    "fair": Question(_named("fair-1", FAIR_SYSTEM, USER, False), FAIR_SYSTEM, USER),
}


def sample(conn, extra_shown: int | None = None) -> list:
    """The labelled sentences to ask about, once per showing. With `extra_shown`,
    every "not shown" one and that many "shown" ones, in the fixed labelling
    shuffle — for a slow variant, a smaller set that still holds every
    sentence the owner rejected."""
    everything = load_claims(conn)
    have = gold.matching(conn, everything)
    at = lambda c: (c.person_id, c.chat_kind, c.position)  # noqa: E731
    # Once per showing: the same words shown two ways are two answers.
    found = list({(c.key, evidence_hash(c)): c for c in reversed(gold.order(everything))
                  if at(c) in have}.values())[::-1]
    if extra_shown is None:
        return found
    no = [c for c in found if have[at(c)] == "unsupported"]
    yes = [c for c in found if have[at(c)] == "supported"][:extra_shown]
    keep = {at(c) for c in no + yes}
    return [c for c in found if at(c) in keep]


def score(conn, found: list, answers: dict) -> dict:
    """The judge alone against the owner: every label counts, nothing is fitted."""
    have = gold.matching(conn, found)
    rows = [Labelled(c.key, 0.0, answers[(c.person_id, c.chat_kind, c.position)],
                     have[(c.person_id, c.chat_kind, c.position)]) for c in found]
    no = [r for r in rows if r.label == "unsupported"]
    yes = [r for r in rows if r.label == "supported"]
    caught = sum(r.judge == "no" for r in no)
    false = sum(r.judge == "no" for r in yes)
    return {"sentences": len(rows), "balanced": balanced(rows, NEVER_BELOW),
            "caught": (caught, len(no)), "caught_interval": wilson(caught, len(no)),
            "false_alarms": (false, len(yes)), "false_interval": wilson(false, len(yes)),
            "unparsed": sum(r.judge == "unparsed" for r in rows)}


def run(conn, llm, names: list[str], *, extra_shown: int | None = None, progress=None) -> dict:
    """Ask each named variant about the sample and score it. Counts only."""
    found = sample(conn, extra_shown)
    out = {}
    for name in names:
        q = VARIANTS[name]
        started = time.perf_counter()
        asked = judge_all(conn, found, llm, q=q, prune=False,
                          progress=(lambda i, n, name=name: progress(name, i, n)) if progress else None)
        out[name] = {**score(conn, found, asked["answers"]), "asked": asked["asked"],
                     "seconds": time.perf_counter() - started, "version": q.version}
    return out


def format_results(results: dict) -> str:
    pct = lambda x: f"{100 * x:.0f}%"  # noqa: E731
    lines = [f"{'variant':<9} {'balanced':>8}   {'said no to your no':<22} {'said no to your yes':<23}"
             f" {'unparsed':>8}  asked"]
    for name, r in results.items():
        ck, cn = r["caught"]
        fk, fn = r["false_alarms"]
        # With one kind of label it is only agreement on that kind, not balanced.
        both = pct(r["balanced"]) if cn and fn else "untested"
        lines.append(f"{name:<9} {both:>8}   {f'{ck} of {cn}':<22} {f'{fk} of {fn}':<23}"
                     f" {r['unparsed']:>8}  {r['asked']:,} now, {r['seconds']:.0f}s")
    lines += ["", "balanced: the mean of its agreement with your yes and with your no; 50% is a"
              " coin flip.", "A good judge says no to most of your no, and to few of your yes."]
    return "\n".join(lines)
