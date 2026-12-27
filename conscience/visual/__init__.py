# M8: write the graph and timeline page into the data folder. It loads nothing from outside. Your
# whole history is added only with `--messages`.

import fcntl
import json
import os
import re
import secrets
import sqlite3
import stat
from pathlib import Path

PAGE = Path(__file__).parent / "page"
FILES = ("index.html", "view.js", "app.js", "explore.js", "places.js", "globe.js", "earth.js",
         "flight.js", "resize.js", "dock.js", "style.css", "places.css", "globe.css", "flight.css",
         "resize.css", "dock.css")
INDEX_HEAD = "window.CONSCIENCE_MESSAGES = "
DATA_HEAD = "window.CONSCIENCE = "
CHUNK_FILE = re.compile(r"messages-\d{4,}\.js")


class UnsafeDestination(OSError):
    # The page would be written through a link, out of the data folder.
    pass


def has_explorer(folder: Path) -> bool:
    # Whether the owner asked for every message in this page (`--messages`). Their whole history may
    # be written on a yes, so only a complete index with all its chunks counts: any doubt is a no.
    from conscience.visual.explore import chunk_name

    folder = Path(folder)
    try:
        text = (folder / "messages.js").read_bytes().decode("ascii").strip()
        if not (text.startswith(INDEX_HEAD) and text.endswith(";")):
            return False
        index = json.loads(text[len(INDEX_HEAD):-1])
        size, chunks, total = index["chunk"], index["chunks"], index["total"]
        counts = [conversation["count"] for conversation in index["conversations"]]
        return (all(type(n) is int and n >= 0 for n in (size, chunks, total, *counts))
                and size > 0 and chunks == -(-total // size) and sum(counts) == total
                and isinstance(index["generation"], str) and bool(index["generation"])
                and all((folder / chunk_name(n)).is_file() for n in range(chunks)))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return False


def _files(data: dict, index: dict | None, chunks: list, generation: str):
    # (name, bytes) for each file of the page, in the order written, made one at a time. Every
    # exported file carries the generation, so files from two exports can be told apart.
    from conscience.visual.explore import chunk_name

    for name in FILES:
        yield name, (PAGE / name).read_bytes()
    # Chunks before their index, so a page reloaded mid-export finds them all.
    for n, rows in enumerate(chunks):
        yield chunk_name(n), _script(f'window.CONSCIENCE_CHUNK({n}, "{generation}", ', rows, ");\n")
    yield "messages.js", _script(INDEX_HEAD, index and {**index, "generation": generation}, ";\n")
    yield "data.js", _script(DATA_HEAD, {**data, "generation": generation}, ";\n")


def is_current(conn, folder: Path) -> bool:
    # Whether every file in `folder` is what a page written from `conn` now would hold, under the
    # generation this page was saved with. One missing, damaged, left over or from another export: no.
    from conscience.visual import explore, export

    folder = Path(folder)
    try:
        text = (folder / "data.js").read_bytes().decode("ascii").strip()
        if not (text.startswith(DATA_HEAD) and text.endswith(";")):
            return False
        generation = json.loads(text[len(DATA_HEAD):-1])["generation"]
        if not (isinstance(generation, str) and generation):
            return False
        index, chunks = explore.build(conn) if has_explorer(folder) else (None, [])
        saved = {p.name for p in folder.iterdir() if CHUNK_FILE.fullmatch(p.name)}
        if saved != {explore.chunk_name(n) for n in range(len(chunks))}:
            return False
        return all((folder / name).read_bytes() == body
                   for name, body in _files(export.build(conn), index, chunks, generation))
    except (OSError, ValueError, KeyError, TypeError, RecursionError, sqlite3.Error):
        return False


def write(conn, folder: Path, messages: bool = False) -> dict:
    # Write the page into `folder`; returns counts only. It holds message text, so links are refused
    # and every write goes through the opened folder.
    from conscience.db import ensure_local
    from conscience.visual import explore, export

    # Each export has its own id, so a page left open can tell that newer chunks are not its own.
    generation = secrets.token_hex(8)
    data = export.build(conn)
    index, chunks = explore.build(conn) if messages else (None, [])
    contents = dict(_files(data, index, chunks, generation))

    folder = Path(folder)
    if folder.is_symlink():
        raise UnsafeDestination(f"refusing to write the page through a link: {folder} is a link to"
                                f" {os.readlink(folder)}. Remove the link and run this again.")
    expected = folder.resolve()
    ensure_local(expected)
    folder.mkdir(parents=True, exist_ok=True)
    checked = os.stat(expected, follow_symlinks=False)
    dir_fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(dir_fd)
        if (opened.st_dev, opened.st_ino) != (checked.st_dev, checked.st_ino):
            raise UnsafeDestination(f"refusing to write the page: the folder opened is not the folder"
                                    f" checked ({folder} changed in between). Run this again.")
        ensure_local(opened_path(dir_fd))
        os.fchmod(dir_fd, 0o700)
        for name in contents:
            _check(folder, name, dir_fd)
        for name, body in contents.items():
            _put(name, body, dir_fd)
        for name in os.listdir(dir_fd):     # an earlier, larger or opted-in export's chunks
            if CHUNK_FILE.fullmatch(name) and name not in contents:
                os.unlink(name, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    return {**export.counts(data), "explorer": index["total"] if index else None}


def _script(head: str, value, tail: str) -> bytes:
    # A value as a script. ASCII only, so no text can end the statement.
    return (head + json.dumps(value, ensure_ascii=True, separators=(",", ":")) + tail).encode()


def _check(folder: Path, name: str, dir_fd: int) -> None:
    try:
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return
    if stat.S_ISLNK(st.st_mode):
        raise UnsafeDestination(f"refusing to write the page through a link: {folder / name} is a"
                                f" link to {os.readlink(name, dir_fd=dir_fd)}. Remove it and run"
                                " this again.")
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeDestination(f"refusing to write the page: {folder / name} is not a file.")
    if st.st_nlink > 1:
        raise UnsafeDestination(f"refusing to write the page: {folder / name} has another name"
                                " elsewhere (a hard link). Remove it and run this again.")


def opened_path(fd: int) -> Path:
    # Where the open folder `fd` really is (macOS F_GETPATH), links and all resolved.
    raw = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024))
    return Path(os.fsdecode(raw.split(b"\0", 1)[0]))


def _put(name: str, body: bytes, dir_fd: int) -> None:
    # Write `body` to a new owner-only file of this writer's own and move it onto `name`.
    temp = f".{name}.{secrets.token_hex(8)}.writing"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dir_fd)
    try:
        try:                                    # the file object never owns fd: closed once, here
            with os.fdopen(fd, "wb", closefd=False) as out:
                out.write(body)
        finally:
            os.close(fd)
        os.replace(temp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(temp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise


def format_report(counts: dict, folder: Path) -> str:
    return "\n".join([
        f"weeks on the timeline     {counts['weeks']:>6,}",
        f"people                    {counts['people']:>6,}",
        f"places                    {counts['places']:>6,}",
        f"edges                     {counts['edges']:>6,}",
        f"narrations                {counts['narrated']:>6,}   people with one",
        f"sentences                 {counts['sentences']:>6,}   with {counts['citations']:,} citations, each opening its message",
        "",
        (f"messages to explore        {counts['explorer']:>6,}   your whole history, in this folder"
         if counts.get("explorer") is not None else
         "messages to explore            —   not written: add --messages to explore every message"),
        "",
        f"wrote {folder / 'index.html'}",
        "It shows message text: open it yourself (add --open), and keep it where it is.",
    ])
