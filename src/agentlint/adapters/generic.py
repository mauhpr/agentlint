"""Generic adapter for custom agent frameworks and tooling.

Pipe a JSON tool call to ``agentlint check --adapter generic --event <event>``;
AgentLint prints a JSON decision and exits non-zero when the call is blocked.
See docs/agents/generic.md for the input and output shapes.
"""

from __future__ import annotations

import os

from agentlint.adapters.base import AgentAdapter
from agentlint.models import AgentEvent, NormalizedTool


class GenericAdapter(AgentAdapter):
    """AgentAdapter implementation for generic HTTP/webhook integrations.

    Expects normalized event names and tool names in the payload.
    """

    @property
    def platform_name(self) -> str:
        return "generic"

    @property
    def formatter(self):
        from agentlint.formats.plain_json import PlainJsonFormatter

        return PlainJsonFormatter()

    def resolve_project_dir(self) -> str:
        return os.environ.get("AGENTLINT_PROJECT_DIR") or os.getcwd()

    def resolve_session_key(self) -> str:
        return os.environ.get("AGENTLINT_SESSION_ID") or f"pid-{os.getppid()}"

    def translate_event(self, native_event: str) -> AgentEvent:
        """Accepts both generic event values and AgentEvent member names."""
        try:
            return AgentEvent.from_string(native_event)
        except ValueError as exc:
            # Try matching against enum member names for convenience
            for member in AgentEvent:
                if member.name == native_event:
                    return member
            raise ValueError(f"Unknown generic event: {native_event}") from exc

    def normalize_tool_name(self, native_tool: str) -> str:
        """Accepts NormalizedTool values directly."""
        try:
            return NormalizedTool(native_tool).value
        except ValueError:
            return NormalizedTool.UNKNOWN.value

    def install_hooks(
        self,
        project_dir: str,
        scope: str = "project",
        dry_run: bool = False,
        cmd: str | None = None,
    ) -> None:
        """Generic adapter does not install hooks; print how to call AgentLint."""
        import click

        agentlint = cmd or "agentlint"
        click.echo("The generic adapter has no hook file. Call AgentLint from your tool:")
        click.echo(f"""
echo '{{"tool_name": "Bash", "tool_input": {{"command": "git push --force origin main"}}}}' \\
  | {agentlint} check --adapter generic --event pre_tool_use --project-dir {os.path.abspath(project_dir)}

Use Claude-style tool names (Bash, Write, Edit) or shell/file_write/file_edit.
The output is JSON; a non-zero exit code means the call is blocked.
Details: https://github.com/mauhpr/agentlint/blob/main/docs/agents/generic.md
""")

    def uninstall_hooks(
        self,
        project_dir: str,
        scope: str = "project",
    ) -> None:
        """No-op for generic adapter."""
        pass
