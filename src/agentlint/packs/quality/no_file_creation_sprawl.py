"""Rule: warn when too many new files are created in a single session.

Encourages extending existing files rather than creating sprawl.
Tracks files created via session_state.

Files under common categories that legitimately proliferate (tests, docs,
migrations) are exempt by default so the counter reflects real source-file
sprawl rather than routine test/doc additions. Configure via the rule's
``exempt_paths`` key.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.project_tests import project_of
from agentlint.session import workspace_dir

_DEFAULT_MAX_NEW_FILES = 10

# Path fragments whose presence in a created file's path means the file
# does not count toward the sprawl threshold. Matched as substrings so
# nested locations (e.g. ``backend/tests/foo_test.py``) work correctly.
_DEFAULT_EXEMPT_PATHS: tuple[str, ...] = (
    "tests/",
    "test/",
    "docs/",
    "alembic/versions/",
    "migrations/versions/",
    "spec/",
    "__tests__/",
)


def _is_exempt(file_path: str, exempt_paths: list[str]) -> bool:
    """Return True if file_path falls under any exempt path fragment."""
    normalised = file_path.replace("\\", "/")
    return any(fragment and fragment in normalised for fragment in exempt_paths)


def creation_summary(state: dict, root: str) -> dict | None:
    """Expose aggregate session totals and only this worktree's paths."""
    window = state.get("_creation_windows", {}).get(root)
    if not window:
        return None
    return {
        **window,
        "worktree": root,
        "worktree_count": sum(window["projects"].values()),
        "session_count": len(state["files_created"]),
        "started_at": state["_creation_start"],
        "last_at": state["_creation_last"],
    }


def describe_creations(summary: dict) -> str:
    recent = ", ".join(repr(p) for p in summary["recent_paths"])
    return (
        f"{summary['session_count']} new files this session (max {summary['limit']}) "
        f"from {summary['started_at'] or 'an earlier session event'} to {summary['last_at']}. "
        f"{summary['worktree_count']} in this worktree ({summary['worktree']!r}). "
        f"Most recent here: {recent}."
    )


class NoFileCreationSprawl(Rule):
    id = "no-file-creation-sprawl"
    description = "Warns when too many new files are created in a session"
    severity = Severity.WARNING
    events = [HookEvent.POST_TOOL_USE]
    pack = "quality"
    tool_names = ("Write",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        # Only trigger for new files (no file_content_before means it didn't exist)
        if context.file_content_before is not None or context.file_move:
            return []

        file_path = context.file_path
        if not file_path:
            return []

        rule_config = context.config.get(self.id, {})
        max_new = rule_config.get("max_new_files", _DEFAULT_MAX_NEW_FILES)
        # Defaults + user-supplied exemptions. The user list extends, not
        # replaces, the defaults so common cases stay covered.
        extra_exempt: list[str] = rule_config.get("exempt_paths", [])
        exempt_paths = list(_DEFAULT_EXEMPT_PATHS) + extra_exempt

        # Files in exempt categories never enter the counter. This means
        # later changing the config will not retroactively count earlier
        # files, but that's preferable to surprise re-fires mid-session.
        if _is_exempt(file_path, exempt_paths):
            return []

        state = context.session_state
        created = state.setdefault("files_created", [])
        path = Path(context.working_directory or context.project_dir, file_path).resolve()
        if str(path) in created or file_path in created:
            return []

        root = workspace_dir(context.project_dir, str(path.parent))
        projects = context.config.get("_evidence", {}).get("_projects", [])
        project = project_of(str(path), root, projects)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        # Preserve an older session's total without inventing a start time.
        state.setdefault("_creation_start", None if created else now)
        state["_creation_last"] = now
        created.append(str(path))
        window = state.setdefault("_creation_windows", {}).setdefault(
            root, {"projects": {}, "recent_paths": []}
        )
        window["limit"] = max_new
        counts = window["projects"]
        counts[project] = counts.get(project, 0) + 1
        relative = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
        window["recent_paths"] = [*window["recent_paths"][-2:], relative]

        # A distributed session can cross the overall limit before any one
        # worktree or package does. Report each crossing once.
        if max_new + 1 not in (len(created), sum(counts.values()), counts[project]):
            return []
        summary = creation_summary(state, root)
        assert summary is not None
        label = project if project != "." else "worktree root"
        return [
            Violation(
                rule_id=self.id,
                message=f"{describe_creations(summary)} {counts[project]} in project {label}.",
                severity=self.severity,
                file_path=file_path,
                suggestion="Review related files together. Inspect project counts with agentlint status --diagnostics.",
            )
        ]
