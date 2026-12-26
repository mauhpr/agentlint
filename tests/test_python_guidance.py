"""Syntax diagnostics must use the project metadata of the actual Git input."""

import json
import platform
import shlex
import sys

import pytest
from click.testing import CliRunner

from agentlint import __version__
from agentlint.ci_changes import CIScan
from agentlint.cli import main
from agentlint.core.analysis import AnalysisDiagnostic
from agentlint.python_guidance import python_guidance
from tests.test_ci import GitRepo
from tests.test_reliable_evaluation import scan

REQ = ">=3.14,<3.15"
PYPROJECT = f'[project]\nrequires-python = "{REQ}"\n'
BAD = "def unfinished(private_source\n"
VALID = "try:\n    f()\nexcept TypeError, ValueError:\n    pass\n"


def init(root, files):
    GitRepo()._run_ci(root, config="packs: [python, quality]\n", files=files)


@pytest.mark.parametrize("mode", ["--staged", "HEAD^..HEAD", "HEAD^...HEAD"])
def test_nearest_project_uses_the_index_or_commit_and_preserves_a_real_error(tmp_path, mode):
    init(tmp_path, {"pyproject.toml": '[project]\nrequires-python = ">=3.11"\n'})
    directory = tmp_path / "api layer"
    (directory / "src").mkdir(parents=True)
    (directory / "src/broken.py").write_text(BAD)
    (directory / "pyproject.toml").write_text(PYPROJECT)
    git = GitRepo().git
    git(tmp_path, "add", ".")
    args = ["--staged"]
    if mode != "--staged":
        git(tmp_path, "commit", "-qm", "example")
        args = ["--diff", mode]
    (directory / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.12"\n')
    (directory / "src/.python-version").write_text("3.11\n")
    data = scan(tmp_path, *args, "--require-complete", exit_code=1)
    assert data["status"] == "incomplete" and data["files_incomplete"] == 1
    issue = data["analysis_diagnostics"][0]
    assert issue["reason"] == "SyntaxError" and issue["line"] == 1
    info = issue["python_project"]
    assert info["source"] == "api layer/pyproject.toml" and info["requires_python"] == REQ
    assert info["interpreter_matches"] == (sys.version_info[:2] == (3, 14))
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), *args, "--require-complete"]
    )
    assert text.exit_code == 1 and platform.python_version() in text.output
    assert text.output.count("api layer/pyproject.toml") == 1
    assert "private_source" not in text.output + json.dumps(data)
    if info["interpreter_matches"]:
        assert not info["retry_command"] and "Check source syntax" in text.output
    else:
        assert shlex.split(info["retry_command"]) == [
            "uvx",
            "--python",
            REQ,
            "--from",
            f"agentlint=={__version__}",
            "agentlint",
            "ci",
            *args,
            "--require-complete",
        ]
        assert info["retry_command"] in text.output


def test_python_314_syntax_keeps_the_interpreter_dependent_result(tmp_path):
    init(tmp_path, {"pyproject.toml": PYPROJECT})
    (tmp_path / "module.py").write_text(VALID)
    older = sys.version_info < (3, 14)
    data = scan(tmp_path, "--require-complete", exit_code=int(older))
    if older:
        assert data["analysis_diagnostics"][0]["python_project"]["retry_command"]
    else:
        assert data["analysis_diagnostics"] == []


@pytest.mark.parametrize("args", [["--staged"], ["--diff", "HEAD^...HEAD"], ["--diff", "HEAD"]])
def test_original_snapshot_keeps_its_own_requirement(tmp_path, args):
    init(tmp_path, {"broken.py": BAD, "pyproject.toml": PYPROJECT})
    (tmp_path / "broken.py").write_text("pass\n")
    (tmp_path / "pyproject.toml").write_text('[project]\nrequires-python = ">=3.11"\n')
    GitRepo().git(tmp_path, "add", ".")
    if args[-1] == "HEAD^...HEAD":
        GitRepo().git(tmp_path, "commit", "-qm", "fixed")
    issues = scan(tmp_path, *args)["analysis_diagnostics"]
    assert issues and all(i["snapshot"] == "before" for i in issues)
    assert all(i["python_project"]["requires_python"] == REQ for i in issues)


def test_live_hook_pin_and_ci_checkout_are_source_free(tmp_path):
    pin = "3.14" if sys.version_info[:2] != (3, 14) else "3.13"
    init(tmp_path, {"lib/.python-version": pin + "\n"})
    target = tmp_path / "lib/example.py"
    target.write_text(BAD)
    args = [
        "check",
        "--adapter",
        "claude",
        "--event",
        "PostToolUse",
        "--project-dir",
        str(tmp_path),
    ]
    result = CliRunner().invoke(
        main,
        args,
        input=json.dumps({"tool_name": "Edit", "tool_input": {"file_path": str(target)}}),
    )
    assert result.exit_code == 0
    assert "SyntaxError" in result.output and "private_source" not in result.output
    assert "lib/.python-version" in result.output and f"uvx --python {pin}" in result.output
    data = scan(tmp_path)
    assert data["analysis_diagnostics"][0]["python_project"]["requires_python"] == pin


def test_matching_python_keeps_the_syntax_error_without_suggesting_a_retry(tmp_path):
    init(tmp_path, {"pyproject.toml": '[project]\nrequires-python = ">=3.11"\n'})
    (tmp_path / "bad.py").write_text(BAD)
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), "--require-complete"])
    assert result.exit_code == 1 and "SyntaxError" in result.output
    assert "The running interpreter matches" in result.output and "uvx" not in result.output


def test_renamed_module_uses_the_original_directory_for_before_diagnostics(tmp_path):
    content = "# unchanged line\n" * 20
    init(
        tmp_path,
        {
            "old/broken.py": content + BAD,
            "old/pyproject.toml": PYPROJECT,
            "new/.python-version": "3.12\n",
        },
    )
    git = GitRepo().git
    git(tmp_path, "mv", "old/broken.py", "new/fixed.py")
    (tmp_path / "new/fixed.py").write_text(content + "pass\n")
    git(tmp_path, "add", ".")
    issues = scan(tmp_path, "--staged")["analysis_diagnostics"]
    assert issues and all(i["snapshot"] == "before" for i in issues)
    assert all(i["python_project"]["source"] == "old/pyproject.toml" for i in issues)


@pytest.mark.parametrize(
    ("diff", "snapshot"),
    [("HEAD...--help", "before"), ("-h...HEAD", "before"), ("HEAD..-v", "after")],
)
def test_invalid_git_arguments_cannot_hide_or_change_a_diagnostic(tmp_path, diff, snapshot):
    issue = AnalysisDiagnostic("rule", "broken.py", snapshot, "skipped", "SyntaxError")
    assert python_guidance([issue], str(tmp_path), CIScan(str(tmp_path), diff, False)) == [issue]


def test_unusable_index_metadata_is_ignored(tmp_path):
    init(tmp_path, {"base.py": "pass\n"})
    (tmp_path / ".python-version").write_text("3.14; echo private_metadata")
    (tmp_path / "pyproject.toml").write_text("#" * 300_000 + "\n" + PYPROJECT)
    (tmp_path / "bad.py").write_text(BAD)
    GitRepo().git(tmp_path, "add", ".")
    data = scan(tmp_path, "--staged", "--require-complete", exit_code=1)
    assert data["analysis_diagnostics"] and "private_" not in json.dumps(data)
    assert not any(row.get("python_project") for row in data["analysis_diagnostics"])


@pytest.mark.parametrize(
    "source",
    [
        "invalid toml private_metadata",
        "[project]\nrequires-python=123",
        '[project]\nrequires-python="3.14; echo private_metadata"',
        '[project]\nrequires-python=">=3.14,<"',
        "project = 1",
        # Pytest exports the case ID to child processes. Keep the oversized
        # fixture out of the environment so Linux can still launch Git.
        pytest.param("#" * 300_000 + "\n" + PYPROJECT, id="oversized-pyproject"),
    ],
)
def test_invalid_metadata_cannot_supply_commands_or_hide_syntax_errors(tmp_path, source):
    init(tmp_path, {"pyproject.toml": source})
    (tmp_path / "bad.py").write_text(BAD)
    data = scan(tmp_path, "--require-complete", exit_code=1)
    assert data["analysis_diagnostics"] and "private_" not in json.dumps(data)
    assert not any(row.get("python_project") for row in data["analysis_diagnostics"])


def test_requirement_lookup_stays_inside_the_project(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    init(root, {"base.py": "pass\n"})
    (tmp_path / "pyproject.toml").write_text(PYPROJECT)
    (root / "pyproject.toml").symlink_to(tmp_path / "pyproject.toml")
    (root / "bad.py").write_text(BAD)
    for args in ([], ["--staged"]):
        if args:
            GitRepo().git(root, "add", ".")
        data = scan(root, *args)
        assert data["analysis_diagnostics"]
        assert not any(row.get("python_project") for row in data["analysis_diagnostics"])
