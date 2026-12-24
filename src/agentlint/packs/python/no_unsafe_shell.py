"""Rule: detect unsafe shell execution in Python code."""

from __future__ import annotations

import ast
import re

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_WRITE_TOOLS = {"Write", "Edit"}

# Detects os.system() and os.popen() calls
_OS_SHELL_RE = re.compile(r"\bos\.(system|popen)\s*\(")

# Fallback when a syntax tree cannot establish the call arguments.
_SUBPROCESS_SHELL_RE = re.compile(
    r"\bsubprocess\.(call|run|Popen|check_call|check_output)\s*\([^)]*shell\s*=\s*True",
    re.DOTALL,
)


_UNSAFE = {
    "os": {"system", "popen"},
    "subprocess": {"call", "run", "Popen", "check_call", "check_output"},
}


def _text_calls(source: str) -> set[tuple[int, str]]:
    """Keep conservative text checks for incomplete edits and dynamically executed code."""
    calls = {
        (line_no, "os")
        for line_no, line in enumerate(source.splitlines(), start=1)
        if not line.lstrip().startswith("#") and _OS_SHELL_RE.search(line)
    }
    calls.update(
        (source.count("\n", 0, match.start()) + 1, match.group(1))
        for match in _SUBPROCESS_SHELL_RE.finditer(source)
    )
    return calls


def _enables_shell(value: ast.expr) -> bool:
    if isinstance(value, ast.IfExp):
        return _enables_shell(value.body) or _enables_shell(value.orelse)
    if isinstance(value, ast.BoolOp):
        return any(_enables_shell(option) for option in value.values)
    return isinstance(value, ast.Constant) and value.value is True


def _shell_calls(tree: ast.Module, source: str) -> set[tuple[int, str]]:
    """Resolve simple imports statically, without executing the inspected module."""
    modules = {name: name for name in _UNSAFE}
    functions = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname and alias.name in _UNSAFE:
                    modules[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module in _UNSAFE:
            for alias in node.names:
                if alias.name in _UNSAFE[node.module]:
                    functions[alias.asname or alias.name] = (node.module, alias.name)

    calls = set()
    embedded = False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target = node.func
        if isinstance(target, ast.Name):
            module, method = functions.get(target.id, ("", target.id))
        elif isinstance(target, ast.Attribute):
            owner = target.value
            name = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
            module, method = modules.get(name, ""), target.attr
        else:
            continue
        if (
            method in {"exec", "eval"}
            or (isinstance(target, ast.Name) and method == "compile")
            or (module == "subprocess" and re.search(r"(?<!\w)-c\b", source))
        ):
            embedded = True
        if method not in _UNSAFE.get(module, ()):
            continue
        if module == "os":
            calls.add((node.lineno, "os"))
        elif any(kw.arg == "shell" and _enables_shell(kw.value) for kw in node.keywords):
            calls.add((node.lineno, method))
    if embedded:
        calls.update(_text_calls(source))
    return calls


class NoUnsafeShell(Rule):
    """Detect unsafe shell execution in Python code being written."""

    id = "no-unsafe-shell"
    description = "Prevents unsafe shell execution via subprocess with shell=True"
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "python"
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in _WRITE_TOOLS:
            return []

        file_path = context.file_path
        if not file_path or not file_path.endswith(".py"):
            return []

        content = (
            context.file_content
            if context.file_content is not None
            else context.tool_input.get("content")
        )
        if not content or not re.search(r"\b(?:os|subprocess)\b", content):
            return []

        allow_shell_true = get_rule_setting(context.config, self.id, "allow_shell_true", False)
        tree = context.analysis.python_tree(content, self.id, file_path, status="partial")
        calls = _shell_calls(tree, content) if tree is not None else _text_calls(content)
        violations: list[Violation] = []
        for line, method in sorted(calls):
            if method == "os":
                message = "Unsafe shell execution detected"
                suggestion = "Use subprocess.run() with a list of arguments instead."
            elif allow_shell_true:
                continue
            else:
                message = f"Unsafe shell execution: subprocess.{method}() with shell=True"
                suggestion = "Pass a list of arguments instead of a shell string."
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=message,
                    severity=self.severity,
                    file_path=file_path,
                    line=line,
                    suggestion=suggestion,
                )
            )
        return violations
