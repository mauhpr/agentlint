"""Rule: warn when a file exceeds a configurable line-count limit."""

from __future__ import annotations

import json
from pathlib import PurePath

from agentlint.config import get_rule_setting
from agentlint.core.analysis import Certainty
from agentlint.core.models import SizeMeasurement
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import exempt_test_file

_DEFAULT_LIMIT = 500


class MaxFileSize(Rule):
    """Warn when a written/edited file exceeds a line-count threshold."""

    id = "max-file-size"
    description = "Warns before Write/Edit exceeds a line-count limit, with post-write fallback"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE]
    pack = "universal"
    tool_names = ("Write", "Edit")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        content = context.file_content
        if content is None:
            return []

        rule_config = context.config.get(self.id, {})
        native_roots = get_rule_setting(context.config, self.id, "exempt_native_test_roots", False)
        if exempt_test_file(context.relative_file_path, rule_config, native_roots=native_roots):
            return []

        # JSON is structured data: pretty-printing a receipt must not turn it
        # into an oversized code module. Other rules still inspect its content.
        if (
            rule_config.get("exempt_json_data", True)
            and PurePath(context.file_path or "").suffix.lower() == ".json"
        ):
            try:
                json.loads(content)
            except (ValueError, RecursionError):
                pass
            else:
                return []

        limit = rule_config.get("limit", _DEFAULT_LIMIT)
        line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)

        if line_count > limit:
            # Don't fire on pre-existing large files — only when crossing the threshold
            before = context.file_move.before if context.file_move else context.file_content_before
            if isinstance(context.edit_counts, tuple):
                # A concurrent edit can make the preview stale. Verified hunks
                # establish the size immediately before this specific patch.
                added, removed = context.edit_counts
                if line_count - added + removed > limit:
                    return []
            elif before is not None:
                before_count = before.count("\n") + (
                    1 if before and not before.endswith("\n") else 0
                )
                if before_count > limit:
                    return []  # file was already over the limit before this edit

            over = line_count - limit
            return [
                Violation(
                    rule_id=self.id,
                    message=f"File has {line_count} lines (limit: {limit}, +{over} over)",
                    size=SizeMeasurement("lines", line_count, limit),
                    certainty=Certainty.CONFIRMED,
                    severity=self.severity,
                    file_path=context.file_path,
                    suggestion=f"Remove {over} line{'s' if over != 1 else ''} or split into smaller modules.",
                )
            ]

        return []
