"""Prove the distinction between a runner, its shell status and its checkout."""

import json
import os
import subprocess

import pytest

from agentlint.evidence import find_receipts, git_head
from agentlint.evidence import test_result_is_reliable as reliable
from agentlint.session import drift_diagnostics
from tests.test_ci import GitRepo
from tests.test_project_evidence import POLICY, commit_hint, edit, evidence, hook, invoke, statuses
from tests.test_saved_status import assess


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    GitRepo()._run_ci(
        folder,
        config=POLICY,
        files={
            "api/app.py": "value = 1\n",
            "api/test_app.py": "import unittest\nclass Sample(unittest.TestCase):\n    def test_pass(self):\n        self.assertEqual(1,1)\n",
        },
    )
    return folder


@pytest.mark.parametrize("failed", [False, True])
def test_real_group_and_log_select_only_the_linked_checkout(repo, tmp_path, failed):
    linked = tmp_path / "feature"
    GitRepo().git(repo, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    edit(repo)
    edit(linked)
    if failed:
        (linked / "api/test_app.py").write_text("raise AssertionError('local failure')\n")
    command = "(cd ../feature/api && python3 -m unittest) > ../check.log 2>&1"
    # The hook and the shell receive the same literal command.
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=repo,
        timeout=20,
        capture_output=True,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert bool(result.returncode) == failed
    assert ("FAILED" if failed else "OK") in (tmp_path / "check.log").read_text()
    hook(repo, command, result=result.returncode)
    hook(repo, "git status --short")
    local = evidence(repo)
    assert not local["session_last_tests"] and local["other_checkout_tests"]
    assert not find_receipts(str(repo))
    message = commit_hint(repo)
    assert "different checkout" in message and str(linked) not in message
    assert "different checkout" in invoke(repo, "evidence", "--session-id", "active")
    matched = evidence(linked)
    [run] = matched["session_last_tests"]
    assert run["result"] == ("failed" if failed else "passed")
    assert run["worktree"] == str(linked) and run["revision"] == git_head(str(linked))
    assert run["command"] == "python3 -m unittest" and run["exit_code"] == result.returncode
    assert "check.log" not in json.dumps(run)
    assert bool(find_receipts(str(linked))) is not failed
    assert not evidence(linked, "other-session")["session_last_tests"]
    # A different root's project policy cannot grant the linked suite coverage.
    assert statuses(matched) == {"api": "unverified"}
    if not failed:
        hook(linked, "(cd api && python3 -m unittest) > ../check.log 2>&1")
        actual = evidence(linked)
        assert statuses(actual) == {"api": "verified"}, actual["project_verification"]


@pytest.mark.parametrize(
    "command",
    [
        "(cd api && uv run pytest > one.log 2>&1) && (cd ui && npm test > two.log 2>&1)",
        "(cd api && uv run pytest) >one.log 2>&1; tail one.log",
        "(cd api && uv run pytest) >one.log 2>&1 && git status --short",
        "{ cd api && uv run pytest; } >one.log 2>&1 || true",
        "(cd api && uv run pytest) | tail",
        "(cd api && uv run pytest) >one.log &",
    ],
)
def test_observation_of_an_ambiguous_group_never_issues_receipts(repo, command):
    edit(repo)
    assert not reliable(command)
    hook(repo, command, report={"exit_code": 0, "stdout": "12 passed in 1s"})
    hook(repo, "git status --short")
    assert not find_receipts(str(repo))
    [group] = drift_diagnostics(str(repo), "active", "claude")
    assert group["test_results"] == dict(passed=0, failed=0, skipped=0, unknown=1)
    last = group["last_test"]
    assert last["command"] == "uv run pytest" and last["exit_code"] == 0
    assert "independently verified" in last["reason"]
    text = invoke(repo, "evidence", "--session-id", "active")
    assert "uv run pytest" in text and "shell exit 0" in text and "unknown" in text
    assert git_head(str(repo))[:12] in text
    assert "independently verified" in commit_hint(repo)


@pytest.mark.parametrize(
    "command",
    [
        "echo pytest",
        "(echo pytest) > log; tail log",
        "git status",
        "(git status)",
        "{ pytest } > log",
        "((pytest))",
    ],
)
def test_no_runner_is_invented(command):
    assert assess(command, {"exit_code": 0}) is None


def test_unresolved_directory_keeps_reminder_and_explains_why(repo):
    edit(repo)
    hook(repo, "npm --prefix client --prefix api test")
    data = evidence(repo)
    [run] = data["session_last_tests"]
    assert run["result"] == "unknown" and "resolve" in run["reason"]
    assert not data["receipts"]
    assert "drift-detector" in commit_hint(repo)


def test_diagnostics_exclude_selectors_environment_and_private_logs(repo):
    command = "(cd api && PRIVATE=value uv run pytest -k privateName) >private.log 2>&1"
    hook(repo, command, result=5)
    data = evidence(repo)
    [last] = data["session_last_tests"]
    assert last["command"] == "pytest [arguments redacted]"
    assert last["exit_code"] == 5 and last["result"] == "failed"
    for leak in ["PRIVATE", "privateName", "private.log"]:
        assert leak not in json.dumps(data)
    output = invoke(repo, "status", "--diagnostics", "--session-id", "active")
    assert "shell exit 5" in output and "privateName" not in output


@pytest.mark.parametrize(
    "directory",
    ["test-results", "test-output", "playwright-report", "blob-report", "coverage", "htmlcov"],
)
def test_ignored_runner_output_does_not_invalidate_verified_edits(repo, directory):
    (repo / ".gitignore").write_text(f"{directory}/\n")
    folder = repo / "api" / directory
    folder.mkdir()
    generated = f"api/{directory}/report.js"
    edit(repo, generated)
    [group] = drift_diagnostics(str(repo), "active", "claude")
    assert not group["edited_files"]
    assert "drift-detector" not in commit_hint(repo)
    edit(repo)
    assert "drift-detector" in commit_hint(repo)
    hook(repo, "cd api && python3 -m unittest")
    assert statuses(evidence(repo))["api"] == "verified"
    edit(repo, generated, "report = 2")
    assert "drift-detector" not in commit_hint(repo)
    assert statuses(evidence(repo))["api"] == "verified"


@pytest.mark.parametrize("kind", ["tracked", "staged-delete", "ordinary", "source", "outside"])
def test_output_name_alone_does_not_clear_a_real_edit(repo, kind):
    relative = "api/test-results/page.ts"
    if kind == "source":
        relative = "api/src/page.ts"
    elif kind == "outside":
        relative = "api/test-results-saved/page.ts"
    path = repo / relative
    path.parent.mkdir()
    path.write_text("let first = 1\n")
    if kind != "ordinary":
        (repo / ".gitignore").write_text("test-results/\ntest-results-saved/\nsrc/\n")
    if kind in {"tracked", "staged-delete"}:
        git = GitRepo().git
        git(repo, "add", "-f", relative)
        if kind == "staged-delete":
            git(
                repo,
                "-c",
                "user.name=Tests",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "file",
            )
            git(repo, "rm", "--cached", relative)
    edit(repo, relative)
    [group] = drift_diagnostics(str(repo), "active", "claude")
    assert group["edited_files"] == [str(path)]
    assert "drift-detector" in commit_hint(repo)


@pytest.mark.parametrize(
    "command",
    [
        "uv run --directory ../feature/api --with playwright playwright test",
        "uv --directory ../feature/api run --quiet npx playwright test",
        "uv -q run --directory=../feature/api --with pytest-playwright python -m pytest",
    ],
)
@pytest.mark.parametrize("exit_code", [0, 3, None])
def test_direct_uv_browser_status_belongs_to_the_linked_worktree(
    repo, tmp_path, command, exit_code
):
    linked = tmp_path / "feature"
    GitRepo().git(repo, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    edit(repo)
    edit(linked)
    report = {"stdout": "12 passed in 1.2s" if "pytest" in command else "12 passed (1.2s)"}
    if exit_code is not None:
        report["exit_code"] = exit_code
    hook(repo, command, report=report)
    assert not find_receipts(str(repo))
    assert not evidence(repo)["session_last_tests"]
    assert "different checkout" in commit_hint(repo)
    [run] = evidence(linked)["session_last_tests"]
    assert run["worktree"] == str(linked) and run["revision"] == git_head(str(linked))
    assert run["exit_code"] == exit_code
    assert run["result"] == {0: "passed", 3: "failed", None: "unknown"}[exit_code]
    assert bool(find_receipts(str(linked))) == (exit_code == 0)
    assert "feature/api" not in run["command"]
    assert statuses(evidence(repo))["api"] == "unverified"


@pytest.mark.parametrize(
    "command",
    [
        "uv --quiet run playwright test --list",
        "uv run -q playwright test || true",
        "uv run --with playwright python checks/browser.py",
        "uv run --with playwright python checks/browser.py playwright test",
        "uv run --quiet echo playwright test",
        "uv --directory app run --help playwright test",
        "uv run --quiet playwright test > test.log; tail test.log",
        "uv --unknown run pytest",
        "uv run --directory --quiet pytest",
        "uv run --quiet --script pytest",
        "uv --directory= run playwright test",
    ],
)
def test_opaque_or_incomplete_browser_command_never_creates_test_proof(command):
    result = assess(command, {"exit_code": 0, "stdout": "12 passed (1.2s)"})
    assert result is None or result.result != "passed"


def test_unavailable_git_cannot_exempt_output(tmp_path, monkeypatch):
    from agentlint.utils import git

    def unavailable(*args, **kwargs):
        raise OSError("unavailable")

    monkeypatch.setattr(git.subprocess, "run", unavailable)
    for name in (
        "test-results/out.js",
        "test-results/../kept.js",
        tmp_path.parent / "test-results/a.js",
    ):
        assert not git.ignored_output(str(tmp_path), name, {"test-results"})


def test_nested_checkout_selection_stays_unverified(repo):
    edit(repo)
    hook(repo, "uv --directory api run uv --directory other run playwright test")
    assert not find_receipts(str(repo))
    [run] = evidence(repo)["session_last_tests"]
    assert run["result"] == "unknown" and "resolve" in run["reason"]
    assert "drift-detector" in commit_hint(repo)
