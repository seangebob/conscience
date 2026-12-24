"""The visual export must keep its payload in the private data directory."""

import pytest

from conscience import db
from conscience.__main__ import main
from conscience import visual
from conscience.visual import export


@pytest.mark.parametrize("linked_destination", ["visual", "data.js"])
def test_visual_refuses_a_link_into_synced_storage(tmp_path, monkeypatch, linked_destination):
    data = tmp_path / "data"
    data.mkdir()
    synced = tmp_path / "Library" / "CloudStorage" / "fixture"
    synced.mkdir(parents=True)
    target = synced / "data.js"
    target.write_text("unrelated fixture contents")
    visual = data / "visual"
    if linked_destination == "visual":
        visual.symlink_to(synced, target_is_directory=True)
    else:
        visual.mkdir()
        (visual / "data.js").symlink_to(target)

    monkeypatch.setattr(db, "DATA_DIR", data)
    monkeypatch.setattr(db, "MEMORY_DB", data / "memory.db")
    monkeypatch.setattr(export, "build", lambda _: {
        "weeks": 0, "nodes": [], "edges": [], "fixture": "synthetic private payload",
    })

    status = main(["visual"])

    assert target.read_text() == "unrelated fixture contents"
    assert set(synced.iterdir()) == {target}
    assert status != 0


@pytest.fixture
def cli_data(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(db, "DATA_DIR", data)
    monkeypatch.setattr(db, "MEMORY_DB", data / "memory.db")
    monkeypatch.setattr(export, "build", lambda _: {
        "weeks": 0, "nodes": [], "edges": [], "fixture": "synthetic private payload",
    })
    return data


@pytest.mark.parametrize("name", ["visual", "index.html", "app.js", "explore.js", "style.css",
                                  "data.js", "messages.js"])
def test_any_link_is_refused_even_to_a_local_folder(tmp_path, cli_data, capsys, name):
    """Not only synced storage: the page stays in the data folder, full stop."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = elsewhere / name
    target.write_text("unrelated")
    visual = cli_data / "visual"
    if name == "visual":
        visual.symlink_to(elsewhere, target_is_directory=True)
    else:
        visual.mkdir()
        (visual / name).symlink_to(target)

    assert main(["visual"]) == 1
    assert target.read_text() == "unrelated"
    assert sorted(p.name for p in elsewhere.iterdir()) == [name]
    err = capsys.readouterr().err
    assert "is a link to" in err and str(elsewhere) in err and "synthetic" not in err
    if name != "visual":            # checked before anything is written
        assert sorted(p.name for p in visual.iterdir()) == [name]


def test_a_hard_link_is_refused(tmp_path, cli_data, capsys):
    outside = tmp_path / "outside.js"
    outside.write_text("unrelated")
    visual = cli_data / "visual"
    visual.mkdir()
    (visual / "data.js").hardlink_to(outside)

    assert main(["visual"]) == 1
    assert outside.read_text() == "unrelated"
    assert "hard link" in capsys.readouterr().err


def test_a_folder_where_a_file_should_be_is_refused(cli_data, capsys):
    (cli_data / "visual" / "data.js").mkdir(parents=True)
    assert main(["visual"]) == 1
    assert "is not a file" in capsys.readouterr().err


def test_a_repeat_export_replaces_the_files_and_stays_owner_only(cli_data):
    import stat
    assert main(["visual"]) == 0
    visual = cli_data / "visual"
    (visual / "data.js").chmod(0o644)
    assert main(["visual"]) == 0
    assert sorted(p.name for p in visual.iterdir()) == ["app.js", "data.js", "explore.js", "index.html", "messages.js", "style.css"]
    assert stat.S_IMODE(visual.stat().st_mode) == 0o700
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in visual.iterdir())
    assert "synthetic private payload" in (visual / "data.js").read_text()


def test_write_itself_refuses_a_real_folder_in_synced_storage(tmp_path, monkeypatch):
    """write() is called directly too (the demo, tests), not only by the command."""
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})
    synced = tmp_path / "Library" / "CloudStorage" / "fixture" / "visual"
    with pytest.raises(db.SyncedLocationError):
        visual.write(None, synced)
    assert not synced.exists()


@pytest.mark.parametrize("where, moment, refusal", [
    # swapped between the check and the open: not the folder checked
    ("Library/CloudStorage/fixture", "open", visual.UnsafeDestination),
    ("elsewhere", "open", visual.UnsafeDestination),
    # swapped before the folder's identity is taken: the open folder is synced
    ("Library/CloudStorage/fixture", "stat", db.SyncedLocationError),
])
def test_a_parent_swapped_for_a_link_after_the_check_is_caught(tmp_path, monkeypatch, where,
                                                                moment, refusal):
    """O_NOFOLLOW guards only the last name, so a parent replaced by a link
    after the path was checked must be caught by checking the folder opened."""
    import os
    data = tmp_path / "data"
    (data / "visual").mkdir(parents=True)
    synced = tmp_path / where
    (synced / "visual").mkdir(parents=True)
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})
    real, swapped = getattr(os, moment), []

    def swap_first(path, *args, **kwargs):
        if str(path) == str(data / "visual") and not swapped:
            data.rename(tmp_path / "data-moved")
            data.symlink_to(synced, target_is_directory=True)
            swapped.append(True)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, moment, swap_first)
    with pytest.raises(refusal):
        visual.write(None, data / "visual")
    assert swapped and list((synced / "visual").iterdir()) == []


def test_overlapping_exports_each_publish_their_own_page(tmp_path, monkeypatch):
    """A second export that runs while the first is mid-write (here, from inside
    the first's last move) must not take over or delete the first's file."""
    import os
    payloads = iter(["first", "second"])
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": [],
                                                     "who": next(payloads)})
    folder = tmp_path / "visual"
    real_replace, nested = os.replace, []

    def replace(src, dst, *args, **kwargs):
        if dst == "data.js" and not nested:
            nested.append(True)
            visual.write(None, folder)            # the second export, start to finish
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    visual.write(None, folder)                    # the first: must not raise
    assert '"who":"first"' in (folder / "data.js").read_text()
    assert sorted(p.name for p in folder.iterdir()) == ["app.js", "data.js", "explore.js", "index.html", "messages.js", "style.css"]


def test_a_failed_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})
    real_replace = os.replace

    def fail_on_data(src, dst, *args, **kwargs):
        if dst == "data.js":
            raise OSError("disk full")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "replace", fail_on_data)
    folder = tmp_path / "visual"
    with pytest.raises(OSError, match="disk full"):
        visual.write(None, folder)
    assert not [p.name for p in folder.iterdir() if p.name.startswith(".")]


def test_a_different_folder_at_an_equal_looking_path_is_refused(tmp_path, monkeypatch):
    """Paths can't say whether two folders are one (on a case-sensitive volume,
    Visual and visual are two): the opened folder must be the very one checked,
    same device and inode, whatever its path looks like."""
    import os
    folder = tmp_path / "data" / "visual"
    folder.mkdir(parents=True)
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})
    real_open, swapped = os.open, []

    def swap_then_open(path, *args, **kwargs):
        if str(path) == str(folder) and not swapped:
            folder.rename(tmp_path / "data" / "checked")
            folder.mkdir()                        # same path, another folder
            swapped.append(True)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", swap_then_open)
    with pytest.raises(visual.UnsafeDestination, match="not the folder"):
        visual.write(None, folder)
    assert swapped and list(folder.iterdir()) == [] and list((tmp_path / "data" / "checked").iterdir()) == []


def test_a_file_that_cannot_be_wrapped_is_closed_and_removed(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})
    opened, real_open = [], os.open

    def record_open(path, flags, *args, **kwargs):
        fd = real_open(path, flags, *args, **kwargs)
        if str(path).endswith(".writing"):
            st = os.fstat(fd)
            opened.append((fd, st.st_dev, st.st_ino))
        return fd

    def refuse(fd, *args, **kwargs):
        raise MemoryError("no room for the file object")

    monkeypatch.setattr(os, "open", record_open)
    monkeypatch.setattr(os, "fdopen", refuse)
    folder = tmp_path / "visual"
    with pytest.raises(MemoryError):
        visual.write(None, folder)
    assert opened
    for fd, dev, ino in opened:                   # closed, or reused for something else
        try:
            st = os.fstat(fd)
        except OSError:
            continue
        assert (st.st_dev, st.st_ino) != (dev, ino), "the temporary file was left open"
    assert not [p.name for p in folder.iterdir() if p.name.startswith(".")]


def test_a_late_wrapping_failure_closes_once_and_keeps_the_real_error(tmp_path, monkeypatch):
    """fdopen() can fail after its file object already owns the descriptor and
    has closed it: closing it again would raise EBADF (hiding the real error),
    or close a descriptor something else has since been given."""
    import io
    import os
    monkeypatch.setattr(export, "build", lambda _: {"weeks": 0, "nodes": [], "edges": []})

    def late_failure(fd, mode="r", *args, closefd=True, **kwargs):
        io.open(fd, mode, closefd=closefd).close()    # owned, then closed, as a failing wrap does
        raise MemoryError("no room for the buffer")

    monkeypatch.setattr(os, "fdopen", late_failure)
    folder = tmp_path / "visual"
    with pytest.raises(MemoryError, match="no room for the buffer"):
        visual.write(None, folder)
    assert not [p.name for p in folder.iterdir() if p.name.startswith(".")]
