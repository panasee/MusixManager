import shutil
import sqlite3
from pathlib import Path

import mutagen
import numpy as np
import pytest
import soundfile as sf

from music_manager import Library, LibraryError
from music_manager.naming import stem


def audio(path, title, artist="", length=2000):
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, np.zeros(length), 8000)
    tags = mutagen.File(path, easy=True)
    if title:
        tags["title"] = title
    if artist:
        tags["artist"] = artist
    tags.save()
    return path.read_bytes()


def test_auto_scan_tags_and_collisions(tmp_path):
    root = tmp_path / "library"
    sub = root / "album"
    original = audio(sub / "001.flac", "歌曲", "甲 / 乙")
    audio(sub / "002.flac", "", "歌手", 2200)
    audio(root / "003.flac", "独奏")
    collision = sub / "歌曲 - 甲 _ 乙.flac"
    existing = audio(collision, "", length=2400)
    with Library(tmp_path / "db.sqlite", initialize=True) as lib:
        assert lib.scan(root, rename_new=True)["renamed"] == 2
        assert (sub / "歌曲 - 甲 _ 乙 (2).flac").read_bytes() == original
        assert collision.read_bytes() == existing
        assert (sub / "002.flac").exists()
        assert (root / "独奏.flac").exists()
        assert lib.scan(root, rename_new=True)["skipped"] == 4
        assert lib.scan(root, verify=True, rename_new=True)["renamed"] == 0
        assert all(
            Path(r["root"]) == root for r in lib.db.execute("SELECT root FROM sources")
        )


def test_inbox_rename_then_edit_and_rescan(tmp_path):
    root = tmp_path / "library"
    audio(root / "old.flac", "旧歌", "甲")
    src = tmp_path / "inbox" / "album"
    data = audio(src / "random.flac", "原名", "乙")
    with Library(tmp_path / "db.sqlite", initialize=True) as lib:
        lib.scan(root)
        lib.scan_inbox(rename_new=True)
        assert (root / "old.flac").exists()
        assert (src / "原名 - 乙.flac").exists()
        key = next(s["song_id"] for s in lib.songs() if s["title"] == "原名")
        pid = lib.create("收藏")
        lib.organize(pid, {key: lib.pending()[key]}, dry_run=False)
        old = lib.playlist(pid)["tracks"][0]
        edit = ("新歌名", "新歌手")
        preview = lib.name_tracks([key], edit=edit)
        assert Path(old["path"]).exists()
        lib.name_tracks([key], edit=edit, plan=preview["plan"])
        lib.scan(root, verify=True, rename_new=True)
        song = lib.playlist(pid)["tracks"][0]
        path = root / "新歌名 - 新歌手.flac"
        assert song == {**old, "title": edit[0], "artist": edit[1], "path": str(path)}
        assert path.read_bytes() == data
        assert not Path(old["path"]).exists()
        assert lib.name_tracks([key])["paths"] == []


def test_preview_conflict_and_rollback(tmp_path):
    root = tmp_path / "audio"
    original = root / "random.flac"
    data = audio(original, "歌", "人")
    other = root / "copy.flac"
    shutil.copyfile(original, other)
    with Library(tmp_path / "db.sqlite", initialize=True) as lib:
        lib.scan(root)
        ids = [lib.songs()[0]["song_id"]]
        preview = lib.name_tracks(ids)
        assert len(preview["paths"]) == 2
        target = root / "歌 - 人.flac"
        target.write_bytes(b"occupied")
        with pytest.raises(LibraryError):
            lib.name_tracks(ids, plan=preview["plan"])
        assert target.read_bytes() == b"occupied"
        lib.db.execute("""CREATE TEMP TRIGGER reject BEFORE UPDATE ON sources
                         BEGIN SELECT RAISE(ABORT,'failed'); END""")
        edit = ("new", "singer")
        with pytest.raises(sqlite3.IntegrityError):
            lib.name_tracks(
                ids, edit=edit, plan=lib.name_tracks(ids, edit=edit)["plan"]
            )
        assert lib.songs()[0]["title"] == "歌"
        assert original.read_bytes() == other.read_bytes() == data
        assert not (root / "new - singer.flac").exists()


def test_windows_names():
    assert stem("CON", "") == "_CON"
    assert stem("A:B", "甲/乙") == "A_B - 甲_乙"
    with pytest.raises(LibraryError):
        stem("  ", "X")
