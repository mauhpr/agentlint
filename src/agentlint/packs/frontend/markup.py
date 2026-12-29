"""Share native and JSX markup parsing across accessibility rules."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
from pathlib import Path

_VOID = frozenset(
    [
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    ]
)


def _style(attrs: dict[str, str]) -> dict[str, str]:
    style = {}
    for declaration in attrs.get("style", "").lower().split(";"):
        name, separator, value = declaration.partition(":")
        if separator:
            style[name.strip()] = value.strip()
    return style


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, object | None]] = []

    @property
    def scope(self):
        return self.stack[-1][1] if self.stack else None

    def hidden(self, tag, attrs):
        # Unresolved expressions may be visible. A CSS class name alone
        # reveals nothing about the element's actual display.
        return ("hidden" in attrs and not attrs["hidden"].startswith("{")) or _style(attrs).get(
            "display"
        ) == "none"

    def handle_endtag(self, tag):
        if tag not in _VOID:
            for i in range(len(self.stack) - 1, -1, -1):
                if self.stack[i][0] == tag:
                    if self.stack[i][1] is None:
                        self.end(tag)
                    del self.stack[i:]
                    break

    def end(self, tag):
        """Close a visible element."""

    def read(self, content: str, path: str) -> None:
        suffix = Path(path).suffix
        if suffix not in {".tsx", ".jsx"} or not _jsx(self, content, suffix):
            self.feed(content)
            self.close()

    def handle_starttag(self, tag, attrs):
        self.start(tag, {k: (v or "").strip() for k, v in attrs}, self.getpos()[0])

    def start(self, tag: str, attrs: dict[str, str], line: int, node=None) -> None:
        scope = object() if self.hidden(tag, attrs) else self.scope
        if tag not in _VOID:
            self.stack.append((tag, scope))
        self.visit(tag, attrs, line, node, scope)

    def visit(self, tag, attrs, line, node, scope):
        raise NotImplementedError


def _jsx_value(node) -> str:
    if node.type == "jsx_expression":
        children = [c for c in node.named_children if c.type != "comment"]
        if not children or children[0].type in {"null", "false", "true", "undefined"}:
            return ""
        node = children[0]
        if node.type != "string":
            return "{" + node.text.decode() + "}"
    return unescape(node.text[1:-1].decode()).strip()


def _jsx(form: Markup, source: str, suffix: str) -> bool:
    """Feed JSX tags and label text only. JavaScript strings and comments are data."""
    from tree_sitter import Parser

    from agentlint.utils.syntax import language

    parser = Parser(language(suffix))
    root = parser.parse(source.encode()).root_node
    if root.has_error and source.lstrip().startswith("<"):
        # Adjacent JSX siblings in an edit fragment need a containing element.
        root = parser.parse(b"<>" + source.encode() + b"</>").root_node
    if root.has_error:
        return False
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in {"jsx_opening_element", "jsx_closing_element", "jsx_self_closing_element"}:
            name = node.child_by_field_name("name")
            if name is None:
                continue
            tag = name.text.decode()
            if node.type != "jsx_closing_element":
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
                    attrs[key] = _jsx_value(value)
                form.start(tag, attrs, node.start_point.row + 1, node)
            if node.type != "jsx_opening_element":
                form.handle_endtag(tag)
        elif node.type == "jsx_text":
            form.handle_data(unescape(node.text.decode()))
        elif node.type == "jsx_expression" and b"<" not in node.text:
            form.handle_data(_jsx_value(node))
        else:
            pending.extend(reversed(node.named_children))
    return True
