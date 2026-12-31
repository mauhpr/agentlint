"""Queue-related Click commands.

Kept outside the main CLI module so queue presentation and lifecycle behavior
can evolve without adding more responsibilities to ``agentlint.cli``.
"""

from __future__ import annotations

import json
from typing import Any

import click


def register_queue_commands(main: Any) -> None:
    """Register the local AgentChute queue command group."""

    @main.group("queue")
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
        """Mark pending AgentChute events delivered without uploading them."""
        from agentlint.agentchute.queue import mark_existing_events_delivered, queue_status

        status_data = queue_status()
        if status_data.get("error"):
            raise click.ClickException(status_data["error"])
        pending = int(status_data.get("pending", 0) or 0)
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
            skipped = mark_existing_events_delivered()
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        except OSError as exc:
            raise click.ClickException("Cannot update the legacy queue.") from exc
        click.echo(f"AgentChute queue: discarded {skipped} pending event(s) locally.")

    @queue_group.command("inspect")
    @click.option("--last", "last_n", default=5, type=int, help="Show the last N queued events")
    def queue_inspect(last_n: int) -> None:
        """Show privacy-safe queued event summaries."""
        from agentlint.agentchute.queue import _queue_path, _read_lines

        try:
            lines = _read_lines()
        except ValueError as exc:
            raise click.ClickException(str(exc)) from exc
        if not lines:
            click.echo("Queue is empty.")
            return
        for raw in lines[-last_n:]:
            try:
                item = json.loads(raw)
            except json.JSONDecodeError:
                click.echo("poison line: invalid JSON")
                continue
            event = item.get("event") or {}
            click.echo(
                f"{item.get('line_offset', '?')}: {event.get('event', '?')} "
                f"{event.get('tool_name', '')} session={item.get('session_key', '')} "
                f"violations={len(event.get('violations') or [])}"
            )
        click.echo(f"Queue file: {_queue_path()}")
