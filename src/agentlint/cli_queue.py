"""Queue-related Click commands.

Inspect retained metadata without revealing arbitrary fields from historic events.
"""

from __future__ import annotations

import json
from collections import deque
from typing import Any

import click


def register_queue_commands(main: Any) -> None:
    """Register the local AgentChute queue command group."""

    @main.group("queue", hidden=True)
    def queue_group() -> None:
        """Inspect or retire legacy AgentChute queue data locally."""

    @queue_group.command("status")
    def queue_status_command() -> None:
        """Show local AgentChute queue status."""
        from agentlint.agentchute.queue import queue_status

        status_data = queue_status()
        if status_data.get("error"):
            raise click.ClickException(status_data["error"])
        click.echo(f"Queue: {status_data['queue_path']}")
        click.echo(f"Pending: {status_data['pending']}")
        click.echo(f"Queued total: {status_data['queued']}")
        click.echo(f"Delivered cursor: {status_data['delivered_cursor']}")
        click.echo(f"Failures: {status_data['failures']}")

    @queue_group.command("discard-pending")
    @click.option("--yes", is_flag=True, help="Skip confirmation")
    def queue_discard_pending_command(yes: bool) -> None:
        """Retire pending entries locally. The original file remains available."""
        from agentlint.agentchute.queue import mark_existing_events_delivered, pending_snapshot

        try:
            snapshot = pending_snapshot()
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        cursor, total, _ = snapshot
        pending = total - cursor
        if pending <= 0:
            click.echo("AgentChute queue: no pending events.")
            return
        if not yes and not click.confirm(
            f"Discard {pending} pending AgentChute event(s) without uploading?",
            default=False,
        ):
            click.echo("AgentChute queue unchanged.")
            return
        try:
            skipped = mark_existing_events_delivered(expected=snapshot)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        except OSError as exc:
            raise click.ClickException("Cannot update the legacy queue.") from exc
        click.echo(f"AgentChute queue: discarded {skipped} pending event(s) locally.")

    @queue_group.command("inspect")
    @click.option(
        "--last",
        "last_n",
        default=5,
        type=click.IntRange(min=1, max=1000),
        help="Show the last N queued events",
    )
    def queue_inspect(last_n: int) -> None:
        """Show privacy-safe queued event summaries."""
        from agentlint.agentchute.queue import _queue_path, _read_lines
        from agentlint.models import HookEvent

        allowed_events = tuple(e.value for e in HookEvent) + ("AgentLintTest",)

        def summary(raw: str) -> str:
            try:
                item = json.loads(raw)
            except (ValueError, RecursionError):
                return "poison line: invalid JSON"
            event = item.get("event") if isinstance(item, dict) else None
            if not isinstance(event, dict):
                return "Invalid event envelope."
            kind = event.get("event")
            tool = event.get("tool_name")
            offset = item.get("line_offset")
            issues = event.get("violations", [])
            if kind not in allowed_events:
                kind = "unknown event"
            if tool not in ("Bash", "Read", "Write", "Edit", "Glob", "Grep", "agentlint"):
                tool = "other"
            return (
                f"{offset if type(offset) is int else '?'}: {kind} {tool} "
                f"violations={len(issues) if isinstance(issues, list) else '?'}"
            )

        try:
            lines = deque((summary(line) for line in _read_lines()), maxlen=last_n)
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        if not lines:
            click.echo("Queue is empty.")
            return
        for line in lines:
            click.echo(line)
        click.echo(f"Queue file: {_queue_path()}")
