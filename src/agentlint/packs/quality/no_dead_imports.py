"""Rule: detect unused imports in written/edited files."""

from __future__ import annotations

import ast
import os
import re
from collections import defaultdict
from typing import TYPE_CHECKING

from agentlint.core.analysis import FileAnalysis
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import JS_TS_EXTENSIONS

if TYPE_CHECKING:
    from tree_sitter import Node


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
    analysis = analysis or FileAnalysis()
    root = analysis.syntax_root(content, NoDeadImports.id, file_path)
    if root is None:
        return None
    facts = analysis.script_facts(root)
    names = []
    references: dict[bytes, list[Node]] = defaultdict(list)
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type == "import_statement":
            names.extend((name, None) for name in _import_names(node))
            continue
        if node.type == "variable_declarator" and (binding := _require_binding(node)):
            names.extend(
                (name, facts.scope(binding, name.encode())) for name in _import_names(binding)
            )
            continue
        if node.type == "export_statement" and node.child_by_field_name("source"):
            continue  # Re-exports refer to the other module.
        if node.type == "export_specifier":
            if name := node.child_by_field_name("name"):
                references[name.text].append(name)
            continue
        if node.type in {"identifier", "type_identifier", "shorthand_property_identifier"}:
            references[node.text].append(node)
        pending.extend(reversed(node.named_children))

    # Resolve each reference once even when many functions bind the same require name.
    bindings = {
        (key, facts.scope(ref, key))
        for key in {name.encode() for name, _ in names}
        for ref in references.get(key, ())
    }
    return [
        name
        for name, scope in names
        if not name.startswith("_") and (name.encode(), scope) not in bindings
    ]


def _implicit_reads(node: ast.AST):
    """Recognize forward references and exports without treating every string as a use."""
    values = []
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
        values.append(node.returns)
    elif isinstance(node, ast.AnnAssign | ast.arg):
        values.append(node.annotation)
    elif isinstance(node, ast.Call) and node.args:
        func = node.func
        if (
            isinstance(func, ast.Name)
            and func.id == "cast"
            or isinstance(func, ast.Attribute)
            and func.attr == "cast"
        ):
            values.append(node.args[0])
        elif (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "__all__"
            and len(node.args) == 1
        ):
            argument = node.args[0]
            if (
                func.attr == "append"
                and isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
            ):
                yield argument.value
            elif func.attr == "extend" and isinstance(argument, ast.List | ast.Tuple):
                for item in argument.elts:
                    if isinstance(item, ast.Constant) and isinstance(item.value, str):
                        yield item.value
    if isinstance(node, ast.Assign | ast.AnnAssign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            values.append(node.value)
    for value in values:
        if value is None:
            continue
        for part in ast.walk(value):
            if isinstance(part, ast.Name):
                yield part.id
            elif isinstance(part, ast.Constant) and isinstance(part.value, str):
                yield from re.findall(r"\b[A-Za-z_]\w*\b", part.value)


def _shadowed_only(source: str, names: set[str]) -> set[str]:
    """Use Python's lexical scopes only if the AST found competing bindings."""
    if not names:
        return names
    import symtable

    try:
        pending = [(symtable.symtable(source, "<agentlint>", "exec"), set())]
    except (SyntaxError, ValueError, RecursionError):
        # The module may still be in progress. Retain ambiguous reads.
        return set()
    while pending and names:
        table, captured = pending.pop()
        inherited = captured.copy()
        for symbol in table.get_symbols():
            name = symbol.get_name()
            if name not in names:
                continue
            if symbol.is_referenced() and (
                symbol.is_global()
                or symbol.is_imported()
                or (symbol.is_free() and name in captured)
                or table.get_type() == "class"
            ):
                names.discard(name)
            if symbol.is_imported():
                inherited.add(name)
            elif symbol.is_local():
                inherited.discard(name)
        pending.extend((child, inherited) for child in table.get_children())
    return names


def _find_unused(
    file_path: str, content: str, analysis: FileAnalysis | None = None
) -> list[str] | None:
    """Return unused names, or None if the file could not be analyzed."""
    if file_path.endswith(".py"):
        analysis = analysis or FileAnalysis()
        tree = analysis.python_tree(content, NoDeadImports.id, file_path)
        if tree is None:
            return None
        names = _python_import_names(tree)
        if not names:
            return []
        used = set()
        implicit = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                used.add(node.id)
            elif isinstance(node, ast.stmt | ast.arg | ast.Call):
                implicit.update(_implicit_reads(node))
        ambiguous = {name for name in names if name in used and analysis.bindings(tree)[name] > 1}
        used.difference_update(_shadowed_only(content, ambiguous))
        used.update(implicit)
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
    tool_names = ("Write", "Edit")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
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
