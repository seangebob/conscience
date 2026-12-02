"""The recorded workflow requires a pinned model beyond a responsive server."""

import os
import subprocess
import sys
from pathlib import Path
from textwrap import dedent


ROOT = Path(__file__).resolve().parents[1]

# Replace the watched command with the demo driver's real stage selection.
# All paths under the driver point to the fixture, even if the shell supplies
# its usual data-directory argument.
UV_STUB = dedent("""\
    exec "$DEMO_TEST_PYTHON" - "$@" <<'PY'
    import os
    import subprocess
    import sys
    from scripts import demo

    if "scripts/demo.py" not in sys.argv:
        sys.exit(1)
    args = sys.argv[sys.argv.index("scripts/demo.py") + 1:]
    args[args.index("--dir") + 1] = os.environ["DEMO_TEST_DIR"]
    demo.model_ready = lambda: False

    real_run = subprocess.run

    def stand_in(command, **kwargs):
        if command[1:3] == ["-m", "memgraph"]:
            return subprocess.CompletedProcess(command, 0)
        return real_run(command, **kwargs)

    demo.subprocess.run = stand_in
    sys.exit(demo.main(args))
    PY
""")


def test_offline_demo_fails_when_version_responds_but_pinned_model_is_missing(tmp_path):
    commands = {
        "networksetup": "exit 0",
        "route": "exit 1",
        "ping": "exit 1",
        "curl": """case "$*" in
          */api/tags*) echo '{"models":[]}' ;;
          *) echo '{"version":"fixture"}' ;;
        esac""",
        "uv": UV_STUB,
    }
    for name, command in commands.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/sh\n{command}\n")
        stub.chmod(0o700)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}:/usr/bin:/bin",
        "DEMO_TEST_PYTHON": sys.executable,
        "DEMO_TEST_DIR": str(tmp_path / "demo"),
        "MEMGRAPH_NO_OPEN": "1",
    }

    result = subprocess.run(
        ["bash", str(ROOT / "scripts/offline_demo.sh")],
        env=env, capture_output=True, text=True, timeout=20,
    )

    assert result.returncode != 0, result.stdout + result.stderr
