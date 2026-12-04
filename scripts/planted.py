"""Does the checker catch a made-up sentence? Measured on sentences planted on
the demo history, whose truth is known before anything checks them.

    uv run python scripts/planted.py                     # the judge as `ground` asks it
    uv run python scripts/planted.py --variants current fair think
    uv run python scripts/planted.py --no-judge          # similarity only: no model needed
    uv run python scripts/planted.py --list              # every planted sentence, and its scene

Made-up people only, so everything it prints can be shown. The judge's answers
are cached in ~/Library/Caches/conscience; a re-run asks nothing it has asked.
See conscience/demo/planted.py.
"""

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience import netguard  # noqa: E402
from conscience.demo import planted  # noqa: E402
from conscience.ground import trial  # noqa: E402

# Not personal data: beside the embedding model's cache, not in the data folder.
DEFAULT_CACHE = Path.home() / "Library" / "Caches" / "conscience" / "planted-judgements.db"


def main(argv=None, out=None, embedder=None, model=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--variants", nargs="+", choices=list(trial.VARIANTS), default=["current"])
    parser.add_argument("--no-judge", action="store_true", help="similarity only")
    parser.add_argument("--list", action="store_true", help="print each planted sentence")
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args(argv)
    out = out or sys.stdout
    found = planted.planted()
    if args.list:
        scene = None
        for p in found:
            if p.claim.person_id != scene:
                scene = p.claim.person_id
                print(f"\n{p.claim.shown('    ')}", file=out)
            print(f"  {'TRUE ' if p.shown else 'FALSE'} {p.kind:<13} {p.claim.text}", file=out)
        return 0
    if embedder is None:
        from conscience.retrieve.embed import Embedder
        embedder = Embedder()
    if args.no_judge:
        print(planted.format_score(planted.score(planted.check(found, embedder))), file=out)
        return 0
    if model is None:
        from conscience.narrate import llm
        model = llm.Ollama()
    args.cache.parent.mkdir(parents=True, exist_ok=True)
    cache = sqlite3.connect(args.cache)
    for name in args.variants:
        tick = lambda i, n, name=name: print(f"  {name}: asking about sentence {i} of {n}…",  # noqa: E731
                                             file=sys.stderr, flush=True)
        rows = planted.check(found, embedder, model, q=trial.VARIANTS[name], cache=cache,
                             progress=tick)
        print(f"\n=== judge: {name}", file=out)
        print(planted.format_score(planted.score(rows)), file=out)
    return 0


if __name__ == "__main__":
    netguard.install()
    from conscience.narrate.llm import ModelUnavailable
    try:
        sys.exit(main())
    except ModelUnavailable as error:
        print(f"planted: {error}", file=sys.stderr)
        sys.exit(1)
