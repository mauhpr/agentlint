"""Read cached AgentChute feeds locally, including stale snapshots."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentlint.agentchute.settings import has_agentchute_credentials
from agentlint.feeds import MAX_FEED_BYTES
from agentlint.utils import unique_fields
from agentlint.utils.paths import read_local_text

_DEFAULT_TTL_SECONDS = 24 * 60 * 60


def _feeds_dir() -> Path:
    return Path(os.environ.get("AGENTLINT_FEEDS_DIR", "~/.cache/agentlint/feeds")).expanduser()


def _valid_cache_name(name: str) -> bool:
    return bool(name) and all(c.isalnum() or c in "-_" for c in name)


def _data_path(feed_name: str) -> Path:
    if not _valid_cache_name(feed_name):
        raise ValueError("Invalid cache name.")
    return _feeds_dir() / f"{feed_name}.json"


def _meta_path(feed_name: str) -> Path:
    return _data_path(feed_name).with_suffix(".meta")


@dataclass
class _CachedFeed:
    """In-memory representation of one feed's persisted state."""

    data: Any
    fetched_at: float
    etag: str | None
    ttl: int

    @property
    def is_fresh(self) -> bool:
        return (time.time() - self.fetched_at) < self.ttl


def _read_cache(feed_name: str, *, require_metadata: bool = False) -> _CachedFeed | None:
    """Load a feed's cached data + metadata. Returns None if either side
    is missing or unparseable."""
    data_p = _data_path(feed_name)
    meta_p = _meta_path(feed_name)
    try:
        meta = json.loads(read_local_text(meta_p, limit=64 * 1024), object_pairs_hook=unique_fields)
        if not isinstance(meta, dict) or (
            require_metadata and not {"fetched_at", "ttl"} <= meta.keys()
        ):
            return None
        fetched_at = float(meta.get("fetched_at", 0))
        ttl = int(meta.get("ttl", _DEFAULT_TTL_SECONDS))
        data = json.loads(
            read_local_text(data_p, limit=MAX_FEED_BYTES), object_pairs_hook=unique_fields
        )
        return _CachedFeed(data=data, fetched_at=fetched_at, etag=meta.get("etag"), ttl=ttl)
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        return None


def get(feed_name: str, default: Any = None, *, allow_network: bool = False) -> Any:
    """Return the last local snapshot or the rule's default.

    Retain the legacy credential gate so an unpaired installation ignores old feeds.
    The compatibility argument ``allow_network`` has no effect, even when true.
    """
    if not _meta_path(feed_name).is_file() or not has_agentchute_credentials():
        return default
    cached = _read_cache(feed_name)
    return cached.data if cached is not None else default


def clear(feed_name: str | None = None) -> int:
    """Clear a named snapshot or complete legacy pairs, preserving unrelated files."""
    operator_dir = os.environ.get("AGENTLINT_LOCAL_FEEDS_DIR")
    if operator_dir and _feeds_dir().resolve() == Path(operator_dir).resolve():
        return 0
    if feed_name is None:
        removed = 0
        for meta in _feeds_dir().glob("*.meta"):
            name = meta.stem
            if not _valid_cache_name(name):
                continue
            if _read_cache(name, require_metadata=True) is not None:
                removed += clear(name)
        return removed

    count = 0
    for path in (_data_path(feed_name), _meta_path(feed_name)):
        if path.is_file() and not path.is_symlink():
            path.unlink()
            count += 1
    return count
