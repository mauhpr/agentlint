"""Tests for Python pack PreToolUse rules."""

from __future__ import annotations

from agentlint.models import HookEvent, RuleContext, Severity
from agentlint.packs.python.no_bare_except import NoBareExcept
from agentlint.packs.python.no_dangerous_migration import NoDangerousMigration
from agentlint.packs.python.no_sql_injection import NoSqlInjection
from agentlint.packs.python.no_unnecessary_async import NoUnnecessaryAsync
from agentlint.packs.python.no_unsafe_shell import NoUnsafeShell
from agentlint.packs.python.no_wildcard_import import NoWildcardImport


def _ctx(tool_name: str, tool_input: dict, config: dict | None = None) -> RuleContext:
    return RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name=tool_name,
        tool_input=tool_input,
        project_dir="/tmp/project",
        config=config or {},
    )


# ---------------------------------------------------------------------------
# NoSqlInjection
# ---------------------------------------------------------------------------


class TestNoSqlInjection:
    rule = NoSqlInjection()

    def test_detects_fstring_select(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'query = f"SELECT * FROM users WHERE id = {user_id}"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.ERROR
        assert "f-string" in violations[0].message

    def test_detects_fstring_insert(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": "query = f'INSERT INTO users VALUES ({name})'",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_format_sql(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": '"SELECT * FROM users WHERE id = {}".format(user_id)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert ".format()" in violations[0].message

    def test_detects_concat_sql(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'query = "SELECT * FROM users WHERE id = " + user_id',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert "concatenation" in violations[0].message

    def test_detects_percent_sql(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": '"SELECT * FROM users WHERE id = %s" % user_id',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert "% operator" in violations[0].message

    def test_skips_test_files(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "tests/test_db.py",
                "content": 'query = f"SELECT * FROM users WHERE id = {user_id}"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_sql_files(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "migrations/init.sql",
                "content": "SELECT * FROM users",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_comment_lines(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": '# query = f"SELECT * FROM users WHERE id = {user_id}"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_allows_parameterized_query(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'cursor.execute("SELECT * FROM users WHERE id = %s", (user_id,))',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_python_files(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/query.js",
                "content": 'f"SELECT * FROM users"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_write_tools(self):
        ctx = _ctx(
            "Read",
            {
                "file_path": "app/db.py",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_extra_keywords_config(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'query = f"MERGE INTO {table}"',
            },
            config={"extra_keywords": ["MERGE"]},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_fstring_delete(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'query = f"DELETE FROM users WHERE id = {uid}"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_fstring_update(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/db.py",
                "content": 'query = f"UPDATE users SET name = {name}"',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1


# ---------------------------------------------------------------------------
# NoBareExcept
# ---------------------------------------------------------------------------


class TestNoBareExcept:
    rule = NoBareExcept()

    def test_detects_bare_except(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "try:\n    risky()\nexcept:\n    log()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.WARNING

    def test_allows_except_exception(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "try:\n    risky()\nexcept Exception:\n    log()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_allows_bare_except_with_reraise(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "try:\n    risky()\nexcept:\n    log()\n    raise",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_detects_bare_except_with_reraise_disabled(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "try:\n    risky()\nexcept:\n    log()\n    raise",
            },
            config={"allow_reraise": False},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_indented_bare_except(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "def foo():\n    try:\n        risky()\n    except:\n        log()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_ignores_non_python(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.js",
                "content": "except:",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_write_tools(self):
        ctx = _ctx("Read", {"file_path": "app/handler.py"})
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_multiple_bare_excepts(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/handler.py",
                "content": "try:\n    a()\nexcept:\n    b()\ntry:\n    c()\nexcept:\n    d()",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 2


# ---------------------------------------------------------------------------
# NoUnsafeShell
# ---------------------------------------------------------------------------


class TestNoUnsafeShell:
    rule = NoUnsafeShell()

    def check(self, source, config=None):
        return self.rule.evaluate(
            _ctx("Write", {"file_path": "tests/test_shell.py", "content": source}, config)
        )

    def test_examples_are_data_but_real_calls_in_tests_still_block(self):
        source = '''
"""Example of os.system(command)."""
fixture = {"content": "subprocess.run(command, shell=True)"}
# subprocess.call(command, shell=True)
subprocess.run(["echo", "shell=True"], shell=False)
os.popen(command)
subprocess.run(build_command(), shell=True)
'''
        findings = self.check(source)
        assert [v.line for v in findings] == [6, 7]
        assert all(v.severity == Severity.ERROR for v in findings)

    def test_aliased_calls_and_multiline_arguments(self):
        source = """
import subprocess as proc
from os import popen as pipe
from subprocess import check_output
pipe(command)
proc.Popen(
    render(input),
    shell=True,
)
check_output(command, shell=True)
proc.run(["echo", command])
"""
        assert [v.line for v in self.check(source)] == [5, 6, 10]
        config = {"no-unsafe-shell": {"allow_shell_true": True}}
        assert [v.line for v in self.check(source, config)] == [5]

    def test_incomplete_edits_keep_text_checks_and_report_fallback(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app.py",
                "content": "os.popen(command)\nsubprocess.run(cmd, shell=True\n",
            },
        )
        assert len(self.rule.evaluate(ctx)) == 2
        (issue,) = ctx.analysis.diagnostics
        assert issue.rule_id == self.rule.id and issue.status == "partial"

    def test_explicitly_executed_python_string_keeps_shell_guard(self):
        source = 'code = "os.popen(command)"\nexec(code)\n'
        assert self.check(source)[0].severity == Severity.ERROR
        assert self.check('subprocess.run(["python", "-c", "os.system(command)"])')

    def test_explicit_shell_value_is_distinct_from_conditions_and_unrelated_calls(self):
        source = """
import os
import re
from os import path
re.compile("os.system(command)")
handlers[0]("os.system(command)")
subprocess.run(command, shell=False if active is True else False)
subprocess.run(command, shell=True if active else False)
subprocess.run(command, shell=enabled or True)
"""
        assert [v.line for v in self.check(source)] == [8, 9]

    def test_detects_os_level_shell_call(self):
        """Detects os-level shell execution functions."""
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'os.system("rm -rf /")',  # noqa: S605
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.ERROR

    def test_detects_os_popen(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'result = os.popen("ls")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_subprocess_shell_true(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'subprocess.run("ls -la", shell=True)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert "shell=True" in violations[0].message

    def test_detects_subprocess_call_shell_true(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'subprocess.call("echo hello", shell=True)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_detects_subprocess_popen_shell_true(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'subprocess.Popen("echo hello", shell=True)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1

    def test_allows_subprocess_list_args(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'subprocess.run(["ls", "-la"])',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_allows_shell_true_when_configured(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": 'subprocess.run("ls -la", shell=True)',
            },
            config={"allow_shell_true": True},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_skips_comment_lines(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.py",
                "content": '# os.popen("ls")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_python(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/deploy.sh",
                "content": 'os.popen("ls")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0


# ---------------------------------------------------------------------------
# NoDangerousMigration
# ---------------------------------------------------------------------------


class TestNoDangerousMigration:
    rule = NoDangerousMigration()

    def check(self, content):
        return self.rule.evaluate(
            _ctx("Write", {"file_path": "alembic/versions/r1.py", "content": content})
        )

    def test_text_about_operations_is_not_a_migration(self):
        source = '''
"""Never call op.drop_table("accounts") or sa.DateTime()."""
def upgrade():
    # op.drop_column("users", "email")
    log("op.alter_column('users', 'email', nullable=False)")
    note = "op.drop_table() in upgrade()"
'''
        assert self.check(source) == []

    def test_comments_and_a_different_table_cannot_prove_reversal(self):
        source = """
def upgrade():
    op.drop_table("users")
    op.drop_table(table_name="events", schema="billing")
    op.drop_table("logs")
def downgrade():
    # op.create_table("users")
    op.create_table("events", schema="archive")
    op.create_table("logs", sa.Column("id", sa.Integer))
"""
        assert [v.line for v in self.check(source)] == [3, 4]

    def test_real_arguments_with_nested_calls(self):
        source = """
def upgrade():
    op.alter_column("users", "email", existing_type=sa.String(120), nullable=False)
    op.alter_column("users", "name", comment="nullable=False", nullable=True)
    op.add_column("users", sa.Column("created", sa.DateTime(), comment="timezone=True"))
    op.add_column("users", sa.Column("edited", sa.DateTime(timezone=True)))
"""
        assert [v.line for v in self.check(source)] == [3, 5]

    def test_rollback_needs_an_identifiable_direct_create(self):
        source = """
def upgrade():
    op.drop_table(name)
    op.drop_table("users", schema=tenant)
    op.drop_table("logs")
    op.drop_table("events")
    op.drop_table("actions")
def downgrade():
    def unused():
        op.create_table("logs")
    op.create_table(name)
    op.create_table("users", schema=tenant)
    op.create_table("events", **options)
    saved = op.create_table("actions", schema=None)
    return saved
    op.create_table("events")
"""
        assert [v.line for v in self.check(source)] == [3, 4, 5, 6]

    def test_incomplete_source_still_gets_every_fallback_check(self):
        source = "def upgrade(\n    op.drop_table('t')\n    op.drop_column('u', 'v')\n    op.alter_column('u', 'v', nullable=False)\n    sa.DateTime()\n"
        assert [v.line for v in self.check(source)] == [2, 3, 4, 5]

    def test_detects_drop_table_without_create(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/001_drop_users.py",
                "content": 'def upgrade():\n    op.drop_table("users")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("drop_table" in v.message for v in violations)

    def test_allows_drop_table_with_create(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/001_rename.py",
                "content": 'def upgrade():\n    op.drop_table("old")\ndef downgrade():\n    op.create_table("old")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("drop_table" in v.message for v in violations)

    def test_detects_drop_column(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/002_remove_col.py",
                "content": 'def upgrade():\n    op.drop_column("users", "email")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("drop_column" in v.message for v in violations)

    def test_detects_alter_nullable_false(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "migration/003_strict.py",
                "content": 'op.alter_column("users", "name", nullable=False)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("nullable=False" in v.message for v in violations)

    def test_detects_datetime_without_timezone(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/004_add_ts.py",
                "content": 'sa.Column("created_at", sa.DateTime)',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("DateTime" in v.message for v in violations)

    def test_allows_datetime_with_timezone(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/004_add_ts.py",
                "content": 'sa.Column("created_at", sa.DateTime(timezone=True))',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("DateTime" in v.message for v in violations)

    def test_skips_non_migration_files(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/models.py",
                "content": 'op.drop_table("users")',
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_custom_migration_paths(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "db/changes/001.py",
                "content": 'op.drop_column("users", "name")',
            },
            config={"migration_paths": ["changes"]},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) >= 1

    def test_datetime_timezone_config_disabled(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/004.py",
                "content": 'sa.Column("ts", sa.DateTime)',
            },
            config={"require_timezone": False},
        )
        violations = self.rule.evaluate(ctx)
        assert not any("DateTime" in v.message for v in violations)


class TestNoDangerousMigrationScope:
    """v1.10.0: drop_* in downgrade() is the expected inverse, not destructive."""

    rule = NoDangerousMigration()

    def test_drop_column_in_downgrade_only_does_not_fire(self):
        # Symmetric migration: add_column in upgrade, drop_column in downgrade.
        # The drop_column lives in downgrade() and should NOT fire — that's
        # the user's reported false positive in v1.9.x.
        content = (
            "def upgrade():\n"
            '    op.add_column("users", sa.Column("nickname", sa.String()))\n'
            "\n"
            "def downgrade():\n"
            '    op.drop_column("users", "nickname")\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/005_add_nickname.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("drop_column" in v.message for v in violations)

    def test_drop_column_in_upgrade_still_fires(self):
        content = (
            'def upgrade():\n    op.drop_column("users", "email")\n\ndef downgrade():\n    pass\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/006_drop_email.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("drop_column" in v.message for v in violations)

    def test_drop_table_in_downgrade_only_does_not_fire(self):
        # Symmetric: create_table in upgrade, drop_table in downgrade.
        content = (
            "def upgrade():\n"
            '    op.create_table("audits", sa.Column("id", sa.Integer))\n'
            "\n"
            "def downgrade():\n"
            '    op.drop_table("audits")\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/007_audits.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("drop_table" in v.message for v in violations)

    def test_drop_table_in_upgrade_with_create_in_downgrade_passes(self):
        # Symmetric inverse — drop in upgrade, create in downgrade. Still
        # destructive in the forward direction but reversible.
        content = (
            "def upgrade():\n"
            '    op.drop_table("legacy")\n'
            "\n"
            "def downgrade():\n"
            '    op.create_table("legacy", sa.Column("id", sa.Integer))\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/008_drop_legacy.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        # Reversible: drop in upgrade, create in downgrade — should not fire.
        assert not any("drop_table" in v.message for v in violations)

    def test_drop_table_in_upgrade_without_downgrade_create_fires(self):
        content = 'def upgrade():\n    op.drop_table("legacy")\n\ndef downgrade():\n    pass\n'
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/009_drop_legacy.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("drop_table" in v.message for v in violations)

    def test_alter_nullable_false_in_downgrade_does_not_fire(self):
        content = (
            "def upgrade():\n"
            '    op.alter_column("users", "name", nullable=True)\n'
            "\n"
            "def downgrade():\n"
            '    op.alter_column("users", "name", nullable=False)\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/010_relax.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("nullable=False" in v.message for v in violations)

    def test_alter_nullable_false_in_upgrade_fires(self):
        content = (
            "def upgrade():\n"
            '    op.alter_column("users", "name", nullable=False)\n'
            "\n"
            "def downgrade():\n"
            "    pass\n"
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/011_strict.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("nullable=False" in v.message for v in violations)

    def test_docstring_mention_of_drop_column_does_not_fire(self):
        # A docstring referring to op.drop_column without an actual call
        # (no parentheses) must not fire — the regex requires `(` after
        # the function name, so prose mentions are ignored even when they
        # appear inside the upgrade() body.
        content = (
            "def upgrade():\n"
            '    """Renames the user table. Avoid op.drop_column on email here."""\n'
            "    op.rename_table('user', 'users')\n"
            "\n"
            "def downgrade():\n"
            "    pass\n"
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/012_rename.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert not any("drop_column" in v.message for v in violations)

    def test_malformed_migration_falls_back_to_whole_file(self):
        # Syntactically invalid Python — AST extraction returns None for
        # both upgrade and downgrade, and the rule falls back to whole-file
        # scanning so a real bug in a malformed file still gets surfaced.
        content = (
            "def upgrade(\n"  # syntax error
            '    op.drop_column("users", "email")\n'
        )
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/013_broken.py",
                "content": content,
            },
        )
        # Should not crash and should still fire.
        violations = self.rule.evaluate(ctx)
        assert any("drop_column" in v.message for v in violations)

    def test_top_level_drop_column_outside_function_falls_back(self):
        # Calls at module scope — neither upgrade() nor downgrade() defined.
        # The fallback path treats the whole file as upgrade and fires.
        content = 'op.drop_column("users", "email")\n'
        ctx = _ctx(
            "Write",
            {
                "file_path": "alembic/versions/014_module_scope.py",
                "content": content,
            },
        )
        violations = self.rule.evaluate(ctx)
        assert any("drop_column" in v.message for v in violations)


# ---------------------------------------------------------------------------
# NoWildcardImport
# ---------------------------------------------------------------------------


class TestNoWildcardImport:
    rule = NoWildcardImport()

    def test_detects_wildcard_import(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/utils.py",
                "content": "from os.path import *",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.WARNING

    def test_allows_specific_import(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/utils.py",
                "content": "from os.path import join, exists",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_allows_wildcard_in_init_py(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/__init__.py",
                "content": "from app.models import *",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_custom_allow_in(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/compat.py",
                "content": "from os.path import *",
            },
            config={"allow_in": ["compat.py"]},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_detects_multiple_wildcards(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/utils.py",
                "content": "from os import *\nfrom sys import *",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 2

    def test_ignores_non_python(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/utils.js",
                "content": "from os import *",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0

    def test_ignores_non_write_tools(self):
        ctx = _ctx("Read", {"file_path": "app/utils.py"})
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 0


# ---------------------------------------------------------------------------
# NoUnnecessaryAsync
# ---------------------------------------------------------------------------


class TestNoUnnecessaryAsync:
    rule = NoUnnecessaryAsync()

    def test_detects_plain_async_without_await(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/service.py",
                "content": "async def compute():\n    return 1\n",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1
        assert violations[0].severity == Severity.INFO

    def test_skips_fastapi_route_by_default(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/api/routes.py",
                "content": "@router.get('/health')\nasync def health():\n    return {'ok': True}\n",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert violations == []

    def test_skips_fastapi_app_route_by_default(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/main.py",
                "content": "@app.post('/items')\nasync def create_item():\n    return {'ok': True}\n",
            },
        )
        violations = self.rule.evaluate(ctx)
        assert violations == []

    def test_fastapi_route_can_be_checked_when_configured(self):
        ctx = _ctx(
            "Write",
            {
                "file_path": "app/api/routes.py",
                "content": "@router.get('/health')\nasync def health():\n    return {'ok': True}\n",
            },
            config={"ignore_fastapi_routes": False},
        )
        violations = self.rule.evaluate(ctx)
        assert len(violations) == 1


# ---------------------------------------------------------------------------
# Pack loader
# ---------------------------------------------------------------------------


class TestPythonPackLoader:
    def test_load_python_pack(self):
        from agentlint.packs import load_rules

        rules = load_rules(["python"])
        assert len(rules) == 6
        ids = {r.id for r in rules}
        assert "no-sql-injection" in ids
        assert "no-bare-except" in ids
        assert "no-unsafe-shell" in ids
        assert "no-dangerous-migration" in ids
        assert "no-wildcard-import" in ids
        assert "no-unnecessary-async" in ids

    def test_all_rules_have_python_pack(self):
        from agentlint.packs import load_rules

        rules = load_rules(["python"])
        for rule in rules:
            assert rule.pack == "python"
