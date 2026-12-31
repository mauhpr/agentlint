"""Lightweight Click entry point. Passive observations never load policy or CI."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import sys
from importlib import import_module

import click

from agentlint import __version__
from agentlint.adapters import get_adapter
from agentlint.models import AgentEvent, to_hook_event


def _resolve_project_dir(project_dir: str | None = None) -> str:
    """Resolve project directory from explicit arg or environment."""
    return (
        project_dir
        or os.environ.get("AGENTLINT_PROJECT_DIR")
        or os.environ.get("CLAUDE_PROJECT_DIR")
        or os.getcwd()
    )


def _configure_logging() -> None:
    level = os.environ.get("AGENTLINT_LOG_LEVEL", "WARNING").upper()
    logging.basicConfig(
        level=getattr(logging, level, logging.WARNING),
        format="%(name)s: %(message)s",
        stream=sys.stderr,
    )


class _AgentLintGroup(click.Group):
    """Load the complete command set only for an active command or help."""

    def get_command(self, ctx, cmd_name):
        if cmd_name not in self.commands:
            import_module("agentlint.cli")
        return super().get_command(ctx, cmd_name)

    def list_commands(self, ctx):
        import_module("agentlint.cli")
        return super().list_commands(ctx)

    def invoke(self, ctx):
        from agentlint.adapters._utils import UnreadableSettingsError
        from agentlint.offline import OfflineUnavailable

        try:
            return super().invoke(ctx)
        except OfflineUnavailable as exc:
            raise click.ClickException(
                f"Verification incomplete. {exc}. No unrestricted fallback was used."
            ) from exc
        except UnreadableSettingsError as exc:
            raise click.ClickException(str(exc)) from exc


@click.group(cls=_AgentLintGroup)
@click.version_option(__version__, prog_name="agentlint", message="agentlint %(version)s")
def main():
    """AgentLint - Real-time quality guardrails for AI coding agents."""
    _configure_logging()


@main.command()
@click.option(
    "--event",
    required=True,
)
@click.option("--adapter", required=True, help="Supported adapter name")
@click.option("--project-dir", default=None, help="Project directory")
def observe(event: str, adapter: str, project_dir: str | None):
    """Passively record native lifecycle state. Never decide an approval."""
    try:
        adapter_obj = get_adapter(adapter)
        raw = json.loads(sys.stdin.read(2_000_001))
        if not isinstance(raw, dict):
            raise ValueError("Expected a hook object")
        adapter_obj.observe_activity(event, raw, _resolve_project_dir(project_dir))
        try:
            translated = adapter_obj.translate_event(event)
        except ValueError:
            from agentlint.models import to_agent_event

            translated = to_agent_event(to_hook_event(event))
        if translated in {AgentEvent.POST_TOOL_USE, AgentEvent.POST_TOOL_FAILURE}:
            from agentlint.activity import pending_context
            from agentlint.adapters.normalize import activity_payload

            pending = pending_context(
                _resolve_project_dir(project_dir),
                activity_payload(adapter_obj, raw).get("session_id"),
                platform=adapter,
            )
            if pending:
                click.echo(adapter_obj.formatter.add_activity_context(None, translated, pending))
    except (OSError, ValueError, TypeError, sqlite3.Error):
        click.echo("AgentLint: activity observation unavailable; host state unknown", err=True)
    if event == "SubagentStop":
        click.echo("{}")
