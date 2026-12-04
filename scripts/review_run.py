"""Everything the models were asked and answered, in one file to read.

    uv run python scripts/review_run.py                  # judge's answers hidden until labelling is done
    uv run python scripts/review_run.py --show-verdicts  # show them anyway

For each narrated relationship: the exact prompt the narrator was sent, the
sentences it kept (with their citation numbers) and the lines it wrote and was
refused, then every yes/no question the judge was asked about those sentences
— the same sentence and messages `ground --label` showed you — with your own
label under each. A sentence the judge was not asked about (no model when
`ground` ran) has no question here: it was never put.

Holds names, messages and what a model wrote about them, so it is written to
your private data folder (owner-only, never in a cloud-synced folder), not
printed and not put in the repo. Only the path and counts are printed.

While any sentence is unlabelled, the judge's answers and the verdicts stay
out of the file: seeing them first would pull your remaining labels toward
them, and the agreement M7 measures would partly be the verifier agreeing
with itself. The questions themselves are shown — they are only the sentence
and its cited messages, what labelling shows you anyway.
"""

import argparse
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience import netguard  # noqa: E402
from conscience.db import MEMORY_DB, ensure_local  # noqa: E402
from conscience.ground import gold, judge as judges  # noqa: E402
from conscience.ground.evidence import claims as load_claims  # noqa: E402
from conscience.narrate.parse import PREAMBLE  # noqa: E402
from conscience.narrate.prompt import SYSTEM, build  # noqa: E402
from conscience.signal.display import _who  # noqa: E402

WHY = {"uncited": "no citation", "unknown_citation": "cited a number it was not shown",
       "malformed": "not one cited statement", "preamble": "a heading"}


def _has(conn, name):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone())


def _place(c) -> tuple:
    """Where a sentence is: its relationship and position, as gold.matching keys it."""
    return (c.person_id, c.chat_kind, c.position)


def render(conn: sqlite3.Connection, show_verdicts: bool) -> tuple[str, dict]:
    found = load_claims(conn)
    # Read-only: each sentence's label, matched on the evidence it was given on
    # (two sentences can share a key and show different messages), and the rest.
    given = gold.matching(conn, found)
    again = gold.sort(conn, found)["review"]
    labelled = sum(_place(c) in given for c in found)
    checks = {(p, k, pos): (s, j, v) for p, k, pos, s, j, v in conn.execute(
        "SELECT person_id, chat_kind, position, similarity, judge, verdict FROM claim_checks")} \
        if _has(conn, "claim_checks") else {}
    reveal = show_verdicts or (found and labelled == len(found))

    out = ["# Narration and judging, everything asked and answered", ""]
    if checks and not reveal:
        out += [f"> The judge's answers and the verdicts are hidden: {labelled} of {len(found)}"
                " sentences are labelled. Finish labelling first, or pass `--show-verdicts`.", ""]
    out += ["## The narrator's rules (the same for every relationship)", "", "```", SYSTEM, "```",
            "", "## The judge's rules (the same for every question)", "", "```", judges.SYSTEM,
            "```", ""]
    by_rel: dict = {}
    for c in found:
        by_rel.setdefault((c.person_id, c.chat_kind), []).append(c)
    counts = {"relationships": 0, "sentences": 0, "refused": 0, "questions": 0}
    for pid, kind, digest, attempts in conn.execute(
            "SELECT person_id, chat_kind, prompt_digest, attempts FROM narrations"
            " ORDER BY person_id, chat_kind").fetchall():
        counts["relationships"] += 1
        p = build(conn, pid, kind)
        same = "exactly as sent" if p and p.digest == digest else \
            "rebuilt now — it has CHANGED since it was narrated"
        out += ["---", "", f"## {_who(conn, pid)} — {kind}", "",
                f"### Prompt ({same})", "", "```", p.user if p else "(no selection now)", "```", ""]
        mine = by_rel.get((pid, kind), [])
        out += [f"### Kept sentences ({len(mine)})", ""]
        for c in mine:
            numbers = ", ".join(str(x.number) for x in c.cited)
            out.append(f"{c.position + 1}. {c.text} [{numbers}]")
        counts["sentences"] += len(mine)
        refused = conn.execute(
            "SELECT attempt, text, reason FROM claim_rejections WHERE person_id = ?"
            " AND chat_kind = ? AND reason != ? ORDER BY attempt, line_number",
            (pid, kind, PREAMBLE)).fetchall()
        if refused:
            out += ["", f"### Written and refused ({len(refused)})", ""]
            for attempt, text, reason in refused:
                where = f"attempt {attempt + 1}, " if attempts > 1 else ""
                out.append(f"- ({where}{WHY.get(reason, reason)}) {text}")
            counts["refused"] += len(refused)
        # Only what the judge was asked: with no model when ground ran, nothing was.
        asked = [c for c in mine
                 if (checks.get((c.person_id, c.chat_kind, c.position)) or (0, None))[1]]
        if asked:
            out += ["", "### Questions put to the judge", ""]
            for c in asked:
                at = checks.get((c.person_id, c.chat_kind, c.position))
                out += [f"**Sentence {c.position + 1}**", "", "```", judges.question(c), "```"]
                # Your own answer is always shown: it cannot sway itself. The
                # judge's stays hidden until labelling is done.
                mark = {"supported": "y — the messages show it",
                        "unsupported": "n — they do not"}.get(given.get(_place(c)))
                yours = f"your label **{mark}**" if mark else \
                    "your label: to give again (its messages read differently now)" \
                    if c.key in again else \
                    "your label: none yet (not reached, or skipped — skips are not saved)"
                if at and reveal:
                    sim, answer, verdict = at
                    out.append(f"judge: **{answer or 'not asked'}** · similarity {sim:.2f}"
                               f" · verdict **{verdict}** · {yours}")
                else:
                    out.append(yours)
                out.append("")
                counts["questions"] += 1
        out.append("")
    counts.update(labelled=labelled, total=len(found), revealed=bool(checks and reveal))
    return "\n".join(out), counts


def main(argv=None, db: Path = MEMORY_DB, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--show-verdicts", action="store_true",
                        help="include the judge's answers even before labelling is finished")
    parser.add_argument("--out", type=Path, default=None, help="where to write it")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    if not Path(db).exists():
        print("No memory.db yet: run the pipeline up to `conscience narrate` first.", file=out)
        return 1
    conn = sqlite3.connect(f"{Path(db).resolve().as_uri()}?mode=ro", uri=True)
    if not _has(conn, "narrations"):
        print("Nothing narrated yet: run `uv run python -m conscience narrate` first.", file=out)
        return 1
    text, n = render(conn, args.show_verdicts)
    target = args.out or Path(db).parent / "review.md"
    ensure_local(target.parent)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"Wrote {target}", file=out)
    print(f"  {n['relationships']} prompts, {n['sentences']} kept sentences, {n['refused']} refused"
          f" lines, {n['questions']} judge questions", file=out)
    if n["questions"]:
        print("  judge's answers: " + ("shown" if n["revealed"] else
              f"hidden until labelling is done ({n['labelled']} of {n['total']} labelled)"), file=out)
    # `open -a`, not `code`: VS Code's shell command is an optional install.
    print(f"It holds message text: open it yourself, e.g. `open -a \"Visual Studio Code\""
          f" \"{target}\"` (or `open -t` for TextEdit).", file=out)
    return 0


if __name__ == "__main__":
    netguard.install()
    sys.exit(main())
