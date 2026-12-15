import shutil
import sqlite3
import wave
from pathlib import Path

import pytest

from music_manager import Library, inbox
from music_manager.errors import LibraryError


def audio(path, samples):
    path.parent.mkdir(exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setparams((1, 2, 8000, 0, "NONE", ""))
        output.writeframes(bytes(samples * 2))
    return path


@pytest.fixture
def pair(tmp_path):
    dest = tmp_path / "library"
    src = tmp_path / "inbox"
    src.mkdir()
    audio(dest / "old.wav", 100)
    with Library(tmp_path / "test.db", initialize=True) as lib:
        lib.scan(dest)
        yield lib, src, dest, lib.create("收藏")


def test_pending_union_and_assignment(pair):
    lib, src, dest, pid = pair
    old = lib.songs()[0]["song_id"]
    lib.add(pid, [old])
    lib.scan(audio(dest.parent / "other" / "outside.wav", 50).parent)
    assert not lib.pending()
    same = src / "old.wav"
    shutil.copyfile(dest / "old.wav", same)
    added = audio(src / "album" / "new.wav", 200)
    local = audio(dest / "local.wav", 300)
    unchanged = (local.read_bytes(), local.stat().st_ino, local.stat().st_mtime_ns)
    assert str(added.parent) in lib.scan_inbox()
    keys = {row["title"]: row["song_id"] for row in lib.songs()}
    pending = lib.pending()
    assert set(pending) == {old, keys["new"], keys["local"]}
    assert len(lib.organize(pid, pending)) == 2
    assert same.exists() and added.exists()
    result = lib.organize(pid, pending, dry_run=False)
    assert (result["inserted"], result["skipped"], result["moved"]) == (2, 1, 2)
    assert not same.exists() and not added.exists()
    assert (dest / "old (2).wav").read_bytes() == (dest / "old.wav").read_bytes()
    assert (
        local.read_bytes(),
        local.stat().st_ino,
        local.stat().st_mtime_ns,
    ) == unchanged
    assert not lib.pending()
    lib.scan_inbox()
    assert not lib.pending()
    assert all(Path(t["path"]).parent == dest for t in lib.playlist(pid)["tracks"])
    lib.undo(result["operation_id"])
    assert set(lib.pending()) == {keys["new"], keys["local"]}
    assert (dest / "new.wav").exists() and not added.exists()
    lib.delete(pid)
    assert old in lib.pending()


def test_multiple_inbox_files_preserve_every_copy(pair):
    lib, src, dest, pid = pair
    first = audio(src / "a" / "old.wav", 400)
    second = audio(src / "b" / "old.wav", 400)
    lib.scan_inbox()
    selected = {k: v for k, v in lib.pending().items() if len(v) == 2}
    data = first.read_bytes()
    lib.organize(pid, selected, dry_run=False)
    assert not first.exists() and not second.exists()
    assert len(lib.playlist(pid)["tracks"]) == 1
    assert (dest / "old.wav").read_bytes() != data
    for i in (2, 3):
        assert (dest / f"old ({i}).wav").read_bytes() == data


def test_changed_or_removed_source(pair):
    lib, src, dest, pid = pair
    path = audio(src / "new.wav", 600)
    lib.scan_inbox()
    selected = lib.pending()
    audio(path, 900)
    with pytest.raises(LibraryError):
        lib.organize(pid, selected, dry_run=False)
    assert path.exists() and not (dest / path.name).exists()
    lib.scan_inbox()
    with pytest.raises(LibraryError):
        lib.organize(pid, selected, dry_run=False)
    path.rename(src.parent / path.name)
    lib.scan_inbox()
    assert len(lib.pending()) == 1
    assert not lib.playlist(pid)["tracks"]


def test_collision_during_second_move_rolls_back(pair, monkeypatch):
    lib, src, dest, pid = pair
    one = audio(src / "1.wav", 110)
    two = audio(src / "2.wav", 120)
    lib.scan_inbox()
    original = inbox.rename_exclusive

    def race(path, target):
        if path == two:
            target.write_bytes(b"another file")
        original(path, target)

    monkeypatch.setattr(inbox, "rename_exclusive", race)
    with pytest.raises(FileExistsError):
        lib.organize(pid, lib.pending(), dry_run=False)
    assert one.exists() and two.exists()
    assert not (dest / one.name).exists()
    assert (dest / two.name).read_bytes() == b"another file"
    assert not lib.playlist(pid)["tracks"] and len(lib.pending()) == 3


def test_database_failure_after_rename_restores_original(pair):
    lib, src, dest, pid = pair
    path = audio(src / "sample.wav", 200)
    lib.scan_inbox()
    lib.db.execute("""CREATE TEMP TRIGGER reject BEFORE UPDATE ON sources
                      BEGIN SELECT RAISE(ABORT, 'failed'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        lib.organize(None, lib.pending(), new_name="临时", dry_run=False)
    assert path.exists() and not (dest / path.name).exists()
    assert lib.playlists() == [{"id": pid, "name": "收藏", "total": 0}]
    assert len(lib.pending()) == 2


def test_destination_replaced_by_link(pair):
    lib, src, dest, pid = pair
    path = audio(src / "sample.wav", 200)
    lib.scan_inbox()
    selection = {k: v for k, v in lib.pending().items() if v[0]["path"] == str(path)}
    outside = dest.rename(dest.parent / "outside")
    dest.symlink_to(outside, target_is_directory=True)
    with pytest.raises(LibraryError):
        lib.organize(pid, selection, dry_run=False)
    assert path.exists() and not (outside / path.name).exists()
    assert not lib.playlist(pid)["tracks"]
