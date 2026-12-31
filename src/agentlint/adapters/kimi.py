"""Kimi Code CLI adapter for AgentLint.

Kimi (Moonshot AI) provides a native hooks system with 13 lifecycle events.
Configuration is done via TOML in ~/.kimi/config.toml using [[hooks]] arrays.

Reference: https://www.kimi-cli.com/en/customization/hooks.html
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from agentlint.adapters._utils import (
    UnreadableSettingsError,
    hook_command,
    is_agentlint_flat_entry,
    read_settings_snapshot,
    resolve_command,
    save_settings,
)
from agentlint.adapters.base import AgentAdapter
from agentlint.formats.claude_hooks import ClaudeHookFormatter
from agentlint.models import AgentEvent, NormalizedTool

# Mapping from Kimi native event names to generic AgentEvent
_KIMI_EVENT_MAP: dict[str, AgentEvent] = {
    "PreToolUse": AgentEvent.PRE_TOOL_USE,
    "PostToolUse": AgentEvent.POST_TOOL_USE,
    "PostToolUseFailure": AgentEvent.POST_TOOL_FAILURE,
    "UserPromptSubmit": AgentEvent.USER_PROMPT,
    "Stop": AgentEvent.STOP,
    "StopFailure": AgentEvent.STOP,
    "SessionStart": AgentEvent.SESSION_START,
    "SessionEnd": AgentEvent.SESSION_END,
    "SubagentStart": AgentEvent.SUB_AGENT_START,
    "SubagentStop": AgentEvent.SUB_AGENT_STOP,
    "PreCompact": AgentEvent.PRE_COMPACT,
    "PostCompact": AgentEvent.PRE_COMPACT,
    "Notification": AgentEvent.NOTIFICATION,
}

# Mapping from Kimi tool names to NormalizedTool
_KIMI_TOOL_MAP: dict[str, NormalizedTool] = {
    "Shell": NormalizedTool.SHELL,
    "WriteFile": NormalizedTool.FILE_WRITE,
    "StrReplaceFile": NormalizedTool.FILE_EDIT,
    "ReadFile": NormalizedTool.FILE_READ,
    "Grep": NormalizedTool.SEARCH,
    "Glob": NormalizedTool.SEARCH,
    "Task": NormalizedTool.SUB_AGENT,
    "Agent": NormalizedTool.SUB_AGENT,
    "WebFetch": NormalizedTool.WEB_FETCH,
    "WebSearch": NormalizedTool.WEB_SEARCH,
}


def _build_hooks(cmd: str) -> list[dict]:
    """Build the Kimi hooks configuration as TOML-compatible dict entries.

    Kimi uses [[hooks]] arrays in ~/.kimi/config.toml.
    Each hook has: event, command, matcher (optional), timeout (optional).
    """
    return [
        {
            "event": "PreToolUse",
            "matcher": "Shell|WriteFile|StrReplaceFile",
            "_agentlint": "v2",
            "command": f"{cmd} check --event PreToolUse --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "PostToolUse",
            "matcher": "Shell|WriteFile|StrReplaceFile",
            "_agentlint": "v2",
            "command": f"{cmd} check --event PostToolUse --adapter kimi",
            "timeout": 10,
        },
        {
            "event": "UserPromptSubmit",
            "_agentlint": "v2",
            "command": f"{cmd} check --event UserPromptSubmit --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "SubagentStart",
            "_agentlint": "v2",
            "command": f"{cmd} check --event SubagentStart --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "SubagentStop",
            "_agentlint": "v2",
            "command": f"{cmd} check --event SubagentStop --adapter kimi",
            "timeout": 10,
        },
        {
            "event": "Notification",
            "_agentlint": "v2",
            "command": f"{cmd} check --event Notification --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "Stop",
            "_agentlint": "v2",
            "command": f"{cmd} report --adapter kimi",
            "timeout": 30,
        },
        {
            "event": "SessionStart",
            "_agentlint": "v2",
            "command": f"{cmd} check --event SessionStart --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "PostToolUseFailure",
            "_agentlint": "v2",
            "command": f"{cmd} observe --event PostToolUseFailure --adapter kimi",
            "timeout": 5,
        },
        {
            "event": "PostToolUse",
            "_agentlint": "v2",
            "command": f"{cmd} observe --event PostToolUse --adapter kimi",
            "timeout": 5,
        },
    ]


def _config_path(scope: str, project_dir: str | None = None) -> Path:
    """Return the path to the Kimi config file."""
    if scope == "user":
        return Path.home() / ".kimi" / "config.toml"
    base = Path(project_dir) if project_dir else Path.cwd()
    return base / ".kimi" / "config.toml"


def _render_hooks(hooks: list[dict]) -> str:
    """Generate only our scalar hook fields, leaving host TOML untouched."""
    lines = []
    for hook in hooks:
        lines.append("[[hooks]]")
        for key, value in hook.items():
            lines.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
        lines.append("")
    return "\n".join(lines)


def _without_managed_tables(source: str) -> str:
    """Only cut independently parseable hook tables. Validate the full result below."""
    chunks = re.split(r"(?m)(?=^[ \t]*\[)", source)
    kept = []
    for chunk in chunks:
        if chunk.lstrip().startswith("[[hooks]]"):
            try:
                hooks = tomllib.loads(chunk).get("hooks", [])
            except tomllib.TOMLDecodeError:
                hooks = []
            if len(hooks) == 1 and is_agentlint_flat_entry(hooks[0]):
                # A comment introducing the next table belongs to the user.
                lines = chunk.splitlines(keepends=True)
                start = len(lines)
                while start and (
                    not lines[start - 1].strip() or lines[start - 1].lstrip().startswith("#")
                ):
                    start -= 1
                trailing = "".join(lines[start:])
                if trailing.strip():
                    kept.append(trailing)
                continue
        kept.append(chunk)
    return "".join(kept)


def _update_config(path: Path, additions: list[dict] | None, dry_run: bool = False) -> None:
    original, source = read_settings_snapshot(path)
    try:
        config = tomllib.loads(source)
    except (tomllib.TOMLDecodeError, RecursionError) as exc:
        raise UnreadableSettingsError(path) from exc
    hooks = config.get("hooks", [])
    if not isinstance(hooks, list) or not all(isinstance(hook, dict) for hook in hooks):
        raise UnreadableSettingsError(path)
    kept = [hook for hook in hooks if not is_agentlint_flat_entry(hook)]
    if dry_run:
        import click

        click.echo(f"\nDry run — AgentLint entries for {path} (other settings omitted):")
        click.echo(_render_hooks(additions or []))
    if additions is None and kept == hooks:
        return

    text = _without_managed_tables(source) if hooks != kept else source
    if additions:
        if text and not text.endswith("\n"):
            text += "\n"
        text += _render_hooks(additions)
        kept.extend(additions)
    if kept:
        config["hooks"] = kept
    else:
        config.pop("hooks", None)
    try:
        if tomllib.loads(text) != config:
            raise ValueError("Unexpected TOML change")
    except (ValueError, RecursionError) as exc:
        raise UnreadableSettingsError(
            path, "Cannot safely edit these TOML tables. Preview with --dry-run and edit manually."
        ) from exc
    if not dry_run and text != source:
        save_settings(path, text if text.strip() else None, original)


class KimiAdapter(AgentAdapter):
    """AgentAdapter implementation for Kimi Code CLI."""

    @property
    def platform_name(self) -> str:
        return "kimi"

    @property
    def formatter(self) -> ClaudeHookFormatter:
        return ClaudeHookFormatter()

    def resolve_project_dir(self) -> str:
        return (
            os.environ.get("AGENTLINT_PROJECT_DIR")
            or os.environ.get("KIMI_PROJECT_DIR")
            or os.getcwd()
        )

    def resolve_session_key(self) -> str:
        return (
            os.environ.get("AGENTLINT_SESSION_ID")
            or os.environ.get("KIMI_SESSION_ID")
            or f"pid-{os.getppid()}"
        )

    def translate_event(self, native_event: str) -> AgentEvent:
        try:
            return _KIMI_EVENT_MAP[native_event]
        except KeyError as exc:
            raise ValueError(f"Unknown Kimi event: {native_event}") from exc

    def normalize_tool_name(self, native_tool: str) -> str:
        return _KIMI_TOOL_MAP.get(native_tool, NormalizedTool.UNKNOWN).value

    def install_hooks(
        self,
        project_dir: str,
        scope: str = "project",
        dry_run: bool = False,
        cmd: str | None = None,
    ) -> None:
        """Install AgentLint hooks into Kimi config.toml."""
        hooks = _build_hooks(hook_command(cmd or resolve_command()))
        _update_config(_config_path(scope, project_dir), hooks, dry_run)

    def uninstall_hooks(
        self,
        project_dir: str,
        scope: str = "project",
    ) -> None:
        """Remove AgentLint hooks from Kimi config.toml."""
        _update_config(_config_path(scope, project_dir), None)
