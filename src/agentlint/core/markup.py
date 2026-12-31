"""Literal JSX attributes and visibility shared by React and HTML rules."""

from __future__ import annotations


def inline_style(attrs: dict[str, str]) -> dict[str, str]:
    style = {}
    for declaration in attrs.get("style", "").lower().split(";"):
        name, separator, value = declaration.partition(":")
        if separator:
            style[name.strip()] = value.strip()
    return style


def statically_hidden(attrs: dict[str, str]) -> bool:
    # Unresolved expressions may be visible. A CSS class name alone
    # reveals nothing about the element's actual display.
    return ("hidden" in attrs and not attrs["hidden"].startswith("{")) or inline_style(attrs).get(
        "display"
    ) == "none"


def jsx_value(node) -> str:
    if node.type == "jsx_expression":
        children = [c for c in node.named_children if c.type != "comment"]
        if not children or children[0].type in {"null", "false", "true", "undefined"}:
            return ""
        node = children[0]
        if node.type != "string":
            return "{" + node.text.decode() + "}"
    from html import unescape

    return unescape(node.text[1:-1].decode()).strip()


def jsx_attributes(node) -> dict[str, str]:
    """Read literal attributes consistently across JSX rules."""
    attrs = {}
    for attr in node.named_children:
        if attr.type != "jsx_attribute" or not attr.named_children:
            continue
        key = attr.named_children[0].text.decode().lower()
        if len(attr.named_children) == 1:
            attrs[key] = ""
            continue
        value = attr.named_children[1]
        if key in {"hidden", "aria-hidden", "open"} and value.type == "jsx_expression":
            expression = value.text[1:-1].strip()
            if expression == b"true" or (
                key == "aria-hidden" and expression in {b"'true'", b'"true"'}
            ):
                attrs[key] = "true"
            elif key == "open" and expression != b"false":
                attrs[key] = "dynamic"
            continue
        attrs[key] = jsx_value(value)
    return attrs
