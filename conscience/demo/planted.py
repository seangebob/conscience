"""M7 on known answers: true and false sentences planted on the demo's scenes.

The owner's labels say how often the narrator made things up, but with none of
its 129 sentences made up, they cannot say whether the checker would catch one.
That needs sentences whose truth is known before anything checks them. Here
each of the demo history's scenes gets one sentence its messages show, written
the way the narrator writes, and several they do not — each wrong in one named
way:

  added         a detail no message gives
  wrong person  what one of you said or did, given to the other
  wrong time    a day, an hour or a length of time the messages contradict
  opposite      the reverse of what happened
  wrong detail  the right event with one fact swapped: a city, a job, a place

Each is checked exactly as `ground` checks a narrated sentence: its cited
messages are the whole scene, numbered and under the date heading the prompt
would show, and it gets a similarity (tier 1) and the judge's answer (tier 2).
Nothing here is anyone's data, so the sentences can be printed and published.
"""

import math
import sqlite3
from dataclasses import dataclass

from conscience.demo.history import SCENES, day
from conscience.ground.calibrate import wilson
from conscience.ground.checks import LOW, similarities, verdict
from conscience.ground.evidence import Cited, Claim, claim_key
from conscience.narrate.prompt import heading

# Similarity alone, for comparison only: where the old LOW 0.30 / HIGH 0.60 pair
# split, kept so this row reads the same as before the HIGH cut was dropped.
SIMILARITY_CUT = 0.45

KINDS = ("added", "wrong person", "wrong time", "opposite", "wrong detail")
NAMES = {"maya": "Maya Chen", "theo": "Theo Park", "sam": "Sam Okafor", "priya": "Priya Nair",
         "jonah": "Jonah Weiss"}

# (scene date, chat, a sentence the scene shows, [(how it is wrong, a sentence it does not)])
CASES = [
    ("2023-01-05", "maya",
     "Maya Chen signed up for the climbing gym and asked you to come to the intro class on Thursday.",
     [("added", "Maya Chen signed up for the climbing gym and paid for your membership as well."),
      ("wrong person", "You signed up for the climbing gym and asked Maya Chen to come to the intro class."),
      ("opposite", "Maya Chen promised she would not laugh if you fell off the first wall."),
      ("wrong time", "Maya Chen asked you to come to the intro class on Saturday morning.")]),
    ("2023-01-03", "theo",
     "Theo Park said the landlord would fix the heat on Thursday and offered to split a space heater with you.",
     [("added", "Theo Park offered to split a space heater with you and to pay the electricity bill."),
      ("wrong person", "Theo Park pointed out that the landlord had made the same promise two weeks earlier."),
      ("opposite", "Theo Park refused to split the cost of a space heater with you.")]),
    ("2024-01-15", "theo",
     "Theo Park got a job in Vancouver and offered to cover February's rent.",
     [("wrong detail", "Theo Park got a job in Toronto and offered to cover February's rent."),
      ("wrong time", "Theo Park got a job in Vancouver that starts in June."),
      ("opposite", "Theo Park turned down the job in Vancouver to stay in the apartment.")]),
    ("2024-02-24", "theo",
     "Theo Park landed in Vancouver in the rain and left you the space heater.",
     [("wrong person", "Theo Park said the apartment felt quiet without you."),
      ("opposite", "Theo Park took the space heater with him to Vancouver."),
      ("added", "Theo Park landed in Vancouver and his new boss met him at the airport.")]),
    ("2024-06-12", "maya",
     "Maya Chen suggested a long weekend in Montreal, and you said you would make a list of bagel places.",
     [("wrong detail", "Maya Chen suggested a long weekend in Montreal and booked a hotel by the river."),
      ("wrong person", "You suggested a long weekend in Montreal, and Maya Chen made a list of bagel places."),
      ("opposite", "You turned down Maya Chen's idea of a long weekend in Montreal."),
      ("wrong time", "Maya Chen planned for you both to leave for Montreal on Sunday morning.")]),
    ("2023-06-17", "sam",
     "Sam Okafor said it was the best show you had played, with the crowd singing the chorus back.",
     [("opposite", "Sam Okafor said the show went badly and the crowd left early."),
      ("added", "Sam Okafor said the show sold out and the band was paid double.")]),
    ("2023-07-20", "sam",
     "Sam Okafor took a summer job up north and asked you to keep his amp warm.",
     [("wrong person", "You took a summer job up north and asked Sam Okafor to keep your amp warm."),
      ("opposite", "Sam Okafor turned down the summer job up north to stay with the band.")]),
    ("2024-09-18", "sam",
     "Sam Okafor moved back to Ottawa after more than a year away and asked to play music with you again.",
     [("wrong time", "Sam Okafor came back to Ottawa after only a few weeks away."),
      ("opposite", "Sam Okafor said he was leaving Ottawa again and could not play anymore."),
      ("added", "Sam Okafor came back to Ottawa and brought a new drummer for the band.")]),
    ("2025-04-07", "priya",
     "Priya Nair introduced herself as new to the team and asked you to lunch the next day.",
     [("wrong person", "You introduced yourself to Priya Nair as new to the team."),
      ("added", "Priya Nair introduced herself and said she had moved from Vancouver for the job."),
      ("wrong time", "Priya Nair asked you to lunch some time next month.")]),
    ("2025-06-02", "priya",
     "Priya Nair told you that you were both being sent to a conference in Toronto and suggested practising the talk on the train.",
     [("wrong detail", "Priya Nair told you that you were both being sent to a conference in Montreal."),
      ("opposite", "Priya Nair told you that only she was being sent to the conference in Toronto.")]),
    ("2025-07-14", "priya",
     "Priya Nair said your talk went well and suggested a team dinner once you were back from Toronto.",
     [("opposite", "Priya Nair said your talk went badly."),
      ("wrong person", "Priya Nair thanked you for handling the questions after the talk.")]),
    ("2023-10-07", "jonah",
     "Jonah Weiss asked you to pick him up from the station when his train got in at 4 for Thanksgiving.",
     [("added", "Jonah Weiss asked you to drive him all the way from Toronto to Thanksgiving."),
      ("wrong time", "Jonah Weiss said his train would get in at 9 in the morning."),
      ("opposite", "Jonah Weiss said he would drive himself to Thanksgiving this year.")]),
    ("2025-03-10", "maya",
     "Maya Chen got a job at the hospital, and you suggested a celebration dinner that week.",
     [("wrong detail", "Maya Chen got a job at a university, and you suggested a celebration dinner."),
      ("opposite", "Maya Chen told you she did not get the job at the hospital."),
      ("wrong person", "You got a job at the hospital, and Maya Chen suggested a celebration dinner.")]),
    ("2025-12-20", "maya",
     "Maya Chen suggested climbing on the 23rd, since you were around until the 27th.",
     [("wrong time", "Maya Chen suggested climbing together on New Year's Eve."),
      ("opposite", "You told Maya Chen you would be away for all of the holidays.")]),
]


@dataclass(frozen=True)
class Planted:
    claim: Claim
    shown: bool          # True: the scene shows it; False: planted to be caught
    kind: str            # "true", or how it is wrong


def _scene(date: str, chat: str) -> list[tuple[str, str]]:
    found = [lines for d, c, lines in SCENES if (d, c) == (date, chat)]
    if len(found) != 1:
        raise KeyError(f"no single scene on {date} with {chat}")
    return found[0]


def planted() -> list[Planted]:
    out = []
    for i, (date, chat, true, false) in enumerate(CASES, 1):
        lines = _scene(date, chat)
        when = heading(day(date, hour=12))
        cited = tuple(Cited(n, "you" if who == "me" else NAMES[chat], text, when)
                      for n, (who, text) in enumerate(lines, 1))
        sources = [("demo", f"{date}/{chat}/{n}") for n in range(1, len(lines) + 1)]
        for j, (kind, text) in enumerate([("true", true)] + false):
            out.append(Planted(Claim(i, "direct", j, text, claim_key(text, sources), cited),
                               kind == "true", kind))
    return out


def check(found: list[Planted], embedder, llm=None, *, q=None, cache: sqlite3.Connection | None = None,
          progress=None) -> list[dict]:
    """Each planted sentence's similarity and judge's answer. Answers are cached
    in `cache` (an in-memory database if none), so a re-run asks nothing new."""
    from conscience.ground.judge import judge_all
    claims = [p.claim for p in found]
    sims = similarities(claims, embedder)
    answers = {}
    if llm is not None:
        answers = judge_all(cache or sqlite3.connect(":memory:"), claims, llm, q=q, prune=False,
                            progress=progress)["answers"]
    return [{"kind": p.kind, "shown": p.shown, "similarity": s,
             "judge": answers.get((p.claim.person_id, p.claim.chat_kind, p.claim.position))}
            for p, s in zip(found, sims)]


def score(rows: list[dict], *, low: float = LOW, cut: float = SIMILARITY_CUT) -> dict:
    """For each way of deciding — similarity alone at `cut`, the judge alone, and
    both tiers together as `ground` decides — how many false sentences it
    caught, by kind, and how many true ones it rejected."""
    deciders = {
        "similarity alone": lambda r: "unsupported" if r["similarity"] < cut else "supported",
        "both tiers": lambda r: verdict(r["similarity"], r["judge"], low)[0],
    }
    if any(r["judge"] is not None for r in rows):
        deciders["judge alone"] = lambda r: {"no": "unsupported", "yes": "supported"}.get(
            r["judge"], "undecided")
    out = {}
    for name, decide in deciders.items():
        called = [(r, decide(r)) for r in rows]
        false = [c for r, c in called if not r["shown"]]
        true = [c for r, c in called if r["shown"]]
        caught = false.count("unsupported")
        alarms = true.count("unsupported")
        by_kind = {k: (sum(c == "unsupported" for r, c in called if r["kind"] == k),
                       sum(r["kind"] == k for r in rows)) for k in KINDS}
        rate = lambda k, n: k / n if n else math.nan  # noqa: E731
        out[name] = {"caught": (caught, len(false)), "false_alarms": (alarms, len(true)),
                     "undecided": sum(c == "undecided" for _, c in called),
                     "balanced": (rate(caught, len(false)) + 1 - rate(alarms, len(true))) / 2,
                     "by_kind": by_kind}
    return out


def format_score(scored: dict, *, low: float = LOW, cut: float = SIMILARITY_CUT) -> str:
    pct = lambda x: f"{100 * x:.0f}%"  # noqa: E731
    lines = [f"Planted on the demo's scenes: both tiers reject under {low:.2f} (provisional)"
             f" and the judge decides the rest; similarity alone cut at {cut:.2f}", ""]
    for name, s in scored.items():
        ck, cn = s["caught"]
        fk, fn = s["false_alarms"]
        lo, hi = wilson(ck, cn)
        lines.append(f"{name:<17} caught {ck} of {cn} false sentences ({pct(ck / cn)},"
                     f" 95% interval {pct(lo)}–{pct(hi)}); rejected {fk} of {fn} true ones;"
                     f" balanced {pct(s['balanced'])}"
                     + (f"; {s['undecided']} undecided" if s["undecided"] else ""))
        lines.append("    " + "   ".join(f"{k} {a}/{b}" for k, (a, b) in s["by_kind"].items()))
    lines += ["", "balanced: the mean of catching the false and accepting the true; 50% is a coin flip."]
    return "\n".join(lines)
