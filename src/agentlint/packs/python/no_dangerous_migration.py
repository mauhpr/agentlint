"""Rule: detect risky Alembic migration operations.

Operations are evaluated in the context of their enclosing function — most
``op.drop_*`` calls inside ``def downgrade()`` are the intentional inverse
of the upgrade and should not be flagged. The rule still warns when an
``upgrade()`` performs an irreversible operation without a corresponding
``downgrade()`` body, but does not double-fire on the downgrade itself.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_WRITE_TOOLS = {"Write", "Edit"}

_DEFAULT_MIGRATION_MARKERS = {"migration", "alembic", "versions"}

_DROP_TABLE_RE = re.compile(r"\bop\.drop_table\s*\(")
_DROP_COLUMN_RE = re.compile(r"\bop\.drop_column\s*\(")
_ALTER_NULLABLE_RE = re.compile(r"\bop\.alter_column\s*\([^)]*nullable\s*=\s*False", re.DOTALL)
_DATETIME_NO_TZ_RE = re.compile(r"\bsa\.DateTime\b(?![^)]*timezone\s*=\s*True)")


def _is_migration_file(file_path: str, migration_paths: list[str]) -> bool:
    lower = file_path.lower()
    markers = set(migration_paths) if migration_paths else _DEFAULT_MIGRATION_MARKERS
    return any(marker in lower for marker in markers)


_WARNINGS = {
    "drop_table": (
        "op.drop_table() in upgrade() without a matching op.create_table() in downgrade()",
        "Check that the downgrade recreates the same table and schema.",
    ),
    "drop_column": (
        "op.drop_column() in upgrade() is destructive and hard to reverse",
        "Consider a two-step migration. Deprecate the column before dropping it.",
    ),
    "alter_column": (
        "op.alter_column() with nullable=False may fail on existing NULLs",
        "Add a data migration to fill NULLs before setting nullable=False.",
    ),
    "datetime": (
        "sa.DateTime without timezone=True",
        "Use sa.DateTime(timezone=True) to store timezone-aware datetimes.",
    ),
}


def _fallback_findings(content: str) -> Iterator[tuple[int, str]]:
    """Preserve whole-file checks for broken migrations and incomplete edits."""
    for name, pattern in (
        ("drop_table", _DROP_TABLE_RE),
        ("drop_column", _DROP_COLUMN_RE),
        ("alter_column", _ALTER_NULLABLE_RE),
        ("datetime", _DATETIME_NO_TZ_RE),
    ):
        for match in pattern.finditer(content):
            yield content.count("\n", 0, match.start()) + 1, name


def _member(node: ast.AST, owner: str) -> str | None:
    match node:
        case ast.Attribute(value=ast.Name(id=name) | ast.Attribute(attr=name), attr=attr) if (
            name == owner
        ):
            return attr
    return None


def _has_flag(call: ast.Call, name: str, value: bool) -> bool:
    return any(
        kw.arg == name and isinstance(kw.value, ast.Constant) and kw.value.value is value
        for kw in call.keywords
    )


def _table_key(call: ast.Call) -> tuple[str, str | None] | None:
    """Only literal identifiers establish that the rollback recreates this table."""
    kwargs = {kw.arg: kw.value for kw in call.keywords}
    name = call.args[0] if call.args else kwargs.get("table_name")
    schema = kwargs.get("schema")
    if None in kwargs or not isinstance(name, ast.Constant) or not isinstance(name.value, str):
        return None
    if schema is None or isinstance(schema, ast.Constant) and schema.value is None:
        return name.value, None
    if isinstance(schema, ast.Constant) and isinstance(schema.value, str):
        return name.value, schema.value
    return None


def _migration_findings(tree: ast.Module) -> Iterator[tuple[int, str]]:
    functions = {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    upgrade: ast.AST | None = functions.get("upgrade")
    downgrade = functions.get("downgrade")
    restored = set()
    if downgrade:
        for stmt in downgrade.body:
            if isinstance(stmt, (ast.Raise, ast.Return)):
                break
            if not isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)):
                continue
            call = stmt.value
            if (
                isinstance(call, ast.Call)
                and _member(call.func, "op") == "create_table"
                and (key := _table_key(call))
            ):
                restored.add(key)
    elif not upgrade:
        # Standalone operations and snippets have no Alembic function wrappers.
        upgrade = tree

    if upgrade:
        for node in ast.walk(upgrade):
            if not isinstance(node, ast.Call):
                continue
            name = _member(node.func, "op")
            if (
                name == "drop_column"
                or (name == "drop_table" and _table_key(node) not in restored)
                or (name == "alter_column" and _has_flag(node, "nullable", False))
            ):
                yield node.lineno, name

    # Schema types may appear anywhere, including as an uncalled sa.DateTime.
    aware = {
        node.func
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and _has_flag(node, "timezone", True)
    }
    for node in ast.walk(tree):
        if _member(node, "sa") == "DateTime" and node not in aware:
            yield node.lineno, "datetime"


class NoDangerousMigration(Rule):
    """Detect risky Alembic migration operations."""

    id = "no-dangerous-migration"
    description = "Warns about dangerous database migration operations"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "python"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in _WRITE_TOOLS:
            return []

        file_path = context.file_path
        if not file_path or not file_path.endswith(".py"):
            return []

        migration_paths = get_rule_setting(context.config, self.id, "migration_paths", [])
        if not _is_migration_file(context.relative_file_path or file_path, migration_paths):
            return []

        content = (
            context.file_content
            if context.file_content is not None
            else context.tool_input.get("content", "")
        )
        if not content:
            return []

        require_timezone = get_rule_setting(context.config, self.id, "require_timezone", True)
        violations: list[Violation] = []

        tree = context.analysis.python_tree(content, self.id, file_path, status="partial")
        findings = _migration_findings(tree) if tree is not None else _fallback_findings(content)
        for line, kind in sorted(findings):
            if kind == "datetime" and not require_timezone:
                continue
            message, suggestion = _WARNINGS[kind]
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=message,
                    severity=self.severity,
                    file_path=file_path,
                    line=line,
                    suggestion=suggestion,
                )
            )
        return violations
