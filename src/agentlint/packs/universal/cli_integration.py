"""Rule: run external CLI commands on PostToolUse and report violations.

Generic subprocess integration — configure any CLI tool (linter, scanner,
test runner, custom script) as a PostToolUse check. Non-zero exit codes
become violations. Placeholder data stays separate from shell source.
"""

from __future__ import annotations

import logging
import subprocess
import tempfile
from contextlib import ExitStack
from fnmatch import fnmatch
from pathlib import Path

from agentlint import offline
from agentlint.core.analysis import Certainty
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.template import build_template_context, checker_command

logger = logging.getLogger("agentlint")

_MAX_OUTPUT_CHARS = 500
_DEFAULT_TIMEOUT = 10
_DEFAULT_ON = ["Write", "Edit"]
_DEFAULT_GLOB = "**/*"
_DEFAULT_SEVERITY = "warning"

_SEVERITY_MAP = {
    "error": Severity.ERROR,
    "warning": Severity.WARNING,
    "info": Severity.INFO,
}


def _snapshot_path(context: RuleContext, template_ctx: dict[str, str], stack: ExitStack) -> str:
    """Provide a private copy of the actual Git blob, never reconstructed text."""
    path = template_ctx.get("file.path")
    if not path:
        raise ValueError("Snapshot input requires a file within the project")
    if not context.ci_scan or context.ci_scan.snapshot == "checkout":
        return path
    if context.ci_snapshot_bytes is None:
        raise ValueError("Git snapshot bytes unavailable")
    directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="agentlint-"))
    target = Path(directory, Path(path).name)
    target.write_bytes(context.ci_snapshot_bytes)
    target.chmod(0o400)
    return str(target)


def _check_input(context: RuleContext, name: str, file_path: str | None, keys: set[str]) -> dict:
    scan = context.ci_scan
    use_snapshot = "file.snapshot" in keys
    report = {
        "name": name,
        "file_path": context.relative_file_path if file_path else None,
        "input": scan.snapshot if scan and use_snapshot else "checkout",
        "status": "skipped",
        "network": "offline-required",
    }
    if scan:
        scan.external_checks.append(report)
        checkout_path = sorted(keys & {"file.path", "file.relative"})
        if not use_snapshot or checkout_path:
            matches = scan.checkout_matches(
                file_path if checkout_path else None, context.ci_snapshot_bytes
            )
            if use_snapshot and scan.snapshot != "checkout":
                report["input"] = f"{scan.snapshot}+checkout"
            if matches is not True:
                report["input_status"] = "mismatch" if matches is False else "unknown"
                detail = "differs from" if matches is False else "could not be compared with"
                report["checkout_placeholders"] = checkout_path
                report["unstaged_count"] = scan.unstaged_count
                if checkout_path:
                    inputs = ", ".join("{" + key + "}" for key in checkout_path)
                    remedy = f"{name} requires a matching checkout for {inputs}. "
                    remedy += (
                        "Keep {file.snapshot} and remove checkout paths if they are unnecessary."
                        if use_snapshot
                        else "Use {file.snapshot} for a snapshot-only check."
                    )
                else:
                    remedy = f"Run the project check {name} in a matching checkout."
                report["diagnostic"] = (
                    f"Checkout {detail} the {scan.snapshot} snapshot. {remedy} {scan.inspection_hint}"
                )
    return report


def _filter_diff_violations(
    output: str,
    content_before: str | None,
    content_after: str | None,
) -> str:
    """Filter CLI output to only violations on changed lines."""
    if content_before is None or content_after is None:
        return output  # new file or no before content — show everything

    import difflib

    before_lines = content_before.splitlines(keepends=True)
    after_lines = content_after.splitlines(keepends=True)
    changed_lines: set[int] = set()

    for group in difflib.SequenceMatcher(None, before_lines, after_lines).get_opcodes():
        tag, _, _, j1, j2 = group
        if tag in ("replace", "insert"):
            changed_lines.update(range(j1 + 1, j2 + 1))  # 1-indexed

    import re

    filtered = []
    located = kept = False
    for line in output.splitlines():
        if re.match(r"\s*(?:error:|fatal:|Traceback\b)", line, re.IGNORECASE):
            filtered.append(line)
            continue
        match = re.search(r":(\d+)(?:[:\s]|$)|line\s+(\d+)", line)
        if match:
            located = True
            lineno = int(match.group(1) or match.group(2))
            if lineno in changed_lines:
                kept = True
                filtered.append(line)
        else:
            # Non-line-specific output (headers, summaries) — keep
            filtered.append(line)

    if located and not kept:
        # Drop known summaries of removed findings, retaining unlocated errors
        # and output formats we cannot safely classify as summaries.
        summary = re.compile(
            r"^\s*(?:Found\s+\d+\s+(?:errors?|warnings?)\b|"
            r"\[\*\]\s+\d+\s+fixable\b|Summary:\s*\d+\s+(?:errors?|warnings?)\b)",
            re.IGNORECASE,
        )
        filtered = [line for line in filtered if not summary.match(line)]
    return "\n".join(filtered)


def validate_commands(settings: dict) -> None:
    """Validate CI checker configuration before the first command can run."""
    if settings is False or settings is True:
        return
    if not isinstance(settings, dict) or not isinstance(settings.get("commands", []), list):
        raise ValueError("cli-integration requires a list of commands")
    for item in [settings, *settings.get("commands", [])]:
        if not isinstance(item, dict):
            raise ValueError("Each external check must be a mapping")
        if item is not settings and any(
            not isinstance(item.get(key), str) or not item[key].strip()
            for key in ("name", "command")
        ):
            raise ValueError("Each external check requires a name and command")
        if not isinstance(item.get("required", False), bool):
            raise ValueError("External check required must be a boolean")
        if item.get("severity", _DEFAULT_SEVERITY) not in tuple(_SEVERITY_MAP):
            raise ValueError("External check severity must be error, warning or info")
        if item.get("scope", "file") not in ("file", "project"):
            raise ValueError("External check scope must be file or project")
        if item.get("mode", "check") not in ("check", "auto-fix"):
            raise ValueError("External check mode must be check or auto-fix")
        if not isinstance(item.get("glob", ""), str) or not isinstance(
            item.get("diff_only", False), bool
        ):
            raise ValueError("External check glob must be a string and diff_only a boolean")
        limit = item.get("max_output", _MAX_OUTPUT_CHARS)
        if type(limit) is not int or limit < 0:
            raise ValueError("External check max_output must be a nonnegative integer")
        # PyYAML also accepts unquoted 'on' as the boolean key True.
        tools = item.get("on", item.get(True, _DEFAULT_ON))
        if (
            not isinstance(tools, list)
            or not tools
            or not all(isinstance(t, str) and t for t in tools)
        ):
            raise ValueError("External check on must be a nonempty list of tool names")
        timeout = item.get("timeout", _DEFAULT_TIMEOUT)
        if type(timeout) not in (int, float) or not 0 < timeout < float("inf"):
            raise ValueError("External check timeout must be a positive number")


class CliIntegration(Rule):
    id = "cli-integration"
    description = "Run external CLI tools on file changes and report violations"
    severity = Severity.WARNING
    events = [HookEvent.POST_TOOL_USE]
    pack = "universal"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        rule_config = context.config.get(self.id, {})
        if not isinstance(rule_config, dict):
            return []
        commands = rule_config.get("commands", [])
        if not commands:
            return []

        # Global defaults from rule config (top-level keys)
        global_timeout = rule_config.get("timeout", _DEFAULT_TIMEOUT)
        global_severity = rule_config.get("severity", _DEFAULT_SEVERITY)
        global_diff_only = rule_config.get("diff_only", False)
        global_max_output = rule_config.get("max_output", _MAX_OUTPUT_CHARS)
        global_on = rule_config.get("on", rule_config.get(True, _DEFAULT_ON))

        template_ctx = build_template_context(context)
        violations: list[Violation] = []

        for cmd_config in commands:
            name = cmd_config.get("name")
            if not name:
                continue

            command_template = cmd_config.get("command", "")
            keys = _extract_placeholders(command_template)
            per_file = any(key.startswith("file.") for key in keys)
            project = cmd_config.get("scope") == "project" and not per_file
            on_tools = cmd_config.get("on", cmd_config.get(True, global_on))
            mode = cmd_config.get("mode", "check")
            transition = context.ci_scan is not None and context.tool_name in {"Rename", "Delete"}
            if transition and not project:
                continue
            # Existing project checks use Write for path changes. Never
            # implicitly run a fixer on an old or removed path.
            if context.tool_name not in on_tools and not (
                transition and mode == "check" and "Write" in on_tools
            ):
                continue

            # Filter by file glob
            glob_pattern = cmd_config.get("glob", _DEFAULT_GLOB)
            file_path = context.file_path
            if file_path:
                rel = (
                    context.relative_file_path
                    if transition
                    else template_ctx.get("file.relative", "")
                )
                if not fnmatch(rel, glob_pattern) and not fnmatch(file_path, glob_pattern):
                    continue
            elif per_file:
                continue

            if context.ci_project_commands is not None and project:
                key = (name, command_template)
                if key in context.ci_project_commands:
                    continue
                context.ci_project_commands.add(key)
                file_path = None

            # Per-command overrides global defaults
            timeout = cmd_config.get("timeout", global_timeout)
            severity_str = cmd_config.get("severity", global_severity)
            severity = _SEVERITY_MAP.get(severity_str, Severity.WARNING)
            diff_only = cmd_config.get("diff_only", global_diff_only)
            max_output = cmd_config.get("max_output", global_max_output)

            report = _check_input(context, name, file_path, keys)
            if transition:
                report.update(trigger=context.tool_name, trigger_path=context.relative_file_path)
            required = context.workspace_required or cmd_config.get(
                "required", rule_config.get("required", severity.is_blocking)
            )
            report["required"] = required
            snapshot_path = None
            try:
                with ExitStack() as stack:
                    inputs = template_ctx
                    if "file.snapshot" in keys:
                        if mode != "check":
                            raise ValueError("{file.snapshot} requires check mode")
                        snapshot_path = _snapshot_path(context, template_ctx, stack)
                        inputs = {**template_ctx, "file.snapshot": snapshot_path}
                    resolved = checker_command(command_template, inputs)
                    if resolved is None:
                        report["reason"] = "Unresolved command placeholder"
                    else:
                        argv, env = resolved
                        result = offline.run_offline(
                            argv,
                            env=env,
                            cwd=context.project_dir,
                            stdin=subprocess.DEVNULL,
                            capture_output=True,
                            text=True,
                            errors="replace",
                            timeout=timeout,
                        )
                        if result.returncode < 0:
                            report.update(
                                status="error",
                                reason=f"Checker terminated by signal {-result.returncode}",
                            )
                        else:
                            report["status"] = "passed" if result.returncode == 0 else "failed"
                        report["network"] = "denied"
            except subprocess.TimeoutExpired:
                logger.warning("CLI command '%s' timed out after %ds", name, timeout)
                report.update(status="timeout", reason=f"Timed out after {timeout}s")
            except offline.OfflineUnavailable as exc:
                report.update(status="error", reason=str(exc), network="unavailable")
            except (OSError, ValueError) as exc:
                logger.warning("CLI command '%s' could not run: %s", name, exc)
                report.update(status="error", reason=str(exc))
            if report["status"] in {"timeout", "error", "skipped"}:
                if (
                    required
                    or context.ci_scan is not None
                    or "file.snapshot" in keys
                    or report["network"] == "unavailable"
                ):
                    violations.append(
                        Violation(
                            rule_id=f"{self.id}/{name}",
                            message=report["reason"],
                            certainty=Certainty.UNKNOWN,
                            severity=Severity.ERROR
                            if required
                            else Severity.WARNING
                            if severity.is_blocking
                            else severity,
                            file_path=file_path,
                        )
                    )
                continue

            # Retain checker failures even when a different checkout cannot
            # establish a result for the requested snapshot.
            if context.ci_scan and context.ci_scan.require_complete and "input_status" in report:
                report["checkout_status"] = report["status"]
                report["status"] = "incomplete"

            if result.returncode == 0:
                continue

            output = "\n".join(
                part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
            )
            if snapshot_path and file_path:
                output = output.replace(snapshot_path, file_path)
            # Only compare line numbers when the checker saw the same file.
            if (
                mode != "auto-fix"
                and diff_only
                and file_path
                and output
                and "diagnostic" not in report
            ):
                output = _filter_diff_violations(
                    output, context.file_content_before, context.file_content
                )
                if not output:
                    report["status"] = "filtered"
                    continue

            if len(output) > max_output:
                output = output[:max_output] + "..."
            failure = "Auto-fix failed" if mode == "auto-fix" else "Command exited"
            violations.append(
                Violation(
                    rule_id=f"{self.id}/{name}",
                    message=output or f"{failure} with code {result.returncode}",
                    severity=severity,
                    file_path=file_path,
                    suggestion=f"Run `{command_template}` to see full output",
                )
            )

        return violations


def _extract_placeholders(template: str) -> set[str]:
    """Extract placeholder keys from a template string."""
    import re

    return set(re.findall(r"\{([^}]+)\}", template))
