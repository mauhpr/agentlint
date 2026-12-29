"""Private SQLite writers for the local hook and review stores."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Lock

_create_lock = Lock()


@contextmanager
def cache_writer(path: Path, *, timeout: float = 1):
    """Reserve the writer before schema initialization and any dependent reads."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Closing any independent descriptor for an open database can drop this
    # process's POSIX locks. Only open a brand new file, and finish closing
    # it before another local writer can start using it through SQLite.
    with _create_lock:
        try:
            fd = os.open(
                path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600
            )
        except FileExistsError:
            if not stat.S_ISREG(path.lstat().st_mode):
                raise OSError("Expected a regular SQLite cache file") from None
        else:
            os.close(fd)
    # If the file disappears, never recreate it with default permissions.
    uri = path.absolute().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db
