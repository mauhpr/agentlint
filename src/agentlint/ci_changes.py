"""Read CI inputs from the same Git comparison that supplies the line counts."""

from __future__ import annotations

import os
import shlex
import subprocess
from collections import Counter
from dataclasses import dataclass, field, replace
from functools import cached_property
from pathlib import Path

from agentlint.core.analysis import AnalysisDiagnostic, FileAnalysis
from agentlint.core.models import Rule, RuleContext, Violation


def record_rule_coverage(report: dict, path: str, analysis: FileAnalysis) -> None:
    """Count supported file checks once per evaluated path, never just rule dispatches."""
    suffix = os.path.splitext(path)[1] or "(none)"
    row = report.setdefault(
        suffix,
        {
            "files_evaluated": 0,
            "checks": {
                "naming-conventions": 0,
                "no-dead-imports": 0,
                "no-error-handling-removal": 0,
                "no-large-diff": 0,
            },
            "skipped": {},
        },
    )
    row["files_evaluated"] += 1
    incomplete = {d.rule_id for d in analysis.diagnostics}
    for rule_id in row["checks"]:
        if rule_id in incomplete:
            reason = "incomplete"
        elif rule_id in analysis.checked_rules:
            row["checks"][rule_id] += 1
            continue
        else:
            reason = analysis.skipped_rules.get(rule_id, "not_selected")
        counts = row["skipped"].setdefault(rule_id, {})
        counts[reason] = counts.get(reason, 0) + 1


def _finding_keys(findings: list[Violation], content: str):
    lines = content.splitlines()
    for finding in findings:
        # Structural rules supply their own identity. Otherwise match the actual
        # source line and message, independent of its position in the file.
        key = finding.comparison_key
        if key is None and finding.line and 0 < finding.line <= len(lines):
            key = lines[finding.line - 1].strip()
        yield finding.rule_id, finding.message, key


def classify_findings(rule: Rule, context: RuleContext, findings: list[Violation]) -> None:
    """Annotate findings only. Neither comparison nor display can remove a finding."""
    if not findings:
        return
    if any(d.rule_id == rule.id for d in context.analysis.diagnostics):
        return
    if not rule.compare_snapshots:
        # These rules already compute a delta. Other stateful and external checks
        # remain visible without making a claim about their previous result.
        if rule.id in {"no-error-handling-removal", "max-file-size", "no-large-diff", "no-secrets"}:
            for finding in findings:
                finding.status = "new"
        return

    before = context.file_content_before
    previous = Counter()
    if before is not None:
        baseline = replace(
            context,
            tool_input={"file_path": context.file_path, "content": before},
            file_content=before,
            file_content_before=None,
            session_state={},
            ci_scan=None,
            ci_project_commands=None,
            ci_snapshot_bytes=None,
            diff_counts=None,
            analysis=replace(context.analysis, snapshot="before"),
        )
        issues = context.analysis.diagnostics
        start = len(issues)
        try:
            previous.update(_finding_keys(rule.evaluate(baseline), before))
        except Exception as exc:
            # Failure of an optional comparison must never discard current findings.
            issues.append(
                AnalysisDiagnostic(
                    rule.id, context.file_path or "", "before", "skipped", type(exc).__name__
                )
            )
        if len(issues) != start:
            return
    keys = _finding_keys(findings, context.file_content or "")
    for finding, key in zip(findings, keys, strict=True):
        if previous[key]:
            previous[key] -= 1
            finding.status = "existing"
        else:
            finding.status = "new"


@dataclass
class Change:
    path: str
    before: str | None = None
    after: str | None = None
    added: int = 0
    removed: int = 0
    skipped: str | None = None
    tool: str = "Write"
    snapshot_bytes: bytes | None = None
    previous_path: str | None = None
    mode: str = ""

    def project_events(self, root: str) -> tuple[tuple[str, str], ...]:
        """Expose Git path transitions without inventing content for a missing file."""
        if self.previous_path:
            return (("Rename", os.path.join(root, self.previous_path)), ("Rename", self.path))
        if self.skipped == "deleted":
            return (("Delete", self.path),)
        return ()


def _checkout_bytes(root: str, filename: str) -> bytes:
    path = Path(filename)
    if (
        path.is_symlink()
        or not path.is_file()
        or not path.resolve().is_relative_to(Path(root).resolve())
    ):
        raise OSError("not a regular project file")
    with open(path, "rb") as stream:
        return stream.read()


def _snapshot_source(diff: str | None, staged: bool) -> str:
    if staged:
        return "staged"
    return "commit" if diff and ".." in diff else "checkout"


@dataclass
class CIScan:
    """Input identity and command results shared by one CI invocation."""

    root: str
    diff: str | None
    staged: bool
    external_checks: list[dict] = field(default_factory=list)
    require_complete: bool = False

    @property
    def snapshot(self) -> str:
        return _snapshot_source(self.diff, self.staged)

    @cached_property
    def unstaged_count(self) -> int | None:
        """A single diagnostic snapshot on the first mismatch, never evidence of a match."""
        try:
            paths = _git(
                self.root, "diff", "--name-only", "--no-ext-diff", "--no-textconv", "-z", "--", "."
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return paths.count(b"\0")

    @property
    def _selected_tip(self) -> str:
        return (self.diff or "").rsplit("..", 1)[-1] or "HEAD"

    @property
    def inspection_hint(self) -> str:
        count = self.unstaged_count
        label = str(count) if count is not None else "unknown"
        hint = (
            f"Unstaged tracked paths at first mismatch: {label}. Inspect with git diff --name-only"
        )
        if self.diff:
            tip = self._selected_tip
            if tip.isprintable() and not tip.startswith("-"):
                hint += (
                    f" and compare the selected tip with git diff --name-only {shlex.quote(tip)} --"
                )
        return hint + ". Check untracked paths with git status --short."

    @property
    def _project_matches(self) -> bool | None:
        # Commands without a file argument may inspect a *different* tracked
        # path, even when their first matching file is identical.
        args = ["diff", "--quiet", "--no-ext-diff", "--no-textconv"]
        if self.diff:
            tip = self._selected_tip
            if tip.startswith("-"):
                return None
            args.append(tip)
        try:
            _git(self.root, *args, "--", ".")
            # Git diff omits untracked inputs, including files restored only in
            # the checkout after an indexed deletion. Ignore build artifacts
            # excluded by the project's Git rules.
            untracked = _git(
                self.root,
                "ls-files",
                "--others",
                "--directory",
                "--no-empty-directory",
                "--exclude-standard",
                "-z",
                "--",
                ".",
            )
        except subprocess.CalledProcessError as exc:
            return False if exc.returncode == 1 else None
        except (OSError, subprocess.SubprocessError):
            return None
        return not untracked

    def checkout_matches(self, path: str | None, blob: bytes | None) -> bool | None:
        if self.snapshot == "checkout":
            return True
        if path is None:
            return self._project_matches
        try:
            return _checkout_bytes(self.root, path) == blob
        except (OSError, RuntimeError):
            return False


def _git(root: str, *args: str) -> bytes:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def _read(root: str, change: Change, old: str | None, new: str | None) -> Change:
    try:
        before = _git(root, "cat-file", "blob", old) if old and old.strip("0") else None
        if new is None:
            after = _checkout_bytes(root, change.path)
        else:
            after = _git(root, "cat-file", "blob", new)
        if b"\0" in after:
            change.skipped = "binary"
        else:
            change.before = before.decode(errors="replace") if before is not None else None
            change.after = after.decode(errors="replace")
            change.snapshot_bytes = after
            if old == "":
                change.mode = "100755" if os.access(change.path, os.X_OK) else "100644"
                change.added = len(after.splitlines())
    except (OSError, subprocess.SubprocessError):
        change.skipped = "unreadable"
    return change


def changes(
    root: str,
    diff: str | None,
    staged: bool,
    *,
    read_before: bool = True,
    stats_only: bool = False,
    directories: tuple[str, ...] = (),
):
    """Use raw blob IDs so merge bases, renames and index versions agree with Git."""
    if diff and diff.startswith("-"):
        raise ValueError("Expected a Git revision or range")
    args = [
        "diff",
        "--raw",
        "--numstat",
        "-z",
        "--no-abbrev",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--relative",
    ]
    # Directory names come from project policy. Never treat them as glob patterns.
    paths = [f":(literal){path}" for path in directories] if "." not in directories else []
    untracked = []
    if not staged and not diff:
        untracked = _git(
            root, "ls-files", "--others", "--exclude-standard", "-z", "--", *paths
        ).split(b"\0")
    if staged:
        args.append("--cached")
    elif diff:
        args.append(diff)
    elif (
        subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=root, capture_output=True, timeout=10
        ).returncode
        == 0
    ):
        args.append("HEAD")
    else:
        # An unborn branch has no base commit. Compare against the empty tree.
        args.append(_git(root, "hash-object", "-t", "tree", "--stdin").decode().strip())
    snapshot = _snapshot_source(diff, staged) != "checkout"
    fields = iter(_git(root, *args, "--", *paths).split(b"\0"))
    # --raw and --numstat emit two blocks in the same order. A rename
    # consumes two paths in each block, even when a path contains tabs.
    records = []
    field = next(fields)
    while field.startswith(b":"):
        _, mode, old, new, status = field.decode().split()
        path = next(fields)
        previous_path = path if status.startswith("R") else None
        if status.startswith(("R", "C")):
            path = next(fields)
        records.append((mode, old, new, status, path, previous_path))
        field = next(fields)
    for mode, old, new, status, path, previous_path in records:
        added, removed, name = field.split(b"\t", 2)
        if not name:
            next(fields)
            name = next(fields)
        if name != path:
            raise ValueError("Git change and line counts disagree")
        field = next(fields)
        change = Change(
            os.path.join(root, os.fsdecode(path)),
            tool="Edit" if status == "M" else "Write",
            previous_path=os.fsdecode(previous_path) if previous_path else None,
            mode=mode,
        )
        if added != b"-":
            change.added, change.removed = int(added), int(removed)
        if status == "D":
            change.skipped = "deleted"
        elif added == b"-":
            change.skipped = "binary"
        elif not mode.startswith("100") or status == "U":
            change.skipped = "unreadable"
        elif not stats_only:
            _read(root, change, old if read_before else None, new if snapshot else None)
        yield change
    for path in untracked:
        if path:
            yield _read(root, Change(os.path.join(root, os.fsdecode(path))), "", None)
