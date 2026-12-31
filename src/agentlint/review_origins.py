"""Trace a combined finding through explicit Git boundaries without replaying checks."""

from __future__ import annotations

import os
import subprocess
from collections import defaultdict
from dataclasses import asdict
from functools import cache

from agentlint.ci_changes import Change, _git, changes
from agentlint.core.models import Violation


def previous_name(root: str, change: Change) -> str | None:
    if change.previous_path:
        return os.path.join(root, change.previous_path)
    return change.path if change.tool == "Edit" else None


def finding_origins(
    root: str,
    base: str,
    ranges: list[tuple[str, str]],
    findings: list[Violation],
    traces: dict[str, list[tuple[int, Change]]],
    originals: dict[str, str | None],
    unavailable: set[str],
) -> list[dict]:
    """Use the same starting snapshot for every cumulative comparison.

    A later PR can replace or revert earlier lines. Summing per-PR additions
    would put the first crossing in the wrong review. Cache each extra Git
    comparison once and use only stats. No project commands run here.
    """
    if not findings:
        return []
    start = ranges[0][0]
    try:
        aligned = _git(root, "merge-base", base, ranges[-1][1]).decode().strip() == start
    except (OSError, subprocess.SubprocessError):
        aligned = False

    @cache
    def prefix(index: int) -> dict[str, Change] | None:
        comparison = f"{start}..{ranges[index - 1][1]}"
        try:
            return {c.path: c for c in changes(root, comparison, False, stats_only=True)}
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def cumulative(index, change, original, metric):
        snapshot = prefix(index)
        if snapshot is None:
            return None
        delta = snapshot.get(change.path)
        if not delta:
            return 0 if change.path == original else None
        if delta.skipped or previous_name(root, delta) != original:
            return None
        return getattr(delta, metric)

    rows = []
    for number, finding in enumerate(findings, 1):
        row = dict(number=number, range=None, basis="unknown", certainty="unknown")
        rows.append(row)
        size = finding.size
        if size:
            row["size"] = asdict(size)
        path = finding.file_path
        if finding.status == "existing":
            row.update(basis="existing", certainty="confirmed")
            continue
        if not aligned or path in unavailable or path not in originals:
            continue
        trace = list(reversed(traces.get(path, [])))
        if not trace or any(c.skipped for _, c in trace):
            continue
        original = originals[path]
        if previous_name(root, trace[0][1]) != original:
            continue
        if not size:
            if finding.status == "new" and len(trace) == 1:
                row.update(range=trace[0][0], basis="only_touch", certainty="possible")
            continue

        if size.metric == "lines":
            value = size.total - sum(c.added - c.removed for _, c in trace)
            if value < 0 or value > size.limit:
                continue
        else:
            row["largest"] = max(getattr(c, size.metric) for _, c in trace)

        for index, delta in trace:
            if size.metric == "lines":
                value += delta.added - delta.removed
                individual = delta.added - delta.removed
            else:
                individual = getattr(delta, size.metric)
                if index == trace[-1][0]:
                    value = size.total
                elif index == trace[0][0]:
                    value = individual
                else:
                    value = cumulative(index, delta, original, size.metric)
            if value is None or value < 0:
                break
            if value > size.limit:
                row.update(
                    range=index,
                    basis="first_crossing",
                    certainty="confirmed",
                    cumulative=value,
                    individual=individual,
                )
                break
    return rows


def render_origins(rows: list[dict]) -> list[str]:
    """Keep uncertain and inherited findings visible alongside measured crossings."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["range"]].append(row)
    lines = []
    for index in sorted(i for i in groups if i):
        lines.append(f"Review {index} · findings in the full comparison")
        for row in groups[index]:
            key = f"  #{row['number']}"
            if row["basis"] == "only_touch":
                lines.append(f"{key} · possible origin · only range touching this path")
                continue
            size = row["size"]
            quantity = size["metric"]
            if quantity == "lines":
                part = f"{row['individual']:+d} lines vs parent"
            else:
                part = f"{row['individual']} {quantity} vs parent · largest single range {row['largest']}"
            lines.append(
                f"{key} · {quantity} first exceeded {size['limit']} at {row['cumulative']} "
                f"· {part} · combined {size['total']}"
            )
    for basis, label in (("existing", "Existing findings"), ("unknown", "Origin unknown")):
        items = [f"#{r['number']}" for r in groups[None] if r["basis"] == basis]
        if items:
            lines.append(f"{label} · " + ", ".join(items))
    return lines
