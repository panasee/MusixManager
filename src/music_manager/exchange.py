import csv
import io
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .errors import LibraryError

MAX_MEMBERS = 100_000


def check_capacity(count):
    if count > MAX_MEMBERS:
        raise LibraryError(
            "capacity", "Playlist exceeds member limit", limit=MAX_MEMBERS, count=count
        )


class Track(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, hide_input_in_errors=True)
    song_id: str = ""
    sha256: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    added_at: int | None = Field(default=None, ge=0, le=2**63 - 1)
    batch_rank: int | None = Field(default=None, ge=0, le=2**63 - 1)

    @model_validator(mode="after")
    def require_key(self):
        if not (self.song_id or self.sha256 or self.title):
            raise ValueError("Each track needs title, sha256 or song_id")
        return self


def _fields(row, allowed, index):
    for field in row.keys() - allowed:
        # Never reflect arbitrary JSON keys, credentials or URL parameters.
        safe = (
            field
            if isinstance(field, str) and re.fullmatch(r"[A-Za-z_]{1,32}", field)
            else "<unknown>"
        )
        raise LibraryError("unknown_field", "Unsupported field", row=index, field=safe)


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise LibraryError("invalid_input", "Duplicate JSON field")
    return result


def parse_json(data):
    try:
        return json.loads(data, object_pairs_hook=_object)
    except json.JSONDecodeError as exc:
        raise LibraryError(
            "invalid_input", "Invalid JSON", row=exc.lineno, column=exc.colno
        ) from None
    except UnicodeError:
        raise LibraryError("invalid_input", "Expected UTF-8") from None


def read_tracks(path, data=None):
    path = Path(path)
    if data is None:
        data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise LibraryError("invalid_input", "Expected UTF-8") from None
    if path.suffix.lower() == ".csv":
        reader = csv.DictReader(io.StringIO(text, newline=""), strict=True)
        try:
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(
                reader.fieldnames
            ):
                raise LibraryError(
                    "invalid_input", "Missing or duplicate CSV headers", row=1
                )
            rows = list(reader)
        except csv.Error:
            raise LibraryError(
                "invalid_input", "Malformed CSV", row=reader.line_num
            ) from None
    elif path.suffix.lower() == ".json":
        rows = parse_json(text)
        if isinstance(rows, dict):
            _fields(rows, {"id", "name", "tracks", "musicList"}, 0)
            if "tracks" in rows and "musicList" in rows:
                raise LibraryError("invalid_input", "Conflicting track lists")
            rows = rows.get("tracks", rows.get("musicList"))
    else:
        raise LibraryError("invalid_input", "Expected JSON or CSV")
    if not isinstance(rows, list) or not rows:
        raise LibraryError("invalid_input", "Expected a nonempty track list")
    check_capacity(len(rows))
    allowed = set(Track.model_fields) | {"position", "path"}
    tracks = []
    for index, row in enumerate(rows, 1):
        if (
            not isinstance(row, dict)
            or None in row
            or (path.suffix.lower() == ".csv" and None in row.values())
        ):
            raise LibraryError(
                "invalid_input", "Invalid track or inconsistent columns", row=index
            )
        _fields(row, allowed, index)
        try:
            tracks.append(Track.model_validate(row))
        except ValidationError as exc:
            error = exc.errors(
                include_input=False, include_context=False, include_url=False
            )[0]
            raise LibraryError(
                "invalid_input",
                "Invalid track field"
                if error["loc"]
                else "Expected title, sha256 or song_id",
                row=index,
                field=error["loc"][0] if error["loc"] else "track",
                reason=error["type"],
            ) from None
    return tracks


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def match(tracks, catalog):
    by_title = defaultdict(set)
    by_hash = {}
    songs = {}
    for row in catalog:
        key = row["song_id"]
        songs[key] = row
        by_hash[row["sha256"]] = key
        by_title[normalized(row["title"])].add(key)
    report = {
        "matched": [],
        "unmatched": [],
        "ambiguous": [],
        "duplicates": [],
        "conflicts": [],
    }
    seen = set()
    for index, t in enumerate(tracks, 1):
        fields = {
            k: normalized(v)
            for k, v in (("title", t.title), ("artist", t.artist), ("album", t.album))
            if v
        }
        entry = {"row": index}
        if t.sha256 or t.song_id:
            key = by_hash.get(t.sha256.lower()) if t.sha256 else t.song_id
            if t.song_id and t.sha256 and key != t.song_id:
                report["conflicts"].append({**entry, "reason": "id_hash_mismatch"})
                continue
            candidates = {key} if key in songs else set()
        else:
            candidates = by_title[fields["title"]]
        filtered = {
            k
            for k in candidates
            if all(normalized(songs[k][f]) == v for f, v in fields.items())
        }
        if not filtered:
            if candidates and (t.sha256 or t.song_id):
                report["conflicts"].append({**entry, "reason": "metadata_mismatch"})
            else:
                report["unmatched"].append(entry)
        elif len(filtered) > 1:
            report["ambiguous"].append({**entry, "candidates": sorted(filtered)})
        elif not (t.song_id or t.sha256 or t.artist):
            report["conflicts"].append(
                {**entry, "reason": "artist_or_stable_id_required"}
            )
        else:
            song = next(iter(filtered))
            report["duplicates" if song in seen else "matched"].append(
                {**entry, "song_id": song}
            )
            seen.add(song)
    return report


def write_playlist(path, playlist):
    path = Path(path)
    fmt = path.suffix.lower()
    if fmt not in {".csv", ".json", ".m3u8"}:
        raise LibraryError("invalid_input", "Expected JSON, CSV or M3U8")
    tracks = playlist["tracks"]
    if fmt == ".m3u8" and any(
        not t["path"]
        or not Path(t["path"]).is_file()
        or any(c in t["path"] for c in "\r\n")
        for t in tracks
    ):
        raise LibraryError("invalid_input", "M3U8 requires existing single-line paths")
    with path.open("x", encoding="utf-8", newline="") as stream:
        if fmt == ".json":
            json.dump(playlist, stream, ensure_ascii=False, indent=2)
        elif fmt == ".csv":
            writer = csv.DictWriter(
                stream,
                fieldnames=[
                    "song_id",
                    "title",
                    "artist",
                    "album",
                    "position",
                    "added_at",
                    "batch_rank",
                    "sha256",
                    "path",
                ],
            )
            writer.writeheader()
            writer.writerows(tracks)
        else:
            stream.write("#EXTM3U\n")
            for track in tracks:
                stream.write(track["path"] + "\n")
