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
