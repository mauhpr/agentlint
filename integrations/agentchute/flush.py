"""Manual export of one bounded batch from an existing v1 queue."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import re
import time
from itertools import islice

import click

from agentlint.adapters import get_adapter
from agentlint.agentchute import queue
from agentlint.models import HookEvent, to_hook_event

from .client import _post_events_batch, parse_retry_after

_MAX_BATCH = 50
_EVENT_NAMES = {event.value for event in HookEvent} | {"PolicySimulation", "AgentLintTest"}
_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,128}")
_RULE_ID = re.compile(r"(?:cli-integration/)?" + _NAME.pattern)


def _export(raw: str) -> dict | None:
    """Rebuild metadata from an allowlist. Old queues may include complete tool inputs."""
    if len(raw.rstrip("\r\n")) > 65_536:
        return None
    try:
        item = json.loads(raw)
        event = item["event"]
        name = event["event"]
        if name not in _EVENT_NAMES:
            adapter = get_adapter(event["agent_platform"])
            name = to_hook_event(adapter.translate_event(name)).value
        if (
            item["v"] != 1
            or event["v"] != 1
            or not re.fullmatch("[a-f0-9]{32}", item["event_id"])
            or not isinstance(item["session_key"], str)
            or not item["session_key"]
            or type(item["line_offset"]) is not int
            or item["line_offset"] < 0
            or not math.isfinite(item["queued_at"])
            or not math.isfinite(event["ts"])
            or name not in _EVENT_NAMES
            or type(event["is_blocking"]) is not bool
            or type(event["rules_evaluated"]) is not int
        ):
            return None
        violations = [
            {"rule_id": violation["rule_id"], "severity": violation["severity"]}
            for violation in event["violations"]
            if _RULE_ID.fullmatch(violation["rule_id"])
            and violation["severity"] in {"info", "warning", "error"}
        ]
        return {
            "v": 1,
            "event_id": item["event_id"],
            "session_key": hashlib.sha256(item["session_key"].encode()).hexdigest(),
            "line_offset": item["line_offset"],
            "queued_at": item["queued_at"],
            "event": {
                "v": 1,
                "ts": event["ts"],
                "event": name,
                "tool_name": event["tool_name"] if _NAME.fullmatch(event["tool_name"]) else "",
                "violations": violations,
                "rules_evaluated": event["rules_evaluated"],
                "is_blocking": event["is_blocking"],
            },
        }
    except (KeyError, ValueError, TypeError, OverflowError, RecursionError):
        return None


def _health(**fields) -> None:
    with contextlib.suppress(OSError):
        path = queue._health_path()
        queue._save_json(path, {**queue._load_json(path, {}), **fields})


def _failure(outcome: str, status: int | None = None, retry_after: float = 0) -> None:
    retry = queue._load_json(queue._retry_path(), {})
    failures = int(retry.get("failures", 0)) + 1
    delay = max(retry_after, 2 ** min(failures, 8))
    queue._save_json(
        queue._retry_path(), {"failures": failures, "next_attempt_at": time.time() + delay}
    )
    _health(last_error_at=time.time(), last_outcome=outcome, last_http_status=status)
    raise click.ClickException(f"Export failed ({outcome}). Cursor unchanged.")


def _deliver(batch: list[dict]) -> None:
    try:
        response = _post_events_batch(batch)
    except click.ClickException:
        _health(last_error_at=time.time(), last_outcome="network_error")
        raise

    status = response.status_code
    if status in (429, 503):
        delay = parse_retry_after(response.headers.get("Retry-After")) or 0
        _failure("rate_limited" if status == 429 else "server_error", status, delay)
    if status >= 500:
        _failure("server_error", status)
    if not 200 <= status < 300:
        _failure("auth_error" if status in (401, 403) else "client_error", status)
    try:
        body = response.json()
        accepted = body.get("accepted", 0)
        duplicates = body.get("duplicates", 0)
        if (
            body.get("failed")
            or type(accepted) is not int
            or type(duplicates) is not int
            or min(accepted, duplicates) < 0
            or accepted + duplicates != len(batch)
        ):
            _failure("partial_failure", status)
    except (AttributeError, ValueError):
        _failure("invalid_response", status)
    _health(last_success_at=time.time(), last_outcome="ok", last_http_status=status)


def _pending(limit: int) -> tuple[int, list[str]]:
    try:
        cursor = queue._cursor_offset(strict=True)
        with queue._queue_path().open(encoding="utf-8") as stream:
            return cursor, list(islice(stream, cursor, cursor + limit))
    except FileNotFoundError:
        return 0, []
    except (OSError, ValueError) as exc:
        raise click.ClickException("Cannot read legacy queue or cursor") from exc


def flush_queue(*, send: bool = False, limit: int = _MAX_BATCH) -> tuple[int, int]:
    """Preview one batch by default. Only an explicit send can advance the cursor."""
    if not 1 <= limit <= _MAX_BATCH:
        raise click.ClickException(f"Limit must be between 1 and {_MAX_BATCH}")
    with queue.cursor_lock() if send else contextlib.nullcontext():
        cursor, lines = _pending(limit)
        batch = [item for line in lines if (item := _export(line)) is not None]
        if send and lines:
            if batch:
                _deliver(batch)
            queue._save_json(queue._cursor_path(), {"offset": cursor + len(lines)})
            queue._clear_retry()
        return len(batch), len(lines) - len(batch)
