"""One-shot refresh of a policy or a single named feed."""

from __future__ import annotations

import json
import re
import time

import click

from agentlint.agentchute import feeds, policy
from agentlint.utils.storage import write_atomic

from .client import get_snapshot

_MAX_POLICY_BYTES = 512 * 1024


def refresh_policy() -> int | None:
    cached = policy.load_cached_policy()
    etag = policy._read_meta().get("etag") if cached is not None else None
    snapshot = get_snapshot("policy", etag, _MAX_POLICY_BYTES)
    if snapshot is None:
        return (cached or {}).get("version")
    data, headers = snapshot
    errors = policy.validate_policy(data)
    if errors:
        raise click.ClickException("; ".join(errors))

    try:
        write_atomic(policy._policy_path(), json.dumps(data, sort_keys=True))
    except OSError as exc:
        raise click.ClickException("Cannot store policy. Previous snapshot retained.") from exc
    policy._write_meta(
        {
            "etag": headers.get("ETag"),
            "fetched_at": time.time(),
            "version": data.get("version"),
            "updated_at": data.get("updated_at"),
            "error": None,
        }
    )
    return data.get("version")


def refresh_feed(name: str) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise click.ClickException("Invalid feed name")
    cached = feeds._read_cache(name)
    snapshot = get_snapshot(f"feeds/{name}", cached.etag if cached else None, feeds._MAX_FEED_BYTES)
    if snapshot is None:
        return
    data, headers = snapshot
    try:
        ttl = int(headers.get("X-Feed-TTL", feeds._DEFAULT_TTL_SECONDS))
    except (TypeError, ValueError) as exc:
        raise click.ClickException("Invalid feed TTL") from exc
    if not feeds._write_cache(name, data, headers.get("ETag"), ttl):
        raise click.ClickException("Feed payload too large")
