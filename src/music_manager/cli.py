import csv
import json
import sqlite3
import sys
from pathlib import Path
from typing import Annotated

import typer
from mutagen import MutagenError
from typer.exceptions import TyperException

from .errors import LibraryError
from .exchange import parse_json
from .library import Library, UnknownSong

app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False)


@app.callback()
def root(ctx: typer.Context, db: Annotated[Path, typer.Option("--db")]):
    """Manage an explicit local SQLite library."""
    library = Library(db, initialize=ctx.invoked_subcommand == "init")
    ctx.obj = library
    ctx.call_on_close(library.db.close)


def emit(value):
    typer.echo(json.dumps(value, ensure_ascii=False))


@app.command()
def init(ctx: typer.Context):
    emit({"ok": True, "operation": "init", "database": str(ctx.obj.path)})


@app.command()
def scan(
    ctx: typer.Context, folder: Path, verify: bool = typer.Option(False, "--verify")
):
    emit({"ok": True, "operation": "scan", **ctx.obj.scan(folder, verify=verify)})


@app.command()
def songs(ctx: typer.Context):
    emit(ctx.obj.songs())


@app.command()
def playlists(ctx: typer.Context):
    emit(ctx.obj.playlists())


@app.command()
def create(ctx: typer.Context, name: str):
    emit({"ok": True, "operation": "create", "id": ctx.obj.create(name)})


@app.command()
def rename(ctx: typer.Context, playlist_id: str, name: str):
    emit(ctx.obj.rename(playlist_id, name))


@app.command()
def delete(ctx: typer.Context, playlist_id: str):
    emit(ctx.obj.delete(playlist_id))


@app.command()
def show(ctx: typer.Context, playlist_id: str, order: str = "manual"):
    emit(ctx.obj.playlist(playlist_id, order=order))


def batch_ids(ids, ids_file):
    if ids_file is None:
        return ids
    if ids:
        raise LibraryError("invalid_ids", "Use positional IDs or --ids-file, not both")
    data = sys.stdin.buffer.read() if ids_file == "-" else Path(ids_file).read_bytes()
    return parse_json(data)


@app.command()
def undo(ctx: typer.Context, operation_id: str):
    emit(ctx.obj.undo(operation_id))


@app.command()
def add(
    ctx: typer.Context,
    playlist_id: str,
    song_ids: Annotated[list[str] | None, typer.Argument()] = None,
    ids_file: str | None = None,
):
    emit(ctx.obj.add(playlist_id, batch_ids(song_ids, ids_file)))


@app.command()
def remove(
    ctx: typer.Context,
    playlist_id: str,
    song_ids: Annotated[list[str] | None, typer.Argument()] = None,
    ids_file: str | None = None,
):
    emit(ctx.obj.remove(playlist_id, batch_ids(song_ids, ids_file)))


@app.command()
def reorder(
    ctx: typer.Context,
    playlist_id: str,
    song_ids: Annotated[list[str] | None, typer.Argument()] = None,
    ids_file: str | None = None,
):
    emit(ctx.obj.reorder(playlist_id, batch_ids(song_ids, ids_file)))


@app.command("import")
def import_playlist(
    ctx: typer.Context,
    playlist_id: str,
    path: Path,
    plan: str | None = None,
    apply: bool = typer.Option(False, "--apply/--dry-run"),
):
    """Preview replacement in file order. Only --apply writes."""
    report = ctx.obj.import_playlist(playlist_id, path, dry_run=not apply, plan=plan)
    emit(report)
    if not report["ok"]:
        raise typer.Exit(2)


@app.command()
def export(ctx: typer.Context, playlist_id: str, path: Path):
    emit(ctx.obj.export(playlist_id, path))


@app.command()
def backup(ctx: typer.Context, path: Path):
    emit(ctx.obj.backup(path))


def main():
    if sys.stdout is not None and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = app(standalone_mode=False)
        if isinstance(result, int):
            raise SystemExit(result)
        return
    except LibraryError as error:
        report = error.report()
    except UnknownSong as error:
        report = {"code": "unknown_song", "errors": error.errors}
    except TyperException:
        report = {"code": "usage", "message": "Invalid arguments. See --help."}
    except FileExistsError:
        report = {"code": "already_exists"}
    except OSError as error:
        report = {"code": "io_error", "errno": error.errno}
    except sqlite3.Error as error:
        report = {
            "code": "database",
            "reason": getattr(error, "sqlite_errorname", "SQLITE_ERROR"),
        }
    except (ValueError, MutagenError, csv.Error):
        report = {"code": "invalid_input"}
    code = report["code"]
    typer.echo(json.dumps({"ok": False, **report}), err=True)
    raise SystemExit(
        3
        if code == "conflict"
        else 1
        if code in {"io_error", "database", "already_exists", "backup_invalid"}
        else 2
    )
