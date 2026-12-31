"""MCP (Model Context Protocol) adapter for AgentLint.

Provides two integration modes:
1. MCP Server mode — exposes AgentLint as an MCP server (existing functionality)
2. MCP Interceptor mode — prepares for SEP-1763 interceptor framework
"""

from __future__ import annotations

import json
import os
from typing import Any

from agentlint.adapters.base import AgentAdapter
from agentlint.adapters.normalize import CANONICAL_TOOLS
from agentlint.config import load_config
from agentlint.models import (
    AgentEvent,
    HookEvent,
    NormalizedTool,
    to_agent_event,
)

# Mapping from MCP tool event names to generic AgentEvent
_MCP_EVENT_MAP: dict[str, AgentEvent] = {
    "tools/call/request": AgentEvent.PRE_TOOL_USE,
    "tools/call/response": AgentEvent.POST_TOOL_USE,
    "prompts/get/request": AgentEvent.PRE_TOOL_USE,
    "resources/read/request": AgentEvent.PRE_TOOL_USE,
}


class MCPAdapter(AgentAdapter):
    """AgentAdapter implementation for MCP hosts.

    Mode 1 (active): MCP Server — provides check_content, list_rules, etc.
    Mode 2 (future): MCP Interceptor — intercepts tools/call requests.
    """

    @property
    def platform_name(self) -> str:
        return "mcp"

    @property
    def formatter(self):
        from agentlint.formats.plain_json import PlainJsonFormatter

        return PlainJsonFormatter()

    def resolve_project_dir(self) -> str:
        return (
            os.environ.get("AGENTLINT_PROJECT_DIR")
            or os.environ.get("CLAUDE_PROJECT_DIR")
            or os.getcwd()
        )

    def resolve_session_key(self) -> str:
        return (
            os.environ.get("AGENTLINT_SESSION_ID")
            or os.environ.get("MCP_SESSION_ID")
            or f"pid-{os.getppid()}"
        )

    def translate_event(self, native_event: str) -> AgentEvent:
        try:
            return _MCP_EVENT_MAP[native_event]
        except KeyError:
            # Fall back to generic parsing
            return AgentEvent.from_string(native_event)

    def normalize_tool_name(self, native_tool: str) -> str:
        """MCP tools use arbitrary names — normalize known ones."""
        # Strip MCP: prefix if present
        if native_tool.startswith("MCP:"):
            native_tool = native_tool[4:]
        mapping = {
            "write": NormalizedTool.FILE_WRITE,
            "file_write": NormalizedTool.FILE_WRITE,
            "edit": NormalizedTool.FILE_EDIT,
            "file_edit": NormalizedTool.FILE_EDIT,
            "bash": NormalizedTool.SHELL,
            "shell": NormalizedTool.SHELL,
            "read": NormalizedTool.FILE_READ,
            "grep": NormalizedTool.SEARCH,
            "search": NormalizedTool.SEARCH,
            "web_fetch": NormalizedTool.WEB_FETCH,
            "web_search": NormalizedTool.WEB_SEARCH,
        }
        return mapping.get(native_tool.lower(), NormalizedTool.UNKNOWN).value

    def install_hooks(
        self,
        project_dir: str,
        scope: str = "project",
        dry_run: bool = False,
        cmd: str | None = None,
    ) -> None:
        """Print MCP server configuration for various hosts."""
        import click

        click.echo("Add this to your MCP host configuration:")
        click.echo(
            json.dumps(
                {
                    "mcpServers": {
                        "agentlint": {
                            "command": _mcp_command(cmd),
                            "args": [],
                            "env": {
                                "AGENTLINT_PROJECT_DIR": os.path.abspath(project_dir),
                            },
                        }
                    }
                },
                indent=2,
            )
        )

    def uninstall_hooks(
        self,
        project_dir: str,
        scope: str = "project",
    ) -> None:
        """No-op — MCP is configured via host settings, not project files."""
        pass

    def check_content(
        self,
        content: str,
        file_path: str,
        tool_name: str = "Write",
        event: str = "PreToolUse",
    ) -> list[dict[str, Any]]:
        """MCP server mode: check content against rules."""
        operation = self.normalize_tool_name(tool_name)
        if operation not in CANONICAL_TOOLS:
            from agentlint.tool_calls import analysis_gap

            return [
                analysis_gap(
                    "Use Write or Edit for files, Bash for shell commands, or check_patch for a patch.",
                    file_path,
                ).to_dict()
            ]
        shell = operation == NormalizedTool.SHELL.value
        tool_input = {"command": content} if shell else {"file_path": file_path, "content": content}
        return self.check_event(event, tool_name, tool_input, None if shell else content)

    def check_event(
        self, event: str, tool_name: str, tool_input: dict, file_content: str | None = None
    ) -> list[dict[str, Any]]:
        """Evaluate native, generic and hook event names using the same project rules."""
        try:
            agent_event = self.translate_event(event)
        except ValueError:
            try:
                agent_event = to_agent_event(HookEvent.from_string(event))
            except ValueError as exc:
                return [{"error": str(exc)}]

        from agentlint.proposals import evaluate_embedded

        result = evaluate_embedded(
            self, agent_event, tool_name, tool_input, self.resolve_project_dir(), file_content
        )
        return [v.to_dict() for v in result.violations]

    def list_rules(self, pack: str | None = None) -> list[dict[str, Any]]:
        """MCP server mode: list all available rules."""
        from agentlint.packs import (
            PACK_MODULES,
            load_custom_rules,
            load_installed_rules,
            load_rules,
        )

        project_dir = self.resolve_project_dir()
        config = load_config(project_dir)
        all_rules = load_rules(list(PACK_MODULES.keys()))
        all_rules.extend(load_installed_rules())
        if config.custom_rules_dir:
            all_rules.extend(load_custom_rules(config.custom_rules_dir, project_dir))
        try:
            from agentlint.agentchute.policy import build_policy_rules

            all_rules.extend(build_policy_rules())
        except Exception:
            pass
        if pack:
            all_rules = [r for r in all_rules if r.pack == pack]
        return [
            {
                "id": r.id,
                "description": r.description,
                "severity": r.severity.value,
                "events": [e.value for e in r.events],
                "pack": r.pack,
            }
            for r in sorted(all_rules, key=lambda r: (r.pack, r.id))
        ]

    def get_config(self) -> dict[str, Any]:
        """MCP server mode: get current configuration."""
        config = load_config(self.resolve_project_dir())
        return {
            "severity": config.severity,
            "packs": config.packs,
            "custom_rules_dir": config.custom_rules_dir,
            "rules": config.rules,
        }


def _mcp_command(cmd: str | None) -> str:
    """The MCP server executable, next to the resolved agentlint binary if present.

    `setup` passes the path of the `agentlint` CLI; the MCP server is the separate
    `agentlint-mcp` entry point (installed with the `agentlint[mcp]` extra).
    """
    if cmd:
        candidate = os.path.join(os.path.dirname(cmd), "agentlint-mcp")
        if os.path.basename(cmd) == "agentlint" and os.path.exists(candidate):
            return candidate
        if os.path.basename(cmd) == "agentlint-mcp":
            return cmd
    return "agentlint-mcp"
