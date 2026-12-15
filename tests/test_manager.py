import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import mutagen
import numpy as np
import pytest
import soundfile as sf
from mutagen import MutagenError
from mutagen.easyid3 import EasyID3

from music_manager import Library


def test_id3_prefixed_ogg(tmp_path):
    path = tmp_path / "wrapped.mp3"
    sf.write(path, np.zeros(4410), 44100, format="OGG", subtype="VORBIS")
    tags = EasyID3()
    tags["title"] = "Wrapped"
    tags.save(path)
    before = path.read_bytes()
    with Library(tmp_path / "test.db", initialize=True) as lib:
        lib.scan(tmp_path)
        (song,) = lib.songs()
        assert song["title"] == "Wrapped"
        assert song["format"] == "ogg"
        assert song["duration"] == pytest.approx(0.1)
    assert path.read_bytes() == before


def make(path, title, artist):
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, np.zeros(4410), 44100)
    tags = mutagen.File(path, easy=True)
    tags["title"] = title
    tags["artist"] = artist
    tags["album"] = "合集"
    tags.save()


@pytest.fixture
def music(tmp_path):
    root = tmp_path / "music"
    make(root / "disc" / "one.flac", "同名", "甲")
    make(root / "two.mp3", "同名", "乙")
    return root


@pytest.fixture
def lib(tmp_path, music):
    with Library(tmp_path / "test.db", initialize=True) as db:
        assert db.scan(music)["new_songs"] == 2
        yield db


def test_schema(tmp_path):
    p = tmp_path / "test.db"
    with pytest.raises(sqlite3.Error):
        Library(p)
    assert not p.exists()
    with Library(p, initialize=True) as db:
        assert db.db.execute("PRAGMA user_version").fetchone()[0] == 2
        db.db.execute("PRAGMA user_version=9")
    with pytest.raises(ValueError):
        Library(p, initialize=True)


def test_scan(tmp_path, music):
    originals = {
        p: (p.read_bytes(), p.stat().st_mtime_ns)
        for p in music.rglob("*")
        if p.is_file()
    }
    with Library(tmp_path / "music.db", initialize=True) as db:
        db.scan(music)
        assert db.scan(music)["skipped"] == 2
        assert db.scan(music, verify=True)["hashed"] == 2
        assert all(
            (p.read_bytes(), p.stat().st_mtime_ns) == v for p, v in originals.items()
        )
        rows = db.songs()
        assert {r["artist"] for r in rows} == {"甲", "乙"}
        assert all(r["duration"] > 0 and r["album"] == "合集" for r in rows)
        src = Path(rows[0]["path"])
        dest = src.rename(music / ("renamed" + src.suffix))
        shutil.copyfile(dest, music / ("copy" + src.suffix))
        assert db.scan(music)["missing"] == 1
        matches = [r for r in db.songs() if r["song_id"] == rows[0]["song_id"]]
        assert len(matches) == 3 and sum(r["available"] for r in matches) == 2
        make(dest, "不同", "丙")
        assert db.scan(music)["new_songs"] == 1


def test_scan_error(lib, music):
    old = lib.songs()
    (music / "two.mp3").unlink()
    (music / "bad.flac").write_bytes(b"not music")
    with pytest.raises((ValueError, MutagenError)):
        lib.scan(music)
    assert old == lib.songs()


def test_members(lib, tmp_path):
    pid = lib.create("一")
    lib.rename(pid, "新")
    ids = [s["song_id"] for s in lib.songs()]
    lib.add(pid, ids)
    old = lib.playlist(pid)
    assert old["name"] == "新"
    with pytest.raises(ValueError):
        lib.reorder(pid, ids[:1])
    with pytest.raises(sqlite3.IntegrityError):
        lib.add(pid, ["unknown"])
    assert lib.playlist(pid) == old
    lib.reorder(pid, ids[::-1])
    assert lib.playlist(pid)["tracks"][0]["song_id"] == ids[1]
    assert [
        (t["song_id"], t["added_at"])
        for t in lib.playlist(pid, order="added")["tracks"]
    ] == [(t["song_id"], t["added_at"]) for t in old["tracks"]]
    lib.remove(pid, ids[:1])
    backup = tmp_path / "backup.db"
    lib.backup(backup)
    with pytest.raises(FileExistsError):
        lib.backup(backup)
    lib.delete(pid)
    assert not lib.playlists()
    with Library(backup) as restored:
        assert restored.playlists() == [{"id": pid, "name": "新", "total": 1}]
        assert restored.playlist(pid)["tracks"][0]["position"] == 0


def test_reports(lib, tmp_path):
    pid = lib.create("test")
    lib.add(pid, [lib.songs()[0]["song_id"]])
    before = lib.playlist(pid)
    src = tmp_path / "a.json"
    src.write_text(
        json.dumps(
            [
                {"title": "同名"},
                {"title": "无"},
                {"title": "同名", "artist": "甲"},
                {"title": "同名", "artist": "甲"},
            ]
        )
    )
    report = lib.import_playlist(pid, src, dry_run=False)
    assert not report["applied"]
    assert [
        report[k][0]["row"] for k in ["ambiguous", "unmatched", "matched", "duplicates"]
    ] == [1, 2, 3, 4]
    assert lib.playlist(pid) == before


def test_exchange(lib, tmp_path):
    pid = lib.create("test")
    src = tmp_path / "external.csv"
    src.write_text("title,artist\n同名,乙\n同名,甲\n", encoding="utf-8-sig")
    preview = lib.import_playlist(pid, src)
    assert len(preview["matched"]) == 2
    assert not lib.playlist(pid)["tracks"]
    assert lib.import_playlist(pid, src, dry_run=False, plan=preview["plan"])["applied"]
    tracks = lib.playlist(pid)["tracks"]
    assert [t["artist"] for t in tracks] == ["乙", "甲"]
    for fmt in ("json", "csv", "m3u8"):
        path = tmp_path / ("out." + fmt)
        lib.export(pid, path)
        with pytest.raises(FileExistsError):
            lib.export(pid, path)
        if fmt == "m3u8":
            assert path.read_text(encoding="utf8").splitlines() == ["#EXTM3U"] + [
                t["path"] for t in tracks
            ]
        else:
            other = lib.create(fmt)
            plan = lib.import_playlist(other, path)["plan"]
            lib.import_playlist(other, path, dry_run=False, plan=plan)
            assert lib.playlist(other)["tracks"] == tracks


def test_cli(tmp_path, music):
    def run(*args, code=0):
        result = subprocess.run(
            ["music-manager", "--db", tmp_path / "cli.db", *args],
            capture_output=True,
            check=False,
            encoding="utf8",
        )
        assert result.returncode == code, result.stderr
        if result.stdout:
            return json.loads(result.stdout)

    run("init")
    run("scan", music)
    pid = run("create", "我的歌单")["id"]
    src = tmp_path / "list.json"
    src.write_text('[{"title":"missing"}]')
    assert run("import", pid, src, "--apply", code=2)["unmatched"]
    ids = [t["song_id"] for t in run("songs")]
    run("add", pid, *ids)
    run("reorder", pid, *ids[::-1])
    run("export", pid, src.with_suffix(".csv"))
    run("remove", pid, *ids)
    preview = run("import", pid, src.with_suffix(".csv"), "--dry-run")
    assert run("show", pid)["tracks"] == []
    run("import", pid, src.with_suffix(".csv"), "--apply", "--plan", preview["plan"])
    assert run("show", pid)["tracks"][0]["song_id"] == ids[1]


def test_collection_snapshot(lib, tmp_path, music):
    ids = [r["song_id"] for r in lib.songs()]
    a, b = lib.create("A"), lib.create("B")
    lib.create("空歌单")
    lib.add(a, ids)
    lib.add(b, ids[:1])
    lib.reorder(a, ids[::-1])
    before = {p: p.read_bytes() for p in music.rglob("*") if p.is_file()}
    target = tmp_path / "all.musix.json"
    first = lib.export_snapshot(target)
    raw = target.read_bytes()
    data = json.loads(raw)
    assert data["format"] == "musix-playlist" and data["version"] == 1
    assert set(data["songs"]) == set(ids)
    assert [p["id"] for p in data["playlists"][:2]] == [a, b]
    assert data["playlists"][2]["tracks"] == []
    for index, p in enumerate(data["playlists"]):
        assert p["position"] == index
        assert p["tracks"] == [
            {k: row[k] for k in ("song_id", "position", "added_at", "batch_rank")}
            for row in lib.playlist(p["id"])["tracks"]
        ]
    for row in lib.songs():
        (asset,) = data["songs"][row["song_id"]]["assets"]
        assert asset["filename"] == Path(row["path"]).name
        assert asset["sha256"] == row["sha256"]
        assert asset["duration_ms"] == round(row["duration"] * 1000)
    assert tmp_path.name not in raw.decode()
    assert lib.export_snapshot(tmp_path / "same.musix.json") == first
    lib.add(b, ids[1:])
    assert (
        lib.export_snapshot(tmp_path / "new.musix.json")["revision"]
        != first["revision"]
    )
    with pytest.raises(FileExistsError):
        lib.export_snapshot(target)
    with pytest.raises(ValueError):
        lib.export_snapshot(tmp_path / "bad.flac")
    assert target.read_bytes() == raw
    assert all(p.read_bytes() == content for p, content in before.items())


def test_drag_transfer_and_undo(lib):
    ids = [row["song_id"] for row in lib.songs()]
    a, b = lib.create("A"), lib.create("B")
    lib.add(a, ids)
    lib.transfer(b, ids[:1])
    before = [lib.playlist(p) for p in (a, b)]
    receipt = lib.transfer(b, ids, move_from=a)
    assert receipt["skipped"] == receipt["inserted"] == 1
    assert not lib.playlist(a)["tracks"]
    assert [r["song_id"] for r in lib.playlist(b)["tracks"]] == ids
    lib.undo_transfer(receipt["operation_id"], receipt["paired"])
    assert [lib.playlist(p) for p in (a, b)] == before
    with pytest.raises(ValueError):
        lib.transfer(b, ids, move_from="bad")
    assert [lib.playlist(p) for p in (a, b)] == before
    again = lib.transfer(b, ids, move_from=a)
    lib.rename(a, "changed")
    with pytest.raises(ValueError):
        lib.undo_transfer(again["operation_id"], again["paired"])
    assert len(lib.playlist(b)["tracks"]) == 2


def test_recycle_source_guard(lib, tmp_path):
    row = lib.songs()[0]
    path = Path(row["path"])
    params = (row["song_id"], row["path"], row["sha256"])
    with pytest.raises(ValueError, match="trash"):
        lib.recycle_source(*params, recycle=lambda _: False)
    assert lib.songs()[0]["available"] and path.exists()
    moved = tmp_path / "test-trash"

    def recycle(name):
        Path(name).rename(moved)
        return True

    lib.recycle_source(*params, recycle=recycle)
    assert moved.is_file() and not lib.songs()[0]["available"]
    moved.rename(path)
    with pytest.raises(ValueError):
        lib.recycle_source(*params, recycle=recycle)
    assert path.exists()
    second = lib.songs()[1]
    Path(second["path"]).write_bytes(b"changed")
    with pytest.raises(ValueError):
        lib.recycle_source(
            second["song_id"], second["path"], second["sha256"], recycle=recycle
        )
    assert not moved.exists()
