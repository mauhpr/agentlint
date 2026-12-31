"""Inspect and retire legacy AgentChute queue entries locally."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from agentlint.agentchute.settings import read_legacy_metadata
from agentlint.utils import unique_fields
from agentlint.utils.paths import open_snapshot, read_snapshot
from agentlint.utils.storage import write_atomic


def _queue_root() -> Path:
    return Path(
        os.environ.get("AGENTLINT_AGENTCHUTE_QUEUE_DIR", "~/.cache/agentlint/agentchute/events")
    ).expanduser()


def _queue_path() -> Path:
    return _queue_root() / "queue.jsonl"


def _cursor_path() -> Path:
    return _queue_root() / "cursor.json"


def _retry_path() -> Path:
    return _queue_root() / "retry.json"


def _health_path() -> Path:
    return _queue_root() / "health.json"


# Soft limits only produce warnings; queued events are never discarded automatically.
MAX_EVENT_CHARS = 1_000_000
SOFT_CAP_EVENTS = 10_000
SOFT_CAP_BYTES = 50 * 1024 * 1024


def _cursor_offset() -> int:
    try:
        offset = json.loads(
            read_snapshot(_cursor_path(), limit=64 * 1024), object_pairs_hook=unique_fields
        )["offset"]
        if type(offset) is not int or offset < 0:
            raise ValueError
        return offset
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Cannot read legacy queue cursor.") from exc


def _save_json(path: Path, value: Any) -> None:
    write_atomic(path, json.dumps(value, sort_keys=True))


@contextlib.contextmanager
def cursor_lock():
    """Avoid overwriting a concurrent update, including from older installations."""
    lock = _queue_root() / "flush.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        lock.touch(exist_ok=False)
    except FileExistsError as exc:
        raise ValueError("Legacy queue is locked") from exc
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def pending_snapshot() -> tuple[int, int, bytes]:
    """Bind confirmation to the retained events even if the queue rotates in place."""
    cursor = _cursor_offset()
    digest = hashlib.sha256()
    total = 0
    for total, raw in enumerate(_read_lines(), 1):
        if total > cursor:
            digest.update(raw.encode("utf-8"))
            digest.update(b"\n")
    if cursor > total:
        raise ValueError("Legacy queue cursor exceeds the number of retained events.")
    return cursor, total, digest.digest()


def mark_existing_events_delivered(*, expected: tuple[int, int, bytes] | None = None) -> int:
    """Advance the legacy cursor only for the reviewed backlog. No events are sent."""
    with cursor_lock():
        snapshot = pending_snapshot()
        cursor, total, _ = snapshot
        if expected is not None and expected != snapshot:
            raise ValueError("The queue or its cursor changed. Inspect the retained data again.")
        if cursor < total:
            _save_json(_cursor_path(), {"offset": total})
            _clear_retry()
        return total - cursor


def _timestamp(value: Any) -> float | None:
    try:
        if type(value) in (int, float) and math.isfinite(value) and value >= 0:
            return float(value)
    except OverflowError:
        pass
    return None


def _queued_at(raw: str) -> float | None:
    try:
        return _timestamp(json.loads(raw).get("queued_at"))
    except (ValueError, AttributeError, RecursionError):
        return None


def queue_status(now: float | None = None) -> dict:
    """Queue size, backlog age and delivery health. Read-only."""
    now = now if now is not None else time.time()
    try:
        cursor = _cursor_offset()
        total = 0
        oldest = None
        for total, raw in enumerate(_read_lines(), 1):
            if total > cursor and oldest is None:
                oldest = _queued_at(raw)
        if cursor > total:
            raise ValueError("Legacy queue cursor exceeds the number of retained events.")
    except ValueError as exc:
        return {
            "queue_path": str(_queue_path()),
            "queued": None,
            "pending": None,
            "error": str(exc),
            "warnings": [str(exc)],
        }
    retry = read_legacy_metadata(_retry_path())
    health = read_legacy_metadata(_health_path())
    pending = total - cursor
    try:
        size = _queue_path().stat().st_size
    except OSError:
        size = 0
    next_attempt = _timestamp(retry.get("next_attempt_at"))
    failures = retry.get("failures")
    code = health.get("last_http_status")
    outcome = health.get("last_outcome")
    if outcome not in (
        "ok",
        "network_error",
        "rate_limited",
        "server_error",
        "client_error",
        "auth_error",
        "invalid_response",
        "partial_failure",
    ):
        outcome = None
    warnings = []
    if pending >= SOFT_CAP_EVENTS:
        warnings.append(f"{pending} undelivered events exceed the soft limit of {SOFT_CAP_EVENTS}")
    if size >= SOFT_CAP_BYTES:
        warnings.append(f"queue file is {size // (1024 * 1024)} MB (soft limit 50 MB)")
    return {
        "queue_path": str(_queue_path()),
        "queued": total,
        "delivered_cursor": cursor,
        "pending": pending,
        "bytes": size,
        "oldest_pending_age_s": (now - oldest) if oldest is not None else None,
        "next_attempt_at": next_attempt,
        "next_attempt_in_s": max(0.0, next_attempt - now) if next_attempt else None,
        "failures": failures if type(failures) is int and failures >= 0 else 0,
        "last_outcome": outcome,
        "last_http_status": code if type(code) is int and 100 <= code <= 599 else None,
        "last_error_at": _timestamp(health.get("last_error_at")),
        "last_success_at": _timestamp(health.get("last_success_at")),
        "warnings": warnings,
    }


def _read_lines() -> Iterator[str]:
    try:
        with open_snapshot(_queue_path()) as stream:
            while line := stream.readline(MAX_EVENT_CHARS + 1):
                if len(line) > MAX_EVENT_CHARS:
                    raise ValueError(
                        "Legacy queue event exceeds the size limit. Inspect the original file."
                    )
                yield line.rstrip("\n")
    except FileNotFoundError:
        return
    except (OSError, UnicodeError) as exc:
        raise ValueError("Cannot read legacy queue. Check permissions and UTF-8 encoding.") from exc


def _clear_retry() -> None:
    with contextlib.suppress(OSError):
        _retry_path().unlink()
