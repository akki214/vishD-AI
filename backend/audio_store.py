"""Controlled permanent storage for original audio recordings.

* Files live in AUDIO_STORAGE_DIR (never in the database, never under a public URL).
* The database keeps only a *storage key* – a relative path such as ``2026/11/VG-20261113-AB12CD.wav``.
* Every key is resolved through :func:`resolve`, which rejects absolute paths, ``..`` segments,
  backslashes, symlinks and anything that ends up outside the storage root (path traversal).
* The recording is moved byte-for-byte; its SHA-256 is compared before/after to prove it was not altered.
* Deletion overwrites the bytes with zeros before unlinking (best effort - see docs for SSD caveats).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from config.settings import ALLOWED_EXTENSIONS, get_settings

log = logging.getLogger("vishguard.audio_store")

CONTENT_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac", "ogg": "audio/ogg"}
_TEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,31}$")
_KEY_RE = re.compile(r"^\d{4}/\d{2}/[A-Za-z0-9_-]{3,32}\.(?:wav|mp3|flac|ogg)$")


class AudioStoreError(RuntimeError):
    """Base class for storage problems (message is safe to show)."""


class AudioAccessError(AudioStoreError):
    """Key is malformed / points outside the storage root."""


class AudioMissingError(AudioStoreError):
    """The key is valid but the file is not on disk."""


def valid_test_id(test_id: str) -> bool:
    return bool(_TEST_ID_RE.match(test_id or ""))


def root() -> Path:
    r = get_settings().audio_storage_dir
    r.mkdir(parents=True, exist_ok=True)
    return r.resolve()


def content_type(ext: str) -> str:
    return CONTENT_TYPES.get((ext or "").lower().lstrip("."), "application/octet-stream")


def make_key(test_id: str, ext: str, when: datetime | None = None) -> str:
    ext = ext.lower().lstrip(".")
    if not valid_test_id(test_id):
        raise AudioAccessError("Invalid test id.")
    if f".{ext}" not in ALLOWED_EXTENSIONS:
        raise AudioAccessError(f"Unsupported audio format '{ext}'.")
    when = when or datetime.now(timezone.utc)
    return f"{when:%Y}/{when:%m}/{test_id}.{ext}"


def resolve(key: str) -> Path:
    """Map a storage key to an absolute path *inside* the storage root, or raise AudioAccessError."""
    if not key or not isinstance(key, str) or not _KEY_RE.match(key):
        raise AudioAccessError("Invalid audio storage key.")
    base = root()
    candidate = base / key
    # Reject symlinks anywhere below the root, then confirm containment on the real path.
    probe = candidate
    while probe != base:
        if probe.is_symlink():
            raise AudioAccessError("Symbolic links are not allowed in audio storage.")
        probe = probe.parent
    real = candidate.resolve()
    if base not in real.parents:
        raise AudioAccessError("Audio path escapes the storage directory.")
    return real


def exists(key: str | None) -> bool:
    if not key:
        return False
    try:
        return resolve(key).is_file()
    except AudioAccessError:
        return False


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def store_file(src: Path, test_id: str, ext: str, expected_sha256: str | None = None) -> tuple[str, Path]:
    """Move the validated upload into permanent storage unchanged. Returns (key, absolute path)."""
    key = make_key(test_id, ext)
    dest = resolve(key)  # validates containment before anything is written
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        raise AudioStoreError("A recording with this test id already exists.")
    shutil.copyfile(src, dest)  # copy first; the staging file is removed by the caller
    try:
        os.chmod(dest, 0o600)
    except OSError:  # pragma: no cover - not supported on some filesystems (Windows)
        pass
    if expected_sha256 and sha256_file(dest) != expected_sha256:
        dest.unlink(missing_ok=True)
        raise AudioStoreError("Stored copy did not match the uploaded file (integrity check failed).")
    return key, dest


def read_bytes(key: str) -> bytes:
    path = resolve(key)
    if not path.is_file():
        raise AudioMissingError("The audio file is missing from storage.")
    return path.read_bytes()


def verify_integrity(key: str, expected_sha256: str | None) -> dict:
    """Recompute the SHA-256 of the stored file and compare with the value saved at upload time."""
    path = resolve(key)
    if not path.is_file():
        raise AudioMissingError("The audio file is missing from storage.")
    actual = sha256_file(path)
    return {"ok": bool(expected_sha256) and actual == expected_sha256, "expected": expected_sha256,
            "actual": actual}


def secure_delete(key: str | None) -> bool:
    """Overwrite with zeros, flush, then unlink. Returns True if a file was removed.

    Best effort: journaling file systems and SSD wear levelling can keep old blocks, so for
    highly sensitive data also use full-disk encryption.
    """
    if not key:
        return False
    try:
        path = resolve(key)
    except AudioAccessError:
        log.warning("Refusing to delete suspicious key %r", key)
        return False
    if not path.is_file():
        return False
    try:
        size = path.stat().st_size
        with open(path, "r+b", buffering=0) as fh:
            remaining = size
            block = b"\x00" * (1 << 20)
            while remaining > 0:
                n = min(remaining, len(block))
                fh.write(block[:n])
                remaining -= n
            fh.flush()
            os.fsync(fh.fileno())
    except OSError as exc:  # still try to unlink
        log.warning("Zero-overwrite failed for %s: %s", path.name, exc)
    path.unlink(missing_ok=True)
    _prune_empty_dirs(path.parent)
    return True


def _prune_empty_dirs(d: Path) -> None:
    base = root()
    while d != base and base in d.parents:
        try:
            d.rmdir()
        except OSError:
            break
        d = d.parent


def list_keys() -> list[str]:
    """Every audio file currently in storage, as storage keys (used for orphan detection)."""
    base = root()
    keys = []
    for p in base.rglob("*"):
        if p.is_file() and not p.is_symlink():
            k = p.relative_to(base).as_posix()
            if _KEY_RE.match(k):
                keys.append(k)
    return keys


def usage() -> dict:
    keys = list_keys()
    base = root()
    total = sum((base / k).stat().st_size for k in keys)
    return {"files": len(keys), "bytes": total, "path": str(base)}
