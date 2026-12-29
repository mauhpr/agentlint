"""Rule: array .map() without empty state handling."""

from __future__ import annotations

from pathlib import Path

from tree_sitter import Node

from agentlint.core.analysis import AnalysisDiagnostic
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.frontend.markup import jsx_attributes, statically_hidden
from agentlint.packs.react.list_sources import FUNCTIONS, Lists, reference
from agentlint.utils.syntax import expression, jsx_root, operator, required_tests


def _length_test(node: Node, length: bytes) -> bool | None:
    """Which branch excludes zero? An unrelated predicate establishes nothing."""
    if reference(node) == length:
        return True
    if node.type != "binary_expression":
        return None
    left = expression(node.child_by_field_name("left"))
    right = expression(node.child_by_field_name("right"))
    op = operator(node)
    if left.type == "number":
        left, right = right, left
        op = {b"<": b">", b">": b"<", b"<=": b">=", b">=": b"<="}.get(op, op)
    if reference(left) != length or right.type != "number":
        return None
    if right.text == b"0":
        if op in {b">", b"!==", b"!="}:
            return True
        if op in {b"<=", b"===", b"=="}:
            return False
    elif right.text.isdigit() and right.text.strip(b"0"):
        if op in {b">", b">=", b"==", b"==="}:
            return True
        if op in {b"<", b"<=", b"!=", b"!=="}:
            return False
    return None


def _nonempty_branch(node: Node, selected: bool, length: bytes) -> bool:
    return any(
        _length_test(test, length) is truth for test, truth in required_tests(node, selected)
    )


def _visible_value(node: Node) -> bool:
    value = expression(node)
    if value.type == "jsx_element":
        value = value.child_by_field_name("open_tag")
    if value.type in {"jsx_opening_element", "jsx_self_closing_element"}:
        return not statically_hidden(jsx_attributes(value))
    return value.type not in {"false", "true", "null", "undefined"}


def _fallback(node: Node, length: bytes) -> bool:
    """An adjacent empty indicator may render alongside the list in the same element."""
    if node.type == "jsx_element":
        return _visible_value(node) and any(
            _fallback(c, length) for c in node.named_children if c.type == "jsx_expression"
        )
    if node.type != "jsx_expression" or not node.named_child_count:
        return False
    content = next((c for c in node.named_children if c.type != "comment"), None)
    if not content:
        return False
    expr = expression(content)
    if expr.type == "ternary_expression":
        condition = expr.child_by_field_name("condition")
        return any(
            _nonempty_branch(condition, selected, length)
            and _visible_value(expr.child_by_field_name(fallback))
            for selected, fallback in ((True, "alternative"), (False, "consequence"))
        )
    if expr.type != "binary_expression" or (op := operator(expr)) not in {b"&&", b"||"}:
        return False
    # The empty case must be sufficient to display the sibling, not just one
    # of several necessary conditions (e.g. !items.length && debug && ...).
    value = expression(expr.child_by_field_name("right"))
    return (
        value.type
        in {"jsx_element", "jsx_self_closing_element", "string", "template_string", "identifier"}
        and _nonempty_branch(expr.child_by_field_name("left"), op == b"||", length)
        and _visible_value(value)
    )


def _returns(node: Node) -> bool:
    if node.type == "statement_block":
        return any(c.type == "return_statement" for c in node.named_children)
    return node.type == "return_statement"


def _guarded(method: Node, name: bytes | None, lists: Lists) -> bool:
    if not name:
        return False
    length = name + b".length"
    base = name.partition(b".")[0]
    binding = lists.scope(method, base)
    last_change = max(
        (i for i in lists.changed.get((binding, base), ()) if i < method.start_byte), default=-1
    )
    child = method
    while (parent := child.parent) and parent.type not in FUNCTIONS:
        if parent.type in {"if_statement", "ternary_expression"}:
            positive = child == parent.child_by_field_name("consequence")
            if (
                positive or child == parent.child_by_field_name("alternative")
            ) and _nonempty_branch(parent.child_by_field_name("condition"), positive, length):
                return True
        elif parent.type == "binary_expression" and child == parent.child_by_field_name("right"):
            if (op := operator(parent)) in {b"&&", b"||"} and _nonempty_branch(
                parent.child_by_field_name("left"), op == b"&&", length
            ):
                return True
        elif parent.type == "jsx_element":
            if any(c != child and _fallback(c, length) for c in parent.named_children):
                return True
        elif parent.type in {"program", "statement_block"}:
            for stmt in reversed(parent.named_children):
                if stmt.start_byte < last_change:
                    break
                if (
                    stmt.type == "if_statement"
                    and stmt.end_byte <= child.start_byte
                    and _returns(stmt.child_by_field_name("consequence"))
                    and _nonempty_branch(stmt.child_by_field_name("condition"), False, length)
                ):
                    return True
        if parent == binding or parent.start_byte <= last_change:
            break
        child = parent
    return False


def _source(target: Node) -> Node:
    """A positive prefix retains at least one element of a nonempty source."""
    if target.type == "call_expression":
        method = target.child_by_field_name("function")
        if (
            method.type == "member_expression"
            and method.child_by_field_name("property").text == b"slice"
        ):
            args = target.child_by_field_name("arguments").named_children
            if not args or (
                args[0].text == b"0"
                and (
                    len(args) == 1
                    or len(args) == 2
                    and args[1].text.isdigit()
                    and args[1].text.strip(b"0")
                )
            ):
                return method.child_by_field_name("object")
    return target


def _container(node: Node) -> Node:
    """Look through value-preserving wrappers and alternatives to the consuming expression."""
    parent = node.parent
    while parent.type in {
        "ternary_expression",
        "parenthesized_expression",
        "as_expression",
        "satisfies_expression",
        "non_null_expression",
    } or operator(parent) in {b"&&", b"||", b"??"}:
        parent = parent.parent
    return parent


def _displayed(container: Node) -> bool:
    if container.type == "jsx_expression":
        return container.parent.type != "jsx_attribute"
    if container.type == "arrow_function":
        return container.parent.type != "arguments"
    return container.type in {"return_statement", "expression_statement"}


def _needs_fallback(method: Node, target: Node, lists: Lists) -> bool:
    target = _source(target)
    if lists.nonempty(target) or _guarded(method, reference(target), lists):
        return False
    call = method.parent.parent
    container = _container(call)
    if container.type == "variable_declarator":
        # The rendered array may be named and checked *after* mapping.
        name = container.child_by_field_name("name")
        scope = lists.scope(name, name.text)
        uses = [
            ref
            for ref in lists.identifiers.get(name.text, ())
            if ref.start_byte >= container.end_byte
            and lists.scope(ref, name.text) == scope
            and _displayed(_container(ref))
        ]
        if uses:
            return any(not _guarded(ref, name.text, lists) for ref in uses)
    if _displayed(container):
        return True
    pending = [call.child_by_field_name("arguments")]
    while pending:
        node = pending.pop()
        if node.type in {"jsx_element", "jsx_self_closing_element"}:
            return True
        pending.extend(node.named_children)
    return False


class ReactEmptyState(Rule):
    """Array .map() without empty state handling."""

    id = "react-empty-state"
    description = "Suggests adding empty state handling for array.map() in JSX"
    severity = Severity.INFO
    events = [HookEvent.PRE_TOOL_USE]
    pack = "react"
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        path = context.file_path or ""
        if context.tool_name not in {"Write", "Edit"} or not path.endswith((".tsx", ".jsx")):
            return []
        content = context.proposed_content
        if not content or "map" not in content:
            return []

        root = jsx_root(content, Path(path).suffix)
        if root.has_error:
            while not (root.is_error or root.is_missing):
                root = next(child for child in root.children if child.has_error)
            context.analysis.diagnostics.append(
                AnalysisDiagnostic(
                    self.id,
                    path,
                    context.analysis.snapshot,
                    "skipped",
                    "JSX syntax error",
                    root.start_point.row + 1,
                )
            )
            return []

        lists = Lists(root)
        return [
            Violation(
                rule_id=self.id,
                message=".map() without empty state handling",
                severity=self.severity,
                file_path=path,
                line=method.start_point.row + 1,
                suggestion="Check the length of the displayed list after filtering and render a fallback when empty.",
            )
            for method, target in lists.calls
            if _needs_fallback(method, target, lists)
        ]
