import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from . import inbox, naming
from .catalog import checked_stamp, connect, scan_root, verified_stamp
from .errors import LibraryError, conflict
from .exchange import check_capacity, match, read_tracks, write_playlist


class UnknownSong(sqlite3.IntegrityError):
    def __init__(self, errors):
        self.errors = errors
        super().__init__("Unknown song IDs")


def encode(state):
    return json.dumps(state, sort_keys=True, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data.encode()).hexdigest()


def file_stamp(path):
    info = path.stat()
    return info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino


def changed_count(old, new):
    before = {r[0]: r for r in old}
    modified = sum(before.pop(r[0], None) != r for r in new)
    return modified + len(before)


def name_of(value):
    if not value.strip():
        raise LibraryError("invalid_input", "Empty playlist name")
    return value.strip()


class Library:
    def __init__(self, database, *, initialize=False):
        self.path = Path(database).resolve()
        self.db = connect(self.path, initialize)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def scan(self, root, *, verify=False, rename_new=False):
        return scan_root(
            self.db, root, verify, rename=naming.auto if rename_new else None
        )

    def scan_inbox(self, folders=(), *, rename_new=False):
        return inbox.scan(self.db, folders, rename=naming.auto if rename_new else None)

    def name_tracks(self, ids, *, edit=None, plan=None):
        """Preview filenames or apply an unchanged plan. Edit is (title, artist)."""
        revision = self._revision()
        rows, moves = naming.prepare(self.db, ids, edit)
        paths = [(str(p), str(t)) for p, t, _ in moves]
        token = digest(encode([rows, paths, edit]))
        if plan is None:
            return {"plan": token, "paths": paths, "sources": len(rows)}
        if plan != token or self.db.in_transaction:
            raise conflict("names_changed")
        verified = [(p, t, r, verified_stamp(p, r)) for p, t, r in moves]
        with inbox.relocating(self.db, verified) as apply_moves, self._atomic():
            if revision != self._revision():
                raise conflict("database_changed")
            if edit is not None:
                row = rows[0]
                self.db.execute(
                    "UPDATE songs SET title=?,artist=? WHERE id=?",
                    (row["title"], row["artist"], row["song_id"]),
                )
            apply_moves()
        return {"renamed": len(moves)}

    def pending(self):
        return inbox.pending(self.db)

    def organize(self, target, selection, *, new_name=None, dry_run=True):
        """Use the selected subset of pending() as a snapshot of authorized sources."""
        if (target is None) == (new_name is None) or self.db.in_transaction:
            raise LibraryError(
                "invalid_input", "Expected one playlist and a fresh transaction"
            )
        revision = self._revision()
        moves = inbox.plan(self.db, selection)
        if dry_run:
            return [(str(src), str(dst)) for src, dst, _, _ in moves]
        with inbox.relocating(self.db, moves) as apply_moves, self._atomic():
            if self._revision() != revision:
                raise conflict("database_changed")
            if new_name is not None:
                target = self.create(new_name)
            result = self.transfer(target, list(selection))
            apply_moves()
        return dict(result, playlist_id=target, moved=len(moves))

    def songs(self):
        return [
            dict(r)
            for r in self.db.execute("""SELECT s.id song_id,title,artist,album,
            a.sha256,size,duration,format,path,available FROM songs s JOIN assets a ON s.id=a.song_id
            JOIN sources USING(sha256) ORDER BY title,s.id,path""")
        ]

    def playlists(self):
        return [
            dict(r)
            for r in self.db.execute("""SELECT id,name,count(song_id) total FROM playlists
            LEFT JOIN members ON playlist_id=id GROUP BY id ORDER BY name,id""")
        ]

    def playlists_for_song(self, song_id):
        return [
            dict(row)
            for row in self.db.execute(
                """SELECT id,name FROM playlists JOIN members ON playlist_id=id
                WHERE song_id=? ORDER BY name,id""",
                (song_id,),
            )
        ]

    def create(self, name):
        key = uuid4().hex
        with self._atomic():
            self.db.execute("INSERT INTO playlists VALUES(?,?)", (key, name_of(name)))
        return key

    def rename(self, playlist_id, name):
        before = self._existing(playlist_id)
        return self._commit("rename", before, {**before, "name": name_of(name)})

    def delete(self, playlist_id):
        return self._commit("delete", self._existing(playlist_id), None)

    def playlist(self, playlist_id, *, order="manual"):
        ordering = {
            "manual": "position",
            "added": "added_at,batch_rank,m.song_id",
            "newest": "added_at DESC,batch_rank DESC,m.song_id DESC",
        }
        if order not in ordering:
            raise LibraryError("invalid_input", "Expected manual, added or newest")
        row = self.db.execute(
            "SELECT * FROM playlists WHERE id=?", (playlist_id,)
        ).fetchone()
        if not row:
            raise LibraryError("not_found", "Unknown playlist")
        tracks = self.db.execute(
            f"""SELECT m.song_id,title,artist,album,position,added_at,batch_rank,
            a.sha256,(SELECT min(path) FROM sources WHERE sha256=a.sha256 AND available=1) path
            FROM members m JOIN songs s ON s.id=m.song_id
            JOIN assets a ON a.sha256=(SELECT x.sha256 FROM assets x WHERE x.song_id=m.song_id
                ORDER BY EXISTS(SELECT 1 FROM sources WHERE sha256=x.sha256 AND available=1) DESC,
                x.sha256 LIMIT 1)
            WHERE playlist_id=? ORDER BY {ordering[order]}""",
            (playlist_id,),
        )
        return dict(row, tracks=[dict(t) for t in tracks])

    def _state(self, pid):
        row = self.db.execute(
            "SELECT name FROM playlists WHERE id=?", (pid,)
        ).fetchone()
        if row is None:
            return None
        members = [
            tuple(r)
            for r in self.db.execute(
                "SELECT song_id,position,added_at,batch_rank FROM members WHERE playlist_id=? ORDER BY position",
                (pid,),
            )
        ]
        return {"id": pid, "name": row[0], "members": members}

    def _existing(self, pid):
        state = self._state(pid)
        if state is None:
            raise LibraryError("not_found", "Unknown playlist")
        return state

    def _catalog(self):
        return [
            dict(row)
            for row in self.db.execute("""SELECT s.id song_id,title,artist,album,a.sha256
            FROM songs s JOIN assets a ON s.id=a.song_id
            WHERE EXISTS(SELECT 1 FROM sources WHERE sha256=a.sha256 AND available=1)
            ORDER BY a.sha256""")
        ]

    def _revision(self):
        return self.db.execute("PRAGMA data_version").fetchone()[0]

    @contextmanager
    def _atomic(self):
        # A drag and its paired undo each own a single outer transaction.
        if self.db.in_transaction:
            yield
            return
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def _commit(self, action, before, after, *, undo_id=None, source=None):
        pid = (before or after)["id"]
        old = before["members"] if before else []
        new = after["members"] if after else []
        before_json = encode(before)
        receipt = {
            "ok": True,
            "operation": action,
            "playlist_id": pid,
            "before_hash": digest(before_json),
            "after_hash": digest(encode(after)),
            "changed": changed_count(old, new)
            if action != "rename"
            else int(before != after),
            "operation_id": None,
        }
        inserts = [(pid, *r) for r in (new[len(old) :] if action == "add" else new)]
        # Re-read after potentially expensive matching, before acquiring the
        # writer lock. The in-transaction stat covers ordinary later changes.
        if source:
            path, stamp, input_hash, revision, catalog = source
            try:
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != input_hash:
                        raise conflict("input_changed")
            except FileNotFoundError:
                raise conflict("input_missing") from None
        with self._atomic():
            if self._state(pid) != before:
                raise conflict("playlist_changed")
            if source:
                try:
                    if file_stamp(path) != stamp:
                        raise conflict("input_changed")
                except FileNotFoundError:
                    raise conflict("input_missing") from None
                # Only a concurrent commit during preparation needs this check.
                # Compare music data, never invalidate for another playlist.
                if self._revision() != revision and self._catalog() != catalog:
                    raise conflict("catalog_changed")
            if before == after:
                return receipt
            if undo_id:
                if not self.db.execute(
                    "DELETE FROM undo WHERE playlist_id=? AND operation_id=?",
                    (pid, undo_id),
                ).rowcount:
                    raise conflict("undo_superseded")
                receipt["undone_operation_id"] = undo_id
            else:
                op = uuid4().hex
                self.db.execute(
                    """INSERT INTO undo VALUES(?,?,?,?)
                    ON CONFLICT(playlist_id) DO UPDATE SET operation_id=excluded.operation_id,
                    before_json=excluded.before_json,after_hash=excluded.after_hash""",
                    (pid, op, before_json, receipt["after_hash"]),
                )
                receipt["operation_id"] = op
            if after is None:
                self.db.execute("DELETE FROM playlists WHERE id=?", (pid,))
            else:
                if before is None:
                    self.db.execute(
                        "INSERT INTO playlists VALUES(?,?)", (pid, after["name"])
                    )
                elif before["name"] != after["name"]:
                    self.db.execute(
                        "UPDATE playlists SET name=? WHERE id=?", (after["name"], pid)
                    )
                if old != new:
                    if action != "add":
                        self.db.execute(
                            "DELETE FROM members WHERE playlist_id=?", (pid,)
                        )
                    self.db.executemany(
                        "INSERT INTO members VALUES(?,?,?,?,?)", inserts
                    )
        return receipt

    def undo(self, operation_id):
        row = self.db.execute(
            "SELECT * FROM undo WHERE operation_id=?", (operation_id,)
        ).fetchone()
        if not row:
            raise conflict("undo_unavailable")
        current = self._state(row["playlist_id"])
        if digest(encode(current)) != row["after_hash"]:
            raise conflict("playlist_changed")
        saved = json.loads(row["before_json"])
        if saved["id"] != row["playlist_id"]:
            raise LibraryError("invalid_snapshot", "Snapshot identity mismatch")
        saved["members"] = [tuple(r) for r in saved["members"]]
        return self._commit("undo", current, saved, undo_id=operation_id)

    def _edit(self, pid, action, ids, *, expected_order=None):
        if action not in ("add", "remove", "reorder"):
            raise LibraryError("invalid_input", "Unknown playlist action")
        if isinstance(ids, (str, bytes)) or not isinstance(ids, (list, tuple)):
            raise LibraryError("invalid_ids", "Expected an array of song IDs")
        if not ids:
            raise LibraryError("invalid_ids", "Empty song ID list")
        before = self._existing(pid)
        old = {r[0]: r for r in before["members"]}
        if expected_order is not None and list(old) != expected_order:
            raise conflict("playlist_changed")
        errors = []
        selected = set()
        for i, key in enumerate(ids, 1):
            if not isinstance(key, str) or not key.strip():
                reason = "invalid_id"
            elif key in selected:
                reason = "duplicate_id"
            elif action == "add" and key in old:
                reason = "already_member"
            elif action != "add" and key not in old:
                reason = "not_member"
            else:
                selected.add(key)
                continue
            errors.append({"row": i, "reason": reason})
        if errors:
            raise LibraryError("invalid_ids", "Invalid song IDs", errors=errors)
        if action == "add":
            check_capacity(len(old) + len(ids))
            # Check existence outside the write transaction. Foreign keys
            # remain authoritative if a song disappears before insertion.
            known = set()
            for start in range(0, len(ids), 500):
                batch = ids[start : start + 500]
                placeholders = ",".join("?" for _ in batch)
                known.update(
                    r[0]
                    for r in self.db.execute(
                        f"SELECT id FROM songs WHERE id IN ({placeholders})", batch
                    )
                )
            if selected - known:
                raise UnknownSong(
                    [
                        {"row": i, "reason": "unknown_song"}
                        for i, k in enumerate(ids, 1)
                        if k not in known
                    ]
                )
            now = time.time_ns() // 1_000_000
            new = before["members"] + [
                (k, len(old) + i, now, i) for i, k in enumerate(ids)
            ]
        else:
            if action == "reorder" and selected != old.keys():
                raise LibraryError(
                    "invalid_ids",
                    "Expected a complete permutation",
                    missing=len(old.keys() - selected),
                )
            order = (
                ids if action == "reorder" else [k for k in old if k not in selected]
            )
            new = [(k, i, *old[k][2:]) for i, k in enumerate(order)]
        return self._commit(action, before, {**before, "members": new})

    def add(self, playlist_id, song_ids):
        return self._edit(playlist_id, "add", song_ids)

    def transfer(self, target, ids, *, move_from=None):
        if target == move_from or not isinstance(ids, list) or not ids:
            raise LibraryError("invalid_input", "Invalid transfer")
        with self._atomic():
            present = {r[0] for r in self._existing(target)["members"]}
            new = [k for k in ids if k not in present]
            added = self.add(target, new) if new else None
            removed = self.remove(move_from, ids) if move_from else None
            result = removed or added or {"operation_id": None}
            if added and removed:
                result["paired"] = added["operation_id"]
            return dict(result, inserted=len(new), skipped=len(ids) - len(new))

    def undo_transfer(self, operation_id, paired):
        with self._atomic():
            self.undo(paired)
            return self.undo(operation_id)

    def recycle_source(self, song_id, filename, sha256, *, recycle):
        """Validate the confirmed indexed file. Only the GUI supplies the OS trash action."""
        path = Path(filename)
        row = self.db.execute(
            """SELECT root,mtime_ns,ctime_ns,size,sha256 FROM sources JOIN assets USING(sha256)
            WHERE path=? AND song_id=? AND sha256=? AND available=1""",
            (filename, song_id, sha256),
        ).fetchone()
        if not row:
            raise conflict("invalid_source")
        before = verified_stamp(path, row)
        with self._atomic():
            changed = self.db.execute(
                "UPDATE sources SET available=0 WHERE path=? AND sha256=? AND available=1",
                (filename, sha256),
            )
            if changed.rowcount != 1 or checked_stamp(path, row) != before:
                raise conflict("source_changed")
            if not recycle(filename) or path.exists():
                raise LibraryError("trash_failed", "Unable to move file to trash")
        return {"operation": "recycle"}

    def cleanup_missing(self, ids=None, *, plan=None):
        """Preview or confirm catalog cleanup. No selection means unassigned songs only."""
        selected = None if ids is None else set(ids)
        with self._atomic():
            groups = {}
            for row in self.songs():
                key = row["song_id"]
                if selected is None or key in selected:
                    groups.setdefault(key, []).append(row)
            tracks = {}
            affected = {}
            for key, rows in groups.items():
                if any(r["available"] for r in rows):
                    continue
                lists = self.playlists_for_song(key)
                if selected is None and lists:
                    continue
                # A restored file may not have been rescanned yet.
                for row in rows:
                    try:
                        Path(row["path"]).stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    break
                else:
                    tracks[key] = {"sources": rows, "playlists": lists}
                    for playlist in lists:
                        affected.setdefault(playlist["id"], []).append(key)
            if selected is not None and tracks.keys() != selected:
                raise conflict("source_changed")
            token = digest(encode(tracks))
            if plan is None:
                return {"plan": token, "tracks": list(tracks.values())}
            if plan != token:
                raise conflict("catalog_changed")

            # Undo snapshots may reference songs no longer in a playlist.
            invalidated = set(affected)
            operations = []
            for pid, op, before in self.db.execute(
                "SELECT playlist_id,operation_id,before_json FROM undo"
            ):
                if pid in affected or any(
                    m[0] in tracks for m in json.loads(before)["members"]
                ):
                    invalidated.add(pid)
                    operations.append(op)
            for pid, members in affected.items():
                self.remove(pid, members)
            self.db.executemany(
                "DELETE FROM undo WHERE playlist_id=?", [(pid,) for pid in invalidated]
            )
            keys = [(key,) for key in tracks]
            self.db.executemany(
                """DELETE FROM sources WHERE available=0 AND sha256 IN
                (SELECT sha256 FROM assets WHERE song_id=?)""",
                keys,
            )
            self.db.executemany("DELETE FROM assets WHERE song_id=?", keys)
            self.db.executemany("DELETE FROM songs WHERE id=?", keys)
            return {"removed": len(keys), "invalidated": operations}

    def remove(self, playlist_id, song_ids):
        return self._edit(playlist_id, "remove", song_ids)

    def reorder(self, playlist_id, song_ids, *, expected_order=None):
        return self._edit(
            playlist_id, "reorder", song_ids, expected_order=expected_order
        )

    def import_playlist(self, playlist_id, path, *, dry_run=True, plan=None):
        """Preview replacement. Apply requires the unchanged preview token."""
        path = Path(path)
        expected = None
        now = time.time_ns() // 1_000_000
        if plan is not None:
            if (
                dry_run
                or not isinstance(plan, str)
                or not re.fullmatch(r"[0-9]{1,18}(:[0-9a-f]{64}){3}", plan)
            ):
                raise LibraryError(
                    "invalid_plan", "Expected the preview token with apply"
                )
            timestamp, *expected = plan.split(":")
            now = int(timestamp)
        try:
            stamp = file_stamp(path)
            data = path.read_bytes()
        except FileNotFoundError:
            if expected:
                raise conflict("input_missing") from None
            raise
        input_hash = hashlib.sha256(data).hexdigest()
        if file_stamp(path) != stamp or expected and input_hash != expected[1]:
            raise conflict("input_changed")
        tracks = read_tracks(path, data)
        before = self._state(playlist_id)
        before_hash = digest(encode(before))
        if expected and before_hash != expected[0]:
            raise conflict("playlist_changed")
        if before is None:
            raise LibraryError("not_found", "Unknown playlist")
        revision = self._revision()
        catalog = self._catalog()
        report = match(tracks, catalog)
        old = {r[0]: r for r in before["members"]}
        ids = [r["song_id"] for r in report["matched"]]
        selected = set(ids)
        report.update(
            operation="import",
            playlist_id=playlist_id,
            applied=False,
            before_hash=before_hash,
            input_hash=input_hash,
            would_remove=[k for k in old if k not in selected],
            would_add=[k for k in ids if k not in old],
        )
        if len(ids) != len(tracks):
            if expected:
                raise conflict("matches_changed")
            return {**report, "ok": False, "code": "unresolved"}
        members = []
        for i, (key, t) in enumerate(zip(ids, tracks, strict=True)):
            added, rank = (
                old[key][2:]
                if key in old
                else (
                    now if t.added_at is None else t.added_at,
                    i if t.batch_rank is None else t.batch_rank,
                )
            )
            members.append((key, i, added, rank))
        after = {**before, "members": members}
        after_hash = digest(encode(after))
        if dry_run:
            return {
                **report,
                "ok": True,
                "after_hash": after_hash,
                "changed": changed_count(before["members"], members),
                "plan": f"{now}:{before_hash}:{input_hash}:{after_hash}",
            }
        if not expected:
            raise LibraryError("plan_required", "Preview first and supply the plan")
        if after_hash != expected[2]:
            raise conflict("matches_changed")
        receipt = self._commit(
            "import", before, after, source=(path, stamp, input_hash, revision, catalog)
        )
        return {**report, **receipt, "applied": True}

    def export_snapshot(self, path):
        """Publish a complete, path-independent collection from one read transaction."""
        target = Path(path)
        if not target.name.lower().endswith(".musix.json"):
            raise LibraryError("snapshot_suffix", "Expected .musix.json")
        with self.db:
            self.db.execute("BEGIN")
            songs = {}
            for row in self.db.execute("""
                SELECT s.id, title, artist, album, a.sha256, size, duration, format,
                       (SELECT path FROM sources WHERE sha256=a.sha256
                        ORDER BY available DESC, path LIMIT 1) filename
                FROM songs s LEFT JOIN assets a ON a.song_id=s.id
                ORDER BY s.id, a.sha256
            """):
                key, title, artist, album, sha, size, duration, fmt, filename = row
                if not sha:
                    raise LibraryError("schema", "Song without asset")
                song = songs.setdefault(
                    key,
                    {"title": title, "artist": artist, "album": album, "assets": []},
                )
                song["assets"].append(
                    {
                        "sha256": sha,
                        "size": size,
                        "duration_ms": round(duration * 1000),
                        "format": fmt,
                        "filename": Path(filename).name if filename else None,
                    }
                )
            lists = {
                p["id"]: {"id": p["id"], "name": p["name"], "position": i, "tracks": []}
                for i, p in enumerate(self.playlists())
            }
            for row in self.db.execute("""
                SELECT playlist_id, song_id, position, added_at, batch_rank
                FROM members ORDER BY playlist_id, position
            """):
                pid, sid, position, added_at, rank = row
                if (
                    pid not in lists
                    or sid not in songs
                    or position != len(lists[pid]["tracks"])
                ):
                    raise LibraryError("schema", "Invalid playlist membership")
                lists[pid]["tracks"].append(
                    {
                        "song_id": sid,
                        "position": position,
                        "added_at": added_at,
                        "batch_rank": rank,
                    }
                )
        data = {
            "format": "musix-playlist",
            "version": 1,
            "songs": songs,
            "playlists": list(lists.values()),
        }
        data["revision"] = digest(encode(data))
        data["exported_at"] = datetime.now(UTC).isoformat()
        # Publish only complete files, never overwrite an existing destination.
        temp = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=target.parent, delete=False
            ) as stream:
                temp = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, separators=(",", ":"))
            if os.name == "nt":
                temp.rename(target)
            else:
                os.link(temp, target)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return {
            "songs": len(songs),
            "playlists": len(lists),
            "revision": data["revision"],
        }

    def export(self, playlist_id, path):
        playlist = self.playlist(playlist_id)
        write_playlist(path, playlist)
        return {
            "ok": True,
            "operation": "export",
            "playlist_id": playlist_id,
            "count": len(playlist["tracks"]),
        }

    def backup(self, path):
        if self.db.in_transaction:
            raise LibraryError(
                "transaction_active", "Commit or roll back before backup"
            )
        path = Path(path)
        if path.suffix.lower() not in {".db", ".sqlite", ".sqlite3"}:
            raise LibraryError("invalid_input", "Expected database extension")
        if path.exists():
            raise FileExistsError("Backup destination exists")
        with tempfile.NamedTemporaryFile(
            dir=path.parent, delete=False, suffix=".tmp"
        ) as handle:
            temp = Path(handle.name)
        try:
            with closing(sqlite3.connect(temp)) as target:
                self.db.backup(target)
                if target.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise LibraryError("backup_invalid", "Integrity check failed")
                if target.execute("PRAGMA foreign_key_check").fetchone():
                    raise LibraryError("backup_invalid", "Foreign key check failed")
            # Atomic no-clobber publication. Windows rename rejects existing paths.
            if os.name == "nt":
                os.rename(temp, path)
                temp = None
            else:
                os.link(temp, path)
        finally:
            if temp is not None:
                temp.unlink(missing_ok=True)
        return {"ok": True, "operation": "backup"}
