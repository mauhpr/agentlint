"""Rule: form inputs without labels or aria-label (WCAG 1.3.1)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.frontend._helpers import is_frontend_file
from agentlint.packs.frontend.markup import Markup

_FORM_ELEMENTS = {"input", "select", "textarea"}
_LABELABLE = _FORM_ELEMENTS | {"button", "meter", "output", "progress"}
_SKIP_TYPES = {"hidden", "submit", "button"}


@dataclass
class _Label:
    target: str | None
    controls: list[int] = field(default_factory=list)
    named: bool = False
    valid: bool = True


class _Form(Markup):
    """Associate one named label with one control, using document order."""

    def __init__(self):
        super().__init__()
        self.controls: list[tuple[str, dict[str, str], int]] = []
        self.labels: list[_Label] = []
        self.open_labels: list[_Label] = []
        self.inside: list[str] = []

    def visit(self, tag, attrs, line, node, scope):
        # aria-hidden and negative tab order can still leave a focusable field.
        # Templates and closed dialogs need names when mounted or opened.
        if scope is not None:
            return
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
        if self.scope is None and self.open_labels and not self.inside and data.strip():
            self.open_labels[-1].named = True

    def end(self, tag):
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


class A11yFormLabels(Rule):
    """Form inputs without labels or aria-label (WCAG 1.3.1)."""

    id = "a11y-form-labels"
    description = "Ensures form inputs have associated labels"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "frontend"
    tool_names = ("Write", "Edit")
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []
        if not is_frontend_file(context.file_path):
            return []

        content = context.proposed_content
        if not content:
            return []

        form = _Form()
        form.read(content, context.file_path, context.analysis, self.id)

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
