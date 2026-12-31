"""Transport-independent local policy loading and proposal checks."""

from __future__ import annotations

import os
import re

import yaml

from agentlint.adapters.normalize import (
    activity_payload,
    hook_context,
    resolve_directory,
    tool_directory,
    validate_operation,
)
from agentlint.config import load_config
from agentlint.core.analysis import Certainty
from agentlint.engine import EvaluationResult
from agentlint.models import AgentEvent, HookEvent, RuleContext, Severity, Violation
from agentlint.offline import OfflineUnavailable
from agentlint.packs import load_checked_rules
from agentlint.template import is_path_within_project
from agentlint.tool_calls import analysis_gap, evaluate_tool_call


class ProposalError(ValueError):
    """A safe explanation for a proposal or policy that cannot be evaluated."""


def resolve_file_target(context: RuleContext) -> None:
    """Match the selected rules and the file snapshot against the same target."""
    path = context.file_path
    if path is None:
        return
    if not isinstance(path, str) or not path or "\0" in path:
        raise ProposalError("Supply a file path.")
    if not is_path_within_project(path, context.project_dir):
        raise ProposalError("File proposal outside the selected project.")
    if os.path.islink(path):
        # Some file tools replace the link, while others edit its destination.
        raise ProposalError("File proposal names a symlink. Specify the intended target.")
    context.tool_input = {**context.tool_input, "file_path": os.path.realpath(path)}


def load_proposal_config(project_dir):
    try:
        return load_config(project_dir, strict=True)
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        raise ProposalError("AgentLint configuration error loading the selected policy.") from None


def load_proposal_rules(config, project_dir, *, deadline=None):
    try:
        rules, missing = load_checked_rules(config, project_dir, extension_deadline=deadline)
    except OfflineUnavailable:
        raise
    except (ValueError, OSError) as exc:
        raise ProposalError("Cannot load all configured policy rules.") from exc
    if missing:
        names = [
            name for name in missing if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name)
        ]
        detail = ": " + ", ".join(names[:5]) if names else ""
        raise ProposalError(f"One or more required packs are unavailable{detail}.")
    return rules


def preview_patch(patch: str, project_dir: str, cwd: str | None):
    """CLI and MCP previews must agree on policy, targets and incomplete checks."""
    try:
        project_dir = resolve_directory(project_dir, require_existing=True)
        directory = resolve_directory(
            project_dir, cwd if cwd is not None else ".", require_existing=True
        )
    except ValueError as exc:
        raise ProposalError(str(exc)) from None
    config = load_proposal_config(project_dir)
    try:
        rules = load_proposal_rules(config, project_dir)
    except OfflineUnavailable as exc:
        return config, EvaluationResult(
            violations=[
                Violation(
                    "hook-evaluation",
                    f"Patch verification incomplete. {exc}",
                    Severity.ERROR,
                    certainty=Certainty.UNKNOWN,
                )
            ]
        )
    context = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="apply_patch",
        tool_input={"command": patch},
        project_dir=project_dir,
        config=config.hook_rules,
        session_state={},
        agent_platform="codex",
        working_directory=directory,
    )
    result, _ = evaluate_tool_call(context, config, rules, patch=True)
    return config, result


def _embedded_context(adapter, event, tool_name, inputs, root, file_content):
    platform = adapter.platform_name
    raw = {"tool_name": tool_name, "tool_input": inputs}
    payload = activity_payload(adapter, raw, native_event=event)
    tool, args = payload["tool_name"], payload["tool_input"]
    pre = event == AgentEvent.PRE_TOOL_USE
    if pre and (platform == "openai" or tool in {"Bash", "Write", "Edit"}):
        if file_content is not None and tool in {"Write", "Edit"}:
            if "content" in args and args["content"] != file_content:
                raise ProposalError("Conflicting proposed file contents.")
            args["content"] = file_content
        validate_operation(tool, args, platform, embedded=True)
    directory = tool_directory(payload, root, platform, require_existing=pre)
    context = hook_context(platform, event, payload, root, {}, directory)
    if file_content is not None and tool != "Bash":
        if not isinstance(file_content, str):
            raise ProposalError("Supply file contents as text.")
        context.file_content = file_content
    if pre:
        resolve_file_target(context)
    return context


def evaluate_embedded(adapter, event, tool_name, inputs, project_dir, file_content=None):
    """Keep policy and coverage gaps visible to clients exposing only a finding list."""
    try:
        root = resolve_directory(project_dir, require_existing=True)
        context = _embedded_context(adapter, event, tool_name, inputs, root, file_content)
    except ValueError as exc:
        return EvaluationResult(violations=[analysis_gap(str(exc))])
    try:
        config = load_proposal_config(root)
        rules = load_proposal_rules(config, root)
    except (ProposalError, OfflineUnavailable) as exc:
        return EvaluationResult(violations=[analysis_gap(str(exc))])

    context.config = config.hook_rules
    result, _ = evaluate_tool_call(context, config, rules, patch=False)
    # Keep the shell boundary rule's own denial visible, even when this
    # directory cannot be covered by the selected project.
    if (
        event == AgentEvent.PRE_TOOL_USE
        and context.working_directory
        and not is_path_within_project(context.working_directory, root)
    ):
        result.violations.append(
            analysis_gap("Supply a working directory within the selected project.")
        )
    for issue in result.analysis_diagnostics:
        if issue.rule_id == "file-coverage":
            result.violations.append(analysis_gap(issue.reason, issue.file_path))
    if (
        adapter.platform_name == "mcp"
        and event == AgentEvent.PRE_TOOL_USE
        and context.tool_name not in {"Bash", "Write", "Edit"}
        and not any(
            rule.id in result.rule_ids_evaluated and context.tool_name in (rule.tool_names or ())
            for rule in rules
        )
    ):
        result.violations.append(
            analysis_gap(
                "No rule explicitly covers this operation. Use Write, Edit, Bash or check_patch for those actions.",
                context.file_path,
            )
        )
    if not result.rules_evaluated and not result.violations:
        result.violations.append(analysis_gap("No applicable policy checks ran."))
    return result
