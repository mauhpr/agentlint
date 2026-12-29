"""Compare parsed JS/TS, Kotlin and Swift handling sites by lexical owner and kind."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from tree_sitter import Node, Parser

from agentlint.core.analysis import AnalysisDiagnostic, FileAnalysis
from agentlint.packs.file_patterns import NATIVE_HANDLERS
from agentlint.packs.quality.guard_sites import EmptyClause, match_sites
from agentlint.utils.syntax import expression, language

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


class _ScriptCalls:
    """Track direct calls to unique module helpers in the inspected after tree."""

    def __init__(self):
        self.definitions: set[str] = set()
        self.bindings: Counter[str] = Counter()
        self.calls: dict[tuple[tuple[str, ...], str], int] = {}
        self.exits: dict[Node, int] = {}

    def _shadow(self, node: Node) -> None:
        # A shadowed or rebound callee is not a reliable link.
        pending = [node]
        while pending:
            part = pending.pop()
            if part.type in {"identifier", "shorthand_property_identifier_pattern"}:
                self.bindings[part.text.decode()] += 1
            pending.extend(part.named_children)

    def _reachable(self, statement: Node) -> bool:
        """Exclude statically dead calls. A dynamic condition still needs review."""
        while (parent := statement.parent) and parent.type not in _OWNERS:
            if parent in self.exits and statement.start_byte >= self.exits[parent]:
                return False
            if parent.type == "if_statement":
                condition = expression(parent.child_by_field_name("condition"))
                if condition.type in {"true", "false"}:
                    positive = statement == parent.child_by_field_name("consequence")
                    if positive != (condition.type == "true"):
                        return False
            statement = parent
        return True

    def visit(self, node: Node, scope: tuple[str, ...]) -> None:
        if node.type in {"function_declaration", "variable_declarator", "class_declaration"}:
            name = node.child_by_field_name("name")
            if name is None:
                return
            if name.type in {"object_pattern", "array_pattern"}:
                self._shadow(name)
                return
            symbol = name.text.decode()
            self.bindings[symbol] += 1
            parent = node.parent
            if node.type == "variable_declarator":
                value = node.child_by_field_name("value")
                if not value or value.type not in {"arrow_function", "function_expression"}:
                    return
                parent = parent.parent
            if parent.type == "export_statement":
                parent = parent.parent
            if parent.type == "program":
                self.definitions.add(symbol)
        elif node.type in {"formal_parameters", "import_statement"}:
            self._shadow(node)
        elif node.type == "catch_clause" and (param := node.child_by_field_name("parameter")):
            self._shadow(param)
        elif (
            node.type in {"return_statement", "throw_statement"}
            and node.parent.type == "statement_block"
        ):
            self.exits.setdefault(node.parent, node.end_byte)
        elif node.type == "assignment_expression":
            self._shadow(node.child_by_field_name("left"))
        elif node.type == "call_expression":
            callee = node.child_by_field_name("function")
            if (
                not callee
                or callee.type != "identifier"
                or node.child_by_field_name("optional_chain")
            ):
                return
            statement = node.parent
            while statement.type in {"await_expression", "parenthesized_expression"}:
                statement = statement.parent
            if statement.type not in {
                "return_statement",
                "expression_statement",
                "arrow_function",
                "variable_declarator",
            }:
                return
            if self._reachable(statement):
                self.calls.setdefault((scope, callee.text.decode()), callee.start_point.row + 1)

    def link(self, previous: _Site, target: _Site) -> int | None:
        if len(target.owner) != 1 or "<anonymous>" in previous.owner or not target.action:
            return None
        name = target.owner[0]
        if name in self.definitions and self.bindings[name] == 1:
            return self.calls.get((previous.owner, name))
        return None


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
    parser: Parser,
    content: str,
    path: str,
    analysis: FileAnalysis,
    rule_id: str,
    snapshot: str,
    calls: _ScriptCalls | None = None,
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
        if calls is not None:
            calls.visit(node, scope)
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


_Location = tuple[int, str, str]


def removed_handlers(
    path: str, before: str, after: str, analysis: FileAnalysis, rule_id: str
) -> tuple[list[_Location], list[EmptyClause], dict[_Location, list[dict]]] | None:
    """Retain exact sites first, then allow body edits within the same owner."""
    suffix = Path(path).suffix
    if suffix in NATIVE_HANDLERS:
        keywords = r"\b(catch|finally)\b" if suffix == ".kt" else r"\b(catch|defer)\b"
        if not re.search(keywords, before):
            return [], [], {}
    elif not any(marker in before for marker in ("try", "catch", "ErrorBoundary")):
        return [], [], {}
    parser = Parser(language(suffix))
    old = _sites(parser, before, path, analysis, rule_id, "before")
    if not old:
        return [], [], {}
    calls = None if suffix in NATIVE_HANDLERS else _ScriptCalls()
    new = _sites(parser, after, path, analysis, rule_id, "after", calls)
    if new is None:
        return None
    counts = Counter((s.kind, s.text) for s in old + new)
    targets = {(s.kind, s.text): s for s in new}
    # An unrelated try in the old owner cannot stand in for an exact
    # extraction elsewhere. Still match edits to the same protected block.
    moved = set()
    if calls is not None:
        for site in old:
            key = site.kind, site.text
            if counts[key] == 2 and key in targets and targets[key].owner != site.owner:
                moved.add(key)
    missing, pairs = match_sites(
        old,
        new,
        lambda s: (s.owner, s.kind, s.protected, s.text),
        lambda s: (s.owner, s.kind, s.protected),
        lambda s: (s.owner, s.kind, s.text if (s.kind, s.text) in moved else None),
    )
    lost = sorted((s.line, s.kind, ".".join(s.owner)) for s in missing)
    emptied = [
        EmptyClause(".".join(a.owner), a.kind, a.action, b.clause)
        for a, b in pairs
        if a.action and b.clause and b.action is None
    ]
    review = {}
    if missing:
        # Native sites record the clause. Script sites retain the entire try
        # and additionally require a call from the previous owner.
        for site in missing:
            key = (site.kind, site.text)
            location = (site.line, site.kind, ".".join(site.owner))
            source = dict(
                file_path=path,
                line=site.line,
                kind="handler",
                symbol=".".join(site.owner),
                snapshot="before",
            )
            if calls is not None:
                review[location] = [source]
            target = targets.get(key)
            if counts[key] != 2 or target is None:
                continue
            symbol = ".".join(target.owner)
            sites = [source]
            if calls is not None:
                line = calls.link(site, target)
                if not line:
                    continue
                sites.append(
                    dict(file_path=path, line=line, kind="call", symbol=symbol, snapshot="after")
                )
            sites.append(
                dict(
                    file_path=path,
                    line=target.line,
                    kind="handler",
                    symbol=symbol,
                    snapshot="after",
                )
            )
            review[location] = sites
    return lost, emptied, review
