"""Regression probes for AST-based checks and the rule settings cascade."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.models import RuleContext
from agentlint.packs import load_rules
from tests.test_ci import GitRepo


def evaluate(rule_id, source, *, before=None, path="module.py", settings=None):
    rule = next(
        r for r in load_rules(["python", "quality", "frontend", "seo", "react"]) if r.id == rule_id
    )
    context = RuleContext(
        event=rule.events[0],
        tool_name="Edit",
        tool_input={"file_path": path, "old_string": "old", "new_string": "fragment"},
        project_dir="/project",
        file_content=source,
        file_content_before=before,
        config=settings or {},
    )
    return [v.line for v in rule.evaluate(context)], context.analysis.diagnostics


@pytest.mark.parametrize(
    "rule,source,lines",
    [
        ("no-bare-except", 'doc = """\nexcept:\n    pass\n"""', []),
        ("no-bare-except", "try: f()\nexcept: raise", []),
        ("no-bare-except", "try: f()\nexcept:\n    record()\n    raise  # propagate", []),
        ("no-bare-except", "try: f()\nexcept:\n    if debug: raise\n    recover()", [2]),
        ("no-bare-except", "try: f()\nexcept:\n    def nested():\n        raise", [2]),
        ("no-bare-except", "try: f()\nexcept: raise ValueError('different')", [2]),
        ("no-wildcard-import", 'doc = """\nfrom module import *\n"""', []),
        ("no-wildcard-import", "value = 1; from .module import *\n", [1]),
        ("no-wildcard-import", "from foo \\\n    import *\n", [1]),
        ("no-sql-injection", 'example = """\nquery = f"SELECT {value}"\n"""', []),
        ("no-sql-injection", 'q = f"SELECT 1"\ns = "SELECT " + "1"', []),
        ("no-sql-injection", 'q = f"""\n SELECT value\n WHERE key = {key}\n"""', [1]),
        ("no-sql-injection", 'q = "SELECT " + "value " + where_clause', [1]),
        ("no-sql-injection", 'q = ("SELECT {}"\n     .format(col))', [1]),
        ("no-sql-injection", 'q = "SELECT %(name)s" % params', [1]),
        ("no-sql-injection", 'q = "SELECT {name}".format_map(params)', [1]),
    ],
)
def test_executable_python_only(rule, source, lines):
    assert evaluate(rule, source) == (lines, [])


@pytest.mark.parametrize(
    "source",
    [
        'raise ValueError(\n    "Update the preview with these changes.\\n"\n'
        '    + "\\n".join(issues) + "\\nRead the guide."\n)',
        'title = f"uPdAtE settings for {user}"',
        'print("UPDATE profile: %s" % label)',
        'dialog("Create a project for {}".format(owner))',
        'dialog("Create a user for {}".format(team))',
        'notice = "Update help: " + "-" * width',
        'hint = "Delete the draft for " + team',
        'notice = f"Select a file for {report}"',
        'alert = f"Drop files here to upload {name}"',
        'hint = "Insert your card into {}.".format(reader)',
        'error = "Alter the display for {device}".format_map(values)',
        'hint = f"Update {user} to set a password"',
        'db.execute("UPDATE users SET name = ?", (name,))',
    ],
)
def test_instructions_with_sql_verbs_are_not_statements(source):
    assert evaluate("no-sql-injection", source) == ([], [])


@pytest.mark.parametrize(
    "source",
    [
        'return f"UPDATE {table} SET flag = 1"',
        'result = f"update records\\nSet name = {name}"',
        'text = "UPDATE " + relation + " SET flag = 1"',
        'message = "UPDATE records SET " + changes',
        'raise ValueError("UPDATE entries SET id = %s" % supplied)',
        'result = "UPDATE {table} SET items = 2".format_map(values)',
        'result = "UPDATE {} SET {}".format(table, field)',
        'cursor.execute("UPDATE " + fragment)',
        'session.execute(statement=f"UPDATE {fragment}")',
        'client.executemany("DELETE " + expression, rows)',
        'statement = "UPDATE inventory " + assignments',
        'result = f"DELETE FROM {table}"',
        'result = f"DROP TABLE {table}"',
        'result = f"DROP USER {user}"',
        'result = f"CREATE OR REPLACE VIEW {name} AS SELECT 1"',
        'result = f"CREATE EXTENSION IF NOT EXISTS {name}"',
        'result = f"CREATE UNIQUE INDEX {name} ON items(id)"',
        'result = f"AlTeR TABLE {name} ADD COLUMN value INT"',
        'result = f"INSERT INTO {table} VALUES (1)"',
        'result = f"SELECT {column} FROM items"',
        'result = f"SELECT {value}"',
        'result = f"SELECT upper({value})"',
        'result = f"SELECT DISTINCT {column}"',
        'result = f"INSERT items SELECT {column} FROM origin"',
        'obj.query: str = f"UPDATE {fragment}"',
        'statement = f"SELECT {value}" + " WHERE ready"',
        'return "UPDATE " + table + " SET id = %s" % user_id',
        'return "UPDATE " + table + " SET id = {}".format(user_id)',
        'query = f"UPDATE {table}" + fragment',
    ],
)
def test_structured_queries_and_execution_calls_remain_blocked(source):
    assert evaluate("no-sql-injection", source) == ([1], [])


@pytest.mark.parametrize(
    "rule,source",
    [
        ("no-bare-except", "try: f()\nexcept:\n    unfinished("),
        ("no-wildcard-import", "from module import *\nunfinished("),
        ("no-sql-injection", '# f"SELECT {ignored}"\nq = f"SELECT {value}"\nunfinished('),
        ("no-sql-injection", 'q = f"MERGE {value}"\nunfinished('),
    ],
)
def test_partial_python_preserves_conservative_checks(rule, source):
    lines, diagnostics = evaluate(rule, source, settings={rule: {"extra_keywords": ["MERGE"]}})
    assert lines
    [issue] = diagnostics
    assert (issue.rule_id, issue.status, issue.reason) == (rule, "partial", "SyntaxError")


@pytest.mark.parametrize(
    "rule,path,source,key,global_value,local_value",
    [
        (
            "no-bare-except",
            "module.py",
            "try: f()\nexcept:\n    raise",
            "allow_reraise",
            True,
            False,
        ),
        ("no-wildcard-import", "compat.py", "from foo import *", "allow_in", ["compat.py"], []),
        ("no-sql-injection", "db.py", 'q = f"MERGE INTO {table}"', "extra_keywords", [], ["MERGE"]),
        (
            "a11y-image-alt",
            "Card.tsx",
            '<Picture src="photo" />',
            "extra_components",
            [],
            ["Picture"],
        ),
        (
            "react-lazy-loading",
            "pages/Home.tsx",
            "import Big from './Big'",
            "heavy_components",
            ["Card"],
            ["Big"],
        ),
        ("seo-semantic-html", "pages/Home.tsx", "<div><div><div>", "min_div_threshold", 12, 2),
    ],
)
def test_per_rule_settings_take_precedence(rule, path, source, key, global_value, local_value):
    settings = {key: global_value}
    assert not evaluate(rule, source, path=path, settings=settings)[0]
    settings[rule] = {key: local_value}
    assert evaluate(rule, source, path=path, settings=settings)[0]


def test_testlike_directories_do_not_disable_production_checks():
    sql = 'q = f"SELECT {name}"'
    for path in ("lib/testing_client.py", "testing-tools/db.py", "app/db.py"):
        assert evaluate("no-sql-injection", sql, path=path)[0] == [1]
    for path in ("tests/db.py", "app/test_db.py", "db_test.py"):
        assert not evaluate("no-sql-injection", sql, path=path)[0]


def test_guards_are_scoped_per_method_and_nested_function():
    original = """class First:
    def load(self, x):
        if x is None:
            return
        return x.data

class Second:
    def load(self, x):
        if x is None:
            return
        return x.data
"""
    changed = original.replace("        if x is None:\n            return\n", "", 1)
    assert evaluate("no-error-handling-removal", changed, before=original) == ([3], [])
    nested = """async def outer(x):
    if x is None:
        return
    def inner(x):
        if x is None:
            return
"""
    new = nested.replace("    if x is None:\n        return\n", "", 1)
    assert evaluate("no-error-handling-removal", new, before=nested) == ([2], [])


def test_editing_an_exception_type_leaves_a_handler_in_place():
    typed = "try:\n    work()\nexcept ValueError:\n    recover()\n"
    bare = typed.replace("except ValueError:", "except:")
    for before, after in [(typed, bare), (bare, typed)]:
        assert evaluate("no-error-handling-removal", after, before=before) == ([], [])
    assert evaluate("no-bare-except", bare, before=typed) == ([3], [])
    assert evaluate("no-error-handling-removal", "work()\n", before=typed) == ([3], [])


def test_changing_the_guard_target_or_cleanup_still_needs_review():
    guard = "def f(x,y):\n    if x is None: return\n"
    assert evaluate("no-error-handling-removal", guard.replace("if x", "if y"), before=guard) == (
        [2],
        [],
    )
    cleanup = "try: f()\nfinally: cleanup()\n"
    replacement = "try: f()\nexcept ValueError: recover()\n"
    assert evaluate("no-error-handling-removal", replacement, before=cleanup) == ([1], [])
    assert evaluate("no-error-handling-removal", cleanup, before=replacement) == ([2], [])


def test_preserved_guards_cannot_be_used_twice():
    original = """def f(x,y):
    if x is None: return
    if y is None: return
    try: do(x,y)
    except TypeError: recover()
    except LookupError: handle()
    finally: cleanup()
"""
    changed = """def f(x,y):
    if y is None: return
    try: do(x,y)
    except LookupError: other()
    finally: cleanup()
"""
    assert evaluate("no-error-handling-removal", changed, before=original) == ([2, 5], [])
    assert evaluate("no-error-handling-removal", original, before=changed) == ([], [])
    assert evaluate("no-error-handling-removal", "# prefix\n" + original, before=original) == (
        [],
        [],
    )


def test_real_ci_reports_only_lost_guard_on_old_line(tmp_path):
    before = "def f(x):\n    if x is None: return\n    return x.name\n"
    other = before.replace("def f(", "def g(")
    GitRepo()._run_ci(
        tmp_path, files={"api.py": before + other}, config="severity: strict\npacks: [quality]\n"
    )
    (tmp_path / "api.py").write_text(before.replace("    if x is None: return\n", "") + other)
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), "--format", "json"])
    assert result.exit_code == 1
    [v] = json.loads(result.stdout)["violations"]
    assert "removed or relocated in f" in v["message"]
    assert (v["rule_id"], v["line"], v["severity"], v["status"]) == (
        "no-error-handling-removal",
        2,
        "error",
        "new",
    )


def test_one_call_cannot_prove_two_relocations(tmp_path):
    guard = "    if x is not None: process(x)\n"
    before = "def show(x):\n" + guard * 2
    after = "from .guards import check\ndef show(x):\n    check(x)\n"
    rule = next(r for r in load_rules(["quality"]) if r.id == "no-error-handling-removal")
    ctx = RuleContext(
        event=rule.events[0],
        tool_name="Edit",
        tool_input={"file_path": "contest_view.py"},
        project_dir=str(tmp_path),
        file_content=after,
        file_content_before=before,
        related_files={str(tmp_path / "guards.py"): "def check(x):\n" + guard},
    )
    [missing] = rule.evaluate(ctx)
    assert missing.line == 3
    ctx.file_content_before = "def show(x):\n" + guard
    assert rule.evaluate(ctx) == []


def test_fragment_fallback_respects_empty_preview():
    ctx = RuleContext(
        event=load_rules(["quality"])[0].events[0],
        tool_name="Edit",
        tool_input={"file_path": "app.py", "new_string": "fragment"},
        project_dir="/project",
    )
    assert ctx.content_or_fragment == "fragment"
    ctx.file_content = ""
    assert ctx.content_or_fragment == ""
    ctx.file_content = None
    ctx.tool_input["new_string"] = []
    assert ctx.content_or_fragment == ""
