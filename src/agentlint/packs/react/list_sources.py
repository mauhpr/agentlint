"""Local evidence for nonempty JSX lists. Unknown inputs still require a check."""

from __future__ import annotations

from collections import defaultdict

from tree_sitter import Node

from agentlint.utils.syntax import expression, operator

FUNCTIONS = {
    "arrow_function",
    "function_expression",
    "function_declaration",
    "method_definition",
    "generator_function",
    "generator_function_declaration",
}


def reference(node: Node) -> bytes | None:
    """Only compare stable names. A new call (especially filter) is a new list."""
    node = expression(node)
    parts = []
    while node.type == "member_expression":
        parts.append(node.child_by_field_name("property").text)
        node = expression(node.child_by_field_name("object"))
    if node.type in {"identifier", "this"}:
        return b".".join([node.text, *reversed(parts)])
    return None


def _tuple(annotation: Node | None) -> bool:
    if annotation is None:
        return False
    node = annotation
    while node.type in {"type_annotation", "readonly_type", "parenthesized_type"}:
        node = next(c for c in node.named_children if c.type != "comment")
    return node.type == "tuple_type" and any(
        part.type not in {"comment", "optional_type", "optional_parameter", "rest_type"}
        and not (part.type == "required_parameter" and part.named_child(0).type == "rest_pattern")
        for part in node.named_children
    )


def _bindings(pattern: Node):
    """A shadowing parameter also hides a module constant with the same name."""
    names = set()
    annotation = None
    if pattern.type == "required_parameter":
        annotation = pattern.child_by_field_name("type")
        pattern = pattern.child_by_field_name("pattern")
    if annotation and (fields := annotation.named_child(0)).type == "object_type":
        names = {
            prop.child_by_field_name("name").text
            for prop in fields.named_children
            if prop.type == "property_signature"
            and not any(c.type == "?" for c in prop.children)
            and _tuple(prop.child_by_field_name("type"))
        }
    if pattern.type == "identifier":
        yield pattern.text, {b""} if _tuple(annotation) else names
    elif pattern.type == "object_pattern":
        for prop in pattern.named_children:
            if prop.type == "shorthand_property_identifier_pattern":
                yield prop.text, {b""} if prop.text in names else set()
            elif (
                prop.type == "pair_pattern"
                and prop.child_by_field_name("value").type == "identifier"
            ):
                name = prop.child_by_field_name("key").text
                yield prop.child_by_field_name("value").text, {b""} if name in names else set()
            elif prop.type != "comment":
                yield from _bindings(prop)
    else:
        # Unknown destructuring and defaults are never proof of a fixed value.
        pending = [pattern]
        while pending:
            child = pending.pop()
            if child.type in {"identifier", "shorthand_property_identifier_pattern"}:
                yield child.text, set()
            pending.extend(child.named_children)


def _literal(node: Node) -> str | None:
    if node.type == "array" and any(
        c.type not in {"spread_element", "comment"} for c in node.named_children
    ):
        return "array"
    if node.type == "object" and any(
        c.type in {"shorthand_property_identifier", "method_definition"}
        or c.type == "pair"
        and c.child_by_field_name("key").type in {"property_identifier", "string", "number"}
        and c.child_by_field_name("key").text.strip(b"'\"") != b"__proto__"
        for c in node.named_children
    ):
        return "object"
    return None


class Lists:
    """Index declarations, obvious mutations and map calls once per snapshot."""

    def __init__(self, root: Node):
        self.calls: list[tuple[Node, Node]] = []
        self.constants: dict[tuple[Node, bytes], str | None] = {}
        self.tuples: dict[tuple[Node, bytes], set[bytes]] = {}
        self.changed: dict[tuple[Node | None, bytes], list[int]] = defaultdict(list)
        self.identifiers: dict[bytes, list[Node]] = defaultdict(list)
        pending = [(root, root)]
        while pending:
            node, scope = pending.pop()
            if node.type == "identifier":
                self.identifiers[node.text].append(node)
            elif node.type in FUNCTIONS:
                scope = node
                params = node.child_by_field_name("parameters")
                args = params.named_children if params else [node.child_by_field_name("parameter")]
                for arg in args:
                    for name, fields in _bindings(arg):
                        self.tuples[scope, name] = fields
            elif node.type == "catch_clause":
                scope = node
                if parameter := node.child_by_field_name("parameter"):
                    for name, _ in _bindings(parameter):
                        self.constants[scope, name] = None
            elif node.type in {"statement_block", "for_statement", "for_in_statement"}:
                scope = node
                if node.type == "for_in_statement" and node.child_by_field_name("kind"):
                    for name, _ in _bindings(node.child_by_field_name("left")):
                        self.constants[scope, name] = None
            elif node.type == "variable_declarator":
                pattern = node.child_by_field_name("name")
                kind = node.parent.child_by_field_name("kind")
                value = node.child_by_field_name("value")
                constant = kind and kind.text == b"const" and pattern.type == "identifier"
                for name, _ in _bindings(pattern):
                    self.constants[scope, name] = (
                        _literal(expression(value)) if constant and value else None
                    )
            elif node.type == "call_expression":
                callee = node.child_by_field_name("function")
                if callee and callee.type == "member_expression":
                    method = callee.child_by_field_name("property")
                    target = callee.child_by_field_name("object")
                    if method.text == b"map":
                        self.calls.append((method, target))
                    elif method.text in {b"pop", b"shift", b"splice"}:
                        self._invalidate(target)
            elif node.type in {"assignment_expression", "augmented_assignment_expression"}:
                self._invalidate(node.child_by_field_name("left"))
            elif node.type == "update_expression" or (
                node.type == "unary_expression" and operator(node) == b"delete"
            ):
                self._invalidate(node.child_by_field_name("argument"))
            pending.extend((c, scope) for c in reversed(node.named_children))

    def _invalidate(self, node: Node):
        while node.type in {"member_expression", "subscript_expression"}:
            node = node.child_by_field_name("object")
        if node.type == "identifier":
            self.changed[self.scope(node, node.text), node.text].append(node.start_byte)

    def scope(self, node: Node, name: bytes) -> Node | None:
        scope = node.parent
        while scope and (scope, name) not in self.tuples and (scope, name) not in self.constants:
            scope = scope.parent
        return scope

    def nonempty(self, node: Node) -> bool:
        node = expression(node)
        expected = "array"
        if node.type == "call_expression":
            method = reference(node.child_by_field_name("function"))
            if method not in {b"Object.entries", b"Object.keys", b"Object.values"} or self.scope(
                node, b"Object"
            ):
                return False
            args = node.child_by_field_name("arguments")
            if args.named_child_count != 1:
                return False
            node = expression(args.named_child(0))
            expected = "object"
        if _literal(node) == expected:
            return True
        path = reference(node)
        if not path:
            return False
        name, _, field = path.partition(b".")
        key = self.scope(node, name), name
        if key in self.changed:
            return False
        if key in self.tuples:
            return expected == "array" and field in self.tuples[key]
        return not field and self.constants.get(key) == expected
