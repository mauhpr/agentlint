"""Session state persistence for AgentLint.

Each agent session gets a JSON file in ~/.cache/agentlint/sessions/
so that state survives across separate hook invocations within the
same session.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path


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


def load_session(key: str | None = None) -> dict:
    """Load session state from disk; returns empty dict if missing."""
    path = _session_path(key)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return {}
    return {}


def save_session(state: dict, key: str | None = None) -> None:
    """Persist session state to disk."""
    path = _session_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(state)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        stream.write(data)
    os.replace(stream.name, path)


def _drift_files(key: str | None):
    prefix = native_key("drift", key or _session_key())
    return _cache_dir().glob(f"{prefix}-*.json")


def agent_drift_key(agent_id: str) -> str:
    """Named agents update separate files, even when they share a parent session."""
    return native_key(native_key("drift", _session_key()), agent_id)


def cleanup_session(key: str | None = None) -> None:
    """Remove the session file (called on Stop)."""
    path = _session_path(key)
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)
        for child in _drift_files(key):
            child.unlink(missing_ok=True)


def native_key(platform: str, identity: str) -> str:
    return platform + "-" + hashlib.sha256(identity.encode()).hexdigest()


def operation_directory(context, test_command: str | None = None) -> Path | None:
    """Resolve the literal cd and git -C chain leading to a test or commit."""
    from agentlint.runners import runner_directory, runner_operations
    from agentlint.utils.shell import split_operations, unwrap_simple_command

    directory = Path(context.working_directory or context.project_dir)
    operations = (
        runner_operations(
            context.command or "", context.config.get("_evidence", {}).get("suites", [])
        )
        if test_command
        else split_operations(context.command or "")
    )
    for op in operations or []:
        words = unwrap_simple_command(list(op.words)) or []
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


def session_keys(session_id: str | None, platform: str | None = None) -> set[str]:
    """Resolve the keys for a selected host session."""
    keys = {_session_key()}
    if session_id:
        keys = {session_id} if session_id == _session_key() else set()
        keys.update(
            native_key(p, session_id) for p in ([platform] if platform else ["claude", "codex"])
        )
    return keys


def drift_diagnostics(project_dir: str, session_id: str | None, platform: str | None) -> list[dict]:
    """Read only the selected session and worktree. Never enumerate unrelated sessions."""
    keys = session_keys(session_id, platform)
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
                    )
                )
    return groups
