"""Session state persistence for AgentLint.

Each agent session gets a JSON file in ~/.cache/agentlint/sessions/
so that state survives across separate hook invocations within the
same session.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from agentlint.utils.paths import MAX_FILE_BYTES
from agentlint.utils.storage import write_atomic


def _cache_dir() -> Path:
    """Return the cache directory, reading env var lazily."""
    return Path(os.environ.get("AGENTLINT_CACHE_DIR", "~/.cache/agentlint/sessions")).expanduser()


def workspace_dir(project_dir: str, working_directory: str | None = None) -> str:
    """Find the actual worktree without collapsing linked trees to their common repo."""
    directory = Path(working_directory or project_dir).resolve()
    for candidate in (directory, *directory.parents):
        if (candidate / ".git").exists():
            return str(candidate)
    return str(Path(project_dir).resolve())


def _session_key() -> str:
    """Derive a session key from the environment.

    Checks agent-specific env vars first, then generic, then falls back
    to parent PID for compatibility with standalone usage.
    """
    return (
        os.environ.get("AGENTLINT_SESSION_ID")
        or os.environ.get("CLAUDE_SESSION_ID")
        or os.environ.get("CURSOR_SESSION_ID")
        or os.environ.get("CODEX_SESSION_ID")
        or os.environ.get("OPENAI_SESSION_ID")
        or f"pid-{os.getppid()}"
    )


def _session_path(key: str | None = None) -> Path:
    """Return the path for the session file."""
    key = key or _session_key()
    safe = key.replace("/", "_").replace("\\", "_")
    return _cache_dir() / f"{safe}.json"


def load_session(key: str | None = None, *, strict: bool = False) -> dict:
    """Load session state from disk; returns empty dict if missing."""
    path = _session_path(key)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        if strict:
            raise OSError(errno.EINVAL, "Invalid session state")
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, UnicodeError) as exc:
        if strict:
            raise OSError(errno.EINVAL, "Invalid session state") from exc
    except OSError:
        if strict:
            raise
    return {}


def save_session(state: dict, key: str | None = None) -> None:
    """Persist session state to disk."""
    path = _session_path(key)
    write_atomic(path, json.dumps(state))


def storage_full(exc: BaseException) -> bool:
    return (
        isinstance(exc, OSError) and exc.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", -1)}
    ) or (
        isinstance(exc, sqlite3.Error)
        and getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL
    )


def storage_guidance(exc: BaseException) -> str:
    """Expose the affected directory, never raw exceptions or a host session ID."""
    directory = str(_cache_dir().absolute())
    if storage_full(exc):
        return f"Storage full at {directory!r}. Free disk space there and retry."
    return f"Check session files and permissions in {directory!r} and retry."


def _drift_files(key: str | None):
    prefix = native_key("drift", key or _session_key())
    return _cache_dir().glob(f"{prefix}-*.json")


def agent_drift_key(agent_id: str) -> str:
    """Named agents update separate files, even when they share a parent session."""
    return native_key(native_key("drift", _session_key()), agent_id)


def edit_key(context, target: str) -> str:
    """Scope a pending file or patch within the current session, without storing host IDs."""
    identity = (
        context.agent_platform,
        context.agent_id,
        os.path.abspath(context.project_dir),
        os.path.abspath(context.working_directory or context.project_dir),
        context.tool_name,
        context.tool_use_id,
        target,
    )
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


_MAX_PENDING_BYTES = 2 * MAX_FILE_BYTES


def _snapshot_bytes(entry) -> int:
    if isinstance(entry, str):
        return len(entry.encode("utf-8"))
    if isinstance(entry, dict):
        return sum(
            len(item["before"].encode("utf-8"))
            for item in entry.values()
            if isinstance(item, dict) and isinstance(item.get("before"), str)
        )
    return 0


def remember_edit(cache: dict, key: str, value) -> None:
    """Bound pending and recent calls, including calls whose post event never arrived."""
    cache.pop(key, None)
    size = _snapshot_bytes(value)
    if size > _MAX_PENDING_BYTES:
        return
    total = sum(_snapshot_bytes(item) for item in cache.values()) + size
    while cache and (len(cache) >= 128 or total > _MAX_PENDING_BYTES):
        total -= _snapshot_bytes(cache.pop(next(iter(cache))))
    cache[key] = value


@contextlib.contextmanager
def pending_test_runs(root: str, agent_id: str | None, now: float, max_age: float):
    """Pair concurrent native hooks atomically. Git and the runner execute outside this lock."""
    from agentlint.utils.cache_db import cache_writer

    session = native_key("pending", _session_key())
    scope = native_key("checkout", json.dumps([root, agent_id]))
    with cache_writer(_cache_dir() / "pending-tests.sqlite3") as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS runs (session TEXT, scope TEXT, expires REAL, "
            "data TEXT, PRIMARY KEY(session,scope))"
        )
        db.execute(
            "DELETE FROM runs WHERE expires < ? AND (session != ? OR scope != ?)",
            (now, session, scope),
        )
        row = db.execute(
            "SELECT data FROM runs WHERE session=? AND scope=?", (session, scope)
        ).fetchone()
        try:
            pending = json.loads(row[0]) if row else {}
            if not isinstance(pending, dict):
                raise ValueError
        except (ValueError, RecursionError) as exc:
            raise OSError(errno.EINVAL, "Invalid pending test state") from exc
        yield pending
        if pending:
            # Remember expired starts long enough to reject their late completions.
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?,?,?,?)",
                (session, scope, now + max(30 * 86400, max_age), json.dumps(pending)),
            )
        elif row:
            db.execute("DELETE FROM runs WHERE session=? AND scope=?", (session, scope))


def cleanup_session(key: str | None = None) -> None:
    """Remove the session file (called on Stop)."""
    path = _session_path(key)
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
        for child in _drift_files(key):
            child.unlink(missing_ok=True)
    database = _cache_dir() / "pending-tests.sqlite3"
    if database.is_file():
        from agentlint.utils.cache_db import cache_writer

        with contextlib.suppress(OSError, sqlite3.Error), cache_writer(database) as db:
            db.execute(
                "DELETE FROM runs WHERE session=?", (native_key("pending", key or _session_key()),)
            )


def native_key(platform: str, identity: str) -> str:
    return platform + "-" + hashlib.sha256(identity.encode()).hexdigest()


def operation_directory(context, test_command: str | None = None) -> Path | None:
    """Resolve the literal cd and git -C chain leading to a test or commit."""
    from agentlint.runner_shell import observed_group
    from agentlint.runners import runner_directory, runner_operations
    from agentlint.utils.shell import invocation_words, split_operations

    directory = Path(context.working_directory or context.project_dir)
    command = context.command or ""
    suites = context.config.get("_evidence", {}).get("suites", [])
    operations = (
        runner_operations(command, suites) or observed_group(command, suites)
        if test_command
        else split_operations(command)
    )
    for op in operations or []:
        words = invocation_words(list(op.words)) or []
        if not words:
            continue
        binary = Path(words[0]).name
        args = words[1:]
        if binary == "cd":
            if args[:1] == ["--"]:
                args = args[1:]
            if len(args) != 1 or args[0] == "-" or op.separator not in {"&&", ";", "\n"}:
                return None
            directory = directory / Path(args[0]).expanduser()
            continue
        if test_command:
            if op.text != test_command:
                continue
            override = runner_directory(binary, args)
            if override is None:
                return None
            directory /= override
        else:
            if binary != "git":
                continue
            target = directory
            while len(args) >= 2 and args[0] in {"-C", "-c"}:
                if args[0] == "-C":
                    target /= args[1]
                args = args[2:]
            if args[:1] != ["commit"] or "--no-edit" in args or "--dry-run" in args:
                continue
            directory = target
        if any(c in str(directory) for c in "$`*?"):
            return None
        return directory.resolve()
    return None


def operation_workspace(context, test_command: str | None = None) -> str | None:
    """Preserve the effective directory until the caller needs its enclosing worktree."""
    directory = operation_directory(context, test_command)
    if directory is None:
        return None
    root = workspace_dir(str(directory))
    if not (Path(root) / ".git").exists() and directory.is_relative_to(
        Path(context.project_dir).resolve()
    ):
        return str(Path(context.project_dir).resolve())
    return root


def session_keys(
    session_id: str | None, platform: str | None = None, *, stored: bool = False
) -> set[str]:
    """Resolve a host selection. Only compare arbitrary raw IDs in records, never paths."""
    if not session_id:
        return {_session_key()}
    if platform:
        return {native_key(platform, session_id)}
    keys = {native_key(p, session_id) for p in ("claude", "codex")}
    if stored or session_id == _session_key():
        keys.add(session_id)
    return keys


def other_checkout_tests(session: dict, state: dict) -> bool:
    """Disclose a mismatch without displaying other worktrees or agents' data."""
    return any(
        row.get("_drift_last_test")
        and row.get("_drift_agent") == state.get("_drift_agent")
        and row.get("_drift_worktree") != state.get("_drift_worktree")
        for row in [session, *session.get("_drift_scopes", {}).values()]
    )


def test_description(last: dict) -> str:
    command = last.get("command", "test")
    revision = last.get("revision") or "unknown"
    code = last.get("exit_code")
    detail = f"{command} #{last['fingerprint']} · HEAD {revision[:12]} · shell exit {code if code is not None else 'unknown'} · {last['result']}"
    if last.get("reason"):
        detail += f" ({last['reason']})"
    return detail


def drift_diagnostics(
    project_dir: str,
    session_id: str | None,
    platform: str | None,
    *,
    allowed: set[str] | None = None,
) -> list[dict]:
    """Read only the selected session and worktree. Never enumerate unrelated sessions."""
    keys = session_keys(session_id, platform)
    if allowed is not None:
        keys.intersection_update(allowed)
    groups = []
    root = workspace_dir(project_dir)
    keys.update(child.stem for key in tuple(keys) for child in _drift_files(key))
    for key in sorted(keys):
        session = load_session(key)
        for state in [session, *session.get("_drift_scopes", {}).values()]:
            if state.get("_drift_worktree") == root:
                groups.append(
                    dict(
                        agent_id=state.get("_drift_agent"),
                        worktree=root,
                        edited_files=sorted(state.get("edited_files", [])),
                        test_results=state.get(
                            "_test_results", dict(passed=0, failed=0, skipped=0, unknown=0)
                        ),
                        test_reasons=state.get("_test_reasons", {}),
                        project_tests=state.get("_project_tests", {}),
                        last_test=state.get("_drift_last_test"),
                        other_checkout_tests=other_checkout_tests(session, state),
                    )
                )
    return groups
