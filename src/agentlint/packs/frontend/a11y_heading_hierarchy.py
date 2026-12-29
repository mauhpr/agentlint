"""Rule: heading structure issues."""

from __future__ import annotations

import re
from collections import defaultdict

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.frontend._helpers import _WRITE_TOOLS, is_frontend_file
from agentlint.packs.frontend.markup import Markup, _style


def _jsx_context(node):
    """Different returns and opposite arms of a conditional cannot render together."""
    choices = []
    while node is not None and node.parent is not None:
        parent = node.parent
        if parent.type in {"return_statement", "arrow_function"}:
            return parent.start_byte, tuple(choices)
        if parent.type == "ternary_expression":
            choices.append((parent.start_byte, node.start_byte))
        node = parent
    return None, tuple(choices)


class _Headings(Markup):
    def __init__(self):
        super().__init__()

        self.outlines = defaultdict(dict)
        self.headings = []

    def hidden(self, tag, attrs):
        # Inactive screens still get a complete, independent outline.
        return (
            tag == "template"
            or tag == "dialog"
            and "open" not in attrs
            or attrs.get("aria-hidden", "").lower() == "true"
            or super().hidden(tag, attrs)
            or _style(attrs).get("visibility") == "hidden"
        )

    def visit(self, tag, attrs, line, node, scope):
        if not re.fullmatch(r"h[1-6]", tag):
            return
        component, choices = _jsx_context(node)
        outline = self.outlines[scope, component]
        active = dict(choices)
        compatible = [
            value
            for path, value in outline.items()
            if all(active.get(key, branch) == branch for key, branch in path)
        ]
        level = int(tag[1])
        count = max((entry[2] for entry in compatible), default=0) + (level == 1)
        previous = max(compatible)[1] if compatible else None
        self.headings.append((level, line, count, previous))
        outline[choices] = (len(self.headings), level, count)


class A11yHeadingHierarchy(Rule):
    """Heading structure issues — multiple h1 or skipped levels."""

    id = "a11y-heading-hierarchy"
    description = "Ensures proper heading hierarchy"
    severity = Severity.INFO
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

        max_h1 = get_rule_setting(context.config, self.id, "max_h1", 1)
        violations: list[Violation] = []
        parser = _Headings()
        parser.read(content, context.file_path)
        for level, ln, count, previous in parser.headings:
            if level == 1 and count > max_h1:
                violations.append(
                    Violation(
                        rule_id=self.id,
                        message=f"Multiple <h1> tags (max {max_h1})",
                        severity=self.severity,
                        file_path=context.file_path,
                        line=ln,
                        suggestion="Use only one <h1> per visible screen.",
                    )
                )
            if previous and level > previous + 1:
                violations.append(
                    Violation(
                        rule_id=self.id,
                        message=f"Skipped heading level: h{previous} to h{level}",
                        severity=self.severity,
                        file_path=context.file_path,
                        line=ln,
                        suggestion=f"Add an <h{previous + 1}> between <h{previous}> and <h{level}>.",
                    )
                )

        return violations
