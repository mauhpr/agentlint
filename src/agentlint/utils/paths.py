"""Path classification utilities shared across rules.

Some rules ought to treat paths under ephemeral/scratch directories as safe
(e.g. ``rm -rf /tmp/foo`` is not the destruction of important data, and
``echo > /tmp/scratch.txt`` is not bypassing Edit/Write tooling for source
files). This module centralises the convention so individual rules don't
re-implement it.
"""

from __future__ import annotations

import os
import posixpath
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

# Bound file materialization when expanding edits in memory.
MAX_FILE_BYTES = 5_000_000

# Default ephemeral/scratch path prefixes recognised as "safe" across rules.
# - ``/tmp/`` and ``/private/tmp/`` are POSIX scratch.
# - ``/var/folders/`` is the macOS per-user TMPDIR root.
SAFE_PATH_PREFIXES: tuple[str, ...] = (
    "/tmp/",
    "/private/tmp/",
    "/var/folders/",
    "/private/var/folders/",
)


def _expand_tmpdir_prefix(prefix: str) -> str | None:
    """Resolve ``$TMPDIR`` references in a prefix; return None if undefined."""
    if "$TMPDIR" not in prefix:
        return prefix
    tmpdir = os.environ.get("TMPDIR")
    if not tmpdir:
        return None
    expanded = prefix.replace("$TMPDIR", tmpdir.rstrip("/"))
    return expanded if expanded.endswith("/") else expanded + "/"


def is_safe_path(path: str, extra_prefixes: list[str] | None = None) -> bool:
    """Return True when ``path`` lives under a known-safe (ephemeral) prefix.

    Recognised by default: ``/tmp/``, ``/private/tmp/``, ``/var/folders/``.
    Callers may pass ``extra_prefixes`` to extend the list (e.g. from
    per-rule config). Prefixes containing literal ``$TMPDIR`` are resolved
    against the environment at call time.

    Path matching is prefix-only — relative paths like ``./scratch`` or
    bare names like ``foo`` never match. Empty input returns False.
    """
    if not path:
        return False
    path = posixpath.normpath(path)
    candidates: list[str] = list(SAFE_PATH_PREFIXES)
    if extra_prefixes:
        candidates.extend(extra_prefixes)
    for prefix in candidates:
        resolved = _expand_tmpdir_prefix(prefix)
        if resolved is None:
            continue
        if path.startswith(resolved):
            return True
    return False


@contextmanager
def open_snapshot(
    path: str | os.PathLike, *, errors: str = "strict", newline: str | None = None
) -> Iterator[TextIO]:
    """Open a resolved source path without waiting for pipes or following a swapped link."""

    def opener(name: str, flags: int) -> int:
        flags |= getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        return os.open(name, flags)

    with open(path, encoding="utf-8", errors=errors, opener=opener, newline=newline) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("Expected a regular source file.")
        yield stream


def read_snapshot(
    path: str | os.PathLike,
    *,
    errors: str = "strict",
    limit: int | None = None,
    newline: str | None = None,
) -> str:
    """Read regular files only. Bound metadata reads even when the file grows."""
    with open_snapshot(path, errors=errors, newline=newline) as stream:
        if limit is None:
            return stream.read()
        if os.fstat(stream.fileno()).st_size > limit:
            raise OSError("Local file exceeds the size limit.")
        content = stream.read(limit + 1)
        if len(content.encode("utf-8")) > limit:
            raise OSError("Local file exceeds the size limit.")
        return content


def read_local_text(path: Path, *, limit: int | None = None) -> str:
    """Read a regular configuration or metadata file, allowing intentional links."""
    if path.is_symlink():
        try:
            path = path.resolve(strict=True)
        except RuntimeError as exc:  # Python < 3.13 reports a link loop as RuntimeError.
            raise OSError("Cannot resolve linked file.") from exc
    return read_snapshot(path, limit=limit)
