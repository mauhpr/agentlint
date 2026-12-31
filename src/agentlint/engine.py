"""AgentLint evaluation engine."""

from __future__ import annotations

import logging
import os
from dataclasses import replace
from fnmatch import fnmatch

from agentlint.ci_changes import classify_findings
from agentlint.circuit_breaker import apply_circuit_breaker
from agentlint.config import AgentLintConfig, get_rule_setting
from agentlint.core.analysis import AnalysisDiagnostic, Certainty
from agentlint.core.models import EvaluationResult
from agentlint.exceptions import applies as exception_applies
from agentlint.exceptions import audit_use
from agentlint.feeds import SnapshotError
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.offline import OfflineUnavailable
from agentlint.recorder import safe_command_summary
from agentlint.utils.shell import Operation, active_operations, mutation_command

logger = logging.getLogger("agentlint")

# Only built-in operation guards use the display-argument projection. Credential,
# file-write, custom and organization policies continue inspecting original input.
_MUTATION_RULES = {
    "no-force-push",
    "no-push-to-main",
    "no-skip-hooks",
    "no-destructive-commands",
    "package-publish-guard",
    "production-guard",
    "cloud-resource-deletion",
    "cloud-infra-mutation",
    "destructive-confirmation-gate",
    "network-firewall-guard",
    "docker-volume-guard",
    "bash-rate-limiter",
    "dry-run-required",
    "cloud-paid-resource-creation",
    "cross-account-guard",
    "system-scheduler-guard",
    "remote-boot-partition-guard",
    "remote-chroot-guard",
    "ssh-destructive-command-guard",
    "package-manager-in-chroot",
}

# Rules whose patterns describe a single command. They are evaluated once per
# state-changing operation so text from one operation (e.g. `gh pr create
# --base main`) cannot complete a match started in another (`git push ...`).
# Rules that legitimately correlate operations (dry-run-required, production
# context, rate limits) keep seeing the joined state-changing operations.
_PER_OPERATION_RULES = {"no-destructive-commands", "no-push-to-main", "no-force-push"}


def _operation_allowed(operation: Operation, allowances: list) -> bool:
    """Match a structured `allow_operations` entry against one parsed operation."""
    words = list(operation.words)
    if words and words[0] in {"command", "env"}:
        from agentlint.utils.shell import unwrap_simple_command

        words = unwrap_simple_command(words) or words
    if not words:
        return False
    binary, args = words[0].rsplit("/", 1)[-1], words[1:]
    for entry in allowances:
        if not isinstance(entry, dict) or entry.get("binary") != binary:
            continue
        prefix = entry.get("args_prefix")
        pattern = entry.get("args_regex")
        if prefix is not None and isinstance(prefix, list) and args[: len(prefix)] == prefix:
            return True
        if isinstance(pattern, str):
            import re

            if re.fullmatch(pattern, " ".join(args)):
                return True
    return False


class Engine:
    """Orchestrates rule loading and evaluation."""

    def __init__(self, config: AgentLintConfig, rules: list[Rule]):
        self.config = config
        self.rules = rules

    @property
    def protected_rule_ids(self) -> set[str]:
        """Rules that source directives and session preferences cannot silence."""
        locked = {rule.id for rule in self.rules if getattr(rule, "locked", False)}
        protected = locked.union(self.config.required_rules, {"approval-self-grant"})
        if "cli-integration" in self.config.required_rules:
            checks = self.config.get_rule_config("cli-integration").get("commands")
            if isinstance(checks, list):
                protected.update(
                    f"cli-integration/{check['name']}"
                    for check in checks
                    if isinstance(check, dict) and isinstance(check.get("name"), str)
                )
        return protected

    def evaluate(self, context: RuleContext) -> EvaluationResult:
        """Evaluate all applicable rules against the context."""
        if context.rule_tool_name is not None:
            from agentlint.tool_calls import evaluate_tool_call

            result, _ = evaluate_tool_call(
                context, self.config, self.rules, patch=context.agent_platform == "codex"
            )
            return result
        result = EvaluationResult()
        # An earlier phase may have inspected the same invalid syntax. Share
        # parse caches while collecting fresh evidence for each evaluation.
        analysis = context.analysis
        if analysis.diagnostics or analysis.verified:
            context = replace(context, analysis=replace(analysis, diagnostics=[], verified=[]))
        required = set(self.config.required_rules)
        active_packs = self.config.resolve_packs_for_file(
            context.file_path or "", context.project_dir
        )
        mutation_context = context
        operations: list[Operation] | None = None
        if context.tool_name == "Bash" and isinstance(context.command, str):
            operations = active_operations(context.command)
            projected = (
                " ; ".join(op.text for op in operations)
                if operations is not None
                else mutation_command(context.command)
            )
            mutation_context = replace(
                context,
                tool_input={**context.tool_input, "command": projected},
            )
        if context.event == HookEvent.PRE_TOOL_USE:
            from agentlint.approvals import self_approval_attempt

            attempt = self_approval_attempt(context.tool_name, context.tool_input or {})
            if attempt:
                result.violations.append(
                    Violation(
                        rule_id="approval-self-grant",
                        severity=Severity.ERROR,
                        message=f"Agents cannot create approvals: this tool call {attempt}",
                        operation=context.tool_name,
                        policy_source="AgentLint approvals (built-in, always on)",
                        suggestion=(
                            "Ask the user to run `agentlint approve grant <class>` in their own "
                            "terminal if they want to approve this action."
                        ),
                    )
                )
        protected = self.protected_rule_ids

        for rule in self.rules:
            locked = getattr(rule, "locked", False)
            if not self.config.selects_rule(rule, active_packs):
                continue
            if rule.tool_names and context.tool_name not in rule.tool_names:
                continue
            if not rule.matches_event(context.event) and not (
                context.deferred_edit
                and rule.matches_event(HookEvent.PRE_TOOL_USE)
                and type(rule).__module__.startswith("agentlint.packs.")
                and (
                    rule.compare_snapshots
                    or rule.id
                    in {"no-dangerous-migration", "no-error-handling-removal", "no-test-weakening"}
                )
            ):
                continue

            # Project path exemptions cannot switch off locked organization rules.
            if context.file_path and context.config and rule.id not in required and not locked:
                ignore_paths = context.config.get("ignore_paths", [])
                if isinstance(ignore_paths, list) and ignore_paths:
                    basename = os.path.basename(context.file_path)
                    if any(
                        fnmatch(context.file_path, p)
                        or fnmatch(context.relative_file_path or "", p)
                        or fnmatch(basename, p)
                        for p in ignore_paths
                    ):
                        continue

            # Per-rule allow_paths — skip this specific rule for matching files
            if context.file_path and context.config and not locked:
                rule_config = self.config.get_rule_config(rule.id)
                rule_allow = (
                    rule_config.get("allow_paths", [])
                    if rule.id in required
                    else get_rule_setting(context.config, rule.id, "allow_paths", [])
                )
                if isinstance(rule_allow, list) and rule_allow:
                    basename = os.path.basename(context.file_path)
                    if any(
                        fnmatch(context.file_path, p)
                        or fnmatch(context.relative_file_path or "", p)
                        or fnmatch(basename, p)
                        for p in rule_allow
                    ):
                        continue

                # Per-rule ignore_paths — accepted-pattern alias for allow_paths.
                # Useful when teams want to document why a rule does not apply
                # to a local convention without disabling the rule globally.
                rule_ignore = (
                    rule_config.get("ignore_paths", [])
                    if rule.id in required
                    else get_rule_setting(context.config, rule.id, "ignore_paths", [])
                )
                if isinstance(rule_ignore, list) and rule_ignore:
                    basename = os.path.basename(context.file_path)
                    if any(
                        fnmatch(context.file_path, p)
                        or fnmatch(context.relative_file_path or "", p)
                        or fnmatch(basename, p)
                        for p in rule_ignore
                    ):
                        continue

            result.rules_evaluated += 1
            result.rule_ids_evaluated.append(rule.id)

            try:
                projected_rule = (
                    rule.id in _MUTATION_RULES
                    and type(rule).__module__.startswith("agentlint.packs.")
                    and not getattr(rule, "locked", False)
                )
                # Account history includes cloud reads; its own executable-aware
                # selector separates real cloud flags from unrelated CLI data.
                checked = (
                    mutation_context
                    if projected_rule and rule.id != "cross-account-guard"
                    else context
                )
                # Limit optional end-of-session advice to observed work. Keep
                # the complete checkout for strict, required and custom rules.
                if (
                    context.event == HookEvent.STOP
                    and "_session_changed_files" in context.session_state
                    and rule.id in {"no-debug-artifacts", "no-todo-left", "test-with-changes"}
                    and type(rule).__module__.startswith("agentlint.packs.universal.")
                    and rule.id not in protected
                    and self.config.effective_severity(rule.severity) != Severity.ERROR
                ):
                    checked = replace(
                        checked,
                        session_state={
                            **context.session_state,
                            "changed_files": context.session_state["_session_changed_files"],
                        },
                    )
                if rule.id in required:
                    checked = replace(
                        checked,
                        workspace_required=True,
                        config={
                            key: value
                            for key, value in checked.config.items()
                            if key
                            not in {
                                "allow_paths",
                                "allow_patterns",
                                "allow_operations",
                                "ignore_paths",
                            }
                        },
                    )
                allowances = (
                    []
                    if rule.id in required
                    else get_rule_setting(context.config, rule.id, "allow_operations", [])
                )
                if (
                    projected_rule
                    and operations is not None
                    and (rule.id in _PER_OPERATION_RULES or allowances)
                ):
                    violations = self._evaluate_per_operation(
                        rule,
                        checked,
                        operations,
                        allowances if isinstance(allowances, list) else [],
                    )
                else:
                    violations = rule.evaluate(checked)
            except Exception as exc:
                logger.error("Rule %s failed (%s)", rule.id, type(exc).__name__)
                result.failed_rule_ids.append(rule.id)
                if context.file_path:
                    context.analysis.diagnostics.append(
                        AnalysisDiagnostic(
                            rule.id, context.file_path, "after", "skipped", type(exc).__name__
                        )
                    )
                if rule.id in protected or isinstance(exc, (OfflineUnavailable, SnapshotError)):
                    severity = (
                        self.config.effective_severity(rule.severity)
                        if isinstance(exc, SnapshotError) and rule.id not in protected
                        else Severity.ERROR
                    )
                    protected.add(rule.id)
                    result.violations.append(
                        Violation(
                            rule_id=rule.id,
                            severity=severity,
                            file_path=context.file_path,
                            message=str(exc)
                            if isinstance(exc, (OfflineUnavailable, SnapshotError))
                            else "Locked policy rule could not complete its check"
                            if locked
                            else "Required workspace rule could not complete its check",
                            certainty=Certainty.UNKNOWN,
                        )
                    )
                continue

            if (
                context.ci_scan is not None
                and rule.id not in required
                and not getattr(rule, "locked", False)
                and type(rule).__module__.startswith("agentlint.packs.")
            ):
                classify_findings(rule, checked, violations)

            # Existing informational advice belongs in the full audit. Keep
            # strict modes and protected policies fully visible on live hooks.
            if (
                context.ci_scan is None
                and rule.id not in protected
                and type(rule).__module__.startswith("agentlint.packs.")
                and self.config.effective_severity(rule.severity) == Severity.INFO
            ):
                violations = [
                    v for v in violations if v.status != "existing" or v.severity != Severity.INFO
                ]

            for v in violations:
                if not getattr(rule, "locked", False) and rule.id not in required:
                    v.severity = self.config.effective_severity(v.severity)
                if v.severity == Severity.ERROR:
                    if not v.operation:
                        v.operation = (
                            safe_command_summary(context.command or "")
                            if context.tool_name == "Bash"
                            else context.tool_name
                        )
                    if not v.policy_source:
                        v.policy_source = self.config.describe_policy_source(
                            rule.id,
                            rule.pack,
                            builtin=type(rule).__module__.startswith("agentlint.packs."),
                        )
                    if not v.suggestion:
                        v.suggestion = (
                            "Run 'agentlint policy explain' or inspect the rule configuration."
                        )

            if (
                not getattr(rule, "locked", False)
                and rule.id not in required
                and type(rule).__module__.startswith("agentlint.packs.")
            ):
                self._apply_approvals(rule.id, context, violations)

            for v in violations:
                exempted = False
                if (
                    context.tool_name == "Bash"
                    and not getattr(rule, "locked", False)
                    and not type(rule).__module__.startswith("agentlint.agentchute.")
                    and rule.id not in required
                ):
                    for grant in self.config.exceptions:
                        if exception_applies(
                            grant,
                            rule_id=v.rule_id,
                            repository=context.project_dir,
                            command=context.command or "",
                        ) and audit_use(
                            grant, repository=context.project_dir, command=context.command or ""
                        ):
                            exempted = True
                            break
                if not exempted:
                    result.violations.append(v)

        result.verified_facts = list(context.analysis.verified)
        result.analysis_diagnostics = list(context.analysis.diagnostics)
        if context.analysis is not analysis:
            if result.verified_facts:
                seen = set(analysis.verified)
                analysis.verified.extend(fact for fact in result.verified_facts if fact not in seen)
            for issue in result.analysis_diagnostics:
                if issue not in analysis.diagnostics:
                    analysis.diagnostics.append(issue)
        # CI must retain the full set of policy findings, independent of order or
        # how often a rule fired. Session controls only manage live interruptions.
        if context.ci_scan is not None:
            return result

        cb = {
            **self.config.circuit_breaker,
            **context.config.get("_circuit_breaker_global", {}),
        }
        cb["never_degrade"] = sorted(set(cb.get("never_degrade", [])) | protected)
        result.violations = apply_circuit_breaker(
            result.violations,
            context.session_state,
            {**context.config, "_circuit_breaker_global": cb},
        )

        # Keep protected findings visible even when the session predates the policy.
        suppressed = set(context.session_state.get("suppressed_rules", []))
        if suppressed:
            result.violations = [
                v
                for v in result.violations
                if v.rule_id not in suppressed
                or v.severity == Severity.ERROR
                or v.rule_id in protected
            ]

        # Auto-suppress: track consecutive fires per rule (after manual suppress
        # filter so already-suppressed rules don't accumulate counts)
        auto_suppress_threshold = (
            context.config.get("auto_suppress_after", 0) if context.config else 0
        )
        if auto_suppress_threshold and auto_suppress_threshold > 0:
            fire_counts = context.session_state.setdefault("rule_fire_counts", {})
            # Count once per rule per invocation, not per violation
            fired_non_error_ids: set[str] = {
                v.rule_id
                for v in result.violations
                if v.severity != Severity.ERROR and v.rule_id not in protected
            }
            for rule_id in fired_non_error_ids:
                count = fire_counts.get(rule_id, 0) + 1
                fire_counts[rule_id] = count
                threshold = get_rule_setting(
                    context.config,
                    rule_id,
                    "auto_suppress_after",
                    auto_suppress_threshold,
                )
                if count > threshold:
                    suppressed_rules = context.session_state.setdefault("suppressed_rules", [])
                    if rule_id not in suppressed_rules:
                        suppressed_rules.append(rule_id)
                        logger.info("Auto-suppressed '%s' after %d fires", rule_id, count)
            # Reset count for rules that didn't fire
            for rid in list(fire_counts):
                if rid not in fired_non_error_ids:
                    fire_counts[rid] = 0

            # Filter newly auto-suppressed violations from this evaluation
            newly_suppressed = set(context.session_state.get("suppressed_rules", [])) - suppressed
            if newly_suppressed:
                result.violations = [
                    v
                    for v in result.violations
                    if v.rule_id not in newly_suppressed or v.severity == Severity.ERROR
                ]

        return result

    @staticmethod
    def _evaluate_per_operation(rule, context, operations, allowances):
        """Evaluate a rule against each state-changing operation separately."""
        violations: list[Violation] = []
        seen: set[tuple[str, str]] = set()
        for operation in operations:
            if allowances and _operation_allowed(operation, allowances):
                continue
            for v in rule.evaluate(
                replace(context, tool_input={**context.tool_input, "command": operation.text})
            ):
                key = (v.rule_id, v.message)
                if key in seen:
                    continue
                seen.add(key)
                if not v.operation:
                    v.operation = safe_command_summary(operation.text)
                violations.append(v)
        return violations

    @staticmethod
    def _apply_approvals(rule_id: str, context: RuleContext, violations: list[Violation]) -> None:
        """Relax ERRORs covered by a typed, unexpired, audited human approval."""
        from agentlint.approvals import RULE_ACTION_CLASS, audit_use, matching_grant

        if rule_id not in RULE_ACTION_CLASS:
            return
        command = context.command if context.tool_name == "Bash" else None
        for v in violations:
            if v.severity != Severity.ERROR:
                continue
            path = context.file_path
            if path and not os.path.isabs(path):
                path = os.path.join(context.project_dir, path)
            grant = matching_grant(
                rule_id,
                repository=context.project_dir,
                command=command,
                file_path=path,
                finding_id=v.finding_id,
            )
            if grant and audit_use(
                grant, rule_id=rule_id, repository=context.project_dir, command=command
            ):
                v.severity = Severity.WARNING
                v.message += (
                    f" (allowed by approval {grant['id']}: {grant['action_class']}, "
                    f"until {grant['expires_at']})"
                )
