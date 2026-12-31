"""Cursor IDE adapter for AgentLint."""

from __future__ import annotations

import os
from pathlib import Path

from agentlint.adapters._utils import hook_command, resolve_command, update_json_hooks
from agentlint.adapters.base import AgentAdapter
from agentlint.models import AgentEvent, NormalizedTool

# Mapping from Cursor native event names to generic AgentEvent
_CURSOR_EVENT_MAP: dict[str, AgentEvent] = {
    "sessionStart": AgentEvent.SESSION_START,
    "sessionEnd": AgentEvent.SESSION_END,
    "preToolUse": AgentEvent.PRE_TOOL_USE,
    "postToolUse": AgentEvent.POST_TOOL_USE,
    "postToolUseFailure": AgentEvent.POST_TOOL_FAILURE,
    "subagentStart": AgentEvent.SUB_AGENT_START,
    "subagentStop": AgentEvent.SUB_AGENT_STOP,
    "beforeShellExecution": AgentEvent.PRE_TOOL_USE,
    "afterShellExecution": AgentEvent.POST_TOOL_USE,
    "beforeMCPExecution": AgentEvent.PRE_TOOL_USE,
    "afterMCPExecution": AgentEvent.POST_TOOL_USE,
    "beforeReadFile": AgentEvent.PRE_TOOL_USE,
    "afterFileEdit": AgentEvent.POST_TOOL_USE,
    "beforeSubmitPrompt": AgentEvent.USER_PROMPT,
    "preCompact": AgentEvent.PRE_COMPACT,
    "stop": AgentEvent.STOP,
    "afterAgentResponse": AgentEvent.NOTIFICATION,
    "afterAgentThought": AgentEvent.NOTIFICATION,
}

# Mapping from Cursor tool names to NormalizedTool
_CURSOR_TOOL_MAP: dict[str, NormalizedTool] = {
    "Write": NormalizedTool.FILE_WRITE,
    "Read": NormalizedTool.FILE_READ,
    "Shell": NormalizedTool.SHELL,
    "Grep": NormalizedTool.SEARCH,
    "Delete": NormalizedTool.FILE_WRITE,
    "Task": NormalizedTool.SUB_AGENT,
}


def _build_hooks(cmd: str) -> dict:
    """Build the Cursor hooks.json configuration."""
    config = {
        "version": 1,
        "hooks": {
            "preToolUse": [
                {
                    "matcher": "Shell|Write|Delete",
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event preToolUse --adapter cursor",
                    "timeout": 5,
                }
            ],
            "postToolUse": [
                {
                    "matcher": "Shell|Write|Delete",
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event postToolUse --adapter cursor",
                    "timeout": 10,
                }
            ],
            "beforeShellExecution": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event beforeShellExecution --adapter cursor",
                    "timeout": 5,
                }
            ],
            "afterFileEdit": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event afterFileEdit --adapter cursor",
                    "timeout": 10,
                }
            ],
            "beforeSubmitPrompt": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event beforeSubmitPrompt --adapter cursor",
                    "timeout": 5,
                }
            ],
            "subagentStart": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event subagentStart --adapter cursor",
                    "timeout": 5,
                }
            ],
            "subagentStop": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} check --event subagentStop --adapter cursor",
                    "timeout": 10,
                }
            ],
            "stop": [
                {
                    "_agentlint": "v2",
                    "command": f"{cmd} report --adapter cursor",
                    "timeout": 30,
                }
            ],
        },
    }

    for native, canonical in [("sessionStart", "check"), ("postToolUseFailure", "observe")]:
        config["hooks"][native] = [
            {
                "_agentlint": "v2",
                "command": f"{cmd} {canonical} --event {native} --adapter cursor",
                "timeout": 5,
            }
        ]
    config["hooks"]["postToolUse"].append(
        {
            "_agentlint": "v2",
            "command": f"{cmd} observe --event postToolUse --adapter cursor",
            "timeout": 5,
        }
    )
    return config


def _hooks_path(scope: str, project_dir: str | None = None) -> Path:
    """Return the path to the Cursor hooks file."""
    if scope == "user":
        return Path.home() / ".cursor" / "hooks.json"
    base = Path(project_dir) if project_dir else Path.cwd()
    return base / ".cursor" / "hooks.json"


class CursorAdapter(AgentAdapter):
    """AgentAdapter implementation for Cursor IDE."""

    @property
    def platform_name(self) -> str:
        return "cursor"

    @property
    def formatter(self):
        from agentlint.formats.cursor_hooks import CursorHookFormatter

        return CursorHookFormatter()

    def resolve_project_dir(self) -> str:
        return (
            os.environ.get("AGENTLINT_PROJECT_DIR")
            or os.environ.get("CURSOR_PROJECT_DIR")
            or os.getcwd()
        )

    def resolve_session_key(self) -> str:
        return (
            os.environ.get("AGENTLINT_SESSION_ID")
            or os.environ.get("CURSOR_SESSION_ID")
            or f"pid-{os.getppid()}"
        )

    def translate_event(self, native_event: str) -> AgentEvent:
        try:
            return _CURSOR_EVENT_MAP[native_event]
        except KeyError as exc:
            raise ValueError(f"Unknown Cursor event: {native_event}") from exc

    def normalize_tool_name(self, native_tool: str) -> str:
        return _CURSOR_TOOL_MAP.get(native_tool, NormalizedTool.UNKNOWN).value

    def install_hooks(
        self,
        project_dir: str,
        scope: str = "project",
        dry_run: bool = False,
        cmd: str | None = None,
    ) -> None:
        """Install AgentLint hooks into Cursor hooks.json."""
        path = _hooks_path(scope, project_dir)
        hooks = _build_hooks(hook_command(cmd or resolve_command()))["hooks"]
        update_json_hooks(path, hooks, dry_run=dry_run, cursor=True)

    def uninstall_hooks(
        self,
        project_dir: str,
        scope: str = "project",
    ) -> None:
        """Remove AgentLint hooks from Cursor hooks.json."""
        update_json_hooks(_hooks_path(scope, project_dir), cursor=True)
