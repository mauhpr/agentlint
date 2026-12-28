"""Rule: form inputs without labels or aria-label (WCAG 1.3.1)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser
from pathlib import Path

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.frontend._helpers import _WRITE_TOOLS, is_frontend_file

_FORM_ELEMENTS = {"input", "select", "textarea"}
_LABELABLE = _FORM_ELEMENTS | {"button", "meter", "output", "progress"}
_SKIP_TYPES = {"hidden", "submit", "button"}


@dataclass
class _Label:
    target: str | None
    controls: list[int] = field(default_factory=list)
    named: bool = False
    valid: bool = True


class _Form(HTMLParser):
    """Associate one named label with one control, using document order."""

    def __init__(self):
        super().__init__()
        self.controls: list[tuple[str, dict[str, str], int]] = []
        self.labels: list[_Label] = []
        self.open_labels: list[_Label] = []
        self.inside: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.start(tag, {k: (v or "").strip() for k, v in attrs}, self.getpos()[0])

    def start(self, tag: str, attrs: dict[str, str], line: int) -> None:
        if tag == "label":
            label = _Label(attrs.get("for", attrs.get("htmlfor")))
            if self.open_labels:
                self.open_labels[-1].valid = label.valid = False
            self.open_labels.append(label)
        elif tag in _LABELABLE and not (
            tag == "input" and attrs.get("type", "").lower() == "hidden"
        ):
            if self.open_labels:
                self.open_labels[-1].controls.append(len(self.controls))
            self.controls.append((tag, attrs, line))
        # Text inside an option or a textarea describes the value, not the field.
        if tag in (_LABELABLE - {"input"}) | {"script", "style"}:
            self.inside.append(tag)

    def handle_data(self, data):
        if self.open_labels and not self.inside and data.strip():
            self.open_labels[-1].named = True

    def handle_endtag(self, tag):
        if tag == "label" and self.open_labels:
            label = self.open_labels.pop()
            if label.named and label.valid and len(label.controls) <= 1:
                self.labels.append(label)
        elif self.inside and self.inside[-1] == tag:
            self.inside.pop()

    def unlabelled(self):
        ids = Counter(attrs["id"] for _, attrs, _ in self.controls if attrs.get("id"))
        implicit = set()
        explicit = set()
        for label in self.labels:
            if label.controls:
                index = label.controls[0]
                if label.target is None:
                    implicit.add(index)
                elif self.controls[index][1].get("id") == label.target:
                    explicit.add(label.target)
            elif label.target:
                explicit.add(label.target)

        for index, (tag, attrs, line) in enumerate(self.controls):
            if tag not in _FORM_ELEMENTS or attrs.get("type", "").lower() in _SKIP_TYPES:
                continue
            if attrs.get("aria-label") or attrs.get("aria-labelledby") or index in implicit:
                continue
            target = attrs.get("id")
            if not target or ids[target] != 1 or target not in explicit:
                yield tag, line


def _jsx_value(node) -> str:
    if node.type == "jsx_expression":
        children = [c for c in node.named_children if c.type != "comment"]
        if not children or children[0].type in {"null", "false", "true", "undefined"}:
            return ""
        node = children[0]
        if node.type != "string":
            return "{" + node.text.decode() + "}"
    return unescape(node.text[1:-1].decode()).strip()


def _jsx(form: _Form, source: str, suffix: str) -> bool:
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
                    if attr.type == "jsx_attribute" and len(attr.named_children) == 2:
                        key, value = attr.named_children
                        attrs[key.text.decode().lower()] = _jsx_value(value)
                form.start(tag, attrs, node.start_point.row + 1)
            if node.type != "jsx_opening_element":
                form.handle_endtag(tag)
        elif node.type == "jsx_text":
            form.handle_data(unescape(node.text.decode()))
        elif node.type == "jsx_expression" and b"<" not in node.text:
            form.handle_data(_jsx_value(node))
        else:
            pending.extend(reversed(node.named_children))
    return True


class A11yFormLabels(Rule):
    """Form inputs without labels or aria-label (WCAG 1.3.1)."""

    id = "a11y-form-labels"
    description = "Ensures form inputs have associated labels"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "frontend"
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in _WRITE_TOOLS:
            return []
        if not is_frontend_file(context.file_path):
            return []

        content = context.proposed_content
        if not content:
            return []

        suffix = Path(context.file_path).suffix
        form = _Form()
        if suffix not in {".tsx", ".jsx"} or not _jsx(form, content, suffix):
            form.feed(content)
            form.close()

        return [
            Violation(
                rule_id=self.id,
                message=f"<{tag}> without label or aria-label (WCAG 1.3.1)",
                severity=self.severity,
                file_path=context.file_path,
                line=line,
                suggestion="Add aria-label, aria-labelledby, or an associated <label> element.",
            )
            for tag, line in form.unlabelled()
        ]
