"""Rule: warn when a single Write/Edit produces a large diff.

Forces the agent to work in smaller, reviewable chunks. Uses
file_content_before (cached by PreToolUse) to compute diff size.

Test files and non-code files (.md, .yml, etc.) are exempt by default —
tests are inherently verbose, and config/prompt files are often large
single-write documents.
"""

from __future__ import annotations

import os

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import CODE_EXTENSIONS, exempt_test_file

_DEFAULT_MAX_ADDED = 200
_DEFAULT_MAX_REMOVED = 100

# Default migration directory fragments. A migration is a single
# conceptual unit even when it generates a 200+ line file; splitting
# it into smaller files reduces reviewability rather than improving it.
_DEFAULT_MIGRATION_PATHS: tuple[str, ...] = (
    "alembic/versions/",
    "migrations/versions/",
    "db/migrate/",
)


def _is_migration_file(file_path: str, migration_paths: list[str]) -> bool:
    """Return True if ``file_path`` falls under any migration path fragment."""
    normalised = file_path.replace("\\", "/")
    return any(fragment and fragment in normalised for fragment in migration_paths)


class NoLargeDiff(Rule):
    id = "no-large-diff"
    description = "Warns when an edit or Git comparison adds or removes too many lines per file"
    severity = Severity.WARNING
    events = [HookEvent.POST_TOOL_USE]
    pack = "quality"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in ("Write", "Edit"):
            return []

        content_after = context.file_content
        content_before = context.file_content_before

        if content_after is None:
            return []

        rule_config = context.config.get(self.id, {})

        # Exempt non-code files — .md, .yml, .json, etc. are often large single-write documents
        if context.file_path:
            extensions = rule_config.get("extensions", CODE_EXTENSIONS)
            ext = os.path.splitext(context.file_path)[1]
            if (ext or "extensions" in rule_config) and ext not in extensions:
                context.analysis.skipped_rules[self.id] = (
                    "exempt" if "extensions" in rule_config else "unsupported"
                )
                return []

        # Exempt test files — comprehensive tests should not be penalized
        native_roots = get_rule_setting(context.config, self.id, "exempt_native_test_roots", False)
        if exempt_test_file(context.relative_file_path, rule_config, native_roots=native_roots):
            context.analysis.skipped_rules[self.id] = "exempt"
            return []

        # Exempt migrations — a 220-line Alembic migration is a single
        # conceptual unit. The same ``migration_paths`` key is honoured
        # by ``no_dangerous_migration`` (top-level + per-rule overrides).
        if context.file_path:
            migration_paths_global = (
                context.config.get("migration_paths", []) if context.config else []
            )
            migration_paths_rule = rule_config.get("migration_paths", [])
            migration_paths = (
                list(_DEFAULT_MIGRATION_PATHS)
                + list(migration_paths_global)
                + list(migration_paths_rule)
            )
            if _is_migration_file(context.file_path, migration_paths):
                context.analysis.skipped_rules[self.id] = "exempt"
                return []

        context.analysis.checked_rules.add(self.id)
        max_added = rule_config.get("max_lines_added", _DEFAULT_MAX_ADDED)
        max_removed = rule_config.get("max_lines_removed", _DEFAULT_MAX_REMOVED)

        move = context.file_move
        if move:
            # Charge removals to the old path and additions to the new one,
            # preserving each path's own policy and exemptions.
            added = move.added if context.file_path == move.destination else 0
            removed = move.removed if context.file_path == move.source else 0
            scope = "during a file move"
            limit_label = "max"
        elif context.diff_counts is not None:
            added, removed = context.diff_counts
            scope = "in this Git comparison"
            limit_label = "per-file total, max"
        else:
            scope = "in a single edit"
            limit_label = "max"
            lines_after = content_after.splitlines()
            lines_before = content_before.splitlines() if content_before else []

            added = max(0, len(lines_after) - len(lines_before))
            removed = max(0, len(lines_before) - len(lines_after))

        violations: list[Violation] = []
        stack_hint = (
            " For a stack, review each PR against its immediate parent."
            if context.diff_counts is not None
            else ""
        )

        if added > max_added:
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=f"{added} lines added {scope} ({limit_label} {max_added})",
                    severity=self.severity,
                    file_path=context.file_path,
                    suggestion=(
                        "Review the per-file total." + stack_hint
                        if stack_hint
                        else "Break into smaller, reviewable changes."
                    ),
                )
            )

        if removed > max_removed:
            deleting = not move and context.tool_input.get("patch_action") == "delete"
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=(
                        f"Deleting file removes {removed} lines (max {max_removed})"
                        if deleting
                        else f"{removed} lines removed {scope} ({limit_label} {max_removed})"
                    ),
                    severity=self.severity,
                    file_path=context.file_path,
                    operation="delete" if deleting else "update",
                    suggestion=(
                        "Verify the file is no longer needed and recovery is available."
                        if deleting
                        else "Review large deletions carefully before proceeding." + stack_hint
                    ),
                )
            )

        return violations
