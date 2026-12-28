"""Rule: detect unused imports in written/edited files."""

from __future__ import annotations

import ast
import os
import re

from agentlint.core.analysis import FileAnalysis
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import JS_TS_EXTENSIONS

_FILE_TOOLS = {"Write", "Edit"}

# Match literal module declarations only. Skipping strings and comments in
# the same pass prevents examples in a template or comment becoming imports.
_NAME = r"[a-zA-Z_$][\w$]*"
_BRACES = r"\{[^{};]*\}"
_NAMED = rf"(?:{_BRACES}|\*\s+as\s+{_NAME})"
_STRING = r"""(?:'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*")"""
_JS_IMPORT_RE = re.compile(
    r"//[^\n]*|/\*[\s\S]*?\*/|(?P<template>`(?:\\.|[^`\\])*`)|"
    + _STRING
    + r"|(?:^|(?<=;))[ \t]*(?:"
    + rf"import\b\s*(?:type\s+)?(?:(?P<default>{_NAME})(?:\s*,\s*(?P<mixed>{_NAMED}))?"
    + rf"|(?P<named>{_NAMED}))\s*from\s*{_STRING}"
    + rf"|(?:const|let|var|import)\s+(?P<common>{_NAME}|{_BRACES})\s*=\s*require\s*\(\s*{_STRING}\s*\))",
    re.MULTILINE,
)

# Files where unused imports are expected (re-exports)
_IGNORE_BASENAMES = {"__init__.py", *("index" + ext for ext in JS_TS_EXTENSIONS)}


def _python_import_names(tree: ast.AST) -> list[str]:
    """Extract bound names, including aliases and multiline imports."""
    names: list[str] = []
    module_scope = set(tree.body) if isinstance(tree, ast.Module) else set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "__future__":
            continue
        for alias in node.names:
            # An explicit same-name alias at module level declares a public re-export.
            if alias.asname == alias.name and node in module_scope:
                continue
            if alias.name != "*":
                names.append(alias.asname or alias.name.split(".")[0])
    return names


def _unused_js_names(content: str) -> list[str]:
    """Count references outside declarations, including code on the same line."""
    names: list[str] = []

    def collect(match: re.Match) -> str:
        if match["template"] and "${" in match["template"]:
            return match["template"]  # May contain real references.
        if match["default"]:
            names.append(match["default"])
        if bindings := match["named"] or match["mixed"] or match["common"]:
            for item in bindings.strip("{}").split(","):
                if match["common"]:
                    name = item.rpartition(":")[-1]
                else:
                    name = re.split(r"\s+as\s+", item.strip())[-1].removeprefix("type ")
                if re.fullmatch(_NAME, name.strip()):
                    names.append(name.strip())
        return " "

    used = set(re.findall(r"[\w$]+", _JS_IMPORT_RE.sub(collect, content)))
    return [name for name in names if not name.startswith("_") and name not in used]


def _find_unused(
    file_path: str, content: str, analysis: FileAnalysis | None = None
) -> list[str] | None:
    """Return unused names, or None if the file could not be analyzed."""
    if file_path.endswith(".py"):
        tree = (analysis or FileAnalysis()).python_tree(content, NoDeadImports.id, file_path)
        if tree is None:
            return None
        names = _python_import_names(tree)
        used = {
            node.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.update(re.findall(r"\b[A-Za-z_]\w*\b", node.value))
        return [name for name in names if not name.startswith("_") and name not in used]
    if file_path.endswith(JS_TS_EXTENSIONS):
        return _unused_js_names(content)
    return []


class NoDeadImports(Rule):
    """Detect unused imports in written/edited files.

    Uses a grace period to avoid false positives during multi-edit workflows.
    When imports are added first and used in a subsequent edit, the first edit
    gets a free pass. The violation only fires if the imports are still unused
    on the next edit to the same file.
    """

    id = "no-dead-imports"
    description = "Detects unused imports in Python and JS/TS files"
    severity = Severity.INFO
    events = [HookEvent.POST_TOOL_USE]
    pack = "quality"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in _FILE_TOOLS:
            return []

        file_path = context.file_path or ""
        content = context.file_content
        if not file_path or not file_path.endswith((".py", *JS_TS_EXTENSIONS)):
            context.analysis.skipped_rules[self.id] = "unsupported"
            return []
        if not content:
            context.analysis.skipped_rules[self.id] = "empty_input"
            return []

        rule_config = context.config.get(self.id, {})
        ignore_files = set(rule_config.get("ignore_files", _IGNORE_BASENAMES))
        grace = rule_config.get("grace_period", True)

        # Check if this file should be ignored
        basename = os.path.basename(file_path)
        if basename in ignore_files:
            context.analysis.skipped_rules[self.id] = "exempt"
            return []

        unused = _find_unused(file_path, content, context.analysis)
        if unused is None:
            return []
        context.analysis.checked_rules.add(self.id)

        # Grace period: defer first detection, fire on second consecutive
        if grace and context.ci_scan is None and context.session_state is not None:
            pending = context.session_state.setdefault("_dead_imports_pending", {})
            prev_unused = pending.get(file_path)

            if not unused:
                # Imports are now used — clear any pending
                pending.pop(file_path, None)
                return []

            if prev_unused is None:
                # First time seeing unused imports in this file — defer
                pending[file_path] = unused
                return []

            # Second+ edit and still unused — fire and clear
            pending.pop(file_path, None)

        if not unused:
            return []

        return [
            Violation(
                rule_id=self.id,
                message=f"Potentially unused import{'s' if len(unused) > 1 else ''}: {', '.join(unused)}",
                severity=self.severity,
                file_path=file_path,
                suggestion="Remove unused imports or verify they are needed for side effects.",
            )
        ]
