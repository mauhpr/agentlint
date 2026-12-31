"""Rule: heading structure issues."""

from __future__ import annotations

import re
from collections import defaultdict

from agentlint.config import get_rule_setting
from agentlint.core.markup import inline_style
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.frontend._helpers import is_frontend_file
from agentlint.packs.frontend.markup import Markup
from agentlint.utils.syntax import operator, required_tests


def _jsx_context(node):
    """Keep returns separate and relate opposite tests of the same local flag."""
    choices = []
    while node is not None and node.parent is not None:
        parent = node.parent
        if parent.type in {"return_statement", "arrow_function"}:
            return parent.start_byte, tuple(choices)
        if parent.type == "ternary_expression":
            choices.append((parent.start_byte, node.start_byte))
            condition = parent.child_by_field_name("condition")
            selected = node == parent.child_by_field_name("consequence")
        elif (
            parent.type == "binary_expression"
            and node == parent.child_by_field_name("right")
            and (op := operator(parent)) in {b"&&", b"||"}
        ):
            condition = parent.child_by_field_name("left")
            selected = op == b"&&"
        else:
            node = parent
            continue
        choices.extend(
            (test.text, truth)
            for test, truth in required_tests(condition, selected)
            if test.type == "identifier"
        )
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
            or inline_style(attrs).get("visibility") == "hidden"
        )

    def visit(self, tag, attrs, line, node, scope):
        if not re.fullmatch(r"h[1-6]", tag):
            return
        component, choices = _jsx_context(node)
        outline = self.outlines[scope, component]
        active = dict(choices)
        compatible = [
            (path, value)
            for path, value in outline.items()
            if all(active.get(key, branch) == branch for key, branch in path)
        ]
        level = int(tag[1])
        # A shared heading applies to both alternatives. Never carry a
        # conditional count through it into the opposite branch.
        shared = outline.get((), (0, 0, 0))[2]
        branch = max((entry[2] for path, entry in compatible if path), default=0)
        previous = max((entry for _, entry in compatible), default=(0, None, 0))[1]
        self.headings.append((level, line, shared + branch + 1, previous))
        count = outline.get(choices, (0, 0, 0))[2]
        if level == 1:
            count = (branch if choices else shared) + 1
        outline[choices] = (len(self.headings), level, count)


class A11yHeadingHierarchy(Rule):
    """Heading structure issues — multiple h1 or skipped levels."""

    id = "a11y-heading-hierarchy"
    description = "Ensures proper heading hierarchy"
    severity = Severity.INFO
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

        max_h1 = get_rule_setting(context.config, self.id, "max_h1", 1)
        violations: list[Violation] = []
        parser = _Headings()
        parser.read(content, context.file_path, context.analysis, self.id)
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
