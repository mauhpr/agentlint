"""Rule: detect wildcard imports (from module import *)."""

from __future__ import annotations

import ast
import os
import re

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_WILDCARD_IMPORT_RE = re.compile(r"^\s*from\s+\S+\s+import\s+\*", re.MULTILINE)


class NoWildcardImport(Rule):
    """Detect from module import * statements."""

    id = "no-wildcard-import"
    description = "Prevents wildcard imports that pollute the namespace"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "python"
    tool_names = ("Write", "Edit")
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        file_path = context.file_path
        if not file_path or not file_path.endswith(".py"):
            return []

        content = context.proposed_content
        if not content or "import" not in content or "*" not in content:
            return []

        allow_in = get_rule_setting(context.config, self.id, "allow_in", ["__init__.py"])
        basename = os.path.basename(file_path)
        if basename in allow_in:
            return []

        tree = context.analysis.python_tree(content, self.id, file_path, status="partial")
        if tree is None:
            lines = [
                i
                for i, line in enumerate(content.splitlines(), 1)
                if _WILDCARD_IMPORT_RE.match(line)
            ]
        else:
            lines = sorted(
                node.lineno
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                and any(alias.name == "*" for alias in node.names)
            )
        return [
            Violation(
                rule_id=self.id,
                message="Wildcard import (from ... import *) pollutes namespace",
                severity=self.severity,
                file_path=file_path,
                line=line,
                suggestion="Import specific names instead of using import *.",
            )
            for line in lines
        ]
