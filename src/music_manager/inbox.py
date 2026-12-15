"""The inbox is a projection of indexed sources and real playlist membership."""

import os
from contextlib import contextmanager
from pathlib import Path

from .catalog import check_location, checked_stamp, scan_root, stamp, verified_stamp
from .errors import LibraryError, conflict


def roots(db):
    return {
        Path(row[0])
        for row in db.execute("SELECT DISTINCT root FROM sources")
        if Path(row[0]).name in ("library", "inbox")
    }


def scan(db, folders, *, rename=None):
    indexed = roots(db)
    watched = []
    for parent in sorted({p.parent for p in indexed.union(map(Path, folders))}):
        for name in ("library", "inbox"):
            root = parent / name
            if root not in indexed and not root.exists():
                continue
            check_location(root)
            # The last file leaving inbox is normal. Keep the library's
            # existing empty-volume guard intact.
            scan_root(
                db,
                root,
                False,
                watched=watched,
                allow_empty=name == "inbox",
                rename=rename,
            )
    return watched


def pending(db):
    assigned = {r[0] for r in db.execute("SELECT DISTINCT song_id FROM members")}
    result = {}
    # For a shared song, show the inbox file that is actually going to move.
    for root in sorted(roots(db), key=lambda p: (p.name, p)):
        for row in db.execute(
            """SELECT song_id,path,root,sha256,size,mtime_ns,ctime_ns
            FROM sources JOIN assets USING(sha256)
            WHERE available=1 AND root=? ORDER BY path""",
            (str(root),),
        ):
            key = row["song_id"]
            if root.name == "inbox" or key not in assigned:
                result.setdefault(key, []).append(dict(row))
    return result


def plan(db, selection):
    current = pending(db)
    if not selection or any(
        k not in current or current[k] != rows for k, rows in selection.items()
    ):
        raise conflict("inbox_changed")
    reserved = {Path(r[0]) for r in db.execute("SELECT path FROM sources")}
    moves = []
    for key in selection:
        for row in current[key]:
            path = Path(row["path"])
            root = Path(row["root"])
            if root.name == "library":
                checked_stamp(path, row)
                continue
            dest = root.with_name("library")
            check_location(dest)
            if not dest.is_dir():
                raise NotADirectoryError(str(dest))
            target = dest / path.name
            number = 1
            while target in reserved or os.path.lexists(target):
                number += 1
                target = dest / f"{path.stem} ({number}){path.suffix}"
            reserved.add(target)
            moves.append((path, target, row, verified_stamp(path, row)))
    return moves


def rename_exclusive(source, target):
    if os.name == "nt":
        # Windows rename fails on an existing destination. POSIX rename overwrites.
        source.rename(target)
    else:
        os.link(source, target, follow_symlinks=False)
        try:
            source.unlink()
        except OSError:
            if source.samefile(target):
                target.unlink()
            raise


@contextmanager
def relocating(db, moves):
    """Compensate moves even when SQLite fails at commit time."""
    completed = []

    def apply():
        for path, target, row, before in moves:
            check_location(target.parent)
            if checked_stamp(path, row) != before:
                raise conflict("file_changed")
            rename_exclusive(path, target)
            completed.append((path, target, before))
            info = target.lstat()
            if stamp(info)[:4] != before[:4]:
                raise conflict("file_changed")
            updated = db.execute(
                """UPDATE sources SET path=?,root=?,mtime_ns=?,ctime_ns=?
                WHERE path=? AND sha256=? AND available=1""",
                (
                    str(target),
                    row["root"] if target.parent == path.parent else str(target.parent),
                    info.st_mtime_ns,
                    info.st_ctime_ns,
                    str(path),
                    row["sha256"],
                ),
            )
            if updated.rowcount != 1:
                raise conflict("source_changed")
        return len(moves)

    committed = False
    try:
        yield apply
        committed = True
    finally:
        if not committed:
            failures = []
            for path, target, before in reversed(completed):
                try:
                    check_location(path.parent)
                    check_location(target)
                    if stamp(target.lstat())[:4] != before[:4]:
                        raise conflict("file_changed")
                    rename_exclusive(target, path)
                except (OSError, LibraryError):
                    failures.append(str(target))
            if failures:
                raise LibraryError(
                    "restore_failed", "Check file locations", paths=failures
                )
