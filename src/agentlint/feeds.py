"""Read operator-provided snapshots. No downloads, writes or automatic discovery."""

from __future__ import annotations

import json
import math
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from agentlint.utils import unique_fields
from agentlint.utils.paths import read_snapshot

if TYPE_CHECKING:
    from agentlint.core.analysis import PatchAnalysis


MAX_FEED_BYTES = 10 * 1024 * 1024
MAX_PATTERNS = 500
_COLLECTIONS = {
    "compromised-packages": ("packages", str),
    "blocked-domains": ("domains", str),
    "malicious-urls": ("urls", str),
    "compromised-actions": ("actions", dict),
    "ghsa-vulns": ("records", dict),
    "nvd-cves": ("records", dict),
    "secret-patterns": ("patterns", dict),
}


class SnapshotError(ValueError):
    """A requested local rule input is present but could not be checked."""


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _split_cpe_23(value: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    escaped = False
    for char in value:
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == ":":
            parts.append("".join(current))
            current = []
        else:
            current.append(char)
    if escaped:
        return []
    parts.append("".join(current))
    return parts


def cpe_product_version(cpe: str) -> tuple[str, str] | None:
    """Read the product and version from a formatted CPE or a legacy URI binding."""
    if cpe.startswith("cpe:2.3:"):
        fields = _split_cpe_23(cpe)
        if len(fields) == 13 and all(_text(f) for f in fields[2:]):
            return fields[4], fields[5]
    elif cpe.startswith("cpe:/"):
        fields = cpe.split(":")
        if 5 <= len(fields) <= 8 and _text(fields[1][1:]) and all(_text(f) for f in fields[2:5]):
            return fields[3], fields[4]
    return None


def _validate_ranges(ranges: Any) -> None:
    if not isinstance(ranges, list) or not ranges:
        raise ValueError
    from agentlint.utils.advisories import bounds

    for interval in ranges:
        bounds(interval)


def _validate(name: str, data: Any) -> None:
    if not isinstance(data, dict):
        raise ValueError
    if name == "team-budget-status":
        if "status" in data and data["status"] not in ("ok", "warning", "over"):
            raise ValueError
        for field in (
            "monthly_spend_usd",
            "monthly_budget_usd",
            "days_remaining_in_period",
            "percent_used",
        ):
            if field in data:
                value = data[field]
                if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                    raise ValueError
        if "status" not in data and "percent_used" not in data:
            raise ValueError
        return
    key, kind = _COLLECTIONS[name]
    items = data.get(key)
    if not isinstance(items, list):
        raise ValueError
    if name == "secret-patterns" and len(items) > MAX_PATTERNS:
        raise ValueError
    if name in {"blocked-domains", "malicious-urls"}:
        from agentlint.packs.security.fetch_urls import domain_key, fetch_target

    for item in items:
        if not isinstance(item, kind) or not item:
            raise ValueError
        if kind is str:
            if item.strip() != item:
                raise ValueError
            if name == "blocked-domains" and not domain_key(item):
                raise ValueError
            if name == "malicious-urls" and (not fetch_target(item) or re.search(r"\s", item)):
                raise ValueError
        elif name == "secret-patterns":
            if not _text(item.get("id")) or not _text(item.get("regex")):
                raise ValueError
            severity = item.get("severity", "HIGH")
            if not isinstance(severity, str) or severity.upper() not in {
                "LOW",
                "MEDIUM",
                "HIGH",
                "CRITICAL",
                "INFO",
            }:
                raise ValueError
            re.compile(item["regex"])
        elif name == "nvd-cves":
            meta = item.get("metadata")
            cpes = meta.get("cpe_matches") if isinstance(meta, dict) else None
            if (
                not _text(item.get("cve_id"))
                or not _text(item.get("severity"))
                or not isinstance(cpes, list)
                or not cpes
                or not all(
                    isinstance(cpe, str) and cpe_product_version(cpe) is not None for cpe in cpes
                )
            ):
                raise ValueError
        else:
            fields = ("repo",) if name == "compromised-actions" else ("ecosystem", "package")
            if not all(_text(item.get(field)) for field in fields):
                raise ValueError
            if any(
                item.get(k) is not None and not isinstance(item[k], str)
                for k in ("summary", "severity", "ghsa_id")
            ):
                raise ValueError
            _validate_ranges(item.get("vulnerable_versions"))


def advisory_index(patch: PatchAnalysis | None) -> dict[tuple[str, str], list[dict]]:
    """Index the same advisory records for imports and pinned installations."""
    if patch is not None and patch.advisory_index is not None:
        return patch.advisory_index
    data = get("ghsa-vulns", default={"records": []}, patch=patch)
    index: dict[tuple[str, str], list[dict]] = {}
    if isinstance(data, dict):
        for record in data.get("records") or ():
            if not isinstance(record, dict):
                continue
            ecosystem, package = record.get("ecosystem"), record.get("package")
            if _text(ecosystem) and _text(package):
                index.setdefault((ecosystem, package.lower()), []).append(record)
    if patch is not None:
        patch.advisory_index = index
    return index


def get(name: str, default: Any = None, *, patch: PatchAnalysis | None = None) -> Any:
    """Read each named input once per patch, including absence or a validation failure."""
    if patch is None:
        return _read(name, default)
    if name in patch.errors:
        raise SnapshotError(patch.errors[name])
    if name not in patch.snapshots:
        try:
            patch.snapshots[name] = _read(name, default)
        except SnapshotError as exc:
            patch.errors[name] = str(exc)
            raise
    return patch.snapshots[name]


def _read(name: str, default: Any) -> Any:
    """Prefer a configured JSON file. Only missing files may use the legacy cache."""
    if name != "team-budget-status" and name not in _COLLECTIONS:
        raise ValueError("Unknown rule snapshot.")
    directory = os.environ.get("AGENTLINT_LOCAL_FEEDS_DIR")
    if directory is not None:
        root = Path(directory)
        if not root.is_absolute() or not root.is_dir():
            raise SnapshotError("Set AGENTLINT_LOCAL_FEEDS_DIR to an existing absolute directory.")
        path = root / f"{name}.json"
        try:
            data = json.loads(
                read_snapshot(path, limit=MAX_FEED_BYTES), object_pairs_hook=unique_fields
            )
            _validate(name, data)
            return data
        except FileNotFoundError:
            pass
        except (OSError, ValueError, OverflowError, RecursionError, re.error):
            raise SnapshotError(
                f"Cannot verify {name}.json in AGENTLINT_LOCAL_FEEDS_DIR. Check its format, size and permissions."
            ) from None

    try:
        from agentlint.agentchute import cloud_feed
    except ImportError:
        return default
    return cloud_feed.get(name, default=default, allow_network=False)
