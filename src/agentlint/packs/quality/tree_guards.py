"""Compare parsed JS/TS, Kotlin and Swift handling sites by lexical owner and kind."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from tree_sitter import Language, Node, Parser

from agentlint.core.analysis import AnalysisDiagnostic, FileAnalysis
from agentlint.packs.file_patterns import NATIVE_HANDLERS
from agentlint.packs.quality.guard_sites import EmptyClause, match_sites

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
    "object_declaration",
    "lambda_literal",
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
    if suffix == ".kt":
        import tree_sitter_kotlin as kotlin

        return Language(kotlin.language())
    if suffix == ".swift":
        import tree_sitter_swift as swift

        return Language(swift.language())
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


@dataclass(frozen=True)
class _Site:
    owner: tuple[str, ...]
    kind: str
    line: int
    text: bytes
    protected: bytes = b""
    clause: int = 0
    action: int | None = None


_EMPTY = {"comment", "line_comment", "block_comment", "multiline_comment", "empty_statement"}


def _first_action(body: Node | None) -> int | None:
    if body:
        for child in body.named_children:
            if child.type not in _EMPTY:
                return child.start_point.row + 1
    return None


def _clause(
    scope: tuple[str, ...],
    kind: str,
    node: Node,
    clause: Node,
    body: Node | None,
    protected: Node | None,
) -> _Site:
    return _Site(
        scope,
        kind,
        node.start_point.row + 1,
        node.text,
        protected.text if protected else b"",
        clause.start_point.row + 1,
        _first_action(body),
    )


def _script_site(node: Node, scope: tuple[str, ...]) -> _Site | None:
    if node.type in {"catch_clause", "finally_clause"}:
        parent = node.parent
        kind = "try/catch handler" if node.type == "catch_clause" else "try/finally handler"
        return _clause(
            scope,
            kind,
            parent,
            node,
            node.child_by_field_name("body"),
            parent.child_by_field_name("body"),
        )
    if node.type == "call_expression":
        callee = node.child_by_field_name("function")
        if callee and callee.type == "member_expression":
            prop = callee.child_by_field_name("property")
            if prop and prop.text == b"catch":
                line = prop.start_point.row + 1
                args = node.child_by_field_name("arguments")
                callback = next((c for c in args.named_children if c.type != "comment"), None)
                if callback and callback.type in {"arrow_function", "function_expression"}:
                    body = callback.child_by_field_name("body")
                    action = (
                        _first_action(body)
                        if body.type == "statement_block"
                        else body.start_point.row + 1
                    )
                    return _Site(
                        scope, ".catch handler", line, node.text, callee.text, line, action
                    )
                # A named callback may be defined outside the inspected file.
                return _Site(scope, ".catch handler", line, node.text, callee.text)
    elif node.type in {"jsx_opening_element", "jsx_self_closing_element"}:
        name = node.child_by_field_name("name")
        if name and name.text.split(b".")[-1] == b"ErrorBoundary":
            return _Site(scope, "JSX ErrorBoundary", node.start_point.row + 1, node.text)
    return None


def _child(node: Node, kind: str) -> Node | None:
    return next((child for child in node.named_children if child.type == kind), None)


def _native_site(node: Node, scope: tuple[str, ...], suffix: str) -> _Site | None:
    if node.type in {"catch_block", "finally_block"}:
        block = "block" if suffix == ".kt" else "statements"
        kind = "catch handler" if node.type == "catch_block" else "finally handler"
        return _clause(scope, kind, node, node, _child(node, block), _child(node.parent, block))
    # The Swift grammar represents defer as a bare keyword followed by a trailing
    # closure. Member calls and escaped identifiers are ordinary functions.
    if suffix == ".swift" and node.type == "call_expression":
        callee = node.named_child(0)
        if callee and callee.type == "simple_identifier" and callee.text == b"defer":
            tail = _child(node, "call_suffix")
            if (
                tail
                and (body := _child(tail, "lambda_literal"))
                and not _child(tail, "value_arguments")
            ):
                return _clause(scope, "defer cleanup", node, node, _child(body, "statements"), None)
    return None


def _parse(parser: Parser, source: bytes, suffix: str) -> Node:
    root = parser.parse(source).root_node
    if suffix != ".kt" or not root.has_error:
        return root

    # Kotlin permits the soft keyword open as a function name. The grammar can
    # misread a standalone open() call as an inheritance modifier. Quote only
    # misparsed call identifiers and require a clean reparse of the whole file.
    def quote_call(match: re.Match[bytes]) -> bytes:
        token = root.descendant_for_byte_range(*match.span())
        return b"`open`" if token.type in {"open", "ERROR"} else match.group()

    retry = re.sub(rb"\bopen(?=[ \t]*\()", quote_call, source)
    return parser.parse(retry).root_node if retry != source else root


def _sites(
    parser: Parser, content: str, path: str, analysis: FileAnalysis, rule_id: str, snapshot: str
):
    suffix = Path(path).suffix
    language = NATIVE_HANDLERS.get(suffix, "JS/TS")

    def syntax_error(node: Node) -> None:
        analysis.diagnostics.append(
            AnalysisDiagnostic(
                rule_id,
                path,
                snapshot,
                "skipped",
                f"{language} syntax error",
                node.start_point.row + 1,
            )
        )

    root = _parse(parser, content.encode(), suffix)
    if root.has_error:
        error = root
        while not (error.is_error or error.is_missing):
            error = next(child for child in error.children if child.has_error)
        return syntax_error(error)

    sites = []
    pending = [(root, ())]
    while pending:
        node, scope = pending.pop()
        if node.type in _OWNERS and (owner := _owner(node)):
            scope = (*scope, owner)
        found = (
            _native_site(node, scope, suffix)
            if suffix in NATIVE_HANDLERS
            else _script_site(node, scope)
        )
        if found:
            sites.append(found)
        elif node.type == "try_statement" and not (
            node.child_by_field_name("handler") or node.child_by_field_name("finalizer")
        ):
            # Both grammars also accept an unfinished try without either clause.
            return syntax_error(node)
        pending.extend((child, scope) for child in reversed(node.named_children))
    return sites


def removed_handlers(
    path: str, before: str, after: str, analysis: FileAnalysis, rule_id: str
) -> tuple[list[tuple[int, str, str]], list[EmptyClause], dict[int, list[dict]]] | None:
    """Retain exact sites first, then allow body edits within the same owner."""
    suffix = Path(path).suffix
    if suffix in NATIVE_HANDLERS:
        keywords = r"\b(catch|finally)\b" if suffix == ".kt" else r"\b(catch|defer)\b"
        if not re.search(keywords, before):
            return [], [], {}
    elif not any(marker in before for marker in ("try", "catch", "ErrorBoundary")):
        return [], [], {}
    parser = Parser(_language(suffix))
    old = _sites(parser, before, path, analysis, rule_id, "before")
    if not old:
        return [], [], {}
    new = _sites(parser, after, path, analysis, rule_id, "after")
    if new is None:
        return None
    missing, pairs = match_sites(
        old,
        new,
        lambda s: (s.owner, s.kind, s.protected, s.text),
        lambda s: (s.owner, s.kind, s.protected),
        lambda s: (s.owner, s.kind),
    )
    lost = sorted((s.line, s.kind, ".".join(s.owner)) for s in missing)
    emptied = [
        EmptyClause(".".join(a.owner), a.kind, a.action, b.clause)
        for a, b in pairs
        if a.action and b.clause and b.action is None
    ]
    review = {}
    if missing and suffix in NATIVE_HANDLERS:
        # Exact clause text can link a rename even when the protected call
        # changed. Only offer a unique match, and always retain the warning.
        counts = Counter((s.kind, s.text) for s in old + new)
        targets = {(s.kind, s.text): s for s in new}
        for site in missing:
            key = (site.kind, site.text)
            if counts[key] == 2 and (target := targets.get(key)):
                review[site.line] = [
                    dict(
                        file_path=path,
                        line=s.line,
                        kind="handler",
                        symbol=".".join(s.owner),
                        snapshot=snapshot,
                    )
                    for s, snapshot in ((site, "before"), (target, "after"))
                ]
    return lost, emptied, review
