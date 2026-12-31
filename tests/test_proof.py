"""Use real Git revisions and processes for explicit, advisory suite proof."""

from __future__ import annotations

import json
import shlex
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.evidence import find_receipts, receipts_dir
from tests.test_ci import GitRepo
from tests.test_project_evidence import hook, invoke

CHECK = "python3 -I api/test.py"
UNIT = "pytest api -q"
POLICY = {
    "packs": ["universal"],
    "projects": {"api/": {}, "shared/": {}, "docs/": {}},
    "evidence": {
        "suites": [
            {"command": CHECK, "projects": ["api"]},
            {"command": UNIT, "projects": ["api"]},
        ],
        "requirements": [
            {"name": "recovery", "paths": ["api/*", "shared/*"], "commands": [CHECK]},
        ],
    },
}


@pytest.fixture
def repo(tmp_path):
    tree = tmp_path / "review tree"
    tree.mkdir()
    source = "print('1 passed in 0.2s')\n"
    result = GitRepo()._run_ci(
        tree,
        files={"api/test.py": source, "shared/x": "abc", "docs/x": "0"},
        config=yaml.safe_dump(POLICY),
    )
    assert result.exit_code == 0, result.output
    return tree


def verify(repo, command=CHECK, code=0):
    r = CliRunner().invoke(
        main, ["verify", "--project-dir", str(repo), "--", *shlex.split(command)]
    )
    assert r.exit_code == code, (r.output, r.exception)
    return r.output


def explain(repo, command=CHECK, *args):
    data = json.loads(invoke(repo, "evidence", "--explain", "--json", *args))
    return next(s for s in data["suites"] if s["command"] == command)


def test_verify_runs_with_direct_network_access_denied(repo):
    (repo / "api" / "test.py").write_text(
        "import socket\n"
        "try:\n"
        "    with socket.socket() as s: s.bind(('127.0.0.1', 0))\n"
        "except PermissionError:\n"
        "    print('1 passed in 0.2s')\n"
        "else:\n"
        "    raise SystemExit(9)\n"
    )
    assert "Verified" in verify(repo)
    assert explain(repo)["status"] == "verified"


def test_plain_terminal_entry_and_input_binding(repo):
    assert explain(repo)["reason"] == "unobserved"
    assert "passed" in verify(repo)
    [receipt] = find_receipts(str(repo))
    assert receipt["capture"] == "start-and-completion"
    assert receipt["projects"] == ["api"]
    assert explain(repo)["status"] == "verified"
    assert explain(repo, UNIT)["reason"] == "unobserved"
    (repo / "docs/x").write_text("unrelated")
    assert explain(repo)["status"] == "verified"
    (repo / "shared/x").write_text("later")
    assert explain(repo)["reason"] == "changed_inputs"
    assert "changed" in invoke(repo, "evidence", "--explain")
    verify(repo)
    (repo / "api/test.py").write_text("pass")
    assert explain(repo)["reason"] == "changed_inputs"
    GitRepo().git(repo, "commit", "-qam", "new commit")
    assert explain(repo)["reason"] == "stale_commit"


def test_verify_real_unittest_rejects_zero_exit_when_all_cases_skip(repo, monkeypatch):
    command = "python3 -m unittest discover -s api"
    policy = repo / "agentlint.yml"
    policy.write_text(policy.read_text().replace(CHECK, command))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    (repo / "api/test.py").write_text(
        "import os, unittest\n"
        "class Example(unittest.TestCase):\n"
        "    @unittest.skipIf(os.getenv('SKIP_EXAMPLE'), 'unavailable')\n"
        "    def test_output(self): print('Processed 2 skipped rows')\n"
    )
    monkeypatch.delenv("SKIP_EXAMPLE", raising=False)
    verify(repo, command)
    assert explain(repo, command)["status"] == "verified"
    monkeypatch.setenv("SKIP_EXAMPLE", "1")
    assert "skipped=1" in verify(repo, command, code=1)
    assert explain(repo, command)["reason"] == "skipped"
    assert not find_receipts(str(repo))


def test_an_inferred_project_cannot_cancel_an_independent_named_suite(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    hook(repo, UNIT, cwd=repo / "shared", result=1)
    assert explain(repo, UNIT)["status"] == "verified"
    [receipt] = find_receipts(str(repo))
    assert receipt["projects"] == ["api"]
    hook(repo, UNIT, result=1)
    assert explain(repo, UNIT)["reason"] == "failed"
    assert not find_receipts(str(repo))


def test_pending_result_preserves_inputs_for_final_host_completion(repo):
    hook(repo, UNIT, event="PreToolUse", call="poll")
    hook(repo, UNIT, call="poll", report={"session_id": 112})
    assert explain(repo, UNIT)["status"] != "verified"
    hook(repo, UNIT, call="poll", result=0)
    assert explain(repo, UNIT)["status"] == "verified"
    hook(repo, UNIT, event="PreToolUse", call="next")
    hook(repo, UNIT, call="next", report={"status": "running"})
    (repo / "api/test.py").write_text("changed=1\n")
    hook(repo, UNIT, call="next", result=0)
    assert explain(repo, UNIT)["status"] != "verified"


def test_exact_redacted_suite_keeps_input_and_invalidation_checks(repo):
    cmd = "env MODE=local uv run --frozen python smoke_browser.py"
    path = repo / "agentlint.yml"
    path.write_text(path.read_text().replace(CHECK, cmd))
    (repo / "api/test.py").write_text("updated=True\n")
    hook(repo, cmd, event="PreToolUse", call="a")
    hook(repo, cmd, call="a")
    assert explain(repo, cmd)["status"] == "verified"
    [receipt] = find_receipts(str(repo))
    assert receipt["command"] == "[redacted]"
    assert "MODE=local" not in json.dumps(receipt)
    scan = json.loads(invoke(repo, "ci", "--format", "json"))
    assert "MODE=local" not in json.dumps(scan["project_verification"])
    hook(repo, cmd, call="b", result=1)
    assert not find_receipts(str(repo))
    assert explain(repo, cmd)["reason"] == "failed"


def test_expiry_session_and_worktree_are_explanations_only(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    assert explain(repo, UNIT, "--session-id", "active")["status"] == "verified"
    assert explain(repo, UNIT, "--session-id", "other")["reason"] == "other_session"
    other = repo.parent / "linked"
    GitRepo().git(repo, "worktree", "add", "-q", "--detach", str(other), "HEAD")
    assert explain(other, UNIT)["reason"] == "other_worktree"
    assert not find_receipts(str(other))
    [file] = receipts_dir().glob("*.json")
    row = json.loads(file.read_text())
    row["created_at"] = (datetime.now(UTC) - timedelta(days=5)).isoformat()
    file.write_text(json.dumps(row))
    assert explain(repo, UNIT)["reason"] == "expired"
    assert not find_receipts(str(repo))


def test_filtered_command_and_collection_do_not_satisfy_suite(repo):
    hook(repo, UNIT + " -k subset")
    assert explain(repo, UNIT)["reason"] == "filtered"
    hook(repo, UNIT + " --collect-only")
    assert explain(repo, UNIT)["status"] == "unverified"
    hook(repo, UNIT)
    assert explain(repo, UNIT)["reason"] == "completion_only"
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    assert explain(repo, UNIT)["status"] == "verified"
    hook(repo, UNIT, result=1)
    assert explain(repo, UNIT)["reason"] == "failed"
    assert not find_receipts(str(repo), kind="test-run") or all(
        x["command"] != UNIT for x in find_receipts(str(repo), kind="test-run")
    )


@pytest.mark.parametrize(
    "result,reason",
    [
        ({"test_report": dict(passed=3, failed=0, skipped=1, unknown=0)}, "skipped"),
        ({"stdout": "4 passed, 1 skipped in 0.03s"}, "skipped"),
        ({"stdout": "1 passed, 7 deselected in 0.01s"}, "filtered"),
        ({"stdout": "0 tests completed"}, "skipped"),
        ({"test_report": {}}, "unknown"),
        ({"exit_code": 1}, "failed"),
    ],
)
def test_partial_reports_are_not_proof_or_receipts(repo, result, reason):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT, report={"exit_code": 0, **result})
    assert not find_receipts(str(repo))
    assert explain(repo, UNIT)["reason"] == reason
    assert not list(receipts_dir().glob("*.json"))
    for file in receipts_dir().rglob("*.json"):
        assert UNIT not in file.read_text()


def test_never_run_a_configured_command_on_an_implicit_or_partial_match(repo):
    verify(repo, CHECK + " --extra", code=2)
    verify(repo, "echo pytest", code=2)
    assert not receipts_dir().exists()
    (repo / "api/test.py").write_text(
        "from pathlib import Path\nPath('shared/x').write_text('edited')\n"
    )
    verify(repo, code=1)
    assert explain(repo)["reason"] == "changed_inputs"
    (repo / "api/test.py").write_text("raise SystemExit(7)")
    verify(repo, code=7)
    assert explain(repo)["reason"] == "failed"
    (repo / "api/test.py").write_text("print('2 passed, 1 skipped in 1s')")
    verify(repo, code=1)
    assert explain(repo)["reason"] == "skipped"


@pytest.mark.parametrize(
    "text,reason",
    [
        ("1 failed, 12 passed in 0.1s", "failed"),
        ("3 passed, 1 failed in 3s", "failed"),
        ("ℹ fail 1", "failed"),
        ("# tests 0\n# pass 0\n# fail 0", "skipped"),
        ("ℹ tests 0", "skipped"),
        ("Ran 0 tests in 0.02s\n\nOK", "skipped"),
        ("5 tests collected in 0.1s", "skipped"),
        ("Test run with 0 tests passed", "skipped"),
        ("4 passed, 2 deselected", "filtered"),
        ("> Task :package:testDebugUnitTest FROM-CACHE", "skipped"),
        ("1 passed, 0 failed", None),
        ("✔ handles 2 failed requests safely\nℹ pass 1\nℹ fail 0", None),
    ],
)
def test_wrapper_summaries_override_a_zero_exit(repo, text, reason):
    hook(repo, CHECK, event="PreToolUse")
    hook(repo, CHECK, report={"exit_code": 0, "stdout": text})
    assert explain(repo)["reason"] == reason


def test_cli_can_explain_command_scope_without_running_anything(repo, monkeypatch):
    for command, reason in [
        ("unfamiliar-runner --password private", "unsupported_runner"),
        ("echo pytest", "unsupported_runner"),
        ("pytest --collect-only", "not_executed"),
        (UNIT + " --dry-run", "not_executed"),
        ("pytest -k private api -q", "filtered"),
        (UNIT + " -k private", "filtered"),
        ("pytest more_tests", "unscoped"),
        (UNIT + " || true", "unknown"),
        (UNIT, "unobserved"),
        (CHECK, "unobserved"),
    ]:
        args = ["evidence", "--explain", "--command", command]
        data = json.loads(invoke(repo, *args, "--json"))
        assert data["command_scope"]["reason"] == reason, (command, data["command_scope"])
        assert "private" not in json.dumps(data["command_scope"])
        assert data["command_scope"]["explanation"] in invoke(repo, *args)
    assert "requires" in invoke(repo, "evidence", "--command", "pytest", exit_code=2)
    assert not receipts_dir().exists()


@pytest.mark.parametrize("filters", [False, True])
def test_failed_launch_and_an_unobserved_partial_run(repo, monkeypatch, filters):
    from types import SimpleNamespace

    import agentlint.verification as verification

    if filters:
        GitRepo().git(repo, "config", "filter.fixture.clean", "cat")
    verify(repo)

    def unavailable(args, *a, **kw):
        assert tuple(args) == tuple(shlex.split(CHECK))
        raise FileNotFoundError

    # Narrow the failure to this suite. Filter-aware Git can use the same launcher.
    monkeypatch.setattr(verification, "offline", SimpleNamespace(popen_offline=unavailable))
    verify(repo, code=1)
    assert explain(repo)["reason"] == "unknown"
    assert not find_receipts(str(repo))
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    assert explain(repo, UNIT)["status"] == "verified"
    hook(repo, UNIT, report={"exit_code": 0, "truncated": True})
    assert explain(repo, UNIT)["reason"] == "unknown"


def test_bad_records_cannot_issue_proof_from_observation_storage(repo):
    verify(repo)
    [original] = receipts_dir().glob("*.json")
    observations = receipts_dir() / "observations"
    observations.mkdir()
    original.rename(observations / original.name)
    assert explain(repo)["reason"] == "unobserved"
    assert not find_receipts(str(repo))


def test_requirement_edits_invalidate_both_views(repo):
    (repo / "api/local").write_text("change")
    verify(repo)
    (repo / "shared/x").write_text("different")
    data = json.loads(invoke(repo, "evidence", "--json", "--explain"))
    assert data["suites"][0]["reason"] == "changed_inputs"
    assert all(row["status"] == "unverified" for row in data["project_verification"])


def test_verify_does_not_inherit_a_different_host_checkout(repo, monkeypatch):
    foreign = repo.parent / "host"
    GitRepo().git(repo, "worktree", "add", "-q", "--detach", str(foreign), "HEAD")
    (foreign / "api/test.py").write_text("raise SystemExit(23)")
    monkeypatch.chdir(repo)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(foreign))
    result = CliRunner().invoke(main, ["verify", "--", *shlex.split(CHECK)])
    assert result.exit_code == 0, result.output
    assert explain(repo)["status"] == "verified"
    assert not find_receipts(str(foreign))


@pytest.mark.parametrize(
    ("command", "reason"),
    [
        ("pytest api -k partial", "filtered"),
        ("swift test --filter Focused", "filtered"),
        ("npx playwright test --grep example", "filtered"),
        ("swift test list", "not_executed"),
        ("./gradlew test --tests example", "filtered"),
        ("node --test --test-name-pattern=one", "filtered"),
        ("xcodebuild test -only-testing:Focused", "filtered"),
    ],
)
def test_policy_does_not_turn_a_selector_into_a_full_suite(repo, command, reason):
    data = json.loads(invoke(repo, "evidence", "--explain", "--command", command, "--json"))
    assert data["command_scope"]["reason"] == reason
    if reason == "filtered":
        (repo / "agentlint.yml").write_text(
            yaml.safe_dump(
                {
                    "packs": ["universal"],
                    "projects": {"api/": {}},
                    "evidence": {"suites": [dict(command=command, projects=["api"])]},
                }
            )
        )
        hook(repo, command, event="PreToolUse")
        hook(repo, command)
        assert explain(repo, command)["reason"] == reason


def test_environment_cannot_silently_filter_explicit_verification(repo, monkeypatch):
    runner = repo / "pytest"
    runner.write_text("#!/bin/sh\nprintf '1 passed\\n'\n")
    runner.chmod(0o755)
    import os

    monkeypatch.setenv("PATH", f"{repo}{os.pathsep}{os.environ['PATH']}")
    verify(repo, UNIT)
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only -qq")
    verify(repo, UNIT, code=1)
    assert explain(repo, UNIT)["status"] == "unverified"
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k onlyone")
    verify(repo, UNIT, code=1)
    assert explain(repo, UNIT)["reason"] == "filtered"
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q")
    verify(repo, UNIT)


def test_newer_failed_external_result_and_malformed_records(repo):
    verify(repo)
    [path] = receipts_dir().glob("*.json")
    earlier = json.loads(path.read_text())
    for name, row in (
        ("v", dict(earlier, v=True)),
        ("bad-list", []),
        ("bad-date", dict(earlier, created_at="tomorrow")),
        (
            "future",
            dict(
                earlier,
                result="failed",
                created_at=(datetime.now(UTC) + timedelta(days=2)).isoformat(),
            ),
        ),
    ):
        (receipts_dir() / (name + ".json")).write_text(json.dumps(row))
    (receipts_dir() / "link.json").symlink_to(path)
    (receipts_dir() / "big.json").write_bytes(b"x" * 1_000_001)
    assert len(find_receipts(str(repo))) == 1
    failure = dict(earlier, exit_code=1, result="failed", created_at=datetime.now(UTC).isoformat())
    (receipts_dir() / "failure.json").write_text(json.dumps(failure))
    assert explain(repo)["reason"] == "failed"
    assert not find_receipts(str(repo), kind="test-run")


def test_unknown_inputs_and_revoked_manual_review(repo):
    from agentlint.config import load_config
    from agentlint.evidence import git_head, write_receipt
    from agentlint.proof import Proof
    from agentlint.verification import ProjectChanges

    root = str(repo)
    settings = load_config(root).hook_rules["_evidence"]
    changes = ProjectChanges(root, settings)
    head = git_head(root)
    assert Proof(changes, None).suites()[0]["reason"] == "unknown_inputs"
    for sha, verdict, expected in (
        ("a" * 40, "passed", "stale_commit"),
        (head, "passed", None),
        (head, "failed", "failed"),
    ):
        path = write_receipt("review", command="", repo=root, exit_code=None, result=verdict)
        path.write_text(
            json.dumps({**json.loads(path.read_text()), "check": "device", "git_sha": sha})
        )
        assert Proof(changes, head).review("device")["reason"] == expected
    verify(repo)
    for project in ("api", "shared"):
        changes.files[project][project + "/input"] = None
        assert Proof(changes, head).suites()[0]["reason"] == "unknown_inputs"
        changes.files.clear()
    hook(repo, UNIT, cwd=repo / "api")
    assert explain(repo, UNIT)["reason"] == "unscoped"


def test_requirement_bindings_also_protect_commit_reminders(repo, monkeypatch):
    from agentlint.config import load_config
    from agentlint.verification import ProjectChanges, uncovered_edits

    root = str(repo)
    settings = load_config(root).hook_rules["_evidence"]
    state = {"edited_files": ["api/input"]}
    (repo / "api/input").write_text("version")
    verify(repo)
    receipts = find_receipts(root)
    assert not uncovered_edits(root, settings, state, receipts)
    (repo / "shared/x").write_text("new grammar")
    assert uncovered_edits(root, settings, state, receipts) == ["api/input"]

    def unavailable(self):
        raise OSError

    monkeypatch.setattr(ProjectChanges, "checkout", unavailable)
    assert uncovered_edits(root, settings, state, receipts) == ["api/input"]
