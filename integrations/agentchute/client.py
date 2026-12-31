"""Synchronous requests for the source-only AgentChute companion."""

from __future__ import annotations

from urllib.parse import urlsplit

import click

from agentlint.agentchute.settings import get_api_url, get_license_key

_TIMEOUT = (1.0, 2.0)


def endpoint() -> str:
    url = get_api_url()
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise click.ClickException("Invalid AgentChute endpoint") from exc
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.query
        or parts.fragment
    ):
        raise click.ClickException("Expected an HTTPS API URL without credentials or query")
    return url


def _headers() -> dict[str, str]:
    key = get_license_key()
    if not key:
        raise click.ClickException("AGENTCHUTE_LICENSE_KEY not set")
    return {
        "Authorization": f"Bearer {key}",
        "User-Agent": "agentlint/agentchute",
        "Accept": "application/json",
    }


def _requests():
    try:
        import requests
    except ImportError as exc:
        raise click.ClickException("Install requests in the companion environment") from exc
    return requests


def get_snapshot(path: str, etag: str | None, limit: int) -> tuple[object, dict] | None:
    """Return the requested JSON and headers, or None if unchanged."""
    requests = _requests()
    headers = _headers()
    if etag:
        headers["If-None-Match"] = etag
    try:
        response = requests.get(
            f"{endpoint()}/{path}", headers=headers, timeout=_TIMEOUT, allow_redirects=False
        )
    except requests.exceptions.RequestException as exc:
        raise click.ClickException("AgentChute request failed") from exc
    if response.status_code == 304 and etag:
        return None
    if response.status_code != 200:
        raise click.ClickException(f"HTTP {response.status_code}")
    if len(response.content) > limit:
        raise click.ClickException("Snapshot payload too large")
    try:
        return response.json(), response.headers
    except ValueError as exc:
        raise click.ClickException("Snapshot response is not JSON") from exc


def _post_events_batch(events: list[dict]):
    """Send one reviewed batch without following redirects or retrying."""
    requests = _requests()
    try:
        return requests.post(
            f"{endpoint()}/events/batch",
            json={"events": events},
            headers=_headers(),
            timeout=_TIMEOUT,
            allow_redirects=False,
        )
    except requests.exceptions.RequestException as exc:
        raise click.ClickException("AgentChute batch request failed") from exc


_RETRY_AFTER_CAP_S = 3600.0


def parse_retry_after(value: object, *, now: float | None = None) -> float | None:
    """Parse a Retry-After header (delta seconds or HTTP date), capped at one hour."""
    if not isinstance(value, str) or not value.strip():
        return None
    value = value.strip()
    try:
        seconds = float(value)
    except ValueError:
        from email.utils import parsedate_to_datetime

        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        if when is None:
            return None
        import time as _time

        seconds = when.timestamp() - (now if now is not None else _time.time())
    if seconds != seconds:  # NaN
        return None
    return max(0.0, min(_RETRY_AFTER_CAP_S, seconds))
