import hashlib
import io
import os
import sqlite3
import stat
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

import mutagen
from mutagen.easyid3 import EasyID3
from mutagen.mp3 import HeaderNotFoundError

from .errors import LibraryError, conflict

VERSION = 2
APPLICATION_ID = 0x4D555358  # MUSX
SCHEMA = """
CREATE TABLE songs(id TEXT PRIMARY KEY NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, album TEXT NOT NULL);
CREATE TABLE assets(sha256 TEXT PRIMARY KEY NOT NULL, song_id TEXT NOT NULL REFERENCES songs,
    size INTEGER NOT NULL, duration REAL NOT NULL, format TEXT NOT NULL);
CREATE INDEX asset_song ON assets(song_id);
CREATE TABLE sources(path TEXT PRIMARY KEY NOT NULL, root TEXT NOT NULL,
    sha256 TEXT NOT NULL REFERENCES assets, mtime_ns INTEGER NOT NULL, ctime_ns INTEGER NOT NULL,
    available INTEGER NOT NULL CHECK(available IN (0,1)));
CREATE INDEX source_asset ON sources(sha256);
CREATE TABLE playlists(id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL);
CREATE TABLE members(playlist_id TEXT NOT NULL REFERENCES playlists ON DELETE CASCADE,
    song_id TEXT NOT NULL REFERENCES songs, position INTEGER NOT NULL CHECK(position>=0),
    added_at INTEGER NOT NULL, batch_rank INTEGER NOT NULL,
    PRIMARY KEY(playlist_id,song_id), UNIQUE(playlist_id,position));
"""
UPGRADE = """
CREATE TABLE undo(playlist_id TEXT PRIMARY KEY NOT NULL, operation_id TEXT UNIQUE NOT NULL,
    before_json TEXT NOT NULL, after_hash TEXT NOT NULL);
"""
AUDIO = {".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".aiff", ".ape", ".wv"}


def _validate(db, schema):
    # Only accept the exact v1/v2 DDL we shipped, including keys, indexes and
    # checks. Reading sqlite_schema does not walk the music library.
    expected = {" ".join(sql.split()) for sql in schema.split(";") if sql.strip()}
    actual = {
        " ".join(row[0].split())
        for row in db.execute(
            "SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT GLOB 'sqlite_*'"
        )
    }
    if actual != expected:
        raise LibraryError("schema", "Unexpected database structure")


def connect(path: Path, initialize: bool):
    if path.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
        raise LibraryError("schema", "Use a .db, .sqlite or .sqlite3 database")
    db = sqlite3.connect(
        path.as_uri() + ("?mode=rwc" if initialize else "?mode=rw"), uri=True
    )
    ready = False
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            db.execute("BEGIN IMMEDIATE" if initialize else "BEGIN")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            identity = db.execute("PRAGMA application_id").fetchone()[0]
            if version == VERSION and identity == APPLICATION_ID:
                _validate(db, SCHEMA + UPGRADE)
            elif version in (0, 1) and identity == 0 and initialize:
                if version == 1:
                    _validate(db, SCHEMA)
                    if db.execute("PRAGMA foreign_key_check").fetchone():
                        raise LibraryError(
                            "schema", "Broken foreign key in legacy library"
                        )
                elif db.execute("SELECT 1 FROM sqlite_schema").fetchone():
                    raise LibraryError("schema", "Database is not empty")
                # executescript would commit the pending migration transaction.
                for sql in (UPGRADE if version else SCHEMA + UPGRADE).split(";"):
                    if sql.strip():
                        db.execute(sql)
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
                db.execute(f"PRAGMA user_version={VERSION}")
                _validate(db, SCHEMA + UPGRADE)
            else:
                raise LibraryError(
                    "schema",
                    "Unknown database or version. For v1, back up then run init.",
                )
        ready = True
        return db
    finally:
        if not ready:
            db.close()


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def check_location(path):
    if path.resolve(strict=True) != path or any(
        p.is_symlink() or p.is_junction() for p in (path, *path.parents)
    ):
        raise conflict("linked_source")


def checked_stamp(path, row):
    if not path.is_absolute() or path.suffix.lower() not in AUDIO:
        raise conflict("invalid_source")
    if Path(row["root"]) not in path.parents:
        raise conflict("linked_source")
    check_location(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or (
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
    ) != (row["size"], row["mtime_ns"], row["ctime_ns"]):
        raise conflict("file_changed")
    return stamp(info)


def verified_stamp(path, row):
    before = checked_stamp(path, row)
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
            raise conflict("file_changed")
    return before


def files(root, directories, excluded):
    directories[root] = stamp(root.stat())
    with os.scandir(root) as entries:
        for entry in entries:
            path = Path(entry.path)
            if entry.is_symlink() or entry.is_junction():
                excluded.add(path)
                continue
            mode = entry.stat(follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                yield from files(path, directories, excluded)
            elif path.suffix.lower() in AUDIO and stat.S_ISREG(mode):
                yield path


def metadata(path):
    fmt = path.suffix.lower()[1:]
    try:
        audio = tags = mutagen.File(path, easy=True)
    except HeaderNotFoundError:
        # Some .mp3 downloads wrap Ogg in an ID3 prefix. Only accept that
        # exact boundary and require Mutagen to validate the inner stream.
        with path.open("rb") as stream:
            if stream.read(3) != b"ID3":
                raise
            stream.seek(0)
            tags = EasyID3(stream)
            stream.seek(tags.size)
            if stream.read(4) != b"OggS":
                raise
            stream.seek(tags.size)
            audio = mutagen.File(io.BytesIO(stream.read()), easy=True)
            fmt = "ogg"
    if audio is None:
        raise LibraryError("invalid_audio", "Unrecognized audio")

    def tag(key, frame):
        values = tags.get(key) or tags.get(frame)
        return " / ".join(str(v) for v in values).strip() if values else ""

    return (
        tag("title", "TIT2"),
        tag("artist", "TPE1"),
        tag("album", "TALB"),
        audio.info.length,
        fmt,
    )


def scan_root(db, root, verify, *, watched=None, allow_empty=False, rename=None):
    root = Path(root)
    if root.is_symlink() or root.is_junction():
        raise LibraryError("linked_root", "Scan root must not be a link")
    root = root.resolve(strict=True)
    revision = db.execute("PRAGMA data_version").fetchone()[0]
    for row in db.execute("SELECT DISTINCT root FROM sources"):
        other = Path(row[0])
        if root == other:
            root = other
        if root != other and (root in other.parents or other in root.parents):
            raise LibraryError("overlap", "Overlapping scan root")
    known = {
        row["path"]: row
        for row in db.execute(
            "SELECT * FROM sources JOIN assets USING(sha256) WHERE root=?", (str(root),)
        )
    }
    hashes = {r[0] for r in db.execute("SELECT sha256 FROM assets")}
    new = {}
    candidates = []
    changed = []
    skipped = 0
    directories = {}
    excluded = set()
    observed = {}
    for path in files(root, directories, excluded):
        old = known.pop(str(path), None)
        before = path.stat()
        observed[path] = stamp(before)
        if (
            old
            and old["available"]
            and not verify
            and (old["mtime_ns"], old["ctime_ns"], old["size"])
            == (before.st_mtime_ns, before.st_ctime_ns, before.st_size)
        ):
            skipped += 1
            continue
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        fresh = digest not in hashes and digest not in new
        naming = rename and (not old or old["sha256"] != digest)
        if fresh or naming:
            title, artist, album, duration, fmt = metadata(path)
            if fresh:
                new[digest] = (
                    before.st_size,
                    (title or path.stem, artist, album, duration, fmt),
                )
            if naming and title:
                if digest in hashes:
                    title, artist = db.execute(
                        "SELECT title,artist FROM songs JOIN assets ON song_id=id WHERE sha256=?",
                        (digest,),
                    ).fetchone()
                candidates.append(
                    {
                        "path": str(path),
                        "root": str(root),
                        "sha256": digest,
                        "size": before.st_size,
                        "mtime_ns": before.st_mtime_ns,
                        "ctime_ns": before.st_ctime_ns,
                        "title": title,
                        "artist": artist,
                    }
                )
        if stamp(path.stat()) != observed[path]:
            raise conflict("file_changed")
        changed.append(
            (str(path), str(root), digest, before.st_mtime_ns, before.st_ctime_ns)
        )
    missing = [(p,) for p, r in known.items() if r["available"]]
    if missing and not observed and not allow_empty:
        raise LibraryError(
            "empty_root",
            "Previously populated root now appears empty. Availability unchanged.",
            count=len(missing),
        )
    if excluded and any(
        excluded.intersection([Path(p), *Path(p).parents]) for (p,) in missing
    ):
        raise conflict("previous_source_now_linked")
    # Detect disappearances and late changes even for files visited early.
    for path, initial in observed.items():
        if stamp(path.stat()) != initial:
            raise conflict("file_changed")
    for folder, initial in directories.items():
        if stamp(folder.stat()) != initial:
            raise conflict("directory_changed")
    songs = []
    assets = []
    for digest, (size, (title, artist, album, duration, fmt)) in new.items():
        song = uuid4().hex
        songs.append((song, title, artist, album))
        assets.append((digest, song, size, duration, fmt))
    moves = rename(db, candidates, observed) if candidates else nullcontext()
    with moves as apply_moves, db:
        db.execute("BEGIN IMMEDIATE")
        if revision != db.execute("PRAGMA data_version").fetchone()[0]:
            raise conflict("database_changed_during_scan")
        db.executemany("INSERT INTO songs VALUES(?,?,?,?)", songs)
        db.executemany("INSERT INTO assets VALUES(?,?,?,?,?)", assets)
        db.executemany(
            """INSERT INTO sources VALUES(?,?,?,?,?,1)
            ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256,
            mtime_ns=excluded.mtime_ns,ctime_ns=excluded.ctime_ns,available=1""",
            changed,
        )
        db.executemany("UPDATE sources SET available=0 WHERE path=?", missing)
        renamed = apply_moves() if apply_moves else 0
    if watched is not None:
        watched.extend(map(str, directories))
    return {
        **({"renamed": renamed} if rename else {}),
        "skipped_links": len(excluded),
        "new_songs": len(new),
        "hashed": len(changed),
        "skipped": skipped,
        "missing": len(missing),
    }
