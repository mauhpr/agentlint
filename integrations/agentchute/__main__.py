"""Run manually from a trusted source checkout with python -m integrations.agentchute."""

from __future__ import annotations

import click

from .client import endpoint
from .flush import _MAX_BATCH, flush_queue
from .refresh import refresh_feed, refresh_policy


@click.group()
def main() -> None:
    """Manage AgentChute snapshots and legacy queue exports explicitly."""


@main.command("refresh-policy")
def policy() -> None:
    """Request and validate the current policy."""
    version = refresh_policy()
    click.echo(f"Cached policy version {version}")


@main.command("refresh-feed")
@click.argument("name")
def feed(name: str) -> None:
    """Request one named feed."""
    refresh_feed(name)
    click.echo(f"Cached feed {name}")


@main.command()
@click.option("--send", is_flag=True, help="Export this batch and advance the legacy cursor.")
@click.option("--limit", type=click.IntRange(1, _MAX_BATCH), default=_MAX_BATCH, show_default=True)
def flush(send: bool, limit: int) -> None:
    """Preview pending legacy metadata locally. Use --send to transmit one batch."""
    target = endpoint()
    try:
        count, skipped = flush_queue(send=send, limit=limit)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    except OSError as exc:
        raise click.ClickException("Cannot update the legacy queue.") from exc
    action = "Sent" if send else "Local preview only. Would send"
    click.echo(f"{action} {count} event(s) to {target}. Skipped {skipped} invalid line(s).")


if __name__ == "__main__":
    main()
