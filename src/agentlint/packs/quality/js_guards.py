"""Compare JavaScript and TypeScript handling sites by lexical owner and kind."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from functools import cache
from pathlib import Path

from tree_sitter import Language, Node, Parser

from agentlint.core.analysis import AnalysisDiagnostic, FileAnalysis

_OWNERS = {
    "class",
    "class_declaration",
    "abstract_class_declaration",
    "method_definition",
    "function_declaration",
    "function_expression",
    "generator_function",
    "generator_function_declaration",
    "arrow_function",
    "object",
}
_BINDINGS = {
    "variable_declarator": "name",
    "assignment_expression": "left",
    "pair": "key",
    "field_definition": "property",
    "public_field_definition": "name",
}


@cache
def _language(suffix: str) -> Language:
    if suffix in {".ts", ".mts", ".cts", ".tsx"}:
        import tree_sitter_typescript as ts

        return Language(ts.language_tsx() if suffix == ".tsx" else ts.language_typescript())
    import tree_sitter_javascript as js

    return Language(js.language())


def _owner(node: Node) -> str:
    name = node.child_by_field_name("name")
    parent = node.parent
    if name is None and parent and (field := _BINDINGS.get(parent.type)):
        name = parent.child_by_field_name(field)
    if name and re.fullmatch(r"[\w$#.]+", text := name.text.decode()):
        return text
    return "" if node.type == "object" else "<anonymous>"


def _site(node: Node) -> tuple[str, Node] | None:
    if node.type == "try_statement":
        if node.child_by_field_name("handler"):
            return "try/catch handler", node
        if node.child_by_field_name("finalizer"):
            return "try/finally handler", node
    elif node.type == "call_expression":
        callee = node.child_by_field_name("function")
        if callee and callee.type == "member_expression":
            prop = callee.child_by_field_name("property")
            if prop and prop.text == b"catch":
                return ".catch handler", prop
    elif node.type in {"jsx_opening_element", "jsx_self_closing_element"}:
        name = node.child_by_field_name("name")
        if name and name.text.split(b".")[-1] == b"ErrorBoundary":
            return "JSX ErrorBoundary", node
    return None


def _sites(
    parser: Parser, content: str, path: str, analysis: FileAnalysis, rule_id: str, snapshot: str
):
    def syntax_error(node: Node) -> None:
        analysis.diagnostics.append(
            AnalysisDiagnostic(
                rule_id, path, snapshot, "skipped", "JS/TS syntax error", node.start_point.row + 1
            )
        )

    tree = parser.parse(content.encode())
    root = tree.root_node
    if root.has_error:
        error = root
        while not (error.is_error or error.is_missing):
            error = next(child for child in error.children if child.has_error)
        return syntax_error(error)

    sites = defaultdict(list)
    pending = [(root, ())]
    while pending:
        node, scope = pending.pop()
        if node.type in _OWNERS and (owner := _owner(node)):
            scope = (*scope, owner)
        if found := _site(node):
            kind, location = found
            sites[scope, kind].append((location.start_point.row + 1, node.text))
        elif node.type == "try_statement":
            # Both grammars also accept an unfinished try without either clause.
            return syntax_error(node)
        pending.extend((child, scope) for child in reversed(node.named_children))
    return sites


def removed_handlers(
    path: str, before: str, after: str, analysis: FileAnalysis, rule_id: str
) -> list[tuple[int, str, str]] | None:
    """Retain exact sites first, then allow body edits within the same owner."""
    if not any(marker in before for marker in ("try", "catch", "ErrorBoundary")):
        return []
    parser = Parser(_language(Path(path).suffix))
    old = _sites(parser, before, path, analysis, rule_id, "before")
    if not old:
        return []
    new = _sites(parser, after, path, analysis, rule_id, "after")
    if new is None:
        return None
    lost = []
    for (scope, kind), sites in old.items():
        current = new[scope, kind]
        remaining = len(sites) - len(current)
        if remaining <= 0:
            continue
        matches = Counter(text for _, text in current)
        for line, text in sites:
            if not remaining:
                break
            if matches[text]:
                matches[text] -= 1
            else:
                lost.append((line, kind, ".".join(scope)))
                remaining -= 1
    return sorted(lost)
