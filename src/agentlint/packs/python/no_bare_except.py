"""Rule: detect bare except: clauses that swallow all exceptions."""

from __future__ import annotations

import ast
import re

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:", re.MULTILINE)


class NoBareExcept(Rule):
    """Detect bare except: that swallows SystemExit/KeyboardInterrupt."""

    id = "no-bare-except"
    description = "Prevents bare except: clauses that catch all exceptions"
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
        if not content or "except" not in content:
            return []

        allow_reraise = get_rule_setting(context.config, self.id, "allow_reraise", True)
        tree = context.analysis.python_tree(content, self.id, file_path, status="partial")
        if tree is None:
            # Retain a conservative check on unfinished code. A text match cannot
            # establish that a raise belongs to this handler.
            lines = [
                i for i, line in enumerate(content.splitlines(), 1) if _BARE_EXCEPT_RE.match(line)
            ]
        else:
            lines = sorted(
                handler.lineno
                for handler in ast.walk(tree)
                if isinstance(handler, ast.ExceptHandler)
                and handler.type is None
                and not (
                    allow_reraise
                    and isinstance(handler.body[-1], ast.Raise)
                    and handler.body[-1].exc is None
                )
            )
        return [
            Violation(
                rule_id=self.id,
                message="Bare except: catches SystemExit and KeyboardInterrupt",
                severity=self.severity,
                file_path=file_path,
                line=line,
                suggestion="Use 'except Exception:' instead of bare 'except:'.",
            )
            for line in lines
        ]
