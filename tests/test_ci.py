"""Tests for the agentlint ci command."""

from __future__ import annotations

import json
import platform
import subprocess
import sys

from click.testing import CliRunner

from agentlint.cli import main
from agentlint.models import Severity, Violation


class GitRepo:
    def git(self, root, *args):
        subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)

    def scan(self, root, *args):
        result = CliRunner().invoke(
            main, ["ci", "--project-dir", str(root), "--format", "json", *args]
        )
        assert result.exit_code == 0, (result.output, result.exception)
        return json.loads(result.output)

    def _run_ci(self, tmp_path, args=None, files=None, config=None):
        """Helper to set up a git repo with files and run ci."""
        # Create agentlint.yml
        (tmp_path / "agentlint.yml").write_text(config or "packs:\n  - universal\n")

        # Init git repo and commit files
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, capture_output=True)

        if files:
            for name, content in files.items():
                path = tmp_path / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)

        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        runner = CliRunner()
        cmd_args = ["ci", "--project-dir", str(tmp_path)]
        if args:
            cmd_args.extend(args)
        return runner.invoke(main, cmd_args)


class TestCiCommand(GitRepo):
    def test_ci_no_changes_exits_zero(self, tmp_path):
        result = self._run_ci(tmp_path, files={"app.py": "x = 1\n"})
        assert result.exit_code == 0
        assert "No changed files" in result.output or "Clean" in result.output

    def test_ci_clean_files_exits_zero(self, tmp_path):
        """Uncommitted clean file should pass."""
        # Commit initial, then add a clean file
        self._run_ci(tmp_path, files={"app.py": "x = 1\n"})
        (tmp_path / "clean.py").write_text("def hello():\n    return 'world'\n")
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert result.exit_code == 0

    def test_ci_secret_detected_exits_one(self, tmp_path):
        """File with a secret should cause exit 1."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        (tmp_path / "bad.py").write_text('API_KEY = "sk_live_abc123def456ghi789"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert result.exit_code == 1
        assert "no-secrets" in result.output

    def test_ci_warning_exits_zero(self, tmp_path):
        """Warnings should not fail CI (exit 0)."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        # Large file triggers max-file-size warning but not error
        (tmp_path / "big.py").write_text("x = 1\n" * 600)
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert result.exit_code == 0

    def test_ci_text_format(self, tmp_path):
        """Text format should show human-readable output."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        (tmp_path / "bad.py").write_text('SECRET = "sk_live_test000000000000"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert "ERROR" in result.output
        assert "violation" in result.output

    def test_ci_json_format(self, tmp_path):
        """JSON format should produce valid JSON."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        (tmp_path / "bad.py").write_text('TOKEN = "sk_live_test000000000000"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--format", "json", "--project-dir", str(tmp_path)])
        parsed = json.loads(result.output)
        assert "violations" in parsed
        assert "files_scanned" in parsed
        assert parsed["files_scanned"] >= 1

    def test_ci_respects_config(self, tmp_path):
        """CI should respect agentlint.yml rules config."""
        self._run_ci(
            tmp_path,
            files={"init.py": "x = 1\n"},
            config="packs:\n  - universal\nrules:\n  no-secrets:\n    enabled: false\n",
        )
        (tmp_path / "bad.py").write_text('SECRET = "sk_live_test000000000000"\n')
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        # no-secrets is disabled, so should pass
        assert result.exit_code == 0

    def test_ci_monorepo_resolves_packs(self, tmp_path):
        """CI should resolve project-specific packs for monorepo files."""
        self._run_ci(
            tmp_path,
            files={"init.py": "x = 1\n"},
            config=(
                "packs:\n  - universal\nprojects:\n  backend/:\n    packs: [universal, python]\n"
            ),
        )
        (tmp_path / "backend").mkdir(exist_ok=True)
        (tmp_path / "backend" / "app.py").write_text("try:\n    pass\nexcept:\n    pass\n")
        (tmp_path / "other.py").write_text("try:\n    pass\nexcept:\n    pass\n")
        result = self.scan(tmp_path)
        [issue] = [v for v in result["violations"] if v["rule_id"] == "no-bare-except"]
        assert issue["file_path"] == str(tmp_path / "backend" / "app.py")
        assert (issue["line"], issue["severity"], issue["status"]) == (3, "warning", "new")

    def test_ci_skips_binary_files(self, tmp_path):
        """Binary files should be skipped without false positives."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert result.exit_code == 0

    def test_ci_json_no_changes(self, tmp_path):
        """JSON format with no changes should return empty violations."""
        result = self._run_ci(tmp_path, args=["--format", "json"], files={"app.py": "x = 1\n"})
        parsed = json.loads(result.output)
        assert parsed["violations"] == []
        assert parsed["files_scanned"] == 0

    def test_ci_clean_summary_text(self, tmp_path):
        """Clean scan should show summary message."""
        self._run_ci(tmp_path, files={"init.py": "x = 1\n"})
        (tmp_path / "clean.py").write_text("x = 1\n")
        runner = CliRunner()
        result = runner.invoke(main, ["ci", "--project-dir", str(tmp_path)])
        assert "Clean" in result.output or "No changed" in result.output


class TestCiTextGrouping:
    def test_groups_repeated_rule_findings(self):
        from agentlint.cli import _group_ci_violations

        violations = [
            Violation(
                "no-unnecessary-async",
                "async def one() has no await expression",
                Severity.INFO,
                "app.py",
                1,
            ),
            Violation(
                "no-unnecessary-async",
                "async def two() has no await expression",
                Severity.INFO,
                "app.py",
                4,
            ),
            Violation("max-file-size", "File has 600 lines", Severity.WARNING, "app.py"),
        ]

        groups = _group_ci_violations(violations)
        assert len(groups) == 2
        assert [v.message for v in groups[0]] == [
            "async def one() has no await expression",
            "async def two() has no await expression",
        ]
        assert groups[1][0].rule_id == "max-file-size"


class TestGetDiffFiles:
    def test_diff_range_returns_files(self, tmp_path):
        from agentlint.utils.git import get_diff_files

        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "t@t.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, capture_output=True)
        (tmp_path / "a.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "first"], cwd=tmp_path, capture_output=True)
        (tmp_path / "b.py").write_text("y = 2\n")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "second"], cwd=tmp_path, capture_output=True)
        files = get_diff_files(str(tmp_path), "HEAD~1...HEAD")
        assert any("b.py" in f for f in files)

    def test_diff_range_invalid_returns_empty(self, tmp_path):
        from agentlint.utils.git import get_diff_files

        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "t@t.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, capture_output=True)
        (tmp_path / "a.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "first"], cwd=tmp_path, capture_output=True)
        files = get_diff_files(str(tmp_path), "nonexistent...alsonotreal")
        assert files == []

    def test_diff_no_range_falls_back(self, tmp_path):
        from agentlint.utils.git import get_diff_files

        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "t@t.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "T"], cwd=tmp_path, capture_output=True)
        (tmp_path / "a.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "first"], cwd=tmp_path, capture_output=True)
        (tmp_path / "new.py").write_text("y = 2\n")
        files = get_diff_files(str(tmp_path), None)
        assert any("new.py" in f for f in files)


class TestCiEndToEnd:
    def _run_agentlint(self, args, project_dir, env=None):
        import os

        cmd = [sys.executable, "-m", "agentlint.cli"] + args + ["--project-dir", project_dir]
        run_env = {**os.environ, **(env or {})}
        return subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=run_env)

    def test_ci_end_to_end(self, tmp_path):
        """Full E2E: init repo, commit secret, run agentlint ci."""
        subprocess.run(["git", "init"], cwd=tmp_path, capture_output=True)
        subprocess.run(
            ["git", "config", "user.email", "test@test.com"], cwd=tmp_path, capture_output=True
        )
        subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, capture_output=True)
        (tmp_path / "agentlint.yml").write_text("packs:\n  - universal\n")
        (tmp_path / "ok.py").write_text("x = 1\n")
        subprocess.run(["git", "add", "."], cwd=tmp_path, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, capture_output=True)

        # Add a file with a secret (uncommitted)
        (tmp_path / "leaked.py").write_text('DB_PASSWORD = "sk_live_reallyBadSecret123"\n')

        result = self._run_agentlint(["ci"], str(tmp_path))
        assert result.returncode == 1
        assert "no-secrets" in result.stdout


class TestGitSnapshots(GitRepo):
    def test_incomplete_python_analysis_visible_without_false_removal(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"service.py": "try:\n    call()\nexcept ValueError:\n    recover()\n"},
            config="packs: [python, quality]\n",
        )
        (tmp_path / "service.py").write_text("def incomplete(private_marker\n")
        self.git(tmp_path, "add", "service.py")
        (tmp_path / "service.py").write_text("pass\n")
        data = self.scan(tmp_path, "--staged")
        assert data["python_version"] == platform.python_version()
        assert data["files_evaluated"] == data["files_incomplete"] == 1
        (warning,) = data["violations"]
        assert warning["rule_id"] == "no-error-handling-removal"
        assert warning["status"] == "current"
        assert "Could not verify" in warning["message"] and "removed" not in warning["message"]
        issues = data["analysis_diagnostics"]
        assert {d["rule_id"] for d in issues} == {
            "no-error-handling-removal",
            "no-dead-imports",
            "no-unnecessary-async",
        }
        assert len(issues) == 3
        for issue in issues:
            assert issue["file_path"].endswith("service.py") and issue["line"] == 1
            assert issue["snapshot"] == "after" and issue["status"] == "skipped"
            assert issue["reason"] == "SyntaxError"
        result = CliRunner().invoke(main, ["ci", "--staged", "--project-dir", str(tmp_path)])
        assert result.exit_code == 0
        assert f"Python {platform.python_version()}" in result.output
        assert "service.py:1" in result.output and "skipped" in result.output
        assert "Clean" not in result.output
        assert "private_marker" not in result.output + json.dumps(data)

    def test_python_314_exception_syntax_in_base(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"service.py": "try:\n    f()\nexcept ValueError, TypeError:\n    recover()\n"},
            config="packs: [python, quality]\n",
        )
        (tmp_path / "service.py").write_text("f()\n")
        result = self.scan(tmp_path)
        if sys.version_info >= (3, 14):
            assert result["analysis_diagnostics"] == []
            assert [v["rule_id"] for v in result["violations"]] == ["no-error-handling-removal"]
            assert result["violations"][0]["line"] == 3
        else:
            assert not result["violations"]
            (issue,) = result["analysis_diagnostics"]
            assert issue["snapshot"] == "before"
            assert issue["rule_id"] == "no-error-handling-removal"

    def test_malformed_migration_preserves_fallback(self, tmp_path):
        self._run_ci(tmp_path, config="packs: [python, quality]\n")
        (tmp_path / "migration.py").write_text("op.drop_table('items')\nif (\n")
        data = self.scan(tmp_path)
        assert [v["rule_id"] for v in data["violations"]] == ["no-dangerous-migration"]
        assert {(d["rule_id"], d["status"]) for d in data["analysis_diagnostics"]} == {
            ("no-dangerous-migration", "partial"),
            ("no-unnecessary-async", "skipped"),
            ("no-dead-imports", "skipped"),
        }

    def test_existing_structural_findings_are_collapsed_but_retained(self, tmp_path):
        self._run_ci(
            tmp_path,
            config="packs: [python]\n",
            files={
                "app.py": "from api import *\nasync def old(): return 1\nasync def changed(): return 2\n"
            },
        )
        (tmp_path / "app.py").write_text(
            "# shifted\nfrom api import *\nasync def old():\n    return 1  # same\n"
            "async def changed(): return 3\nasync def fresh(): return 4\n"
        )
        self.git(tmp_path, "add", ".")
        self.git(tmp_path, "commit", "-m", "change")
        (tmp_path / "app.py").write_text("this working copy is invalid\n")
        args = ["--diff", "HEAD~1...HEAD"]
        data = self.scan(tmp_path, *args)
        assert [(v["status"], v["line"]) for v in data["violations"]] == [
            ("new", 5),
            ("new", 6),
            ("existing", 2),
            ("existing", 3),
        ]
        assert data["new_findings"] == data["existing_findings"] == 2
        assert not data["analysis_diagnostics"]
        cmd = ["ci", "--project-dir", str(tmp_path), *args]
        brief = CliRunner().invoke(main, cmd)
        assert "line 5" in brief.output and "fresh()" in brief.output
        assert "old()" not in brief.output and "--show-existing" in brief.output
        full = CliRunner().invoke(main, [*cmd, "--show-existing"])
        assert full.exit_code == 0
        assert full.output.index("fresh()") < full.output.index("old()")
        assert "app.py:3" in full.output

    def test_partial_stage_and_real_crossing(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"old.swift": "x\n" * 512, "new.swift": "x\n" * 499},
            config="packs: [universal, quality]\n",
        )
        old = tmp_path / "old.swift"
        old.write_text("x\n" * 513)
        self.git(tmp_path, "add", "old.swift")
        old.write_text("x\n" * 514)
        staged = self.scan(tmp_path, "--staged")
        assert staged["lines_added"] == 1 and staged["violations"] == []
        assert self.scan(tmp_path, "--diff", "HEAD")["lines_added"] == 2
        (tmp_path / "new.swift").write_text("x\n" * 501)
        self.git(tmp_path, "add", "new.swift")
        self.git(tmp_path, "commit", "-m", "range")
        (tmp_path / "new.swift").unlink()
        old.write_text("z\n" * 900)
        for rev in ("HEAD~1..HEAD", "HEAD~1...HEAD"):
            data = self.scan(tmp_path, "--diff", rev)
            assert data["lines_added"] == 3
            assert [v["rule_id"] for v in data["violations"]] == ["max-file-size"]
            assert "501" in data["violations"][0]["message"]

    def test_rename_replacements_and_counts(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"old.swift": "x\n" * 600, "bye": "bye\n"},
            config="packs: [universal, quality]\n",
        )
        name = "new\tname\n.swift"
        self.git(tmp_path, "mv", "old.swift", name)
        (tmp_path / name).write_text("y\n" * 201 + "x\n" * 399)
        (tmp_path / "bye").unlink()
        (tmp_path / "bin").write_bytes(b"a\0b")
        (tmp_path / "link").symlink_to("bye")
        self.git(tmp_path, "add", "-A")
        data = self.scan(tmp_path, "--staged")
        assert data["files_changed"] == 4
        assert data["files_scanned"] == data["files_evaluated"] == 1
        assert data["files_binary"] == data["files_deleted"] == data["files_unreadable"] == 1
        assert sorted(v["message"].split()[1:3] for v in data["violations"]) == [
            ["lines", "added"],
            ["lines", "removed"],
        ]

    def test_project_command_once_per_scan(self, tmp_path):
        self._run_ci(
            tmp_path,
            config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: boundary
        scope: project
        command: echo run >> project.log
      - name: files
        scope: project
        command: echo {file.path} >> files.log
""",
        )
        for name in ("a", "b", "c"):
            (tmp_path / name).write_text("x")
        self.git(tmp_path, "add", "-A")
        for n in (1, 2):
            data = self.scan(tmp_path, "--staged")
            assert data["files_changed"] == 3
            assert (tmp_path / "project.log").read_text().splitlines() == ["run"] * n
            assert len((tmp_path / "files.log").read_text().splitlines()) == 3 * n

    def test_unborn_branch_and_invalid_ranges(self, tmp_path):
        self.git(tmp_path, "init")
        (tmp_path / "a").write_text("one\n")
        self.git(tmp_path, "add", "a")
        assert self.scan(tmp_path, "--staged")["lines_added"] == 1
        assert self.scan(tmp_path)["lines_added"] == 1
        for args in (
            ["--diff", "missing...HEAD"],
            ["--diff", "--stat"],
            ["--diff", "HEAD", "--staged"],
        ):
            assert (
                CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), *args]).exit_code
                != 0
            )

    def test_new_secret_in_index_is_still_blocking_with_clean_worktree(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"app.py": "pass\n"},
            config="packs: [universal]\nrules:\n  no-secrets:\n    extra_prefixes: [fake_example_]\n",
        )
        path = tmp_path / "app.py"
        path.write_text('value = "fake_example_12345678901234567890"\n')
        self.git(tmp_path, "add", "app.py")
        path.write_text("pass\n")
        result = CliRunner().invoke(
            main, ["ci", "--project-dir", str(tmp_path), "--staged", "--format", "json"]
        )
        assert result.exit_code == 1
        assert "no-secrets" in result.output
        assert self.scan(tmp_path, "--diff", "HEAD")["files_changed"] == 0

    def test_merge_base_precedes_both_branch_tips(self, tmp_path):
        self._run_ci(tmp_path, files={"app.swift": "x\n" * 499})
        self.git(tmp_path, "checkout", "-b", "base")
        (tmp_path / "app.swift").write_text("x\n" * 520)
        self.git(tmp_path, "commit", "-am", "base only")
        self.git(tmp_path, "checkout", "-b", "feature", "HEAD~1")
        (tmp_path / "app.swift").write_text("x\n" * 501)
        self.git(tmp_path, "commit", "-am", "feature")
        self.git(tmp_path, "checkout", "base")
        result = self.scan(tmp_path, "--diff", "base...feature")
        assert result["lines_added"] == 2
        assert [v["rule_id"] for v in result["violations"]] == ["max-file-size"]
        assert self.scan(tmp_path, "--diff", "base..feature")["lines_removed"] == 19
