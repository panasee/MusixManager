"""Plan same-directory name changes without touching audio tags."""

import os
import re
from pathlib import Path

from . import inbox
from .errors import LibraryError


def stem(title, artist):
    def clean(value):
        return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", value.strip()).rstrip(" .")

    name = clean(title)
    if not name:
        raise LibraryError("empty_title", "Empty song title")
    if singer := clean(artist):
        name += " - " + singer
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", name, re.IGNORECASE):
        name = "_" + name
    # Leave space for the extension and collision suffix, including on NTFS.
    name = name[:230]
    while len(name.encode("utf-8")) > 230:
        name = name[:-1]
    return name.rstrip(" .")


def plan(db, rows):
    reserved = {Path(r[0]) for r in db.execute("SELECT path FROM sources")}
    moves = []
    for row in rows:
        path = Path(row["path"])
        base = stem(row["title"], row["artist"])
        target = path.with_name(base + path.suffix)
        number = 1
        while target != path and (target in reserved or os.path.lexists(target)):
            number += 1
            target = path.with_name(f"{base} ({number}){path.suffix}")
        if target.name != path.name:
            reserved.add(target)
            moves.append((path, target, row))
    return moves


def auto(db, rows, observed):
    # The scanner has just hashed these files and checked their stamps.
    moves = [(p, t, r, observed[p]) for p, t, r in plan(db, rows)]
    return inbox.relocating(db, moves)


def prepare(db, ids, edit):
    selected = set(ids)
    if not selected or (edit is not None and len(selected) != 1):
        raise LibraryError("invalid_input", "Select one song to edit")
    rows = [
        dict(r)
        for r in db.execute("""SELECT song_id,title,artist,path,root,sha256,size,mtime_ns,ctime_ns
        FROM sources JOIN assets USING(sha256) JOIN songs ON song_id=id
        WHERE available=1 ORDER BY path""")
        if r["song_id"] in selected
    ]
    if {r["song_id"] for r in rows} != selected:
        raise LibraryError("missing_audio", "Missing local file")
    if edit is not None:
        title, artist = edit
        for row in rows:
            row.update(
                old_title=row["title"],
                old_artist=row["artist"],
                title=title.strip(),
                artist=artist.strip(),
            )
    return rows, plan(db, rows)
