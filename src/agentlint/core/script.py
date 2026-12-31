"""Local JavaScript and TypeScript bindings, references, mutations and list origins."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator
from typing import TYPE_CHECKING

from agentlint.utils.syntax import expression, operator

if TYPE_CHECKING:
    from tree_sitter import Node

FUNCTIONS = {
    "arrow_function",
    "function_expression",
    "function_declaration",
    "method_definition",
    "generator_function",
    "generator_function_declaration",
}

REORDER = {b"reverse", b"toReversed", b"sort", b"toSorted"}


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
    if pattern.type in {"required_parameter", "optional_parameter"}:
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
    if pattern.type in {"assignment_pattern", "object_assignment_pattern"}:
        # An initializer can read an outer declaration. Only the left binds.
        yield from _bindings(pattern.child_by_field_name("left"))
    elif pattern.type == "pair_pattern":
        yield from _bindings(pattern.child_by_field_name("value"))
    elif pattern.type == "array_pattern":
        for element in pattern.named_children:
            yield from _bindings(element)
    elif pattern.type == "identifier":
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


def _declaration_scope(scope: Node, declaration: Node) -> Node:
    """A var declaration escapes a loop or block to its enclosing function."""
    kind = declaration.child_by_field_name("kind")
    if declaration.type == "variable_declaration" or kind and kind.text == b"var":
        # Parameter initializers are evaluated outside the body var scope.
        while scope.parent and scope.parent.type not in FUNCTIONS:
            scope = scope.parent
    return scope


def _receiver(node: Node) -> Node | None:
    """Find the binding that owns a member or an in-place array result."""
    while True:
        node = expression(node)
        if node.type in {"member_expression", "subscript_expression"}:
            node = node.child_by_field_name("object")
            continue
        if node.type == "call_expression":
            method = node.child_by_field_name("function")
            if method.type == "member_expression" and method.child_by_field_name(
                "property"
            ).text in {b"reverse", b"sort", b"copyWithin", b"fill"}:
                node = method.child_by_field_name("object")
                continue
        return node if node.type == "identifier" else None


class ScriptFacts:
    """Index declarations, obvious mutations and map calls once per snapshot."""

    def __init__(self, root: Node):
        self.calls: list[tuple[Node, Node]] = []
        self.constants: dict[tuple[Node, bytes], Node | None] = {}
        self.tuples: dict[tuple[Node, bytes], set[bytes]] = {}
        self.types: set[tuple[Node, bytes]] = set()
        self._aliases: dict[tuple[Node, bytes], tuple[Node | None, bytes]] = {}
        self._changes: dict[tuple[Node | None, bytes], list[int]] = defaultdict(list)
        self.identifiers: dict[bytes, list[Node]] = defaultdict(list)
        aliases = []
        mutations = []
        pending = [(root, root)]
        while pending:
            node, scope = pending.pop()
            if node.type in {"identifier", "shorthand_property_identifier"}:
                self.identifiers[node.text].append(node)
            elif node.type == "type_parameter":
                self.types.add((node.parent.parent, node.child_by_field_name("name").text))
            elif node.type in {"type_alias_declaration", "interface_declaration"}:
                self.types.add((scope, node.child_by_field_name("name").text))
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
                        self.constants[_declaration_scope(scope, node), name] = None
            elif node.type == "variable_declarator":
                pattern = node.child_by_field_name("name")
                kind = node.parent.child_by_field_name("kind")
                value = node.child_by_field_name("value")
                constant = kind and kind.text == b"const" and pattern.type == "identifier"
                for name, _ in _bindings(pattern):
                    owner = _declaration_scope(scope, node.parent)
                    self.constants[owner, name] = expression(value) if constant and value else None
                    # Mutable bindings and destructured properties can share
                    # a receiver too. Copy-producing calls have no receiver.
                    if value and (target := _receiver(value)):
                        aliases.append(((owner, name), target))
            elif node.type == "call_expression":
                callee = node.child_by_field_name("function")
                if callee and callee.type == "member_expression":
                    method = callee.child_by_field_name("property")
                    target = callee.child_by_field_name("object")
                    if method.text == b"map":
                        self.calls.append((method, target))
                    elif method.text in {b"pop", b"shift", b"splice"}:
                        mutations.append(target)
            elif node.type in {"assignment_expression", "augmented_assignment_expression"}:
                mutations.append(node.child_by_field_name("left"))
            elif node.type == "update_expression" or (
                node.type == "unary_expression" and operator(node) == b"delete"
            ):
                mutations.append(node.child_by_field_name("argument"))
            pending.extend((c, scope) for c in reversed(node.named_children))

        # Functions can refer to declarations that appear later in the file.
        # Resolve after indexing, then combine mutation histories in both directions.
        for alias, target in aliases:
            origin = self._owner((self.scope(target, target.text), target.text))
            if origin != alias:
                self._aliases[alias] = origin
        for node in mutations:
            self._invalidate(node)

    def _owner(self, key):
        while key in self._aliases:
            parent = self._aliases[key]
            self._aliases[key] = self._aliases.get(parent, parent)
            key = self._aliases[key]
        return key

    def _invalidate(self, node: Node):
        if target := _receiver(node):
            key = self.scope(target, target.text), target.text
            self._changes[self._owner(key)].append(node.start_byte)

    def changes(self, scope: Node | None, name: bytes) -> list[int]:
        """All known changes to the same receiver, through any known alias."""
        key = scope, name
        return self._changes.get(self._owner(key), [])

    def scope(self, node: Node, name: bytes) -> Node | None:
        scope = node.parent
        # A parameter can shadow the value User while retaining the type User.
        if node.type == "type_identifier":
            while scope and (scope, name) not in self.types:
                scope = scope.parent
            return scope
        while scope and (scope, name) not in self.tuples and (scope, name) not in self.constants:
            scope = scope.parent
        return scope

    def initializer(self, node: Node) -> Node | None:
        """Only direct const bindings evaluated before this use."""
        value = self.constants.get((self.scope(node, node.text), node.text))
        return value if value and value.end_byte <= node.start_byte else None

    def _positive_limit(self, node: Node) -> bool:
        node = expression(node)
        if node.type == "identifier":
            node = self.initializer(node) or node
        limits = (
            [expression(node.child_by_field_name(k)) for k in ("consequence", "alternative")]
            if node.type == "ternary_expression"
            else [node]
        )
        return all(n.type == "number" and n.text.isdigit() and n.text.strip(b"0") for n in limits)

    def _retains_row(self, method: bytes, args: list[Node]) -> bool:
        if method in REORDER:
            return not args
        if method != b"slice":
            return False
        if not args:
            return True
        return args[0].text == b"0" and (
            len(args) == 1 or len(args) == 2 and self._positive_limit(args[1])
        )

    def sources(self, target: Node) -> Iterator[Node]:
        """Yield every possible origin through nonempty-preserving operations."""
        pending = [target]
        while pending:
            current = expression(pending.pop())
            if current.type == "ternary_expression":
                pending.extend(
                    current.child_by_field_name(k) for k in ("consequence", "alternative")
                )
                continue
            if current.type == "array" and current.named_child_count == 1:
                spread = current.named_child(0)
                if spread.type == "spread_element":
                    pending.append(spread.named_child(0))
                    continue
            if current.type == "call_expression":
                method = current.child_by_field_name("function")
                arguments = current.child_by_field_name("arguments")
                if method.type == "member_expression" and arguments.type == "arguments":
                    name = method.child_by_field_name("property").text
                    args = [c for c in arguments.named_children if c.type != "comment"]
                    if self._retains_row(name, args):
                        pending.append(method.child_by_field_name("object"))
                        continue
            yield current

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
        if self.changes(*key):
            return False
        if key in self.tuples:
            return expected == "array" and field in self.tuples[key]
        value = self.constants.get(key)
        return not field and value is not None and _literal(value) == expected
