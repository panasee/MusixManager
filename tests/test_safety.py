import json
import sqlite3
import subprocess
import time
from contextlib import closing

import pytest

from music_manager import Library, LibraryError
from music_manager.catalog import APPLICATION_ID, SCHEMA
from music_manager.exchange import MAX_MEMBERS


def populate(lib, count):
    keys = [f"{i:032x}" for i in range(count)]
    with lib.db:
        lib.db.executemany(
            "INSERT INTO songs VALUES(?,?,?,?)",
            ((k, k, "artist", "album") for k in keys),
        )
        lib.db.executemany(
            "INSERT INTO assets VALUES(?,?,1,1,'flac')", ((k * 2, k) for k in keys)
        )
        lib.db.executemany(
            "INSERT INTO sources VALUES(?,'synthetic',?,1,1,1)",
            ((k, k * 2) for k in keys),
        )
    return keys


@pytest.fixture
def sample(tmp_path):
    with Library(tmp_path / "db.sqlite", initialize=True) as lib:
        ids = populate(lib, 3)
        pid = lib.create("list")
        lib.add(pid, ids[:2])
        src = tmp_path / "list.json"
        src.write_text(json.dumps([{"song_id": ids[0]}]))
        yield lib, ids, pid, src


def cli(lib, *args, stdin=None, code=0):
    proc = subprocess.run(
        ["music-manager", "--db", lib.path, *args],
        input=stdin,
        capture_output=True,
        check=False,
        encoding="utf-8",
    )
    assert proc.returncode == code, (proc.stdout, proc.stderr)
    assert "SECRET" not in proc.stderr + proc.stdout
    return json.loads(proc.stderr or proc.stdout)


def test_plan(sample):
    lib, ids, pid, src = sample
    lib.remove(pid, [ids[1]])
    writes = lib.db.total_changes
    preview = lib.import_playlist(pid, src)
    assert preview["would_remove"] == [] and lib.db.total_changes == writes
    with pytest.raises(LibraryError, match="Preview first"):
        lib.import_playlist(pid, src, dry_run=False)
    with Library(lib.path) as other:
        other.add(pid, [ids[1]])
        with pytest.raises(LibraryError) as error:
            lib.import_playlist(pid, src, dry_run=False, plan=preview["plan"])
        assert error.value.details["reason"] == "playlist_changed"
        assert len(other.playlist(pid)["tracks"]) == 2
        preview = lib.import_playlist(pid, src)
        other.create("unrelated")
        receipt = lib.import_playlist(pid, src, dry_run=False, plan=preview["plan"])
        assert (
            receipt["after_hash"] == preview["after_hash"] and receipt["changed"] == 1
        )


@pytest.mark.parametrize("change", ["file", "availability", "match", "delete"])
def test_changed_plan(sample, change):
    lib, ids, pid, src = sample
    src.write_text(json.dumps([{"title": ids[0], "artist": "artist"}]))
    plan = lib.import_playlist(pid, src)["plan"]
    if change == "file":
        src.write_text("[]")
    elif change == "delete":
        lib.delete(pid)
    else:
        with lib.db:
            if change == "availability":
                lib.db.execute("UPDATE sources SET available=0")
            else:
                lib.db.execute("UPDATE songs SET title=? WHERE id=?", (ids[0], ids[1]))
    writes = lib.db.total_changes
    with pytest.raises(LibraryError) as exc:
        lib.import_playlist(pid, src, dry_run=False, plan=plan)
    assert exc.value.code == "conflict"
    assert lib.db.total_changes == writes


def test_race_in_preparation(sample):
    lib, ids, pid, src = sample
    plan = lib.import_playlist(pid, src)["plan"]
    with Library(lib.path) as other:

        def concurrent_write(sql):
            if sql == "BEGIN IMMEDIATE":
                other.add(pid, [ids[2]])

        lib.db.set_trace_callback(concurrent_write)
        with pytest.raises(LibraryError) as err:
            lib.import_playlist(pid, src, dry_run=False, plan=plan)
        lib.db.set_trace_callback(None)
        assert err.value.code == "conflict"
        assert len(lib.playlist(pid)["tracks"]) == 3


def test_undo(sample):
    lib, ids, pid, src = sample
    before = lib.playlist(pid)
    preview = lib.import_playlist(pid, src)
    for action in [
        lambda: lib.remove(pid, ids[:1]),
        lambda: lib.reorder(pid, ids[1::-1]),
        lambda: lib.delete(pid),
        lambda: lib.rename(pid, "changed"),
        lambda: lib.import_playlist(pid, src, dry_run=False, plan=preview["plan"]),
    ]:
        receipt = action()
        assert receipt["before_hash"] != receipt["after_hash"]
        undo = lib.undo(receipt["operation_id"])
        assert undo["after_hash"] == receipt["before_hash"]
        assert lib.playlist(pid) == before
        with pytest.raises(LibraryError):
            lib.undo(receipt["operation_id"])
    op = lib.remove(pid, ids[:1])
    lib.add(pid, ids[2:])
    with pytest.raises(LibraryError):
        lib.undo(op["operation_id"])
    assert lib.playlist(pid)["tracks"][-1]["song_id"] == ids[2]


def test_atomic_rollback(sample):
    lib, ids, pid, _ = sample
    op = lib.rename(pid, "changed")
    before = lib.playlist(pid)
    lib.db.execute("""CREATE TEMP TRIGGER stop BEFORE INSERT ON members WHEN NEW.position=1
        BEGIN SELECT RAISE(ABORT,'injected failure'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        lib.reorder(pid, ids[1::-1])
    assert lib.playlist(pid) == before
    lib.undo(op["operation_id"])
    assert lib.playlist(pid)["name"] == "list"


def test_safe_errors(sample):
    lib, _, pid, src = sample
    for row, field in [
        ({"token": "SECRET"}, "token"),
        (
            {
                "title": "https://a?sig=SECRET",
                "artist": {"Authorization": "Bearer SECRET"},
            },
            "artist",
        ),
        ({"title": "track", "singer": "SECRET"}, "singer"),
    ]:
        src.write_text(json.dumps([row]))
        with pytest.raises(LibraryError) as exc:
            lib.import_playlist(pid, src)
        assert "SECRET" not in str(exc.value.report())
        error = cli(lib, "import", pid, src, code=2)
        assert error["row"] == 1 and error["field"] == field
    src.write_text('[{"title":"https://a?sig=SECRET"}]')
    assert cli(lib, "import", pid, src, code=2)["unmatched"] == [{"row": 1}]


def test_conflicting_keys(sample):
    lib, ids, pid, src = sample
    src.write_text(
        json.dumps(
            [
                {"song_id": "unknown", "sha256": ids[1] * 2},
                {"song_id": ids[0], "artist": "incorrect"},
                {"title": ids[0]},
                {"song_id": ids[0], "sha256": ids[1] * 2},
            ]
        )
    )
    report = lib.import_playlist(pid, src)
    assert not report["ok"] and len(report["conflicts"]) == 4
    assert "plan" not in report
    src.write_text('[{"title":"first","title":"last"}]')
    with pytest.raises(LibraryError):
        lib.import_playlist(pid, src)


def test_bulk_cli(tmp_path):
    with Library(tmp_path / "cli.db", initialize=True) as lib:
        ids = populate(lib, 1200)
        pid = lib.create("bulk")
        path = tmp_path / "ids.json"
        path.write_text(json.dumps(ids))
        receipt = cli(lib, "add", pid, "--ids-file", path)
        assert receipt["changed"] == 1200
        receipt = cli(
            lib, "reorder", pid, "--ids-file", "-", stdin=json.dumps(ids[::-1])
        )
        assert receipt["changed"] == 1200
        assert lib.playlist(pid)["tracks"][0]["song_id"] == ids[-1]
        receipt = cli(lib, "remove", pid, "--ids-file", path)
        assert not lib.playlist(pid)["tracks"]
        cli(lib, "undo", receipt["operation_id"])
        assert lib.playlist(pid)["tracks"][0]["song_id"] == ids[-1]
        path.write_text(json.dumps([{"song_id": ids[0]}]))
        plan = cli(lib, "import", pid, path)["plan"]
        lib.rename(pid, "renamed")
        assert (
            cli(lib, "import", pid, path, "--apply", "--plan", plan, code=3)["code"]
            == "conflict"
        )
        for values in [[], [1], [ids[1], ids[1]], ["absent"]]:
            with pytest.raises(LibraryError):
                lib.remove(pid, values)


def test_capacity(tmp_path):
    assert MAX_MEMBERS == 100_000
    with Library(tmp_path / "capacity.db", initialize=True) as lib:
        ids = populate(lib, MAX_MEMBERS + 1)
        pid = lib.create("large")

        def timed(label, func, *args, **kwargs):
            start = time.perf_counter()
            result = func(*args, **kwargs)
            print(label, round(time.perf_counter() - start, 3))
            return result

        timed("add 100000", lib.add, pid, ids[:-1])
        with pytest.raises(LibraryError) as err:
            lib.add(pid, ids[-1:])
        assert err.value.code == "capacity"
        timed("reverse 100000", lib.reorder, pid, ids[-2::-1])
        source = tmp_path / "large.json"
        source.write_text(json.dumps([{"song_id": k} for k in ids[:-1]]))
        preview = timed("preview 100000", lib.import_playlist, pid, source)
        assert preview["changed"] == 100000
        receipt = timed(
            "apply 100000",
            lib.import_playlist,
            pid,
            source,
            dry_run=False,
            plan=preview["plan"],
        )
        assert receipt["after_hash"] == preview["after_hash"]
        source.write_text(json.dumps([{"song_id": k} for k in ids]))
        changes = lib.db.total_changes
        for dry_run in (True, False):
            with pytest.raises(LibraryError) as err:
                lib.import_playlist(pid, source, dry_run=dry_run)
            assert err.value.code == "capacity"
        assert lib.db.total_changes == changes
        assert lib.playlists()[0]["total"] == MAX_MEMBERS


def test_migration(tmp_path):
    path = tmp_path / "v1.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            SCHEMA + "PRAGMA user_version=1; INSERT INTO playlists VALUES('p','kept');"
        )
        db.execute("INSERT INTO members VALUES('p','orphan',0,123,0)")
        db.commit()
    with pytest.raises(LibraryError):
        Library(path, initialize=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA application_id").fetchone()[0] == 0
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert not db.execute(
            "SELECT name FROM sqlite_schema WHERE name='undo'"
        ).fetchone()
        db.execute("DELETE FROM members")
        db.commit()
    with pytest.raises(LibraryError):
        Library(path)
    with Library(path, initialize=True) as lib:
        assert lib.playlist("p")["name"] == "kept"
        assert lib.db.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID
        lib.db.execute("DROP INDEX source_asset")
    with pytest.raises(LibraryError):
        Library(path)


def test_impostor(tmp_path):
    path = tmp_path / "wrong.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            SCHEMA.replace("UNIQUE(playlist_id,position)", "UNIQUE(song_id)")
            + "PRAGMA user_version=1;"
        )
    with pytest.raises(LibraryError):
        Library(path, initialize=True)


def test_backup_error(sample, tmp_path):
    lib, _, _, _ = sample
    target = tmp_path / "target.db"
    lib.db.execute("PRAGMA foreign_keys=OFF")
    with lib.db:
        lib.db.execute("DELETE FROM songs")
    before = set(tmp_path.iterdir())
    with pytest.raises(LibraryError, match="Foreign key"):
        lib.backup(target)
    assert set(tmp_path.iterdir()) == before
    target.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        lib.backup(target)
    assert target.read_bytes() == b"keep"
    with pytest.raises(FileNotFoundError):
        lib.backup(tmp_path / "missing" / "target.db")


def test_migration_ddl_rollback(tmp_path, monkeypatch):
    from music_manager import catalog

    path = tmp_path / "legacy.db"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            SCHEMA
            + "PRAGMA user_version=1; INSERT INTO playlists VALUES('old','kept');"
        )
    # Cause an actual SQLite DDL failure after CREATE TABLE undo.
    monkeypatch.setattr(
        catalog, "UPGRADE", catalog.UPGRADE + "CREATE TABLE playlists(bad TEXT);"
    )
    with pytest.raises(sqlite3.OperationalError, match="already exists"):
        Library(path, initialize=True)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (1,)
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='undo'"
        ).fetchone()
        assert db.execute("SELECT * FROM playlists").fetchall() == [("old", "kept")]


def test_add_only_appends_and_undo_detects_direct_changes(sample):
    lib, ids, pid, _ = sample
    lib.db.execute("""CREATE TEMP TRIGGER prevent_rewrite BEFORE DELETE ON members
        BEGIN SELECT RAISE(ABORT,'unexpected rewrite'); END""")
    op = lib.add(pid, [ids[2]])
    with lib.db:
        lib.db.execute("UPDATE members SET added_at=0 WHERE playlist_id=?", (pid,))
    with pytest.raises(LibraryError) as error:
        lib.undo(op["operation_id"])
    assert error.value.details["reason"] == "playlist_changed"
    assert len(lib.playlist(pid)["tracks"]) == 3


def test_application_id_and_export_protection(sample, tmp_path):
    lib, _, pid, _ = sample
    target = tmp_path / "kept.json"
    target.write_text("untouched")
    with pytest.raises(FileExistsError):
        lib.export(pid, target)
    assert target.read_text() == "untouched"
    lib.db.execute("PRAGMA application_id=1234")
    with pytest.raises(LibraryError):
        Library(lib.path, initialize=True)


def test_publication_collision(sample, tmp_path, monkeypatch):
    import os

    lib, _, _, _ = sample
    target = tmp_path / "collision.db"
    publish = "rename" if os.name == "nt" else "link"
    real_publish = getattr(os, publish)

    def create_competing_file(src, dst):
        target.write_bytes(b"concurrent writer")
        real_publish(src, dst)

    monkeypatch.setattr(os, publish, create_competing_file)
    before = set(tmp_path.iterdir())
    with pytest.raises(FileExistsError):
        lib.backup(target)
    assert target.read_bytes() == b"concurrent writer"
    assert set(tmp_path.iterdir()) == before | {target}


def test_preserve_synthetic_sources_through_workflow(tmp_path):
    import numpy as np
    import soundfile as sf

    folder = tmp_path / "music"
    folder.mkdir()
    audio = folder / "test.flac"
    sf.write(audio, np.zeros(8000), 8000)
    initial = (audio.read_bytes(), audio.stat().st_mtime_ns)
    with Library(tmp_path / "test.db", initialize=True) as lib:
        lib.scan(folder)
        pid = lib.create("test")
        key = lib.songs()[0]["song_id"]
        src = tmp_path / "input.json"
        src.write_text(json.dumps([{"song_id": key}]))
        before = (src.read_bytes(), src.stat().st_mtime_ns)
        preview = lib.import_playlist(pid, src)
        receipt = lib.import_playlist(pid, src, dry_run=False, plan=preview["plan"])
        assert receipt["after_hash"] == preview["after_hash"]
        lib.export(pid, tmp_path / "test.m3u8")
        lib.backup(tmp_path / "backup.db")
        lib.undo(lib.delete(pid)["operation_id"])
        assert (src.read_bytes(), src.stat().st_mtime_ns) == before
    assert list(folder.iterdir()) == [audio]
    assert (audio.read_bytes(), audio.stat().st_mtime_ns) == initial
