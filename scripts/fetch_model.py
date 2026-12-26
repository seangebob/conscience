# Downloads the pinned embedding model. Run once: uv run python scripts/fetch_model.py. Sends
# nothing about you.

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conscience.retrieve.model import FILES, digest, local, model_path, url  # noqa: E402


def fetch(name: str, size: int, sha: str) -> str:
    dest = local(name)
    if dest.exists() and dest.stat().st_size == size and digest(dest) == sha:
        return "already present, verified"
    part = dest.with_name(dest.name + ".part")
    part.unlink(missing_ok=True)
    # curl, not urllib: python.org's Python has no certificates until they are installed. The hash
    # is the check that matters.
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--retry", "3", "--output", str(part), url(name)], check=True)
    got = part.stat().st_size
    if got != size or digest(part) != sha:
        part.unlink()
        raise SystemExit(f"fetch_model: {name} arrived as {got:,} bytes that do not match the"
                         " pinned hash — nothing was installed. Try again; if it persists,"
                         " the pin in conscience/retrieve/model.py needs looking at.")
    part.chmod(0o444)
    if dest.exists():
        dest.chmod(0o644)
    part.replace(dest)
    return f"downloaded {size / 1e6:.1f} MB, verified"


def main() -> int:
    model_path().mkdir(parents=True, exist_ok=True)
    for name, (size, sha) in FILES.items():
        print(f"{name:<18} {fetch(name, size, sha)}")
    print(f"\nmodel ready in {model_path()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
