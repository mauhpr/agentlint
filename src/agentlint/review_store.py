"""Private, worktree-local session summaries shared by short-lived hooks."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager

from agentlint.session import _cache_dir, _session_key, session_keys, workspace_dir
from agentlint.session_scope import Scope, baseline, digest

_RETENTION = 30 * 86400


def _path():
    return _cache_dir().absolute() / "reviews.sqlite3"


@contextmanager
def _writer():
    path = _path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
    with closing(sqlite3.connect(path, timeout=1)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS reviews (workspace TEXT, session TEXT, updated REAL, "
            "initial TEXT, data TEXT, PRIMARY KEY(workspace,session))"
        )
        yield db


@contextmanager
def update(root: str, *, before: bool):
    """Serialize updates for sibling agents. Capture dirty paths once per session."""
    key = digest(root), digest(_session_key())
    now = time.time()
    with _writer() as db:
        # Git status can be slow. Keep that work outside the write lock,
        # then recheck the row in case a sibling hook initialized it first.
        exists = db.execute(
            "SELECT 1 FROM reviews WHERE workspace=? AND session=? AND updated>?",
            (*key, now - _RETENTION),
        ).fetchone()
        initial = baseline(root, before=before) if not exists else None
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT data FROM reviews WHERE workspace=? AND session=? AND updated>?",
            (*key, now - _RETENTION),
        ).fetchone()
        if not row:
            db.execute("DELETE FROM reviews WHERE updated<=?", (now - _RETENTION,))
            if initial is None:
                initial = baseline(root, before=False)
            db.execute(
                "INSERT INTO reviews VALUES (?,?,?,?,?)", (*key, now, json.dumps(initial), "{}")
            )
        data = json.loads(row[0]) if row else {}
        yield data
        db.execute(
            "UPDATE reviews SET updated=max(updated,?), data=? WHERE workspace=? AND session=?",
            (now, json.dumps(data, separators=(",", ":")), *key),
        )


def _select(db, root: str, *, last: bool, session_id: str | None, platform: str | None):
    query = "SELECT session,initial,data FROM reviews WHERE workspace=? AND updated>?"
    args = [digest(root), time.time() - _RETENTION]
    if not last:
        keys = session_keys(session_id, platform)
        if session_id and not platform:
            # Explicit integration keys are looked up by digest, never as a path.
            keys.add(session_id)
        query += " AND session IN (" + ",".join("?" for _ in keys) + ")"
        args.extend(digest(k) for k in keys)
    rows = db.execute(query + " ORDER BY updated DESC LIMIT 2", args).fetchall()
    if not last and len(rows) > 1:
        raise ValueError("Ambiguous session ID. Select an adapter.")
    return rows[0] if rows else None


def read(
    project_dir: str, *, last=False, session_id=None, platform=None
) -> tuple[Scope, dict] | None:
    """Read without initializing a database or inspecting another worktree."""
    path = _path()
    if not path.exists() or path.is_symlink():
        return None
    root = workspace_dir(project_dir)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        row = _select(db, root, last=last, session_id=session_id, platform=platform)
    if not row:
        return None
    data = json.loads(row[2])
    return Scope.current(root, json.loads(row[1]), data.get("writes", {})), data


def feedback(
    project_dir: str,
    identifier: str,
    outcome: str,
    seconds: int | None,
    *,
    last=False,
    session_id=None,
    platform=None,
) -> None:
    root = workspace_dir(project_dir)
    if not _path().exists():
        raise ValueError("No session review for this worktree.")
    with _writer() as db:
        db.execute("BEGIN IMMEDIATE")
        row = _select(db, root, last=last, session_id=session_id, platform=platform)
        if not row:
            raise ValueError("No matching session in this worktree.")
        data = json.loads(row[2])
        entry = data.get("events", {}).get(identifier)
        if not entry:
            raise ValueError("Unknown intervention in the selected session.")
        entry["outcome"] = outcome
        if seconds is not None:
            entry["seconds"] = seconds
        # Feedback must never reorder sessions or affect a hook decision.
        db.execute(
            "UPDATE reviews SET data=? WHERE workspace=? AND session=?",
            (json.dumps(data), digest(root), row[0]),
        )
