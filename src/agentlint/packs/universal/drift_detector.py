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
from pathlib import Path, PurePath

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_WRITE_TOOLS = {"Write", "Edit"}
_BASH_TOOLS = {"Bash"}

_DEFAULT_THRESHOLD = 15

_DEFAULT_CODE_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".rs",
    ".go",
    ".rb",
    ".java",
    ".kt",
    ".swift",
    ".c",
    ".cpp",
    ".h",
    ".cs",
    ".ex",
    ".vue",
    ".svelte",
}


class DriftDetector(Rule):
    """Warn when many files are edited without running tests."""

    id = "drift-detector"
    description = "Warns when many edits happen without running tests"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE, HookEvent.POST_TOOL_USE_FAILURE]
    pack = "universal"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        state = context.drift_state if context.drift_state is not None else context.session_state
        from agentlint.evidence import assess_test_run
        from agentlint.session import _session_key, operation_workspace, workspace_dir

        assessment = None
        if context.tool_name in _BASH_TOOLS:
            if context.event != HookEvent.PRE_TOOL_USE:
                assessment = assess_test_run(context)
                if not assessment:
                    return []
            worktree = operation_workspace(context, assessment.command if assessment else None)
            if not worktree:
                return []
        elif (
            context.tool_name in _WRITE_TOOLS
            and context.file_path
            and context.event == HookEvent.POST_TOOL_USE
        ):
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
            "_drift_agent",
            "_drift_worktree",
            "_test_results",
            "_test_reasons",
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
        extensions = set(rule_config.get("extensions", list(_DEFAULT_CODE_EXTENSIONS)))

        # PRE_TOOL_USE: only fire on `git commit` (commit-boundary nudge).
        if context.event == HookEvent.PRE_TOOL_USE:
            files_edited = len(state.get("edited_files", []))
            last_test_run = state.get("last_test_run", True)

            if files_edited > threshold and not last_test_run:
                if state.get("_drift_warned_at_commit"):
                    return []
                from agentlint.evidence import describe, find_receipts

                evidence_cfg = context.config.get("_evidence", {}) or {}
                extra = evidence_cfg.get("receipts_dirs") or []
                max_age = evidence_cfg.get("max_age")
                # A passing test receipt newer than the last edit,
                # possibly written by another tool, satisfies this check.
                if find_receipts(
                    worktree,
                    kind="test-run",
                    since=state.get("last_edit_ts"),
                    extra_dirs=extra,
                    max_age=max_age,
                    session_id=session_id,
                    agent_id=actor,
                ):
                    return []
                state["_drift_warned_at_commit"] = True
                latest = find_receipts(
                    worktree,
                    kind="test-run",
                    extra_dirs=extra,
                    max_age=max_age,
                    session_id=session_id,
                    agent_id=actor,
                )
                evidence = (
                    f" Latest evidence predates these edits — {describe(latest[0])}."
                    if latest
                    else " No test evidence found for this repository, worktree and session."
                )
                return [
                    Violation(
                        rule_id=self.id,
                        message=(
                            f"Committing {files_edited} edits without running tests "
                            "since last test run." + evidence + self._accounting(state)
                        ),
                        severity=self.severity,
                        suggestion=(
                            "Run your test suite before committing — drift this large "
                            "is a common source of regressions."
                        ),
                    )
                ]
            return []

        if assessment:
            command, result = assessment.command, assessment.result
            counts = state.setdefault(
                "_test_results", dict(passed=0, failed=0, skipped=0, unknown=0)
            )
            counts[result] += 1
            if assessment.reason:
                reasons = state.setdefault("_test_reasons", {}).setdefault(result, {})
                reasons[assessment.reason] = reasons.get(assessment.reason, 0) + 1
            state["_drift_last_test"] = {
                "fingerprint": hashlib.sha256(command.encode()).hexdigest()[:12],
                "result": result,
                "reason": assessment.reason,
                "timestamp": time.time(),
            }
            if result == "passed":
                state["edited_files"] = []
                state["last_test_run"] = True
                state["_drift_warned"] = False
                state["_drift_warned_at_commit"] = False
                return []

        # Track unique file edits — only count code files.
        if context.tool_name in _WRITE_TOOLS:
            edited = set(state.get("edited_files", []))
            file_path = context.file_path or context.tool_input.get("file_path", "")
            if file_path and PurePath(file_path).suffix in extensions:
                edited.add(file_path)
                state["last_test_run"] = False
                state["last_edit_ts"] = time.time()
            state["edited_files"] = list(edited)

        files_edited = len(state.get("edited_files", []))
        last_test_run = state.get("last_test_run", True)

        if files_edited > threshold and not last_test_run:
            # Fire once when threshold is crossed, not on every subsequent edit
            if state.get("_drift_warned"):
                return []
            state["_drift_warned"] = True
            return [
                Violation(
                    rule_id=self.id,
                    message=f"Edited {files_edited} files without running tests"
                    + self._accounting(state),
                    severity=self.severity,
                    suggestion="Consider running your test suite to catch regressions early.",
                )
            ]

        return []

    @staticmethod
    def _accounting(state: dict) -> str:
        last = state.get("_drift_last_test")
        reason = f" ({last['reason']})" if last and last.get("reason") else ""
        detail = (
            f"Last recognized test #{last['fingerprint']}: {last['result']}{reason} at {last['timestamp']:.0f}. "
            if last
            else "No test run recognized in this session/worktree. "
        )
        paths = sorted(state.get("edited_files", []))
        files = ", ".join(paths[:3])
        more = (
            f" (+{len(paths) - 3} more, see agentlint status --diagnostics --session-id <session>)"
            if len(paths) > 3
            else ""
        )
        return f" Agent={state.get('_drift_agent') or 'unknown'}, worktree={state['_drift_worktree']}. {detail}Counted files: {files}{more}."
