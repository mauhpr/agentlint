"""Rule: warn when many files are edited without running tests.

Two firing channels (additive):

* **Mid-session warning** (POST_TOOL_USE): fires once when the agent has
  edited more than ``threshold`` code files since the last test run.
* **Commit-boundary warning** (PRE_TOOL_USE on a ``git commit``): fires
  once per commit attempt when the same condition holds. Resets when
  tests run successfully.

The mid-session warning is the existing v1.7+ behaviour. The commit
boundary warning was added in v1.10.0 in response to user feedback that
mid-session is the wrong moment for the nudge — at commit time the
agent is about to publish the work, which is the natural decision point.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import replace
from pathlib import Path, PurePath

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import CODE_EXTENSIONS
from agentlint.project_tests import project_of, scoped, suite_commands
from agentlint.utils.git import ignored_output

_WRITE_TOOLS = {"Write", "Edit"}
_BASH_TOOLS = {"Bash"}

_DEFAULT_THRESHOLD = 15
_REPORT_DIRECTORIES = {
    "test-results",
    "test-output",
    "playwright-report",
    "blob-report",
    "coverage",
    "htmlcov",
}


def _receipts(state: dict, settings: dict) -> list[dict]:
    from agentlint.evidence import find_receipts
    from agentlint.session import _session_key

    return find_receipts(
        state["_drift_worktree"],
        kind="test-run",
        extra_dirs=settings.get("receipts_dirs") or [],
        max_age=settings.get("max_age"),
        session_id=_session_key(),
        agent_id=state["_drift_agent"],
    )


def _restore_edits(state: dict, settings: dict, command: str, projects: tuple[str, ...]) -> None:
    """Reopen only edits that lose their last matching pass on this revision."""
    from agentlint.evidence import command_id, receipt_command_id
    from agentlint.verification import uncovered_edits

    tested = state["_drift_tested"]
    worktree = state["_drift_worktree"]
    affected = [
        path
        for path in tested["paths"]
        if not projects or project_of(path, worktree, settings.get("_projects", [])) in projects
    ]
    if not affected:
        return
    # The hook persists this observation after rule evaluation. Exclude the
    # superseded command now, but keep valid independent suites for the same files.
    digest = command_id(command)
    others = [r for r in _receipts(state, settings) if receipt_command_id(r) != digest]
    if projects:
        affected = uncovered_edits(worktree, settings, {**state, "edited_files": affected}, others)
    elif others and others[0]["_created_ts"] >= tested["since"]:
        return
    if affected:
        tested["paths"] = sorted(set(tested["paths"]).difference(affected))
        state["edited_files"] = sorted(set(state.get("edited_files", [])).union(affected))
        state["last_test_run"] = False
        state["_drift_warned_at_commit"] = False


class DriftDetector(Rule):
    """Warn when many files are edited without running tests."""

    id = "drift-detector"
    description = "Warns when many edits happen without running tests"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE, HookEvent.POST_TOOL_USE_FAILURE]
    pack = "universal"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        state = context.drift_state if context.drift_state is not None else context.session_state
        from agentlint.evidence import (
            assess_test_run,
            exit_status,
            git_head,
            outcome,
            superseding_gap,
        )
        from agentlint.session import _session_key, operation_workspace, workspace_dir

        evidence_cfg = context.config.get("_evidence", {}) or {}
        project_tests = scoped(evidence_cfg)
        projects = evidence_cfg.get("_projects", [])
        run = context.scoped_run
        assessment = None
        if context.tool_name in _BASH_TOOLS:
            if context.event != HookEvent.PRE_TOOL_USE:
                if project_tests and run is None:
                    from agentlint.verification import observe_run

                    run = observe_run(context)
                assessment = run.assessment if run else assess_test_run(context)
                if not assessment:
                    return []
            worktree = operation_workspace(context, assessment.command if assessment else None)
            if not worktree and assessment:
                # Retain an explanation in the invoking checkout only. An
                # unresolved directory cannot establish test coverage.
                worktree = workspace_dir(context.project_dir, context.working_directory)
                assessment = replace(
                    assessment,
                    result="unknown",
                    reason="Cannot resolve the test checkout. Use a single literal working directory",
                    summary_only=False,
                )
                run = None
            if not worktree:
                return []
        elif (
            context.tool_name in _WRITE_TOOLS
            and context.file_path
            and context.event == HookEvent.POST_TOOL_USE
        ):
            if outcome(failed_event=False, tool_response=context.tool_response) not in {
                "completed",
                "passed",
            }:
                return []
            directory = Path(
                context.working_directory or context.project_dir, context.file_path
            ).parent
            worktree = workspace_dir(context.project_dir, str(directory))
        else:
            return []
        session_id = _session_key()
        actor = context.agent_id
        identity = f"{session_id}\0{worktree}"
        if actor:
            identity += f"\0{actor}"
        scope = hashlib.sha256(identity.encode()).hexdigest()
        keys = (
            "edited_files",
            "last_test_run",
            "last_edit_ts",
            "_drift_warned",
            "_drift_warned_at_commit",
            "_drift_last_test",
            "_drift_tested",
            "_drift_agent",
            "_drift_worktree",
            "_test_results",
            "_test_reasons",
            "_project_edit_times",
            "_project_tests",
            "_edits_since_summary",
        )
        previous = state.get("_drift_scope")
        if previous != scope:
            scopes = state.setdefault("_drift_scopes", {})
            if previous is not None:
                scopes[previous] = {key: state[key] for key in keys if key in state}
            for key in keys:
                state.pop(key, None)
            state.update(scopes.pop(scope, {}))
            state["_drift_scope"] = scope
        state["_drift_agent"] = actor
        state["_drift_worktree"] = worktree
        rule_config = context.config.get("drift-detector", {})
        threshold = rule_config.get("threshold", _DEFAULT_THRESHOLD)
        extensions = rule_config.get("extensions", CODE_EXTENSIONS)

        # PRE_TOOL_USE: only fire on `git commit` (commit-boundary nudge).
        if context.event == HookEvent.PRE_TOOL_USE:
            files_edited = len(state.get("edited_files", []))
            last_test_run = state.get("last_test_run", True)

            if files_edited > threshold and not last_test_run:
                if state.get("_drift_warned_at_commit"):
                    return []
                from agentlint.evidence import describe

                latest = _receipts(state, evidence_cfg)
                suggestion = "Run your test suite before committing — drift this large is a common source of regressions."
                if project_tests:
                    from agentlint.verification import uncovered_edits

                    pending = uncovered_edits(worktree, evidence_cfg, state, latest)
                    files_edited = len(pending)
                    if files_edited <= threshold:
                        return []
                    owners = sorted({project_of(path, worktree, projects) for path in pending})
                    labels = [owner if owner != "." else "worktree root" for owner in owners]
                    evidence = f" Unverified projects: {', '.join(labels)}."
                    commands = list(
                        dict.fromkeys(
                            cmd
                            for owner in owners
                            for cmd in suite_commands(evidence_cfg, owner)[:1]
                        )
                    )
                    if commands:
                        suggestion = "Review configured test commands: " + " · ".join(commands)
                else:
                    if latest and latest[0]["_created_ts"] >= (state.get("last_edit_ts") or 0):
                        return []
                    pending = state["edited_files"]
                    evidence = (
                        f" Latest evidence predates these edits — {describe(latest[0])}."
                        if latest
                        else " No test evidence found for this repository, worktree and session."
                    )
                state["_drift_warned_at_commit"] = True
                return [
                    Violation(
                        rule_id=self.id,
                        message=(
                            f"Committing {files_edited} edits without a verified test result."
                            + evidence
                            + self._accounting(state, pending)
                        ),
                        severity=self.severity,
                        suggestion=suggestion,
                    )
                ]
            return []

        if assessment:
            from agentlint.runners import runner_label

            command, result = assessment.command, assessment.result
            counts = state.setdefault(
                "_test_results", dict(passed=0, failed=0, skipped=0, unknown=0)
            )
            counts[result] += 1
            if assessment.reason:
                reasons = state.setdefault("_test_reasons", {}).setdefault(result, {})
                reasons[assessment.reason] = reasons.get(assessment.reason, 0) + 1
            revision = run.revision if run else git_head(worktree)
            state["_drift_last_test"] = {
                "fingerprint": hashlib.sha256(command.encode()).hexdigest()[:12],
                "command": runner_label(command),
                "revision": revision,
                "exit_code": exit_status(context.tool_response),
                "result": result,
                "reason": assessment.reason,
                "timestamp": time.time(),
            }
            if assessment.summary_only:
                state["_drift_last_test"]["summary_only"] = True
                if not project_tests:
                    # Restart the mid-session activity counter only. Keep the
                    # unverified edits for commit checks and evidence reports.
                    state["_edits_since_summary"] = []
                    state["_drift_warned"] = False
                    return []
            else:
                state.pop("_edits_since_summary", None)
            if run is not None:
                last = state["_drift_last_test"]
                last.update(projects=list(run.projects), scope_reason=run.reason)
                for project in run.projects or ("?",):
                    state.setdefault("_project_tests", {})[project] = last
            tested = state.get("_drift_tested", {})
            if tested.get("revision") != revision:
                state.pop("_drift_tested", None)
                tested = {}
            if result == "passed":
                if project_tests and (not run or not run.snapshots):
                    return []
                edited = set(state.get("edited_files", []))
                covered = {
                    path
                    for path in edited
                    if not project_tests or project_of(path, worktree, projects) in run.snapshots
                }
                if covered:
                    state["_drift_tested"] = {
                        "revision": revision,
                        "paths": sorted(covered.union(tested.get("paths", []))),
                        "since": state["last_edit_ts"],
                    }
                state["edited_files"] = sorted(edited - covered)
                state["last_test_run"] = not state["edited_files"]
                state["_drift_warned"] = len(state["edited_files"]) > threshold
                state["_drift_warned_at_commit"] = False
                return []
            if tested and superseding_gap(context, assessment, run):
                _restore_edits(state, evidence_cfg, command, run.projects if run else ())

        # Track unique file edits — only count code files.
        if context.tool_name in _WRITE_TOOLS:
            edited = set(state.get("edited_files", []))
            file_path = context.file_path or context.tool_input.get("file_path", "")
            if file_path and PurePath(file_path).suffix in extensions:
                location = Path(context.working_directory or context.project_dir, file_path)
                if ignored_output(worktree, location, _REPORT_DIRECTORIES):
                    return []
                if project_tests:
                    file_path = str(location.resolve())
                    owner = project_of(file_path, worktree, projects)
                    state.setdefault("_project_edit_times", {})[owner] = time.time()
                    state["_drift_warned_at_commit"] = False
                edited.add(file_path)
                if "_edits_since_summary" in state:
                    recent = state["_edits_since_summary"]
                    if file_path not in recent:
                        recent.append(file_path)
                state["last_test_run"] = False
                state["last_edit_ts"] = time.time()
            state["edited_files"] = list(edited)

        pending = state.get("_edits_since_summary", state.get("edited_files", []))
        files_edited = len(pending)
        last_test_run = state.get("last_test_run", True)

        if files_edited > threshold and not last_test_run:
            # Fire once when threshold is crossed, not on every subsequent edit
            if state.get("_drift_warned"):
                return []
            state["_drift_warned"] = True
            return [
                Violation(
                    rule_id=self.id,
                    message=f"Edited {files_edited} files without a verified test result."
                    + self._accounting(state, pending),
                    severity=self.severity,
                    suggestion="Consider running your test suite to catch regressions early.",
                )
            ]

        return []

    @staticmethod
    def _accounting(state: dict, pending: list[str] | None = None) -> str:
        from agentlint.session import other_checkout_tests, test_description

        last = state.get("_drift_last_test")
        detail = (
            f"Last recognized test {test_description(last)}. "
            if last
            else "No test run recognized in this session/worktree. "
        )
        if other_checkout_tests(state, state):
            detail += "Tests observed in a different checkout cannot verify this worktree. "
        if last and "projects" in last:
            detail += "Test scope: " + (", ".join(last["projects"]) or "unknown") + ". "
            if last.get("scope_reason"):
                detail += last["scope_reason"] + ". "
        paths = sorted(state.get("edited_files", []) if pending is None else pending)
        files = ", ".join(paths[:3])
        more = (
            f" (+{len(paths) - 3} more, see agentlint status --diagnostics --session-id <session>)"
            if len(paths) > 3
            else ""
        )
        return f" Agent={state.get('_drift_agent') or 'unknown'}, worktree={state['_drift_worktree']}. {detail}Counted files: {files}{more}."
