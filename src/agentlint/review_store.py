"""Private, worktree-local session summaries shared by short-lived hooks."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

from agentlint.session import _cache_dir, _session_key, session_keys, workspace_dir
from agentlint.session_scope import Scope, baseline, digest
from agentlint.utils.cache_db import cache_writer

if TYPE_CHECKING:
    from concurrent.futures import Future

_RETENTION = 30 * 86400


def _path():
    return _cache_dir().absolute() / "reviews.sqlite3"


@contextmanager
def _writer():
    with cache_writer(_path()) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS reviews (workspace TEXT, session TEXT, updated REAL, "
            "initial TEXT, data TEXT, PRIMARY KEY(workspace,session))"
        )
        yield db


@contextmanager
def update(root: str, *, before: bool, prepared: tuple[str, Future[dict]] | None = None):
    """Serialize updates for sibling agents. Capture dirty paths once per session."""
    key = digest(root), digest(_session_key())
    now = time.time()
    # On first use, collect Git state before opening the database so its schema
    # and first review commit together. A sibling may still win the race below.
    # Wait outside the writer lock. A committed sibling baseline always wins.
    if before and prepared and prepared[0] == root:
        initial = prepared[1].result()
    else:
        initial = None if _path().exists() else baseline(root, before=before)
    with _writer() as db:
        query = "SELECT data FROM reviews WHERE workspace=? AND session=? AND updated>?"
        args = (*key, now - _RETENTION)
        row = db.execute(query, args).fetchone()
        if not row and initial is None:
            # Git status can be slow. Release the writer while it runs, then
            # preserve any baseline and edits a sibling stored in the meantime.
            db.commit()
            initial = baseline(root, before=before)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(query, args).fetchone()
        if not row:
            db.execute("DELETE FROM reviews WHERE updated<=?", (now - _RETENTION,))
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
        keys = session_keys(session_id, platform, stored=True)
        query += " AND session IN (" + ",".join("?" for _ in keys) + ")"
        args.extend(digest(k) for k in keys)
    rows = db.execute(query + " ORDER BY updated DESC LIMIT 2", args).fetchall()
    if not last and len(rows) > 1:
        raise ValueError("Ambiguous session ID. Select an adapter.")
    return rows[0] if rows else None


def _read_row(root, *, last=False, session_id=None, platform=None):
    path = _path()
    if not path.exists() or path.is_symlink():
        return None
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        return _select(db, root, last=last, session_id=session_id, platform=platform)


def evidence_keys(
    root: str, session_id: str, platform: str | None, history: list[dict]
) -> set[str]:
    """A missing review database cannot establish that a host ID is unambiguous."""
    keys = session_keys(session_id, platform, stored=True)
    if platform:
        return keys
    matches = {
        r["session_id"]
        for r in history
        if r["repo"] == root and isinstance(r.get("session_id"), str) and r["session_id"] in keys
    }
    review = _read_row(root, session_id=session_id)
    if review:
        matches.update(k for k in keys if digest(k) == review[0])
    if len(matches) > 1:
        raise ValueError("Ambiguous session ID. Select an adapter.")
    return matches or keys


def read(
    project_dir: str, *, last=False, session_id=None, platform=None
) -> tuple[Scope, dict] | None:
    """Read without initializing a database or inspecting another worktree."""
    root = workspace_dir(project_dir)
    row = _read_row(root, last=last, session_id=session_id, platform=platform)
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
