"""Bind advisory test evidence to a worktree, revision and project contents."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from agentlint.ci_changes import Change, CIScan, _git, changes
from agentlint.evidence import TestAssessment, _parse_age, _passed, assess_test_run, git_head
from agentlint.models import HookEvent
from agentlint.project_tests import project_of, scoped, suite_commands, test_projects
from agentlint.session import operation_workspace


@dataclass
class ProjectChanges:
    """Keep only relative paths and digests from the bytes actually scanned."""

    root: str
    settings: dict
    files: dict[str, dict[str, str | None]] = field(default_factory=lambda: defaultdict(dict))
    rules: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def evaluated(self, path: str, rules: list[str]) -> None:
        project = project_of(path, self.root, self.settings.get("_projects", []))
        self.rules[project].update(rules)

    def add(self, change: Change) -> None:
        def record(path: str, value: str | None):
            project = project_of(path, self.root, self.settings.get("_projects", []))
            self.files[project][path] = value

        if change.previous_path:
            record(change.previous_path, "deleted")
        path = os.path.relpath(change.path, self.root)
        if change.skipped == "deleted":
            record(path, "deleted")
        elif change.snapshot_bytes is None or change.skipped:
            record(path, None)
        else:
            record(path, change.mode + ":" + hashlib.sha256(change.snapshot_bytes).hexdigest())

    def checkout(self, projects: tuple[str, ...] = ()) -> None:
        for change in changes(self.root, None, False, read_before=False, directories=projects):
            self.add(change)

    def fingerprint(self, project: str, head: str | None, *, committed: bool = False) -> str | None:
        # A clean commit already identifies every file. A checkout or index
        # also needs its complete per-project delta from that commit.
        entries = {} if committed else self.files.get(project, {})
        if not head or None in entries.values():
            return None
        payload = [head, project, suite_commands(self.settings, project), entries]
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()

    def report(self, config, receipts: list[dict], scan: CIScan | None = None) -> list[dict]:
        """Describe what was actually verified, without influencing CI enforcement."""
        head = git_head(self.root)
        snapshot = scan.snapshot if scan else "checkout"
        revision = head
        reference = self
        if scan and scan.diff:
            try:
                if snapshot == "commit":
                    tip = scan.diff.rsplit("..", 1)[-1] or "HEAD"
                    revision = (
                        _git(
                            self.root,
                            "rev-parse",
                            "--verify",
                            "--end-of-options",
                            tip + "^{commit}",
                        )
                        .decode()
                        .strip()
                    )
                else:
                    # A checkout comparison can start at an arbitrary older
                    # base and omit untracked files. Receipts are relative to HEAD.
                    reference = ProjectChanges(self.root, self.settings)
                    reference.checkout()
            except (OSError, subprocess.SubprocessError, ValueError):
                revision = None
        rows = []
        for project, files in sorted(self.files.items()):
            stamp = reference.fingerprint(project, revision, committed=snapshot == "commit")
            if revision != head or None in files.values():
                stamp = None
            commands = suite_commands(self.settings, project)
            receipt = matching_receipt(receipts, project, stamp, revision, commands)
            packs = sorted(
                {pack for path in files for pack in config.resolve_packs_for_file(path, self.root)}
            )
            verified = None
            reason = None
            if receipt:
                verified = {
                    key: receipt.get(key)
                    for key in ("created_at", "git_sha", "agent_id", "producer", "capture")
                }
                verified["command_id"] = hashlib.sha256(
                    str(receipt.get("command", "")).encode()
                ).hexdigest()[:12]
                if commands:
                    verified["command"] = receipt["command"]
            elif not stamp:
                reason = "Cannot verify the contents or revision of this snapshot"
            elif any(
                project in row.get("project_snapshots", {})
                for row in receipts
                if isinstance(row.get("project_snapshots"), dict)
            ):
                reason = "Tested contents or suite configuration differ from this snapshot"
            else:
                reason = "No matching passing test for this project and revision"
            rows.append(
                dict(
                    project=project,
                    status="verified" if receipt else "unverified",
                    snapshot=snapshot,
                    revision=revision,
                    files_changed=len(files),
                    files=sorted(files),
                    packs=packs,
                    rules_evaluated=sorted(self.rules[project]),
                    verified_run=verified,
                    reason=reason,
                    next_commands=[] if receipt else commands,
                )
            )
        return rows


@dataclass(frozen=True)
class ScopedRun:
    assessment: TestAssessment
    projects: tuple[str, ...]
    revision: str | None
    snapshots: dict[str, str]
    reason: str | None = None
    capture: str = "completion"


def _capture(root: str, settings: dict, projects: tuple[str, ...]) -> tuple[str | None, dict]:
    head = git_head(root)
    if not projects or not head:
        return head, {}
    snapshot = ProjectChanges(root, settings)
    try:
        snapshot.checkout(projects)
    except (OSError, subprocess.SubprocessError, ValueError):
        return head, {}
    if head != git_head(root):
        return head, {}
    return head, {
        project: value for project in projects if (value := snapshot.fingerprint(project, head))
    }


def observe_run(context, call_id: str | None = None) -> ScopedRun | None:
    """Correlate pre/post inputs when available. A changed input stays unverified."""
    settings = context.config.get("_evidence", {})
    if (
        context.tool_name != "Bash"
        or not scoped(settings)
        or context.event
        not in {HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE, HookEvent.POST_TOOL_USE_FAILURE}
    ):
        return None
    assessment = assess_test_run(context)
    if not assessment:
        return None
    root = operation_workspace(context, assessment.command)
    if not root:
        return None
    projects = test_projects(context, assessment.command, root)
    state = context.drift_state if context.drift_state is not None else context.session_state
    directory = str(Path(context.working_directory or context.project_dir).resolve())
    identity = [root, context.agent_id, directory, context.command]
    invocation = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    key = (
        hashlib.sha256(call_id.encode()).hexdigest()
        if isinstance(call_id, str) and call_id
        else invocation
    )
    pending = state.setdefault("_pending_test_inputs", {})
    now = time.time()
    previous = pending.pop(key, None)
    stale = previous and not 0 <= now - previous["started"] <= _parse_age(settings.get("max_age"))
    if context.event == HookEvent.PRE_TOOL_USE:
        if projects:
            if len(pending) >= 32:
                pending.pop(next(iter(pending)))
            if previous and not stale:
                # No distinct host IDs. Neither completion can be paired safely.
                previous["remaining"] = previous.get("remaining", 1) + 1
                previous["snapshots"] = {}
                pending[key] = previous
            else:
                head, fingerprints = _capture(root, settings, projects)
                pending[key] = dict(
                    head=head, snapshots=fingerprints, started=now, invocation=invocation
                )
        return None

    if stale:
        return ScopedRun(assessment, projects, git_head(root), {}, "Test input capture expired")
    if previous and previous.get("remaining", 1) > 1:
        previous["remaining"] -= 1
        pending[key] = previous
    if assessment.result != "passed" or not projects:
        return ScopedRun(
            assessment, projects, git_head(root), {}, None if projects else "Unknown project scope"
        )
    head, fingerprints = _capture(root, settings, projects)
    reason = None
    if previous:
        fingerprints = {
            name: value
            for name, value in fingerprints.items()
            if previous.get("invocation") == invocation
            and previous["head"] == head
            and previous["snapshots"].get(name) == value
        }
        if len(fingerprints) < len(projects):
            reason = "Project contents changed during the run or could not be compared"
    elif len(fingerprints) < len(projects):
        reason = "Project contents could not be verified"
    return ScopedRun(
        assessment,
        projects,
        head,
        fingerprints,
        reason,
        "start-and-completion" if previous else "completion",
    )


def matching_receipt(
    receipts: list[dict],
    project: str,
    fingerprint: str | None,
    head: str | None,
    commands: list[str],
    *,
    since: float = 0,
) -> dict | None:
    """A legacy receipt is still visible, but cannot establish project coverage."""
    if not fingerprint or not head:
        return None
    for row in receipts:
        stamps = row.get("project_snapshots")
        if (
            row.get("kind") == "test-run"
            and _passed(row)
            and row.get("git_sha") == head
            and row["_created_ts"] >= since
            and isinstance(row.get("projects"), list)
            and project in row["projects"]
            and isinstance(row.get("command"), str)
            and (not commands or row["command"] in commands)
            and isinstance(stamps, dict)
            and stamps.get(project) == fingerprint
        ):
            return row
    return None


def uncovered_edits(root: str, settings: dict, state: dict, receipts: list[dict]) -> list[str]:
    """At commit time, only reuse a receipt for the right actor and exact contents."""
    paths = state.get("edited_files", [])
    if not receipts:
        return paths
    owners = {path: project_of(path, root, settings.get("_projects", [])) for path in paths}
    head, stamps = _capture(root, settings, tuple(set(owners.values())))
    since = state.get("_project_edit_times", {})
    covered = {
        project
        for project, stamp in stamps.items()
        if matching_receipt(
            receipts,
            project,
            stamp,
            head,
            suite_commands(settings, project),
            since=since.get(project, state.get("last_edit_ts", 0)),
        )
    }
    return [name for name, project in owners.items() if project not in covered]
