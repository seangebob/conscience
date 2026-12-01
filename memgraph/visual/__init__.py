"""M8: the graph and the timeline, as a page that opens from disk.

`memgraph visual` writes four files into the data folder: the page, its
script and style (copied from page/ here) and data.js, the export. The page
loads nothing else — no library, no font, no server, not even on loopback —
so it opens with wifi off and cannot reach anything with it on. It shows
message text, so it lives with the data: owner-only, never cloud-synced,
never in the repo.
"""

import json
import os
import shutil
from pathlib import Path

PAGE = Path(__file__).parent / "page"
FILES = ("index.html", "app.js", "style.css")


def write(conn, folder: Path) -> dict:
    """Export memory.db and write the page into `folder`. Returns counts only."""
    from memgraph.visual import export

    data = export.build(conn)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(folder, 0o700)
    for name in FILES:
        shutil.copyfile(PAGE / name, folder / name)
    payload = "window.MEMGRAPH = " + json.dumps(data, ensure_ascii=True, separators=(",", ":")) + ";\n"
    (folder / "data.js").write_text(payload)
    for name in (*FILES, "data.js"):
        os.chmod(folder / name, 0o600)
    return export.counts(data)


def format_report(counts: dict, folder: Path) -> str:
    return "\n".join([
        f"weeks on the timeline     {counts['weeks']:>6,}",
        f"people                    {counts['people']:>6,}",
        f"places                    {counts['places']:>6,}",
        f"edges                     {counts['edges']:>6,}",
        f"narrations                {counts['narrated']:>6,}   people with one",
        f"sentences                 {counts['sentences']:>6,}   with {counts['citations']:,} citations, each opening its message",
        "",
        f"wrote {folder / 'index.html'}",
        "It shows message text: open it yourself (add --open), and keep it where it is.",
    ])
