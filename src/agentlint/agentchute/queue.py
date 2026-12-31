"""Inspect and retire legacy AgentChute queue entries locally."""

from __future__ import annotations

import contextlib
import json
import math
import os
import time
from pathlib import Path
from typing import Any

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
SOFT_CAP_EVENTS = 10_000
SOFT_CAP_BYTES = 50 * 1024 * 1024


def _load_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else default
    except (OSError, ValueError):
        return default


def _cursor_offset(*, strict: bool = False) -> int:
    """Inspect damaged state conservatively and refuse to export from an unknown offset."""
    try:
        offset = json.loads(_cursor_path().read_text(encoding="utf-8"))["offset"]
        if type(offset) is not int or offset < 0:
            raise ValueError("Invalid legacy queue cursor")
        return offset
    except FileNotFoundError:
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        if strict:
            raise ValueError("Cannot read legacy queue cursor") from exc
        return 0


def _save_json(path: Path, value: Any) -> None:
    write_atomic(path, json.dumps(value, sort_keys=True))


@contextlib.contextmanager
def cursor_lock():
    """Serialize local retirement with send acknowledgments in the manual companion."""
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


def mark_existing_events_delivered() -> int:
    """Retire pending entries in place, retaining the original queue for inspection."""
    with cursor_lock():
        lines = _read_lines()
        total = len(lines)
        cursor = _cursor_offset()
        if cursor >= total:
            _clear_retry()
            return 0
        _save_json(_cursor_path(), {"offset": total})
        _clear_retry()
        return total - cursor


def _queued_at(raw: str) -> float | None:
    try:
        value = json.loads(raw).get("queued_at")
        if isinstance(value, (int, float)) and math.isfinite(value):
            return float(value)
    except (ValueError, AttributeError, OverflowError):
        return None
    return None


def queue_status(now: float | None = None) -> dict:
    """Queue size, backlog age and delivery health. Read-only."""
    now = now if now is not None else time.time()
    try:
        lines = _read_lines()
    except ValueError as exc:
        return {
            "queue_path": str(_queue_path()),
            "queued": None,
            "pending": None,
            "error": str(exc),
            "warnings": [str(exc)],
        }
    cursor = _cursor_offset()
    retry = _load_json(_retry_path(), {})
    health = _load_json(_health_path(), {})
    pending = max(0, len(lines) - cursor)
    oldest = next(
        (ts for ts in (_queued_at(raw) for raw in lines[cursor:]) if ts is not None), None
    )
    try:
        size = _queue_path().stat().st_size
    except OSError:
        size = 0
    next_attempt = retry.get("next_attempt_at")
    if not isinstance(next_attempt, (int, float)):
        next_attempt = None
    warnings = []
    if pending >= SOFT_CAP_EVENTS:
        warnings.append(f"{pending} undelivered events exceed the soft limit of {SOFT_CAP_EVENTS}")
    if size >= SOFT_CAP_BYTES:
        warnings.append(f"queue file is {size // (1024 * 1024)} MB (soft limit 50 MB)")
    return {
        "queue_path": str(_queue_path()),
        "queued": len(lines),
        "delivered_cursor": cursor,
        "pending": pending,
        "bytes": size,
        "oldest_pending_age_s": (now - oldest) if oldest is not None else None,
        "next_attempt_at": next_attempt,
        "next_attempt_in_s": max(0.0, next_attempt - now) if next_attempt else None,
        "failures": retry.get("failures", 0),
        "last_outcome": health.get("last_outcome"),
        "last_http_status": health.get("last_http_status"),
        "last_error_at": health.get("last_error_at"),
        "last_success_at": health.get("last_success_at"),
        "warnings": warnings,
    }


def _read_lines() -> list[str]:
    path = _queue_path()
    try:
        # Keep exactly the physical line boundaries used by the manual exporter.
        with path.open(encoding="utf-8") as stream:
            return [line.rstrip("\n") for line in stream]
    except FileNotFoundError:
        return []
    except (OSError, UnicodeError) as exc:
        raise ValueError("Cannot read legacy queue. Check permissions and UTF-8 encoding.") from exc


def _clear_retry() -> None:
    with contextlib.suppress(OSError):
        _retry_path().unlink()
