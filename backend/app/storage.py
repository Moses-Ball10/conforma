"""Transient file storage behind a swappable adapter.

`LocalStorageAdapter` keeps everything under STORAGE_DIR (default
`./storage/transient`).  Keys are POSIX-style relative paths such as
`runs/<run_id>/original.pdf`; they are validated so a key can never escape the
storage root.  `hard_delete` overwrites file contents with zeros before
unlinking, and reports exactly what was removed so the caller can write a
Deletion Receipt.  A MinIO/S3 adapter only needs to implement the same
abstract interface.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath

from .config import get_settings


class StorageKeyError(ValueError):
    pass


@dataclass(frozen=True)
class DeletedObject:
    key: str
    size_bytes: int
    sha256: str


class StorageAdapter(ABC):
    """Minimal object-store interface used by the pipeline."""

    @abstractmethod
    def save(self, key: str, data: bytes) -> str: ...

    @abstractmethod
    def read(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def local_path(self, key: str) -> Path:
        """Filesystem path for libraries that need one (PyMuPDF, docling)."""

    @abstractmethod
    def list_prefix(self, prefix: str) -> list[str]: ...

    @abstractmethod
    def hard_delete(self, key: str) -> DeletedObject | None: ...

    def hard_delete_prefix(self, prefix: str) -> list[DeletedObject]:
        return [d for k in self.list_prefix(prefix) if (d := self.hard_delete(k)) is not None]


class LocalStorageAdapter(StorageAdapter):
    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    # -- helpers -----------------------------------------------------------------
    def _resolve(self, key: str) -> Path:
        if not key or key.startswith("/") or "\\" in key:
            raise StorageKeyError("invalid storage key")
        parts = PurePosixPath(key).parts
        if any(p in ("..", ".", "") for p in parts):
            raise StorageKeyError("invalid storage key")
        path = (self.root / Path(*parts)).resolve()
        if self.root not in path.parents and path != self.root:
            raise StorageKeyError("storage key escapes root")
        return path

    def key_for(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    # -- interface -----------------------------------------------------------------
    def save(self, key: str, data: bytes) -> str:
        path = self._resolve(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        with open(tmp, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        os.chmod(path, 0o600)
        return key

    def read(self, key: str) -> bytes:
        return self._resolve(key).read_bytes()

    def exists(self, key: str) -> bool:
        try:
            return self._resolve(key).is_file()
        except StorageKeyError:
            return False

    def local_path(self, key: str) -> Path:
        return self._resolve(key)

    def list_prefix(self, prefix: str) -> list[str]:
        base = self._resolve(prefix.rstrip("/"))
        if base.is_file():
            return [self.key_for(base)]
        if not base.is_dir():
            return []
        return sorted(self.key_for(p) for p in base.rglob("*") if p.is_file())

    def hard_delete(self, key: str) -> DeletedObject | None:
        path = self._resolve(key)
        if not path.is_file():
            return None
        size = path.stat().st_size
        digest = hashlib.sha256()
        with open(path, "r+b") as fh:
            while chunk := fh.read(1024 * 1024):
                digest.update(chunk)
            # Overwrite before unlinking so the bytes are not trivially recoverable
            # from the filesystem's free blocks (best effort on SSD/CoW filesystems).
            fh.seek(0)
            remaining = size
            zeros = b"\x00" * (1024 * 1024)
            while remaining > 0:
                n = min(remaining, len(zeros))
                fh.write(zeros[:n])
                remaining -= n
            fh.flush()
            os.fsync(fh.fileno())
        path.unlink()
        self._prune_empty_parents(path.parent)
        return DeletedObject(key=key, size_bytes=size, sha256=digest.hexdigest())

    def _prune_empty_parents(self, directory: Path) -> None:
        while directory != self.root and self.root in directory.parents:
            try:
                directory.rmdir()
            except OSError:
                return
            directory = directory.parent

    def wipe_prefix_dir(self, prefix: str) -> None:
        """Remove a directory tree that no longer holds any files."""
        path = self._resolve(prefix.rstrip("/"))
        if path.is_dir() and not any(p.is_file() for p in path.rglob("*")):
            shutil.rmtree(path, ignore_errors=True)


@lru_cache
def get_storage() -> StorageAdapter:
    return LocalStorageAdapter(get_settings().storage_dir)


# Canonical key layout -------------------------------------------------------------

def run_prefix(run_id: object) -> str:
    return f"runs/{run_id}"


def original_key(run_id: object, ext: str) -> str:
    return f"runs/{run_id}/original{ext}"


def page_key(run_id: object, page_no: int) -> str:
    return f"runs/{run_id}/pages/page_{page_no:03d}.png"


def export_key(run_id: object, fmt: str) -> str:
    return f"exports/{run_id}.{fmt}"


def upload_stash_key(token: str) -> str:
    return f"uploads/{token}.json"
