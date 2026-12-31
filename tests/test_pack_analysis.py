"""Regression checks at the parser, Git snapshot and live hook boundaries."""

from __future__ import annotations

import ast
import json
import platform
from unittest.mock import patch

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.core.analysis import FileAnalysis
from agentlint.models import HookEvent, RuleContext
from agentlint.packs.python.no_wildcard_import import NoWildcardImport
from agentlint.packs.quality.no_dead_imports import NoDeadImports
from tests.test_ci import GitRepo


def test_single_parse_per_input_and_no_pending_import_loss():
    state = {"_dead_imports_pending": {"app.py": ["utils"]}}
    context = RuleContext(
        event=HookEvent.POST_TOOL_USE,
        tool_name="Edit",
        tool_input={"file_path": "app.py"},
        project_dir="/project",
        session_state=state,
        file_content="def bad(\n",
    )
    with patch("agentlint.core.analysis.ast.parse", wraps=ast.parse) as parse:
        for _ in range(2):
            assert NoDeadImports().evaluate(context) == []
        assert len(context.analysis.diagnostics) == 1
        assert state["_dead_imports_pending"]["app.py"] == ["utils"]
        context.file_content = "import utils\n"
        assert NoDeadImports().evaluate(context)
        assert parse.call_count == 2


@pytest.mark.parametrize("error", [ValueError, RecursionError])
def test_parse_failures_exclude_exception_text_and_source(error):
    analysis = FileAnalysis()
    with patch("agentlint.core.analysis.ast.parse", side_effect=error("private text")):
        assert analysis.python_tree("private code", "check", "app.py") is None
    (issue,) = analysis.diagnostics
    assert issue.line is None and issue.reason == error.__name__
    assert "private" not in issue.describe() and "private" not in repr(analysis)


def test_live_hook_incomplete_analysis_is_advisory_and_source_free(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [python, quality]\n")
    path = tmp_path / "app.py"
    path.write_text("def unfinished(private_marker\n")
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", "claude", "--event", "PostToolUse", "--project-dir", str(tmp_path)],
        input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(path)}}),
    )
    assert result.exit_code == 0
    data = json.loads(result.output)
    assert "decision" not in data
    message = data["hookSpecificOutput"]["additionalContext"]
    assert "analysis-incomplete" in message and "app.py:1" in message
    assert "private_marker" not in message
    assert platform.python_version() in message and "no-unnecessary-async" in message


def test_engine_python_reported_outside_ci(tmp_path):
    for command in ("evidence", "status"):
        args = [command, "--project-dir", str(tmp_path)]
        assert f"Python {platform.python_version()}" in CliRunner().invoke(main, args).output
        data = json.loads(CliRunner().invoke(main, args + ["--json"]).output)
        assert data["python_version"] == platform.python_version()


def test_rule_failure_names_file_and_does_not_prevent_other_checks(tmp_path, monkeypatch):
    def fail(rule, context):
        raise RuntimeError("internal details")

    monkeypatch.setattr(NoWildcardImport, "evaluate", fail)
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [python]\n")
    (tmp_path / "app.py").write_text("async def added(): return 5\n")
    data = repo.scan(tmp_path)
    (diagnostic,) = data["analysis_diagnostics"]
    assert diagnostic["rule_id"] == "no-wildcard-import"
    assert diagnostic["file_path"].endswith("app.py") and diagnostic["status"] == "skipped"
    assert data["violations"][0]["rule_id"] == "no-unnecessary-async"
    assert "internal details" not in json.dumps(data)


def test_missing_policy_pack_preserves_reporting_shape_and_denial(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "agentlint.agentchute.policy.missing_required_packs", lambda policy: ["org-rules"]
    )
    args = ["ci", "--project-dir", str(tmp_path)]
    text = CliRunner().invoke(main, args)
    assert text.exit_code == 1 and "org-rules" in text.output
    raw = CliRunner().invoke(main, [*args, "--format", "json"])
    assert raw.exit_code == 1
    data = json.loads(raw.output)
    assert data["current_findings"] == 1 and data["violations"][0]["status"] == "current"
    assert data["files_incomplete"] == data["files_evaluated"] == 0


def test_ast_analysis_reports_any_unverified_related_file(tmp_path):
    from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval

    helper = tmp_path / "shared.py"
    context = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Edit",
        tool_input={"file_path": "app.py"},
        project_dir=str(tmp_path),
        file_content="from shared import check\ncheck(x)\n",
        file_content_before="if x is None:\n    raise ValueError\n",
        related_files={str(helper): "def check(\n"},
    )
    assert NoErrorHandlingRemoval().evaluate(context)
    (issue,) = context.analysis.diagnostics
    assert (
        issue.file_path == str(helper) and issue.snapshot == "related" and issue.status == "partial"
    )


class TestPackComparison(GitRepo):
    def test_deep_async_identity_failure_keeps_the_finding(self, tmp_path):
        self._run_ci(tmp_path, files={"app.py": "pass\n"}, config="packs: [python]\n")
        (tmp_path / "app.py").write_text("async def work(): return 5\n")
        with patch(
            "agentlint.packs.python.no_unnecessary_async.ast.dump", side_effect=RecursionError
        ):
            data = self.scan(tmp_path)
        (finding,) = data["violations"]
        assert finding["status"] == "current" and "work()" in finding["message"]
        (issue,) = data["analysis_diagnostics"]
        assert issue["status"] == "partial" and issue["reason"] == "RecursionError"

    def test_nested_migration_settings_and_real_line_in_a_multiline_upgrade(self, tmp_path):
        self._run_ci(
            tmp_path,
            config="""packs: [python]
rules:
  no-dangerous-migration:
    migration_paths: ["db/revisions/"]
    require_timezone: false
""",
        )
        revision = tmp_path / "db/revisions/r1.py"
        revision.parent.mkdir(parents=True)
        revision.write_text(
            "created = sa.DateTime()\n\ndef upgrade(\n):\n    op.drop_column('items', 'value')\n"
            "def downgrade():\n    op.drop_column('items', 'other')\n"
        )
        data = self.scan(tmp_path)
        (finding,) = data["violations"]
        assert finding["rule_id"] == "no-dangerous-migration" and finding["line"] == 5

    def test_class_scope_and_duplicate_findings_match_once(self, tmp_path):
        old = "class A:\n    async def fetch(self): return 1\n"
        self._run_ci(tmp_path, files={"app.py": old}, config="packs: [python]\n")
        (tmp_path / "app.py").write_text(old.replace("A:", "B:") + old + old)
        data = self.scan(tmp_path)
        assert [(v["line"], v["status"]) for v in data["violations"]] == [
            (2, "new"),
            (6, "new"),
            (4, "existing"),
        ]
        assert "comparison_key" not in json.dumps(data)

    def test_existing_errors_still_block_under_strict_policy(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"app.py": "from lib import *\n"},
            config="packs: [python]\nseverity: strict\n",
        )
        (tmp_path / "app.py").write_text("# shifted\nfrom lib import *\n")
        cmd = ["ci", "--project-dir", str(tmp_path)]
        text = CliRunner().invoke(main, cmd)
        assert text.exit_code == 1
        assert "Existing findings" in text.output and "no-wildcard-import" in text.output
        assert "collapsed" not in text.output
        raw = CliRunner().invoke(main, cmd + ["--format", "json"])
        assert raw.exit_code == 1 and json.loads(raw.output)["existing_findings"] == 1

    def test_frontend_finding_new_source_and_external_command_once(self, tmp_path):
        image = '<img src="photo.png" />\n'
        self._run_ci(
            tmp_path,
            files={"page.tsx": image},
            config="""packs: [universal, frontend]
rules:
  cli-integration:
    commands:
      - name: count
        glob: "*.tsx"
        command: echo run >> checks.log
""",
        )
        (tmp_path / "page.tsx").write_text(image + image.replace("photo", "thumbnail") + image)
        self.git(tmp_path, "add", "page.tsx")
        data = self.scan(tmp_path, "--staged")
        findings = [v for v in data["violations"] if v["rule_id"] == "a11y-image-alt"]
        assert [(v["line"], v["status"]) for v in findings] == [
            (2, "new"),
            (3, "new"),
            (1, "existing"),
        ]
        assert (tmp_path / "checks.log").read_text().splitlines() == ["run"]

    def test_bad_baseline_keeps_current_finding_and_reports_skip(self, tmp_path):
        self._run_ci(tmp_path, files={"app.py": "def bad(\n"}, config="packs: [python]\n")
        (tmp_path / "app.py").write_text("async def new(): return 5\n")
        data = self.scan(tmp_path)
        (finding,) = data["violations"]
        assert finding["status"] == "current" and "new()" in finding["message"]
        assert any(
            d["rule_id"] == "no-unnecessary-async" and d["snapshot"] == "before"
            for d in data["analysis_diagnostics"]
        )
        (tmp_path / "app.py").write_text("pass\n")
        result = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert "Incomplete analysis" in result.output and "Clean" not in result.output

    def test_optional_baseline_exception_does_not_swallow_result(self, tmp_path, monkeypatch):
        self._run_ci(tmp_path, files={"app.py": "pass\n"}, config="packs: [python]\n")
        (tmp_path / "app.py").write_text("from lib import *\n")
        evaluate = NoWildcardImport.evaluate

        def broken_baseline(rule, context):
            if context.file_content == "pass\n":
                raise RuntimeError("private baseline data")
            return evaluate(rule, context)

        monkeypatch.setattr(NoWildcardImport, "evaluate", broken_baseline)
        data = self.scan(tmp_path)
        (finding,) = data["violations"]
        assert finding["status"] == "current"
        (issue,) = data["analysis_diagnostics"]
        assert issue["reason"] == "RuntimeError" and issue["snapshot"] == "before"
        assert "private baseline" not in json.dumps(data)

    def test_new_file_has_no_previous_findings(self, tmp_path):
        self._run_ci(tmp_path, config="packs: [python]\n")
        (tmp_path / "app.py").write_text("async def added(): return 5\n")
        data = self.scan(tmp_path)
        assert data["new_findings"] == 1 and data["existing_findings"] == 0
