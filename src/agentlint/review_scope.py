"""Optional, local PR composition report. Never affects findings or CI status."""

from __future__ import annotations

import os
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

from agentlint.ci_changes import Change, _git, changes
from agentlint.core.models import Violation
from agentlint.review_components import (
    category_for,
    component_for,
    component_paths,
    component_reviews,
)
from agentlint.review_origins import finding_origins, previous_name

_GENERIC = {
    "app",
    "application",
    "client",
    "config",
    "common",
    "index",
    "init",
    "main",
    "model",
    "models",
    "module",
    "routes",
    "screen",
    "service",
    "shared",
    "types",
    "view",
}


def _feature(path: Path) -> str | None:
    for index, part in enumerate(path.parts[:-2]):
        if part in {"features", "feature", "modules"}:
            return path.parts[index + 1]
    return None


def _words(name: str) -> tuple[str, ...]:
    """Match feature words across CamelCase, snake_case and dashed names."""
    split = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return tuple(re.findall(r"[a-z0-9]+", split.lower()))


@dataclass
class _Area:
    term: str
    explicit: bool
    components: set[str] = field(default_factory=set)
    files: list[str] = field(default_factory=list)
    introduced: bool = False


_SUPPORT = {"design", "docs", "boards", "fixtures", "assets", "test-data", "res", "resources"}
_IMAGE_SUFFIXES = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".avif"}
_NAVIGATION = {"dashboard", "router", "navigator", "navigation", "activity", "coordinator", "tabs"}


def _related_names(candidates: dict[str, _Area]) -> dict[str, str]:
    """Keep a multiword feature and its implementations in the same components together."""
    names = {name for name, area in candidates.items() if area.introduced and not area.explicit}
    roots = {}
    suffixes = defaultdict(set)
    # Visit each prefix before any extensions. A shared product name alone
    # cannot join two features like TeamChat and TeamBilling.
    for name in sorted(names):
        prefix = name.rpartition(" ")[0]
        if " " not in prefix or prefix not in names:
            continue
        if candidates[prefix].components != candidates[name].components:
            continue
        root = roots.setdefault(prefix, prefix)
        roots[name] = root
        suffixes[name.partition(" ")[2]].add(root)

    # TrailStopMap and NativeStopMap share "stop map". Keep ambiguous
    # matches separate when a second feature also has that suffix.
    for name in names - roots.keys():
        matches = suffixes.get(name.partition(" ")[2], ())
        if len(matches) == 1:
            (root,) = matches
            if candidates[root].components == candidates[name].components:
                roots[name] = root
    return roots


def _commit(root: str, ref: str) -> str:
    return (
        _git(root, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}").decode().strip()
    )


def _stack_ranges(
    root: str, base: str, tip: str, parents: tuple[str, ...]
) -> list[tuple[str, str]]:
    """Use only caller-supplied boundaries. The target can have advanced since the first PR."""
    if not parents:
        return []
    try:
        tips = [_commit(root, ref) for ref in parents] + [tip]
        start = _git(root, "merge-base", base, tips[0]).decode().strip()
        for left, right in pairwise(tips):
            _git(root, "merge-base", "--is-ancestor", left, right)
    except subprocess.CalledProcessError as exc:
        raise ValueError(
            "--stack-parent needs available commits in ancestor order ending at the tip"
        ) from exc
    if len(set([start, *tips])) != len(tips) + 1:
        raise ValueError(
            "--stack-parent needs distinct intermediate commits between target and tip"
        )
    return list(pairwise([start, *tips]))


def _stack_report(
    root: str,
    ranges: list[tuple[str, str]],
    findings: list[Violation],
    target: str,
    originals: dict,
) -> dict:
    """Read each supplied range once. Never rerun rules or commands on a slice."""
    large = [v for v in findings if v.rule_id == "no-large-diff" and v.file_path]
    # Work backwards so each Git rename maps to the path in the final report.
    paths = {v.file_path: v.file_path for v in findings if v.file_path}
    traces = defaultdict(list)
    sizes = {path: {} for path in paths}
    unavailable = set()
    rows = []
    for base, tip in reversed(ranges):
        row = dict(base_sha=base, tip_sha=tip)
        rows.append(row)
        try:
            delta = {c.path: c for c in changes(root, f"{base}..{tip}", False, stats_only=True)}
        except (OSError, subprocess.SubprocessError, ValueError):
            # A missing delta could contain a rename or the largest increment.
            row["status"] = "unavailable"
            unavailable.update(paths)
            continue
        names = {path: Path(os.path.relpath(path, root)).as_posix() for path in delta}
        row.update(
            status="complete",
            files=sorted(names.values()),
            file_count=len(names),
            added=sum(c.added for c in delta.values()),
            removed=sum(c.removed for c in delta.values()),
            renames={names[c.path]: c.previous_path for c in delta.values() if c.previous_path},
        )
        moved_from = {os.path.join(root, name) for name in row["renames"].values()}
        for final, path in list(paths.items()):
            if not (change := delta.get(path)):
                if path in moved_from:
                    # A later file reused the source of this rename. Its history ends here.
                    del paths[final]
                continue
            traces[final].append((len(ranges) + 1 - len(rows), change))
            if change.skipped in {"binary", "unreadable"}:
                unavailable.add(final)
                continue
            if change.previous_path:
                paths[final] = os.path.join(root, change.previous_path)
            for direction, lines in (("added", change.added), ("removed", change.removed)):
                if lines > sizes[final].get(direction, {}).get("lines", 0):
                    sizes[final][direction] = dict(lines=lines, base_sha=base, tip_sha=tip)

    report = {}
    for finding in large:
        path = finding.file_path
        relative = Path(os.path.relpath(path, root)).as_posix()
        if path in unavailable or not sizes[path]:
            report[relative] = {"status": "unavailable"}
            detail = "Individual range counts unavailable."
        else:
            report[relative] = sizes[path]
            counts = []
            for direction, label in (("added", "addition"), ("removed", "removal")):
                if stat := sizes[path].get(direction):
                    count = stat["lines"]
                    counts.append(
                        f"{count} {label}{'s' if count != 1 else ''} "
                        f"({stat['base_sha'][:8]}...{stat['tip_sha'][:8]})"
                    )
            detail = "Largest per-range counts include " + " and ".join(counts) + "."
        finding.suggestion = f"{finding.suggestion} {detail}"
    rows.reverse()
    result = dict(
        parents=[tip for _, tip in ranges[:-1]],
        files=dict(sorted(report.items())),
        ranges=rows,
        finding_origins=finding_origins(
            root, target, ranges, findings, traces, originals, unavailable
        ),
    )
    if any(row["status"] == "unavailable" for row in rows):
        return {**result, "status": "incomplete"}
    touches = defaultdict(list)
    for index, row in enumerate(rows, start=1):
        for name in row["files"]:
            touches[name].append(index)
    return dict(
        **result,
        status="complete",
        distinct_count=len(touches),
        shared_files={path: ids for path, ids in sorted(touches.items()) if len(ids) > 1},
    )


class ReviewScope:
    def __init__(
        self, root: str, base: str, tip: str, projects: dict, parents: tuple[str, ...] = ()
    ):
        self.root = root
        self.base = base
        self.tip = tip
        self.projects = projects
        self.base_sha = _commit(root, base)
        self.tip_sha = _commit(root, tip)
        self.ranges = _stack_ranges(root, self.base_sha, self.tip_sha, parents)
        self.components = defaultdict(dict)
        self.areas = defaultdict(set)
        self.sources: dict[str, _Area] = {}
        self.paths: dict[str, tuple[str, ...]] = {}
        self.totals: dict[str, dict[str, int]] = {}
        self.originals: dict[str, str | None] = {}
        self.tests: dict[str, set[str]] = defaultdict(set)

    def add(self, change: Change) -> None:
        path = Path(os.path.relpath(change.path, self.root))
        component = component_for(path, self.projects)
        category = category_for(path, change)
        counts = self.components[component].setdefault(category, dict(files=0, added=0, removed=0))
        counts["files"] += 1
        counts["added"] += change.added
        counts["removed"] += change.removed
        relative = path.as_posix()
        self.paths[relative] = _words(path.stem)
        self.totals[relative] = dict(added=change.added, removed=change.removed)
        if self.ranges:
            self.originals[change.path] = previous_name(self.root, change)
        if category == "tests":
            for word in self.paths[relative]:
                self.tests[word].add(component)
        if category != "authored":
            return
        feature = _feature(path)
        stem = re.sub(r"(?:ViewModel|Controller|Screen|View|Routes|Service)$", "", path.stem)
        area = feature or stem.lower().strip("_")
        if not area or (not feature and area in _GENERIC):
            return
        # Retain the original cross-component name matches for inspection.
        # A matching filename alone is weak evidence for splitting a review.
        self.areas[area].add(component)
        # A textual image can have the same stem as source on both clients.
        # It can support that feature but cannot establish an implementation.
        if path.suffix.lower() in _IMAGE_SUFFIXES:
            return
        words = _words(stem)
        if not feature and (
            not words
            or words[-1] in _NAVIGATION
            or _SUPPORT.intersection(path.parts[:-1])
            or (change.before is not None and path.stem.endswith(("Screen", "Routes")))
        ):
            return
        label = feature or " ".join(words)
        source = self.sources.setdefault(label, _Area(feature or words[-1], bool(feature)))
        source.components.add(component)
        source.files.append(relative)
        source.introduced |= change.before is None and not change.previous_path

    def _groups(self) -> dict:
        """Require independent evidence for each suggested review boundary."""
        candidates = {
            name: area
            for name, area in self.sources.items()
            if len(area.components) > 1
            and (
                area.explicit or area.introduced or len(self.tests[area.term] & area.components) > 1
            )
        }
        related = _related_names(candidates)
        terms = Counter(
            area.term
            for name, area in candidates.items()
            if not area.explicit and name not in related
        )
        groups = {}
        anchors = set()
        by_word = defaultdict(set)
        by_phrase = defaultdict(set)
        for name, area in sorted(candidates.items()):
            if area.explicit:
                key, evidence = name, "Shared feature directory"
            elif name in related:
                key = related[name]
                evidence = f"Related source names anchored by '{key}' in the same components"
            elif terms[area.term] > 1:
                key, evidence = area.term, f"Source names share the final word '{area.term}'"
            elif area.introduced:
                key, evidence = name, "Matching source names with new implementation"
            else:
                key, evidence = area.term, "Matching source and test names across components"
            group = groups.setdefault(
                key, dict(evidence=evidence, components=[], files=[], supporting_files=[])
            )
            group["files"].extend(area.files)
            group["components"] = sorted(set(group["components"]) | area.components)
            anchors.update(area.files)
            if len(words := _words(key)) > 1:
                by_phrase[words].add(key)
                by_phrase[_words(name)].add(key)
            else:
                by_word[key].add(key)
                if area.introduced and not area.explicit:
                    for filename in area.files:
                        for word in self.paths[filename]:
                            if word not in _GENERIC:
                                by_word[word].add(key)

        # Require a name or directory match even when only one feature exists.
        # A single word from a multiword feature is insufficient.
        if not groups:
            return {}
        lengths = {len(phrase) for phrase in by_phrase}
        for path in sorted(self.paths.keys() - anchors):
            filename = Path(path)
            feature = _feature(filename)
            if feature in groups:
                matches = {feature}
            else:
                words = self.paths[path]
                matches = {name for word in words for name in by_word.get(word, ())}
                for length in lengths:
                    for start in range(len(words) - length + 1):
                        matches.update(by_phrase.get(words[start : start + length], ()))
                for directory in filename.parts[:-1]:
                    if directory.lower() in groups:
                        matches.add(directory.lower())
                    matches.update(by_phrase.get(_words(directory), ()))
            if len(matches) == 1:
                groups[matches.pop()]["supporting_files"].append(path)
        for group in groups.values():
            group["files"].sort()
        return dict(sorted(groups.items()))

    def _parent_delta(self, paths: set[str]) -> dict:
        """Compare the selected tip to its first parent without re-evaluating policy."""
        try:
            parent = _commit(self.root, self.tip_sha + "^1")
            delta = {
                os.path.relpath(c.path, self.root): c
                for c in changes(self.root, f"{parent}..{self.tip_sha}", False, stats_only=True)
            }
        except (OSError, subprocess.SubprocessError, ValueError):
            return dict(status="unavailable", tip_sha=self.tip_sha)
        files = {}
        for path in sorted(paths):
            change = delta.get(path)
            counts = dict(added=0, removed=0)
            if change:
                counts = (
                    None
                    if change.skipped in {"binary", "unreadable"}
                    else dict(added=change.added, removed=change.removed)
                )
            files[path] = dict(range=self.totals[path], commit=counts)
        return dict(
            status="complete",
            base_sha=parent,
            tip_sha=self.tip_sha,
            files=files,
            paths=sorted(delta),
            file_count=len(delta),
            added=sum(c.added for c in delta.values()),
            removed=sum(c.removed for c in delta.values()),
            binary=sum(c.skipped == "binary" for c in delta.values()),
            deleted=sum(c.skipped == "deleted" for c in delta.values()),
            unreadable=sum(c.skipped == "unreadable" for c in delta.values()),
            components=component_paths(delta, self.projects),
            renames={path: c.previous_path for path, c in delta.items() if c.previous_path},
        )

    def report(self, findings: list[Violation] | None) -> dict:
        shared = {
            area: sorted(parts) for area, parts in sorted(self.areas.items()) if len(parts) > 1
        }
        advisory = None
        groups = self._groups()
        grouped = {
            path for group in groups.values() for path in group["files"] + group["supporting_files"]
        }
        if len(groups) > 1:
            advisory = dict(
                severity="info",
                message="Multiple areas changed across components. Consider separate reviews for "
                + ", ".join(list(groups)[:4])
                + ". Keep each independently testable outcome with its schema, migrations, "
                "generated clients and tests.",
            )
        result = dict(
            base=self.base,
            base_sha=self.base_sha,
            tip=self.tip,
            tip_sha=self.tip_sha,
            components=dict(sorted(self.components.items())),
            component_reviews=component_reviews(
                self.root, self.projects, self.components, self.paths, findings
            ),
            shared_areas=shared,
            groups=groups,
            grouped_count=len(grouped),
            total_count=len(self.paths),
            ungrouped_files=sorted(self.paths.keys() - grouped),
            advisory=advisory,
        )
        if self.ranges:
            result["stack"] = _stack_report(
                self.root, self.ranges, findings or [], self.base_sha, self.originals
            )
            for row in result["stack"]["ranges"]:
                if row["status"] == "complete":
                    row["components"] = component_paths(row["files"], self.projects)
        large = {
            os.path.relpath(v.file_path, self.root)
            for v in findings or ()
            if v.rule_id == "no-large-diff" and v.file_path
        }
        result["immediate_parent"] = self._parent_delta(large & self.totals.keys())
        return result
