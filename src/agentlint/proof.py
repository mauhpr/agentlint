"""Explain exact suite evidence without lending receipts across snapshots or worktrees."""

from __future__ import annotations

import os
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from agentlint.ci_changes import _git
from agentlint.evidence import (
    _parse_age,
    _passed,
    command_id,
    git_head,
    receipt_command_id,
    records,
    scope_id,
)
from agentlint.runners import identify_runner, runner_operations, selection_limit
from agentlint.session import session_keys
from agentlint.verification import ProjectChanges

REASONS = {
    "unobserved": "No matching run observed. Capture history is unknown. Check AGENTLINT_RECEIPTS_DIR.",
    "unknown": "No trustworthy result was reported.",
    "expired": "The last matching result expired.",
    "other_session": "Evidence belongs to a different session.",
    "other_worktree": "Evidence belongs to another linked worktree. Verify in this worktree.",
    "stale_commit": "The tested commit differs from this revision.",
    "other_revision": "Check out the requested tip before verifying it.",
    "changed_inputs": "Project, required inputs or suite policy changed.",
    "unscoped": "Run did not cover the declared projects.",
    "completion_only": "Test inputs were not captured at the start.",
    "skipped": "Some or all tests were skipped.",
    "filtered": "A filtered or partial run cannot verify this suite.",
    "failed": "The last run failed.",
    "unsupported_runner": "AgentLint could not identify this runner.",
    "not_executed": "This command lists tests or requests a dry run.",
    "unknown_inputs": "Cannot verify all inputs for this snapshot.",
    "review_required": "Request a human review on this commit.",
}


def worktrees(root: str) -> list[Path]:
    """Return linked worktrees of this repository only. Do not read other sessions."""
    output = _git(root, "worktree", "list", "--porcelain", "-z")
    return [
        Path(os.fsdecode(item[9:])) for item in output.split(b"\0") if item.startswith(b"worktree ")
    ]


def _extended(command: str, observed: str) -> bool:
    try:
        expected = shlex.split(command)
        actual = shlex.split(observed)
    except ValueError:
        return False
    return len(actual) > len(expected) and actual[: len(expected)] == expected


def _row(reason: str | None, **metadata) -> dict:
    return dict(
        status="unverified" if reason else "verified",
        reason=reason,
        explanation=REASONS[reason] if reason else "Verified on this revision.",
        **metadata,
    )


def explain_command(command: str, settings: dict, suites: list[dict]) -> dict:
    """Classify a request without executing or storing the supplied text."""
    operations = runner_operations(command, settings.get("suites", []))
    if not operations or len(operations) != 1 or operations[0].separator in {"&", "|", "||", "&&"}:
        return _row("unknown")
    op = operations[0]
    words = list(op.words)
    if op.kind == "display":
        return _row("unsupported_runner")
    if limit := selection_limit(words):
        return _row(limit)
    for suite in suites:
        if op.text == suite["command"]:
            return suite
        if _extended(suite["command"], op.text):
            return _row("filtered")
    if not identify_runner(words, tuple(settings.get("test_commands", []))):
        return _row("unsupported_runner")
    return _row("unscoped" if suites else "unobserved")


@dataclass
class Proof:
    """One bounded, read-only view of the observations available at report time."""

    changes: ProjectChanges
    revision: str | None
    session: str | None = None
    committed: bool = False
    history: list[dict] = field(init=False)
    linked: list[Path] = field(init=False)
    worktrees_available: bool = field(init=False, default=True)
    keys: set[str] = field(init=False)
    oldest: float = field(init=False)

    def __post_init__(self):
        self.root = self.changes.root
        self.settings = self.changes.settings
        self.head = git_head(self.root)
        self.keys = session_keys(self.session)
        now = time.time()
        self.oldest = now - _parse_age(self.settings.get("max_age"))
        try:
            self.linked = worktrees(self.root)
        except (OSError, subprocess.SubprocessError):
            self.linked = []
            self.worktrees_available = False
        allowed = {self.root, *(str(p) for p in self.linked)}
        self.history = sorted(
            (
                r
                for r in records(self.settings.get("receipts_dirs"))
                if isinstance(r.get("repo"), str)
                and r["repo"] in allowed
                and r["_created_ts"] <= now
            ),
            key=lambda r: r["_created_ts"],
            reverse=True,
        )

    def rejection(self, row: dict) -> str | None:
        """Check scope before revealing anything about the result."""
        if row["repo"] != self.root:
            return "other_worktree"
        if row.get("git_sha") != self.revision:
            return "stale_commit" if row.get("git_sha") else "unknown_inputs"
        if row["_created_ts"] < self.oldest:
            return "expired"
        if self.session and (
            not isinstance(row.get("session_id"), str) or row["session_id"] not in self.keys
        ):
            return "other_session"
        return None

    def _suite(self, command: str, projects: list[str]) -> dict:
        def result(reason: str | None, source: str | None = None) -> dict:
            return _row(reason, command=command, projects=projects, receipt_source=source)

        if not self.revision:
            return result("unknown_inputs")
        if self.revision != self.head:
            return result("other_revision")
        digest = command_id(command)
        scoped = scope_id(digest, projects)
        fallback = None
        for row in self.history:
            if row["kind"] not in {"test-observation", "test-run"}:
                continue
            observed = row.get("command")
            gap = row["kind"] == "test-observation"
            if gap and (
                row.get("command_id") != digest
                or row.get("scope_id", scoped) not in (digest, scoped)
            ):
                continue
            if not gap and receipt_command_id(row) != digest:
                if (
                    not fallback
                    and isinstance(observed, str)
                    and not self.rejection(row)
                    and _extended(command, observed)
                ):
                    fallback = result("filtered", row["_source"])
                continue
            if rejected := self.rejection(row):
                fallback = fallback or result(rejected, row["_source"])
                continue
            source = row["_source"]
            if gap or not _passed(row):
                outcome = row.get("result")
                return result(
                    outcome
                    if outcome
                    in ("skipped", "filtered", "failed", "unsupported_runner", "changed_inputs")
                    else "unknown",
                    source,
                )
            stamps = row.get("project_snapshots")
            if (
                not isinstance(stamps, dict)
                or not isinstance(row.get("projects"), list)
                or sorted(projects) != sorted(str(p) for p in row["projects"])
            ):
                return result("unscoped", source)
            if row.get("capture") != "start-and-completion":
                return result("completion_only", source)
            for project in projects:
                expected = self.changes.fingerprint(project, self.head)
                if not expected:
                    return result("unknown_inputs", source)
                if stamps.get(project) != expected or (
                    self.committed and self.changes.files.get(project)
                ):
                    return result("changed_inputs", source)
            required = self.changes.requirement_stamp(command, self.head)
            if required is None:
                return result("unknown_inputs", source)
            if required and (
                row.get("requirement_stamp") != required
                or (
                    self.committed
                    and ProjectChanges(self.root, self.settings).requirement_stamp(
                        command, self.head
                    )
                    != required
                )
            ):
                return result("changed_inputs", source)
            return result(None, source)
        return fallback or result("unobserved")

    def suites(self) -> list[dict]:
        """Each command is independent, including commands for the same project."""
        result = []
        for suite in self.settings.get("suites", []):
            command = suite["command"]
            projects = list(dict.fromkeys(x.rstrip("/") for x in suite["projects"]))
            result.append(self._suite(command, projects))
        return result

    def review(self, name: str) -> dict:
        """An explicit, named external review must concern a clean, matching checkout."""
        reason = "review_required"
        for row in self.history:
            if row["kind"] != "review" or row.get("check") != name:
                continue
            if rejected := self.rejection(row):
                if reason == "review_required":
                    reason = rejected
                continue
            if not self.head or self.head != self.revision or any(self.changes.files.values()):
                reason = "changed_inputs"
            elif row.get("result") == "passed" and _passed(row):
                reason = None
            else:
                reason = "failed" if row.get("result") == "failed" else "unknown"
            break
        return _row(reason, review=name)
