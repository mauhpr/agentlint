"""One-hop evidence for a list passed to a file-private JSX component."""

from __future__ import annotations

from typing import TYPE_CHECKING

from agentlint.core.script import FUNCTIONS, REORDER, ScriptFacts
from agentlint.utils.syntax import expression

if TYPE_CHECKING:
    from tree_sitter import Node

_MAX_LOCAL_CALLS = 16


def _reorders_only(ref: Node) -> bool:
    member = ref.parent
    if (
        member.type != "member_expression"
        or member.child_by_field_name("property").text not in REORDER
    ):
        return False
    call = member.parent
    return (
        call.type == "call_expression"
        and call.parent.type == "expression_statement"
        and not call.child_by_field_name("arguments").named_child_count
    )


def _isolated_alias(ref: Node, lists: ScriptFacts) -> bool:
    """A simple alias used solely to reorder the array cannot remove a row."""
    decl = ref.parent
    if decl.type != "variable_declarator" or decl.child_by_field_name("value") != ref:
        return False
    alias = decl.child_by_field_name("name")
    kind = decl.parent.child_by_field_name("kind")
    if alias.type != "identifier" or not kind or kind.text != b"const":
        return False
    scope = lists.scope(alias, alias.text)
    return all(
        use == alias or lists.scope(use, alias.text) != scope or _reorders_only(use)
        for use in lists.identifiers[alias.text]
    )


def _stable(source: Node, allowed: set[Node], lists: ScriptFacts) -> bool:
    """Every reference to this binding must be accounted for, including aliases."""
    name = source.text
    binding = lists.scope(source, name)
    if not binding or binding.type not in FUNCTIONS or lists.changes(binding, name):
        return False
    for ref in lists.identifiers[name]:
        if ref in allowed or lists.scope(ref, name) != binding:
            continue
        parent = ref.parent
        if (
            parent.type == "member_expression"
            and parent.child_by_field_name("property").text == b"length"
        ):
            continue
        if not _isolated_alias(ref, lists):
            return False
    return True


def _spread_prop(spread: Node, prop: bytes, lists: ScriptFacts) -> Node | None:
    """Only resolve a single-use local const object without overrides or escapes."""
    ref = spread.named_child(0)
    if ref.type != "identifier" or len(lists.identifiers[ref.text]) != 2:
        return None
    obj = lists.initializer(ref)
    if not obj or obj.type != "object" or obj.named_child_count != 1:
        return None
    pair = obj.named_child(0)
    if pair.type == "shorthand_property_identifier" and pair.text == prop:
        return pair
    if pair.type == "pair" and pair.child_by_field_name("key").text == prop:
        return expression(pair.child_by_field_name("value"))
    return None


def _argument(tag: Node, prop: bytes, lists: ScriptFacts) -> Node | None:
    if tag.type != "jsx_self_closing_element" or tag.named_child_count != 2:
        return None
    attr = tag.named_child(1)
    if (
        attr.type == "jsx_attribute"
        and attr.named_child_count == 2
        and attr.named_child(0).text == prop
    ):
        attr = attr.named_child(1)
    if not attr or attr.type != "jsx_expression" or attr.named_child_count != 1:
        return None
    value = expression(attr.named_child(0))
    return _spread_prop(value, prop, lists) if value.type == "spread_element" else value


def local_arguments(target: Node, lists: ScriptFacts) -> list[tuple[Node, bytes]]:
    """Resolve all uses or none. A named export or indirect reference can escape."""
    if target.type != "identifier":
        return []
    prop = target.text
    owner = lists.scope(target, prop)
    if not owner or owner.type != "function_declaration" or owner.parent.type != "program":
        return []
    component = owner.child_by_field_name("name")
    params = owner.child_by_field_name("parameters")
    if not component or not component.text[:1].isupper() or params.named_child_count != 1:
        return []
    arg = params.named_child(0)
    pattern = arg.child_by_field_name("pattern") or arg
    if pattern.type != "object_pattern" or not any(
        c.type == "shorthand_property_identifier_pattern" and c.text == prop
        for c in pattern.named_children
    ):
        return []
    refs = lists.identifiers[component.text]
    if len(refs) - 1 > _MAX_LOCAL_CALLS:
        return []
    arguments = []
    uses = {target}
    for ref in refs:
        if ref == component:
            continue
        tag = ref.parent
        if lists.scope(ref, component.text) or tag.child_by_field_name("name") != ref:
            return []
        source = _argument(tag, prop, lists)
        if not source or source.type not in {"identifier", "shorthand_property_identifier"}:
            return []
        if lists.scope(source, source.text) != lists.scope(tag, source.text):
            return []
        arguments.append((tag, source.text))
        uses.add(source)
    if not arguments or not all(_stable(source, uses, lists) for source in uses):
        return []
    return arguments
