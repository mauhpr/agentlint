"""Tree-sitter languages shared by syntax-aware rules. Parsers stay local to each scan."""

from collections.abc import Iterator
from functools import cache

from tree_sitter import Language, Node, Parser


@cache
def language(suffix: str) -> Language:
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


def jsx_root(source: str, suffix: str) -> Node:
    parser = Parser(language(suffix))
    raw = source.encode()
    root = parser.parse(raw).root_node
    if root.has_error and source.lstrip().startswith("<"):
        # A patch can contain adjacent JSX siblings without their parent.
        return parser.parse(b"<>" + raw + b"</>").root_node
    return root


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
