"""Compare ways of asking the judge, against your labels. Counts only.

    uv run python scripts/judge_trial.py                         # every variant, every label
    uv run python scripts/judge_trial.py --variants current fair
    uv run python scripts/judge_trial.py --variants think --sample 28

`--sample N` asks about every sentence you said is not shown plus N you said
is shown — for the slow `think` variant. Answers are cached, so a re-run only
asks what it has not. Nothing here changes what `conscience ground` asks; see
conscience/ground/trial.py.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience import netguard  # noqa: E402
from conscience.db import MEMORY_DB, SyncedLocationError, open_memory  # noqa: E402
from conscience.ground import trial  # noqa: E402
from conscience.narrate import llm  # noqa: E402

NO_LABELS = "No labels yet: run `uv run python -m conscience ground --label` first."


def main(argv=None, db: Path = MEMORY_DB, model=None, out=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--variants", nargs="+", choices=list(trial.VARIANTS),
                        default=list(trial.VARIANTS))
    parser.add_argument("--sample", type=int, default=None, metavar="N",
                        help="every 'not shown' label plus N 'shown' ones")
    args = parser.parse_args(argv)
    out = out or sys.stdout
    # open_memory, as every command does: it refuses a cloud-synced folder and keeps
    # the database private. It would also create one, so a missing file is no labels.
    if not Path(db).exists():
        print(NO_LABELS, file=out)
        return 1
    conn = open_memory(db)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'gold_labels'").fetchone():
        print(NO_LABELS, file=out)
        return 1
    model = model or llm.Ollama()
    tick = lambda name, i, n: print(f"  {name}: asking about sentence {i} of {n}…",  # noqa: E731
                                    file=sys.stderr, flush=True)
    results = trial.run(conn, model, args.variants, extra_shown=args.sample, progress=tick)
    print(trial.format_results(results), file=out)
    return 0


if __name__ == "__main__":
    netguard.install()
    try:
        sys.exit(main())
    except (llm.ModelUnavailable, SyncedLocationError) as error:
        print(f"judge_trial: {error}", file=sys.stderr)
        sys.exit(1)
