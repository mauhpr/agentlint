"""Read cached AgentChute feeds locally, including stale snapshots."""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentlint.agentchute.settings import has_agentchute_credentials
from agentlint.utils.storage import write_atomic

logger = logging.getLogger("agentlint.agentchute.feeds")

# Default refresh window. A feed is considered fresh for this many seconds
# after fetch. Individual feeds can override via the ``ttl`` key in their
# meta file.
_DEFAULT_TTL_SECONDS = 24 * 60 * 60  # 24 hours

# Hard ceiling on a single feed's payload, to avoid pathological cases
# where a misconfigured server returns a 1GB blob.
_MAX_FEED_BYTES = 10 * 1024 * 1024  # 10 MB


def _feeds_dir() -> Path:
    """Resolve the on-disk cache root for feeds.

    Reads ``AGENTLINT_FEEDS_DIR`` lazily so tests can isolate via
    ``monkeypatch.setenv``."""
    return Path(os.environ.get("AGENTLINT_FEEDS_DIR", "~/.cache/agentlint/feeds")).expanduser()


def _data_path(feed_name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in feed_name)
    return _feeds_dir() / f"{safe}.json"


def _meta_path(feed_name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in feed_name)
    return _feeds_dir() / f"{safe}.meta"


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


def _read_cache(feed_name: str) -> _CachedFeed | None:
    """Load a feed's cached data + metadata. Returns None if either side
    is missing or unparseable."""
    data_p = _data_path(feed_name)
    meta_p = _meta_path(feed_name)
    if not data_p.exists() or not meta_p.exists():
        return None
    try:
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        data = json.loads(data_p.read_text(encoding="utf-8"))
        if not isinstance(meta, dict):
            return None
        return _CachedFeed(
            data=data,
            fetched_at=float(meta.get("fetched_at", 0)),
            etag=meta.get("etag"),
            ttl=int(meta.get("ttl", _DEFAULT_TTL_SECONDS)),
        )
    except (OSError, ValueError, TypeError, OverflowError):
        return None


def _write_cache(feed_name: str, data: Any, etag: str | None, ttl: int) -> bool:
    """Persist a local feed snapshot and its metadata."""
    serialized = json.dumps(data)
    if len(serialized.encode("utf-8")) > _MAX_FEED_BYTES:
        logger.warning(
            "agentlint.agentchute.feeds: feed '%s' exceeds %d bytes — refusing to cache",
            feed_name,
            _MAX_FEED_BYTES,
        )
        return False
    write_atomic(_data_path(feed_name), serialized)
    write_atomic(
        _meta_path(feed_name),
        json.dumps(
            {
                "fetched_at": time.time(),
                "etag": etag,
                "ttl": ttl,
            }
        ),
    )
    return True


def get(feed_name: str, default: Any = None, *, allow_network: bool = False) -> Any:
    """Return the last local snapshot or the rule's default.

    Retain the legacy credential gate so an unpaired installation ignores old feeds.
    The compatibility argument ``allow_network`` has no effect, even when true.
    """
    if not has_agentchute_credentials():
        return default
    cached = _read_cache(feed_name)
    return cached.data if cached is not None else default


def clear(feed_name: str | None = None) -> int:
    """Delete one feed's cache files (or all of them). Returns count of
    files removed."""
    feeds_root = _feeds_dir()
    if not feeds_root.exists():
        return 0
    removed = 0
    if feed_name is None:
        for p in feeds_root.iterdir():
            if p.is_file():
                p.unlink()
                removed += 1
    else:
        for p in (_data_path(feed_name), _meta_path(feed_name)):
            if p.exists():
                p.unlink()
                removed += 1
    return removed
