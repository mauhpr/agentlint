"""Rule: array .map() without empty state handling."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentlint.core.analysis import Certainty, VerifiedFact
from agentlint.core.markup import jsx_attributes, statically_hidden
from agentlint.core.script import FUNCTIONS, ScriptFacts, reference
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.react.list_props import local_arguments
from agentlint.utils.syntax import expression, operator, required_tests

if TYPE_CHECKING:
    from tree_sitter import Node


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


def _first_code(node: Node) -> Node | None:
    return next((c for c in node.named_children if c.type != "comment"), None)


def _visible_tag(tag: Node, length: bytes | None) -> bool:
    if statically_hidden(jsx_attributes(tag)):
        return False
    for attr in tag.named_children:
        if attr.type != "jsx_attribute" or attr.named_child_count != 2:
            continue
        name = attr.named_child(0).text
        value = attr.named_child(1)
        if name not in {b"style", b"hidden"} or value.type != "jsx_expression":
            continue
        if not (child := _first_code(value)):
            continue
        test = expression(child)
        if name == b"style":
            if test.type == "object" and any(
                c.type == "pair"
                and c.child_by_field_name("key").text.strip(b"'\"") == b"display"
                and c.child_by_field_name("value").text in {b'"none"', b"'none'"}
                for c in test.named_children
            ):
                return False
        elif test.type not in {"false", "null", "undefined"} and (
            length is None or not _nonempty_branch(test, True, length)
        ):
            # On an empty list, hidden={items.length > 0} is guaranteed
            # false. An unrelated predicate can still hide the message.
            return False
    return True


def _visible_value(
    node: Node, length: bytes | None, *, intentional: bool = False, depth: int = 0
) -> bool:
    """Check visible markup. An explicit empty return remains an intentional guard."""
    if depth > 32:
        return False
    value = expression(node)
    if value.type in {"false", "true", "null", "undefined"}:
        return intentional
    pending = [value]
    while pending:
        child = pending.pop()
        if child.type == "jsx_expression":
            pending.extend(expression(c) for c in child.named_children if c.type != "comment")
            continue
        if child.type in {"false", "true", "null", "undefined"}:
            continue
        if child.type == "ternary_expression":
            condition = child.child_by_field_name("condition")
            visible_on_empty = all(
                (length is not None and _nonempty_branch(condition, branch, length))
                or _visible_value(child.child_by_field_name(field), length, depth=depth + 1)
                for branch, field in ((True, "consequence"), (False, "alternative"))
            )
            if visible_on_empty:
                return True
            continue
        if child.type == "binary_expression" and (op := operator(child)) in {b"&&", b"||"}:
            left = expression(child.child_by_field_name("left"))
            if (length is not None and _nonempty_branch(left, op == b"||", length)) or (
                left.type == ("true" if op == b"&&" else "false")
            ):
                pending.append(expression(child.child_by_field_name("right")))
            continue
        if child.type not in {"jsx_element", "jsx_self_closing_element"}:
            return True
        tag = child.child_by_field_name("open_tag") or child
        if not _visible_tag(tag, length):
            continue
        name = tag.child_by_field_name("name")
        if child.type == "jsx_self_closing_element" or (name and name.text[:1].isupper()):
            return True
        pending.extend(
            c
            for c in child.named_children
            if c.type not in {"jsx_opening_element", "jsx_closing_element"}
            and (c.type != "jsx_text" or c.text.strip())
        )
    return False


def _fallback(node: Node, length: bytes) -> bool:
    """An adjacent empty indicator may render alongside the list in the same element."""
    if node.type == "jsx_element":
        return _visible_tag(node.child_by_field_name("open_tag"), length) and any(
            _fallback(c, length) for c in node.named_children if c.type == "jsx_expression"
        )
    if node.type != "jsx_expression" or not node.named_child_count:
        return False
    content = _first_code(node)
    if not content:
        return False
    expr = expression(content)
    if expr.type == "ternary_expression":
        condition = expr.child_by_field_name("condition")
        return any(
            _nonempty_branch(condition, selected, length)
            and _visible_value(expr.child_by_field_name(fallback), length)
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
        and _visible_value(value, length)
    )


def _returns(node: Node, length: bytes) -> bool:
    if node.type == "else_clause":
        node = _first_code(node)
    if node.type == "statement_block":
        node = next((c for c in node.named_children if c.type == "return_statement"), None)
    if not node or node.type != "return_statement":
        return False
    value = _first_code(node)
    return not value or _visible_value(value, length, intentional=True)


def _guarded(method: Node, name: bytes | None, lists: ScriptFacts) -> bool:
    if not name:
        return False
    length = name + b".length"
    base = name.partition(b".")[0]
    binding = lists.scope(method, base)
    last_change = max(
        (i for i in lists.changes(binding, base) if i < method.start_byte), default=-1
    )
    child = method
    while (parent := child.parent) and parent.type not in FUNCTIONS:
        if parent.type in {"if_statement", "ternary_expression"}:
            positive = child == parent.child_by_field_name("consequence")
            if (
                positive or child == parent.child_by_field_name("alternative")
            ) and _nonempty_branch(parent.child_by_field_name("condition"), positive, length):
                other = parent.child_by_field_name("alternative" if positive else "consequence")
                if parent.type == "ternary_expression":
                    if _visible_value(other, length, intentional=True):
                        return True
                else:
                    following = parent.next_named_sibling
                    while following and following.type == "comment":
                        following = following.next_named_sibling
                    if not other and following and following.type == "return_statement":
                        other = following
                    if not other or _returns(other, length):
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
                    and _nonempty_branch(stmt.child_by_field_name("condition"), False, length)
                    and _returns(stmt.child_by_field_name("consequence"), length)
                ):
                    return True
        if parent == binding or parent.start_byte <= last_change:
            break
        child = parent
    return False


def _always_returns(node: Node | None, depth: int = 0) -> bool:
    """Check simple callback paths without descending into nested functions."""
    if node is None or depth > 32:
        return False
    if node.type in {"statement_block", "else_clause"}:
        return any(_always_returns(c, depth + 1) for c in node.named_children)
    if node.type == "if_statement":
        return all(
            _always_returns(node.child_by_field_name(key), depth + 1)
            for key in ("consequence", "alternative")
        )
    return node.type in {"return_statement", "throw_statement"}


def _callback_can_hide_rows(call: Node) -> bool:
    """An inline mapper can discard every row even after a length check."""
    args = call.child_by_field_name("arguments")
    callback = _first_code(args)
    if not callback:
        return False
    callback = expression(callback)
    if callback.type not in {"arrow_function", "function_expression"}:
        return False
    body = callback.child_by_field_name("body")
    if body.type == "statement_block" and not _always_returns(body):
        return True
    pending = [body]
    while pending:
        node = expression(pending.pop())
        if node.type in {"statement_block", "if_statement", "else_clause"}:
            pending.extend(
                c
                for c in node.named_children
                if c.type in {"return_statement", "if_statement", "statement_block", "else_clause"}
            )
        elif node.type == "return_statement":
            if not (value := _first_code(node)):
                return True
            pending.append(value)
        elif node.type == "ternary_expression":
            pending.extend(node.child_by_field_name(k) for k in ("consequence", "alternative"))
        elif operator(node) == b"&&" or not _visible_value(node, None):
            return True
    return False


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


def _covered(method: Node, source: Node, lists: ScriptFacts) -> bool:
    if lists.nonempty(source) or _guarded(method, reference(source), lists):
        return True
    arguments = local_arguments(source, lists)
    return bool(arguments) and all(_guarded(tag, name, lists) for tag, name in arguments)


def _renders_jsx(call: Node) -> bool:
    pending = [call.child_by_field_name("arguments")]
    while pending:
        node = pending.pop()
        if node.type in {"jsx_element", "jsx_self_closing_element"}:
            return True
        pending.extend(node.named_children)
    return False


def _assess(method: Node, target: Node, lists: ScriptFacts) -> tuple[Certainty, str] | None:
    call = method.parent.parent
    container = _container(call)
    uses = []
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
    if not uses and not _displayed(container) and not _renders_jsx(call):
        return None
    if _callback_can_hide_rows(call):
        return Certainty.POSSIBLE, "The .map() callback can hide every row"
    if uses and all(_guarded(ref, ref.text, lists) for ref in uses):
        return Certainty.VERIFIED, "A length check guards the displayed map result."
    if all(_covered(method, source, lists) for source in lists.sources(target)):
        return Certainty.VERIFIED, "The map input has a length guard or a nonempty source."
    return Certainty.POSSIBLE, ".map() without empty state handling"


class ReactEmptyState(Rule):
    """Array .map() without empty state handling."""

    id = "react-empty-state"
    description = "Suggests adding empty state handling for array.map() in JSX"
    severity = Severity.INFO
    events = [HookEvent.PRE_TOOL_USE]
    pack = "react"
    tool_names = ("Write", "Edit")
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        path = context.file_path or ""
        if context.tool_name not in self.tool_names or not path.endswith((".tsx", ".jsx")):
            return []
        content = context.proposed_content
        if not content or "map" not in content:
            return []

        root = context.analysis.syntax_root(content, self.id, path, language="JSX", fragment=True)
        if root is None:
            return []
        lists = context.analysis.script_facts(root)
        findings = []
        for method, target in lists.calls:
            assessment = _assess(method, target, lists)
            if assessment is None:
                continue
            certainty, message = assessment
            if certainty is Certainty.VERIFIED:
                if context.analysis.snapshot == "after":
                    context.analysis.verified.append(
                        VerifiedFact(self.id, path, "after", message, method.start_point.row + 1)
                    )
                continue
            findings.append(
                Violation(
                    rule_id=self.id,
                    message=message,
                    certainty=certainty,
                    severity=self.severity,
                    file_path=path,
                    line=method.start_point.row + 1,
                    suggestion="Check the length of the displayed list after filtering and render a fallback when empty.",
                )
            )
        return findings
