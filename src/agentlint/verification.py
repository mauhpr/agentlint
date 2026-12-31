"""Bind advisory test evidence to a worktree, revision and project contents."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import time
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from agentlint import offline
from agentlint.ci_changes import Change, CIScan, _git, changes
from agentlint.evidence import (
    TestAssessment,
    _parse_age,
    _passed,
    assess_test_run,
    command_id,
    git_head,
    outcome,
    receipt_command_id,
)
from agentlint.models import HookEvent, RuleContext
from agentlint.project_tests import project_of, scoped, suite_commands, test_projects, triggers
from agentlint.runners import selection_limit, suite_words
from agentlint.session import operation_workspace, pending_test_runs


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

    def requirement_stamp(self, command: str, head: str | None) -> str | None:
        """Include shared inputs without letting one suite claim other projects."""
        rules = _requirements(self.settings, command)
        if not rules:
            return ""
        entries = {
            path: value
            for files in self.files.values()
            for path, value in files.items()
            if any(triggers(rule, path) for rule in rules)
        }
        if not head or None in entries.values():
            return None
        payload = [head, command, rules, entries]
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
        proof_inputs = (
            ProjectChanges(self.root, self.settings) if snapshot == "commit" else reference
        )
        rows = []
        for project, files in sorted(self.files.items()):
            stamp = reference.fingerprint(project, revision, committed=snapshot == "commit")
            if revision != head or None in files.values():
                stamp = None
            commands = suite_commands(self.settings, project)
            receipt = matching_receipt(
                receipts, project, stamp, revision, commands, inputs=proof_inputs
            )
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
                verified["command_id"] = receipt_command_id(receipt)[:12]
                if commands and receipt["command"] != "[redacted]":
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
    requirement_stamp: str | None = None
    possible_scopes: dict[tuple[str, ...], list[str]] = field(default_factory=dict)

    @property
    def gap(self) -> str:
        if self.assessment.reason == "Runner excluded tests":
            return "filtered"
        if self.reason and "changed" in self.reason:
            return "changed_inputs"
        return "unknown" if self.assessment.result == "passed" else self.assessment.result


def _requirements(settings: dict, command: str) -> list[dict]:
    return [
        rule for rule in settings.get("requirements", []) if command in rule.get("commands", [])
    ]


def _capture(root: str, settings: dict, projects: tuple[str, ...]) -> tuple[str | None, dict]:
    head, snapshots, _ = _capture_run(root, settings, projects, "")
    return head, snapshots


def _capture_run(
    root: str, settings: dict, projects: tuple[str, ...], command: str
) -> tuple[str | None, dict, str | None]:
    head = git_head(root)
    if not projects or not head:
        return head, {}, None
    snapshot = ProjectChanges(root, settings)
    try:
        snapshot.checkout(() if _requirements(settings, command) else projects)
    except (OSError, subprocess.SubprocessError, ValueError):
        return head, {}, None
    if head != git_head(root):
        return head, {}, None
    return (
        head,
        {project: value for project in projects if (value := snapshot.fingerprint(project, head))},
        snapshot.requirement_stamp(command, head),
    )


def observe_run(
    context, call_id: str | None = None, *, persistent: bool = False
) -> ScopedRun | None:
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
    directory = str(Path(context.working_directory or context.project_dir).resolve())
    identity = [root, context.agent_id, directory, context.command]
    invocation = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
    key = (
        hashlib.sha256(call_id.encode()).hexdigest()
        if isinstance(call_id, str) and call_id
        else invocation
    )
    recognized = command_id(assessment.command)
    now = time.time()
    # A process handle can precede the final result for the same tool ID.
    if context.event == HookEvent.POST_TOOL_USE and outcome(
        failed_event=False, tool_response=context.tool_response
    ) in {"running", "awaiting_approval"}:
        return ScopedRun(assessment, projects, git_head(root), {}, assessment.reason)
    pre = context.event == HookEvent.PRE_TOOL_USE
    if pre and not projects:
        return None
    if pre:
        head, fingerprints, stamp = _capture_run(root, settings, projects, assessment.command)
    max_age = _parse_age(settings.get("max_age"))
    store = (
        pending_test_runs(root, context.agent_id, now, max_age)
        if persistent
        else nullcontext(context.session_state.setdefault("_pending_test_inputs", {}))
    )
    with store as pending:
        previous = pending.pop(key, None)
        stale = previous and not 0 <= now - previous["started"] <= max_age
        if pre:
            if len(pending) >= 32:
                pending.pop(next(iter(pending)))
            if previous and not stale:
                # Without distinct host IDs neither completion can certify a revision.
                previous["remaining"] = previous.get("remaining", 1) + 1
                previous["snapshots"] = {}
                starts = previous["starts"]
                candidate = [recognized, head, list(projects)]
                if candidate not in starts:
                    starts.append(candidate)
                pending[key] = previous
            else:
                pending[key] = dict(
                    head=head,
                    snapshots=fingerprints,
                    started=now,
                    invocation=invocation,
                    starts=[[recognized, head, list(projects)]],
                    projects=projects,
                    requirement_stamp=stamp,
                )
            return None

        if previous and ("remaining" in previous or previous.get("invocation") != invocation):
            if not stale and previous.get("remaining", 1) > 1:
                previous["remaining"] -= 1
                pending[key] = previous
            scopes = defaultdict(list)
            for command, revision, names in previous["starts"]:
                if command == recognized and revision:
                    scopes[tuple(names)].append(revision)
            return ScopedRun(
                assessment,
                projects,
                None,
                {},
                "Ambiguous test invocation",
                possible_scopes=dict(scopes),
            )
    if stale:
        return ScopedRun(assessment, projects, previous["head"], {}, "Test input capture expired")
    if assessment.result != "passed" or not projects:
        started = previous and previous.get("snapshots")
        return ScopedRun(
            assessment,
            tuple(previous["projects"]) if previous else projects,
            previous["head"] if previous else git_head(root),
            {},
            None if projects else "Unknown project scope",
            "start-only" if started else "completion",
        )
    head, fingerprints, stamp = _capture_run(root, settings, projects, assessment.command)
    reason = None
    if previous:
        fingerprints = {
            name: value
            for name, value in fingerprints.items()
            if previous["head"] == head and previous["snapshots"].get(name) == value
        }
        if len(fingerprints) < len(projects):
            reason = "Project contents changed during the run or could not be compared"
        if previous.get("requirement_stamp") != stamp or stamp is None:
            stamp = None
            fingerprints = {}
            reason = "Required inputs changed during the run or could not be compared"
    elif len(fingerprints) < len(projects):
        reason = "Project contents could not be verified"
    return ScopedRun(
        assessment,
        projects,
        previous["head"] if previous else head,
        fingerprints,
        reason,
        "start-and-completion" if previous else "completion",
        stamp,
    )


def execute_suite(
    root: str, rules: dict, configured: str, argv: tuple[str, ...]
) -> tuple[int, str]:
    """Pair the same observations as a hook, using only literal caller-supplied argv."""
    import sys

    from agentlint.evidence import observe_gap, write_receipt

    ctx = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Bash",
        tool_input={"command": configured},
        project_dir=root,
        working_directory=root,
        config=rules,
        agent_id=os.environ.get("AGENTLINT_AGENT_ID"),
    )
    observe_run(ctx)
    pending = ctx.session_state.get("_pending_test_inputs")
    if not pending:
        raise ValueError("Runner or working directory cannot be verified")
    started = next(iter(pending.values()))
    output = bytearray()
    limit = 8 * 1024 * 1024
    try:
        with offline.popen_offline(
            argv, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
        ) as proc:
            try:
                assert proc.stdout is not None
                for chunk in iter(lambda: proc.stdout.read1(65536), b""):
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                    if len(output) <= limit:
                        output.extend(chunk)
                status = proc.wait()
            except BaseException:
                # Stop descendants before Popen.__exit__ waits on the child.
                offline.stop_group(proc)
                raise
        ctx.event = HookEvent.POST_TOOL_USE
        ctx.tool_response = dict(
            exit_code=status, stdout=output.decode(errors="replace"), truncated=len(output) > limit
        )
        run = observe_run(ctx)
        if not run:
            observe_gap(
                root,
                configured,
                "unknown",
                ctx.agent_id,
                started["head"],
                started["projects"],
                exit_code=status,
                capture="start-only",
            )
            return 1, "Unknown test scope. No proof recorded."
        verdict = run.assessment
        if (
            verdict.result != "passed"
            or run.reason
            or run.capture != "start-and-completion"
            or not run.snapshots
        ):
            observe_gap(
                root,
                configured,
                run.gap,
                ctx.agent_id,
                run.revision,
                run.projects,
                exit_code=status,
                capture=run.capture,
                observed_result=verdict.result,
            )
            detail = run.reason or verdict.reason or verdict.result
            return status if status > 0 else 1, f"Unverified · {detail}"
        write_receipt(
            "test-run",
            command=configured,
            exit_code=status,
            repo=root,
            producer="agentlint verify",
            agent_id=ctx.agent_id,
            result="passed",
            scoped_run=run,
        )
        return 0, f"Verified · {', '.join(run.projects)} · {str(run.revision)[:12]}"
    except BaseException as exc:
        result = "cancelled" if isinstance(exc, KeyboardInterrupt) else "unknown"
        observe_gap(
            root,
            configured,
            result,
            ctx.agent_id,
            started["head"],
            started["projects"],
            capture="start-only",
        )
        raise


def matching_receipt(
    receipts: list[dict],
    project: str,
    fingerprint: str | None,
    head: str | None,
    commands: list[str],
    *,
    since: float = 0,
    inputs: ProjectChanges | None = None,
) -> dict | None:
    """A legacy receipt is still visible, but cannot establish project coverage."""
    if not fingerprint or not head:
        return None
    registered = {command_id(cmd): cmd for cmd in commands if not selection_limit(suite_words(cmd))}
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
            and (not commands or receipt_command_id(row) in registered)
            and isinstance(stamps, dict)
            and stamps.get(project) == fingerprint
        ):
            if inputs is not None:
                command = registered.get(receipt_command_id(row), row["command"])
                expected = inputs.requirement_stamp(command, head)
                if expected is None or (
                    expected
                    and (
                        row.get("requirement_stamp") != expected
                        or row.get("capture") != "start-and-completion"
                    )
                ):
                    continue
            return row
    return None


def uncovered_edits(root: str, settings: dict, state: dict, receipts: list[dict]) -> list[str]:
    """At commit time, only reuse a receipt for the right actor and exact contents."""
    paths = state.get("edited_files", [])
    if not receipts:
        return paths
    owners = {path: project_of(path, root, settings.get("_projects", [])) for path in paths}
    inputs = None
    if settings.get("requirements"):
        inputs = ProjectChanges(root, settings)
        head = git_head(root)
        try:
            inputs.checkout()
        except (OSError, subprocess.SubprocessError, ValueError):
            return paths
        if head != git_head(root):
            return paths
        stamps = {name: inputs.fingerprint(name, head) for name in set(owners.values())}
    else:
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
            inputs=inputs,
        )
    }
    return [name for name, project in owners.items() if project not in covered]
