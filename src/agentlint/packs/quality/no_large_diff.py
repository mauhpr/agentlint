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
from agentlint.core.analysis import AnalysisDiagnostic, Certainty, VerifiedFact
from agentlint.core.models import SizeMeasurement
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import CODE_EXTENSIONS, exempt_test_file
from agentlint.utils.git import snapshot_counts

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
    tool_names = ("Write", "Edit")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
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

        max_added = rule_config.get("max_lines_added", _DEFAULT_MAX_ADDED)
        max_removed = rule_config.get("max_lines_removed", _DEFAULT_MAX_REMOVED)

        lower_bound = ""
        move = context.file_move
        if move and move.net_change is not None:
            context.analysis.diagnostics.append(
                AnalysisDiagnostic(
                    self.id,
                    context.file_path or "",
                    "edit",
                    "unknown",
                    "The move exceeds the local snapshot comparison budget. Only verified hunks and net line growth or loss are known.",
                )
            )
        if context.edit_counts == "unknown" or (
            not move
            and context.diff_counts is None
            and context.tool_name == "Edit"
            and content_before is None
            and context.edit_counts is None
        ):
            context.analysis.diagnostics.append(
                AnalysisDiagnostic(
                    self.id,
                    context.file_path or "",
                    "edit",
                    "unknown",
                    "The edit size is unknown because its snapshots or patch could not be verified.",
                )
            )
            if not move or (move.snapshot_counts is None and move.net_change is None):
                return []
        if move:
            # Charge removals to the old path and additions to the new one.
            # An unexpected loss between snapshots still deserves inspection.
            destination = context.file_path == move.destination
            size = (move.added if destination else move.removed) or 0
            threshold = max_added if destination else max_removed
            scope = "during a file move"
            if move.net_change is not None:
                minimum = move.net_change if destination else -move.net_change
                if minimum > threshold >= size:
                    size = minimum
                    lower_bound = "At least "
                    scope = "between move snapshots (net line change, may include concurrent edits)"
            elif move.snapshot_counts:
                observed = move.snapshot_counts[0 if destination else 1]
                if observed > threshold >= size:
                    size = observed
                    attribution = (
                        f"verified patch +{move.added} -{move.removed}"
                        if move.added is not None
                        else "patch size unknown"
                    )
                    scope = f"between move snapshots (may include concurrent edits, {attribution})"
            added, removed = (size, 0) if destination else (0, size)
            limit_label = "max"
        elif context.diff_counts is not None:
            added, removed = context.diff_counts
            scope = "in this Git comparison"
            limit_label = "per-file total, max"
        else:
            scope = "in a single edit"
            limit_label = "max"
            counts = context.edit_counts or snapshot_counts(content_before, content_after)
            if counts is None:
                context.analysis.diagnostics.append(
                    AnalysisDiagnostic(
                        self.id,
                        context.file_path or "",
                        "edit",
                        "unknown",
                        "The edit exceeds the local snapshot comparison budget.",
                    )
                )
                return []
            added, removed = counts

        context.analysis.checked_rules.add(self.id)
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
                    message=f"{lower_bound}{added} lines added {scope} ({limit_label} {max_added})",
                    size=SizeMeasurement("added", added, max_added),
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
                        else f"{lower_bound}{removed} lines removed {scope} ({limit_label} {max_removed})"
                    ),
                    severity=self.severity,
                    file_path=context.file_path,
                    operation="delete" if deleting else "update",
                    size=SizeMeasurement("removed", removed, max_removed),
                    suggestion=(
                        "Verify the file is no longer needed and recovery is available."
                        if deleting
                        else "Review large deletions carefully before proceeding." + stack_hint
                    ),
                )
            )

        measured = context.diff_counts is not None or isinstance(context.edit_counts, tuple)
        if measured and not violations and not (move and move.net_change is not None):
            context.analysis.verified.append(
                VerifiedFact(
                    self.id,
                    context.file_path or "",
                    context.analysis.snapshot,
                    f"+{added} -{removed} {scope}, within limits of +{max_added} -{max_removed}",
                )
            )
        elif measured:
            for violation in violations:
                violation.certainty = Certainty.CONFIRMED
        return violations
