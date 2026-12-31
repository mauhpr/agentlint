"""Single-interval advisory bounds shared by package and GitHub Actions checks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from packaging.version import Version


def parse_version(value: str) -> Version | None:
    """An unknown tag or malformed version cannot prove that a fix applies."""
    from packaging.version import Version

    try:
        return Version(value)
    except ValueError:
        return None


def bounds(interval: Any) -> tuple[Version | None, Version | None, bool]:
    """Return the lower bound, upper bound and whether the upper bound is inclusive."""
    events = interval.get("events") if isinstance(interval, dict) else None
    if not isinstance(events, list) or not 1 <= len(events) <= 2:
        raise ValueError
    lower = upper = None
    inclusive = False
    for event in events:
        if not isinstance(event, dict) or len(event) != 1:
            raise ValueError
        kind, value = next(iter(event.items()))
        if not isinstance(value, str):
            raise ValueError
        version = parse_version(value)
        if version is None:
            raise ValueError
        if kind == "introduced" and lower is None and upper is None:
            lower = version
        elif kind in {"fixed", "last_affected"} and upper is None:
            upper = version
            inclusive = kind == "last_affected"
        else:
            raise ValueError
    if (
        lower is not None
        and upper is not None
        and (upper < lower or (lower == upper and not inclusive))
    ):
        raise ValueError
    return lower, upper, inclusive


def matches_any_range(version: Version | None, ranges: Any) -> bool:
    if not isinstance(ranges, list):
        return False
    for interval in ranges:
        try:
            lower, upper, inclusive = bounds(interval)
        except ValueError:
            # Explicit snapshots are validated at load time. Old caches may be partial.
            continue
        if version is None:
            return True
        if lower is not None and version < lower:
            continue
        if upper is None or version < upper or (inclusive and version == upper):
            return True
    return False
