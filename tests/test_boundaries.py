import json

import pytest

from music_manager import Library


def test_foreign_schema(tmp_path):
    import sqlite3

    path = tmp_path / "foreign.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE original(id)")
    conn.close()
    with pytest.raises(ValueError):
        Library(path, initialize=True)


def test_bad_import_and_missing_root(tmp_path):
    with Library(tmp_path / "db.sqlite", initialize=True) as db:
        pid = db.create("列表")
        with pytest.raises(FileNotFoundError):
            db.scan(tmp_path / "missing")
        source = tmp_path / "list.json"
        for payload in ([], [{}], {"tracks": [{"artist": "artist"}]}):
            source.write_text(json.dumps(payload))
            with pytest.raises(ValueError):
                db.import_playlist(pid, source, dry_run=False)
        assert db.playlist(pid)["tracks"] == []
