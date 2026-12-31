"""Share native and JSX markup parsing across accessibility rules."""

from __future__ import annotations

from html import unescape
from html.parser import HTMLParser
from pathlib import Path

from agentlint.core.markup import jsx_attributes, jsx_value, statically_hidden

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


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack: list[tuple[str, object | None]] = []

    @property
    def scope(self):
        return self.stack[-1][1] if self.stack else None

    def hidden(self, tag, attrs):
        return statically_hidden(attrs)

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

    def read(self, content: str, path: str, analysis, rule_id: str) -> None:
        suffix = Path(path).suffix
        if suffix in {".tsx", ".jsx"}:
            root = analysis.syntax_root(content, rule_id, path, language="JSX", fragment=True)
            if root is not None:
                _jsx(self, root)
                return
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


def _jsx(form: Markup, root) -> None:
    """Feed JSX tags and label text only. JavaScript strings and comments are data."""
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in {"jsx_opening_element", "jsx_closing_element", "jsx_self_closing_element"}:
            name = node.child_by_field_name("name")
            if name is None:
                continue
            tag = name.text.decode()
            if node.type != "jsx_closing_element":
                attrs = jsx_attributes(node)
                form.start(tag, attrs, node.start_point.row + 1, node)
            if node.type != "jsx_opening_element":
                form.handle_endtag(tag)
        elif node.type == "jsx_text":
            form.handle_data(unescape(node.text.decode()))
        elif node.type == "jsx_expression" and b"<" not in node.text:
            form.handle_data(jsx_value(node))
        else:
            pending.extend(reversed(node.named_children))
