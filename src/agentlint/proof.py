"""Explain exact suite evidence without lending receipts across snapshots or worktrees."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from agentlint.ci_changes import _git
from agentlint.evidence import (
    _parse_age,
    _passed,
    applies_to_revision,
    command_id,
    git_head,
    receipt_command_id,
    records,
    scope_id,
)
from agentlint.review_store import evidence_keys
from agentlint.runners import (
    identify_runner,
    runner_operations,
    selection_detail,
    selection_limit,
    suite_words,
)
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
    "declined": "The host denied permission to run this command.",
    "cancelled": "The last run was cancelled.",
    "timed_out": "The last run timed out.",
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
        separators = {op.separator for op in operations or ()}
        if "||" in separators:
            detail = "An alternative after || can hide a test failure."
        elif "&" in separators:
            detail = "A background job can outlive the reported command."
        elif "|" in separators:
            detail = "A pipeline does not identify a single suite by itself."
        elif operations:
            detail = "Multiple commands cannot be matched to one exact suite here."
        else:
            kind = "shell group" if command.lstrip().startswith(("(", "{")) else "shell expression"
            detail = f"Cannot isolate an exact suite in this {kind}."
        return {
            **_row("unknown"),
            "explanation": detail
            + " Check the configured command with agentlint verify -- COMMAND.",
        }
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


def _observation(row: dict, command: str, reason: str | None, oldest: float) -> dict:
    """Expose bounded provenance, never output, filter values or external receipt text."""
    result = row.get("result")
    code = row.get("exit_code")
    revision = row.get("git_sha")
    if type(code) is not int:
        code = None
    if not isinstance(revision, str) or not re.fullmatch(
        r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision
    ):
        revision = None
    capture = row.get("capture")
    words = suite_words(command)
    limit, option = selection_detail(words)
    if reason == "filtered":
        observed = row.get("command")
        if isinstance(observed, str) and _extended(command, observed):
            limit, option = selection_detail(suite_words(observed))
        limit = limit or "filtered"
    if row["kind"] == "test-run" and _passed(row):
        result = "passed"
    elif (
        row["kind"] == "test-observation"
        and row.get("observed_result") == "passed"
        and code == 0
        and result in ("changed_inputs", "unknown")
    ):
        # A successful runner cannot certify different inputs.
        result = "passed"
    elif result not in (
        "skipped",
        "filtered",
        "failed",
        "changed_inputs",
        "declined",
        "cancelled",
        "timed_out",
    ):
        result = "failed" if code else "unknown"
    return dict(
        runner=identify_runner(words, (command,)) or "unknown",
        worktree=row["repo"],
        revision=revision,
        receipt_source=row["_source"],
        observed_at=datetime.fromtimestamp(row["_created_ts"], UTC).isoformat(),
        fresh=row["_created_ts"] >= oldest,
        selection=limit or ("declared" if row["kind"] == "test-run" else "unknown"),
        filter=option,
        capture=capture
        if capture in ("start-and-completion", "start-only", "completion")
        else "unknown",
        result=result,
        exit_code=code,
    )


def describe_observation(row: dict, proof: dict | None = None) -> str:
    """Describe the latest run separately from any earlier qualifying proof."""
    text = _describe_run(row)
    if reason := row.get("scope_reason"):
        text += " · " + REASONS[reason]
        if proof:
            text += "\n    Matching proof · " + _describe_run(proof)
    return text


def _describe_run(row: dict) -> str:
    code = row["exit_code"]
    selector = row["filter"] or ("unknown filter" if row["selection"] == "filtered" else "")
    return (
        f"{row['runner']} · observed {row['result']} · exit {code if code is not None else 'unknown'}"
        f" · {row['selection']}{' ' + selector if selector else ''} · {row['capture']} · {row['worktree']!r}"
        f" @ {(row['revision'] or 'unknown')[:12]} · {row['observed_at']}"
        f" · {'within age limit' if row['fresh'] else 'expired'}"
    )


@dataclass
class Proof:
    """One bounded, read-only view of the observations available at report time."""

    changes: ProjectChanges
    revision: str | None
    session: str | None = None
    committed: bool = False
    platform: str | None = None
    history: list[dict] = field(init=False)
    linked: list[Path] = field(init=False)
    worktrees_available: bool = field(init=False, default=True)
    keys: set[str] = field(init=False)
    oldest: float = field(init=False)

    def __post_init__(self):
        self.root = self.changes.root
        self.settings = self.changes.settings
        self.head = git_head(self.root)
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
            key=lambda r: (r["_created_ts"], r["kind"] == "test-observation" or not _passed(r)),
            reverse=True,
        )
        self.keys = (
            evidence_keys(self.root, self.session, self.platform, self.history)
            if self.session
            else set()
        )

    def matches_session(self, row: dict) -> bool:
        return not self.session or (
            isinstance(row.get("session_id"), str) and row["session_id"] in self.keys
        )

    def rejection(self, row: dict) -> str | None:
        """Check scope before revealing anything about the result."""
        if row["repo"] != self.root:
            return "other_worktree"
        if not applies_to_revision(row, self.revision):
            return "stale_commit" if row.get("git_sha") else "unknown_inputs"
        if row["_created_ts"] < self.oldest:
            return "expired"
        if not self.matches_session(row):
            return "other_session"
        return None

    def _suite(self, command: str, projects: list[str]) -> dict:
        fallback = None

        def visible(row):
            return row["repo"] == self.root and self.matches_session(row)

        def remember(reason, row):
            # History is newest first. Prefer an observation we may show.
            nonlocal fallback
            if not fallback or (not visible(fallback[1]) and visible(row)):
                fallback = reason, row

        def result(reason: str | None, receipt: dict | None = None) -> dict:
            detail = None
            if receipt and visible(receipt):
                detail = _observation(receipt, command, reason, self.oldest)
            observed = detail
            if fallback and fallback[1] is not receipt and visible(fallback[1]):
                cause, latest = fallback
                observed = _observation(latest, command, cause, self.oldest)
                observed["scope_reason"] = cause
            return _row(
                reason,
                command=command,
                projects=projects,
                receipt_source=detail["receipt_source"] if detail else None,
                observation=observed,
                proof=detail if reason is None else None,
            )

        if not self.revision:
            return result("unknown_inputs")
        other_revision = self.revision != self.head
        digest = command_id(command)
        scoped = scope_id(digest, projects)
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
                    isinstance(observed, str)
                    and not self.rejection(row)
                    and _extended(command, observed)
                ):
                    remember("filtered", row)
                continue
            if other_revision:
                if visible(row):
                    return result("other_revision", row)
                continue
            if rejected := self.rejection(row):
                remember(rejected, row)
                continue
            if gap or not _passed(row):
                outcome = row.get("result")
                return result(
                    outcome
                    if outcome
                    in (
                        "skipped",
                        "filtered",
                        "failed",
                        "declined",
                        "cancelled",
                        "timed_out",
                        "unsupported_runner",
                        "changed_inputs",
                    )
                    else "unknown",
                    row,
                )
            if limit := selection_limit(suite_words(command)):
                return result(limit, row)
            stamps = row.get("project_snapshots")
            if (
                not isinstance(stamps, dict)
                or not isinstance(row.get("projects"), list)
                or sorted(projects) != sorted(str(p) for p in row["projects"])
            ):
                return result("unscoped", row)
            if row.get("capture") != "start-and-completion":
                return result("completion_only", row)
            for project in projects:
                expected = self.changes.fingerprint(project, self.head)
                if not expected:
                    return result("unknown_inputs", row)
                if stamps.get(project) != expected or (
                    self.committed and self.changes.files.get(project)
                ):
                    return result("changed_inputs", row)
            required = self.changes.requirement_stamp(command, self.head)
            if required is None:
                return result("unknown_inputs", row)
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
                return result("changed_inputs", row)
            return result(None, row)
        if other_revision:
            return result("other_revision")
        return result(*fallback) if fallback else result("unobserved")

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
