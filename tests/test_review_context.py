"""Review context for real Git changes, including native test source roots."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.models import HookEvent, RuleContext
from agentlint.packs.file_patterns import exempt_test_file
from agentlint.packs.python.no_dangerous_migration import NoDangerousMigration
from tests.test_ci import GitRepo


def test_staged_native_test_helpers_and_production_control(tmp_path):
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [quality]\nrules:\n  exempt_native_test_roots: true\n")
    production = "mobile/src/main/java/example/FakeServer.kt"
    files = [
        "mobile/ClientTests/PilotServer.swift",
        "mobile/src/androidTest/java/example/FakeServer.kt",
        "mobile/Client/PilotServerTests.swift",
        "mobile/src/main/java/example/FakeServerTest.kt",
        production,
    ]
    for name in files:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("// stand-in\n" * 501)
    repo.git(tmp_path, "add", ".")
    result = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--staged", "--format", "json"]
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["files_changed"] == data["files_evaluated"] == 5
    assert sorted(
        (v["rule_id"], Path(v["file_path"]).relative_to(tmp_path).as_posix(), v["severity"])
        for v in data["violations"]
    ) == [(rule, production, "warning") for rule in ("max-file-size", "no-large-diff")]
    (tmp_path / "agentlint.yml").write_text("packs: [quality]\n")
    defaults = repo.scan(tmp_path, "--staged")
    assert len(defaults["violations"]) == 6
    (tmp_path / "agentlint.yml").write_text(
        "packs: [quality]\nrules:\n  exempt_native_test_roots: true\n"
        "  max-file-size:\n    exempt_native_test_roots: false\n"
        "  no-large-diff:\n    exempt_test_files: false\n"
    )
    overrides = repo.scan(tmp_path, "--staged")
    assert sorted(v["rule_id"] for v in overrides["violations"]) == (
        ["max-file-size"] * 3 + ["no-large-diff"] * 5
    )


@pytest.mark.parametrize(
    "path",
    [
        "Tests/Client/Server.swift",
        "FooUITests/Stubs/Server.swift",
        r"app\src\androidTest\java\pkg\Helper.java",
        "src/test/kotlin/pkg/Fixture.kt",
        "lib/src/testFixtures/java/Helper.java",
        "src/commonTest/kotlin/Fixture.kt",
    ],
)
def test_native_roots_independent_of_basename(path):
    assert not exempt_test_file(path, {})
    assert exempt_test_file(path, {"test_file_patterns": []}, native_roots=True)
    assert not exempt_test_file(path, {"exempt_test_files": False}, native_roots=True)


@pytest.mark.parametrize(
    "path",
    [
        "Sources/TestsSupport/Server.swift",
        "AppTests.old/Server.swift",
        "src/main/java/FakeServer.kt",
        "src/main/java/androidTest/FakeServer.kt",
        "src/androidTesting/kotlin/FakeServer.kt",
        "src/test/resources/processor.py",
        "Tests/Support.kt",
        "ClientTests/production.ts",
    ],
)
def test_nearby_production_paths_keep_size_limits(path):
    assert not exempt_test_file(path, {}, native_roots=True)


def migration_review(source):
    ctx = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Write",
        project_dir="/root",
        tool_input={"file_path": "alembic/versions/add_flag.py", "content": source},
    )
    [issue] = NoDangerousMigration().evaluate(ctx)
    assert issue.severity.value == "warning"
    assert "nullable=False" in issue.message
    return issue.to_dict()


@pytest.mark.parametrize(
    "sql",
    [
        '"UPDATE records SET revision = 1 WHERE revision IS NULL"',
        'sa.text(\'update "records" set "revision" = 8 where id = 1\')',
    ],
)
def test_matching_backfill_is_evidence_and_never_an_exemption(sql):
    source = f"""def upgrade():
    op.execute({sql})
    op.alter_column("records", "revision", nullable=False, server_default="1")
"""
    issue = migration_review(source)
    assert issue["line"] == 3
    assert [(s["kind"], s["line"], s["symbol"]) for s in issue["review_sites"]] == [
        ("backfill", 2, "records.revision"),
        ("not_null", 3, "records.revision"),
    ]
    assert "line 2 before NOT NULL at line 3" in issue["suggestion"]
    assert "every NULL row" in issue["suggestion"]
    assert "WHERE" not in str(issue)


@pytest.mark.parametrize(
    "operation",
    [
        'op.execute("UPDATE other SET revision = 1")',
        'op.execute("UPDATE records SET unrelated = 1")',
        'op.execute("UPDATE other.records SET revision = 1")',
        'op.execute(f"UPDATE {table} SET revision = 1")',
        "op.execute(sql)",
        'if selected: op.execute("UPDATE records SET revision = 1")',
        'def helper(): op.execute("UPDATE records SET revision = 1")',
        '# op.execute("UPDATE records SET revision = 1")',
    ],
)
def test_unrelated_or_late_backfill_cannot_be_cited(operation):
    source = f"""def upgrade():
    {operation}
    op.alter_column(table_name="records", column_name="revision", nullable=False)
    op.execute("UPDATE records SET revision = 1")
"""
    assert "review_sites" not in migration_review(source)


def scan(root, *args):
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(root), *args])
    assert result.exit_code == 0, result.output
    return result.stdout


def test_shared_decoder_and_replacement_lookup_use_inspected_snapshots(tmp_path):
    repo = GitRepo()
    original = """def decode(token):
    try:
        return parse(token)
    except ValueError:
        return None
"""
    caller = """from pkg.old import decode
def load(token):
    item = decode(token) if token else None
    return item
"""
    lookup = """def correct(item):
    if item is not None:
        return item.value
    return None
"""
    repo._run_ci(
        tmp_path,
        files={
            "pkg/old.py": original,
            "pkg/caller.py": caller,
            "pkg/correction.py": lookup,
        },
        config="packs: [quality, python]\n",
    )
    (tmp_path / "pkg/old.py").write_text("VERSION = 2\n")
    (tmp_path / "pkg/caller.py").write_text(
        caller.replace("pkg.old", "pkg.common").replace("decode", "parse_token")
    )
    (tmp_path / "pkg/common.py").write_text(
        original.replace("decode", "parse_token").replace("parse(token)", "new_parser(token)")
    )
    (tmp_path / "pkg/correction.py").write_text(
        "from pkg.lookup import validate\ndef correct(item):\n    prior = store.previous(item)\n"
        "    return validate(prior)\n"
    )
    (tmp_path / "pkg/lookup.py").write_text(
        "def validate(value):\n    if value is None: return 0\n    return value\n"
    )
    repo.git(tmp_path, "add", ".")
    for args in [("--staged",), ("--diff", "HEAD~1...HEAD")]:
        if args[0] == "--diff":
            repo.git(tmp_path, "commit", "-qm", "Replace both lookups")
        # The checkout cannot supply evidence about the staged or committed helper.
        (tmp_path / "pkg/common.py").write_text("def misleading(token): return token\n")
        data = json.loads(scan(tmp_path, *args, "--format", "json"))
        issues = {
            Path(v["file_path"]).name: v
            for v in data["violations"]
            if v["rule_id"] == "no-error-handling-removal"
        }
        assert set(issues) == {"old.py", "correction.py"}
        for v in issues.values():
            assert v["severity"] == "warning"
            assert v["line"] == v["review_sites"][0]["line"]
            assert v["review_sites"][0]["snapshot"] == "before"
            assert all(s["snapshot"] == "after" for s in v["review_sites"][1:])
            assert "unverified" in v["suggestion"]
        assert [
            (Path(s["file_path"]).name, s["symbol"], s["line"])
            for s in issues["old.py"]["review_sites"]
        ] == [
            ("old.py", "decode", 4),
            ("caller.py", "parse_token", 3),
            ("common.py", "parse_token", 4),
        ]
        assert [
            (s["kind"], s["symbol"], s["line"]) for s in issues["correction.py"]["review_sites"]
        ] == [
            ("guard", "correct", 2),
            ("call", "store.previous", 3),
            ("call", "validate", 4),
            ("validation", "validate", 2),
        ]
        text = scan(tmp_path, *args)
        assert "Before pkg/old.py:4" in text and "pkg/common.py:4" in text
        assert "misleading" not in text


def test_guard_without_replacement_stays_visible(tmp_path):
    repo = GitRepo()
    repo._run_ci(tmp_path, files={"main.py": "if x is None: quit()\nif y is None: quit()\n"})
    (tmp_path / "main.py").write_text("")
    output = scan(tmp_path)
    assert "Before main.py:1" in output and "Before main.py:2" in output
    assert "No replacement identified" in output
