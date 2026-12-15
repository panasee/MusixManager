import hashlib
import os
import subprocess

import numpy as np
import pytest
import soundfile as sf

from music_manager import Library, LibraryError


def sound(path, value=0):
    sf.write(path, np.full(4000, value, dtype=float), 8000, subtype="PCM_16")


def test_replace_same_size_and_preserved_mtime(tmp_path):
    root = tmp_path / "audio"
    root.mkdir()
    path = root / "x.wav"
    with Library(tmp_path / "scan.db", initialize=True) as lib:
        assert lib.scan(root)["hashed"] == 0
        sound(path)
        lib.scan(root)
        original = path.stat()
        assert lib.scan(root)["skipped"] == 1
        sound(path, 0.5)
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
        assert (
            original.st_size == path.stat().st_size
            and original.st_mtime_ns == path.stat().st_mtime_ns
        )
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if path.stat().st_ctime_ns == original.st_ctime_ns:
            assert lib.scan(root)["skipped"] == 1
        assert lib.scan(root, verify=True)["hashed"] == 1
        assert lib.songs()[0]["sha256"] == digest
        path.rename(tmp_path / "outside.wav")
        with pytest.raises(LibraryError) as err:
            lib.scan(root)
        assert err.value.code == "empty_root"
        root.rmdir()
        with pytest.raises(FileNotFoundError):
            lib.scan(root)
        assert lib.songs()[0]["available"] == 1


def test_changed_during_read(tmp_path, monkeypatch):
    root = tmp_path / "audio"
    root.mkdir()
    path = root / "track.wav"
    sound(path)
    real_digest = hashlib.file_digest

    def mutate_after_read(stream, method):
        digest = real_digest(stream, method)
        # Change the real fixture between the hash and post-read stat.
        with path.open("ab") as out:
            out.write(b"changed")
        return digest

    with Library(tmp_path / "scan.db", initialize=True) as lib:
        lib.scan(root)
        before = lib.songs()
        monkeypatch.setattr(hashlib, "file_digest", mutate_after_read)
        with pytest.raises(LibraryError) as err:
            lib.scan(root, verify=True)
        assert err.value.details["reason"] == "file_changed"
        assert lib.songs() == before


def test_links(tmp_path):
    root = tmp_path / "audio"
    root.mkdir()
    outside = tmp_path / "other"
    outside.mkdir()
    sound(outside / "external.wav")
    (root / "link.wav").symlink_to(outside / "external.wav")
    (root / "dir").symlink_to(outside, target_is_directory=True)
    if os.name == "nt":
        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-Command",
                "New-Item -ItemType Junction -Path audio/junction -Target (Resolve-Path other).Path -ErrorAction Stop",
            ],
            cwd=tmp_path,
            check=True,
        )
        assert (root / "junction").is_junction()
    with Library(tmp_path / "scan.db", initialize=True) as lib:
        assert lib.scan(root)["skipped_links"] == 2 + int(os.name == "nt")
        assert not lib.songs()
        with pytest.raises(LibraryError):
            lib.scan(root / "dir")


if os.name == "nt":

    def test_locked_file_aborts_partial_scan(tmp_path):
        import msvcrt

        root = tmp_path / "audio"
        root.mkdir()
        a, b = root / "a.wav", root / "b.wav"
        sound(a)
        sound(b, 0.1)
        with Library(tmp_path / "scan.db", initialize=True) as lib:
            lib.scan(root)
            before = lib.songs()
            a.rename(tmp_path / "moved.wav")
            with b.open("r+b") as stream:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 16)
                with pytest.raises(PermissionError):
                    lib.scan(root, verify=True)
            assert lib.songs() == before
            lib.scan(root)
            assert sum(r["available"] for r in lib.songs()) == 1
