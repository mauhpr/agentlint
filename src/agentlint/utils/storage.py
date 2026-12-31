"""Atomic local state replacement for sessions and retained organization snapshots."""

from __future__ import annotations

import contextlib
import os
import stat
import tempfile
from pathlib import Path


def check_unchanged(path: Path, original: os.stat_result) -> None:
    """Refuse to replace or remove settings changed since the initial read."""
    now = path.lstat()
    if (
        not os.path.samestat(now, original)
        or now.st_mtime_ns != original.st_mtime_ns
        or now.st_ctime_ns != original.st_ctime_ns
        or now.st_size != original.st_size
    ):
        raise OSError("File changed during update.")


def write_atomic(
    path: Path, data: str, *, original: os.stat_result | None = None, create_only: bool = False
) -> None:
    """Publish a complete file. Use create_only to refuse any existing destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            delete=False,
            newline="" if original else None,
        ) as stream:
            temporary = stream.name
            stream.write(data)
            stream.flush()
            if original is not None:
                os.chmod(temporary, stat.S_IMODE(original.st_mode) & 0o777)
            os.fsync(stream.fileno())
        if original is not None:
            check_unchanged(path, original)
        if create_only:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
            temporary = None
    finally:
        if temporary:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
