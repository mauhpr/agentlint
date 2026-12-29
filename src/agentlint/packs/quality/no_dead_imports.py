"""Rule: detect unused imports in written/edited files."""

from __future__ import annotations

import ast
import os
import re

from tree_sitter import Node, Parser

from agentlint.core.analysis import AnalysisDiagnostic, FileAnalysis
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import JS_TS_EXTENSIONS
from agentlint.utils.syntax import language

_FILE_TOOLS = {"Write", "Edit"}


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


def _import_names(node: Node):
    """Keep the local alias, never the property name on the imported module."""
    if node.type in {"identifier", "shorthand_property_identifier_pattern"}:
        yield node.text.decode()
    elif node.type in {"import_specifier", "pair_pattern"}:
        local = (
            node.child_by_field_name("alias")
            or node.child_by_field_name("value")
            or node.child_by_field_name("name")
        )
        if local and local.type == "identifier":
            yield local.text.decode()
    elif node.type in {
        "import_statement",
        "import_clause",
        "named_imports",
        "namespace_import",
        "import_require_clause",
        "object_pattern",
    }:
        for child in node.named_children:
            yield from _import_names(child)


def _require_binding(node: Node) -> Node | None:
    value = node.child_by_field_name("value")
    if not value or value.type != "call_expression":
        return None
    function = value.child_by_field_name("function")
    args = value.child_by_field_name("arguments")
    if not function or function.text != b"require" or not args:
        return None
    values = [n for n in args.named_children if n.type != "comment"]
    if len(values) == 1 and values[0].type == "string":
        return node.child_by_field_name("name")
    return None


def _unused_js_names(
    file_path: str, content: str, analysis: FileAnalysis | None
) -> list[str] | None:
    """Tree-sitter separates property names from expressions and shorthand reads."""
    if "import" not in content and "require" not in content:
        return []
    root = Parser(language(os.path.splitext(file_path)[1])).parse(content.encode()).root_node
    if root.has_error:
        error = root
        while not (error.is_error or error.is_missing):
            error = next(child for child in error.children if child.has_error)
        if analysis:
            analysis.diagnostics.append(
                AnalysisDiagnostic(
                    NoDeadImports.id,
                    file_path,
                    analysis.snapshot,
                    "skipped",
                    "JS/TS syntax error",
                    error.start_point.row + 1,
                )
            )
        return None
    names = []
    used = set()
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type == "import_statement":
            names.extend(_import_names(node))
            continue
        if node.type == "variable_declarator" and (binding := _require_binding(node)):
            names.extend(_import_names(binding))
            continue
        if node.type == "export_statement" and node.child_by_field_name("source"):
            continue  # Re-exports refer to the other module.
        if node.type == "export_specifier":
            if name := node.child_by_field_name("name"):
                used.add(name.text.decode())
            continue
        if node.type in {"identifier", "type_identifier", "shorthand_property_identifier"}:
            used.add(node.text.decode())
        pending.extend(reversed(node.named_children))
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
        return _unused_js_names(file_path, content, analysis)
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
