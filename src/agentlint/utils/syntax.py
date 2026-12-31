"""Tree-sitter languages shared by syntax-aware rules. Parsers stay local to each scan."""

from __future__ import annotations

import re
from collections.abc import Iterator
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tree_sitter import Language, Node


@cache
def language(suffix: str) -> Language:
    from tree_sitter import Language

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


def parse(content: str, suffix: str) -> Node:
    from tree_sitter import Parser

    parser = Parser(language(suffix))
    source = content.encode()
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


def expression(node: Node) -> Node:
    """Skip parentheses and type wrappers without evaluating user code."""
    while node.type in {
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
        "non_null_expression",
    }:
        node = next(c for c in node.named_children if c.type != "comment")
    return node


def operator(node: Node) -> bytes:
    token = node.child_by_field_name("operator")
    return token.text if token else b""


def required_tests(condition: Node, outcome: bool) -> Iterator[tuple[Node, bool]]:
    """Yield only facts implied by a selected branch, e.g. both operands of a true AND."""
    pending = [(condition, outcome)]
    while pending:
        node, truth = pending.pop()
        node = expression(node)
        op = operator(node)
        if op == b"!":
            pending.append((node.child_by_field_name("argument"), not truth))
        elif op == (b"&&" if truth else b"||"):
            pending.extend((node.child_by_field_name(side), truth) for side in ("right", "left"))
        else:
            yield node, truth
