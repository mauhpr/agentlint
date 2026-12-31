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


def test_observation_details_remain_scoped_and_show_stale_success(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    row = explain(repo, UNIT, "--session-id", "active")
    observed = row["observation"]
    assert row["status"] == "verified"
    assert observed["runner"] == "pytest"
    assert observed["worktree"] == str(repo.resolve())
    assert observed["revision"] == find_receipts(str(repo))[0]["git_sha"]
    assert observed["fresh"] and observed["observed_at"].endswith("+00:00")
    assert observed["exit_code"] == 0 and observed["result"] == "passed"
    assert observed["capture"] == "start-and-completion"
    assert observed["selection"] == "declared" and observed["filter"] is None
    hidden = explain(repo, UNIT, "--session-id", "different")
    assert hidden["observation"] is None and hidden["receipt_source"] is None
    (repo / "api/test.py").write_text("pass")
    GitRepo().git(repo, "commit", "-qam", "second")
    changed = explain(repo, UNIT)
    assert changed["reason"] == "stale_commit" and changed["observation"] == observed
    output = invoke(repo, "evidence", "--explain")
    assert "pytest · observed passed · exit 0" in output and observed["revision"][:12] in output


@pytest.mark.parametrize("status", ["cancelled", "timed_out"])
def test_stopped_reruns_invalidate_pass_with_specific_reason(repo, status):
    for report in ({"exit_code": 0}, {"status": status, "stderr": "internal text"}):
        hook(repo, UNIT, event="PreToolUse")
        hook(repo, UNIT, report=report)
    stopped = explain(repo, UNIT)
    assert stopped["reason"] == status
    assert stopped["observation"]["result"] == status
    assert stopped["observation"]["exit_code"] is None
    assert stopped["observation"]["capture"] == "start-only"
    assert not find_receipts(str(repo))
    assert "internal text" not in json.dumps(stopped)


@pytest.mark.parametrize("selector", ["-k", "-m"])
def test_only_disclose_known_selector_without_filter_value(repo, selector):
    hook(repo, UNIT + " " + selector + " private_scenario")
    result = explain(repo, UNIT)
    assert result["observation"]["filter"] == selector
    assert result["observation"]["selection"] == "filtered"
    assert result["reason"] == "filtered"
    assert "private_scenario" not in json.dumps(result)


def test_external_data_never_manufactures_valid_provenance(repo):
    verify(repo)
    [path] = receipts_dir().glob("*.json")
    original = json.loads(path.read_text())
    for invalid in [
        "0001-01-01T00:00:00+01:00",
        datetime.now(UTC).replace(tzinfo=None).isoformat(),
    ]:
        path.write_text(json.dumps(dict(original, created_at=invalid)))
        assert explain(repo)["reason"] == "unobserved"
    path.write_text(
        json.dumps(
            dict(
                original,
                result=["receipt-only-result"],
                git_sha="receipt-only-revision",
                exit_code=False,
                capture="receipt-only-capture",
            )
        )
    )
    row = explain(repo)
    assert row["observation"]["result"] == "unknown"
    assert row["observation"]["revision"] is None and row["observation"]["exit_code"] is None
    assert row["status"] == "unverified"
    assert "receipt-only-" not in json.dumps(row)
    path.write_text(json.dumps(original))
    (receipts_dir() / "failure.json").write_text(json.dumps(dict(original, result="failed")))
    assert explain(repo)["reason"] == "failed"


@pytest.mark.parametrize(
    "command, detail",
    [
        (UNIT + " || true", "failure"),
        (UNIT + " | tail -n 5", "pipeline"),
        (UNIT + " &", "background"),
        (UNIT + "; echo private", "multiple commands"),
        (
            "(set -e; (pytest api -q)) > private.log 2>&1; rc=$?; tail -8 private.log; exit $rc",
            "shell group",
        ),
        ('pytest "$private"', "shell expression"),
    ],
)
def test_command_scope_explains_wrappers_even_when_suite_previously_passed(repo, command, detail):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT, report={"exit_code": 0, "stdout": "1 passed"})
    assert explain(repo, UNIT)["status"] == "verified"
    args = ["evidence", "--explain", "--command", command]
    report = json.loads(invoke(repo, *args, "--json"))
    scope = report["command_scope"]
    assert scope["status"] == "unverified" and scope["reason"] == "unknown"
    assert detail in scope["explanation"].lower()
    assert "agentlint verify" in scope["explanation"] and "private" not in json.dumps(scope)
    assert scope["explanation"] in invoke(repo, *args)
    assert explain(repo, UNIT)["status"] == "verified"


@pytest.mark.parametrize(
    ("response", "reason", "code"),
    [
        ({"exit_code": 0, "exitCode": 1}, "failed", None),
        ({"returncode": 4, "return_code": 0}, "failed", None),
        ({"exit_code": 0, "returncode": False}, "unknown", None),
        ({"exit_code": 0, "status": "canceled"}, "cancelled", 0),
        ({"exit_code": 0, "status": "skipped"}, "skipped", 0),
    ],
)
def test_inconsistent_or_unrun_completion_cannot_confirm_suite(repo, response, reason, code):
    for report in ({"exit_code": 0}, response):
        hook(repo, UNIT, event="PreToolUse")
        hook(repo, UNIT, report=dict(report, stdout="1 passed"))
    row = explain(repo, UNIT)
    assert row["status"] == "unverified" and row["reason"] == reason
    assert row["observation"]["exit_code"] == code


def test_equal_exit_aliases_can_confirm_suite(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT, report={"exit_code": 0, "exit_status": 0, "stdout": "1 passed"})
    assert explain(repo, UNIT)["status"] == "verified"


def test_stopped_command_uses_starting_commit(repo):
    hook(repo, UNIT, event="PreToolUse", call="one")
    git = GitRepo().git
    git(repo, "branch", "original")
    git(repo, "commit", "--allow-empty", "-qm", "second")
    hook(repo, UNIT, report={"status": "cancelled"}, call="one")
    record = explain(repo, UNIT)
    assert record["reason"] == "stale_commit"
    assert record["observation"]["result"] == "cancelled"
    assert record["observation"]["capture"] == "start-only"
    git(repo, "switch", "-q", "original")
    assert explain(repo, UNIT)["reason"] == "cancelled"


def test_scope_proof_distinguishes_latest_observed_failure(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    git = GitRepo().git
    git(repo, "branch", "original")
    git(repo, "commit", "--allow-empty", "-qm", "different")
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT, result=1)
    failure = explain(repo, UNIT)["observation"]
    git(repo, "switch", "-q", "original")
    row = explain(repo, UNIT)
    assert row["status"] == "verified"
    assert row["observation"]["revision"] == failure["revision"]
    assert row["observation"]["result"] == "failed"
    assert row["observation"]["scope_reason"] == "stale_commit"
    assert row["proof"]["result"] == "passed"
    assert row["proof"]["revision"] != failure["revision"]
    text = invoke(repo, "evidence", "--explain")
    assert "observed failed" in text and "Matching proof" in text
    assert "observed passed" in text and "tested commit differs" in text


def test_filtered_followup_displays_both_observation_and_earlier_exact_pass(repo):
    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    hook(repo, UNIT + " -k private-case", report={"exit_code": 0})
    row = explain(repo, UNIT)
    assert row["status"] == "verified"
    assert row["observation"]["filter"] == "-k"
    assert row["observation"]["scope_reason"] == "filtered"
    assert row["proof"]["result"] == "passed" and row["proof"]["filter"] is None
    assert "private-case" not in json.dumps(row)


@pytest.mark.parametrize("via_hook", [True, False])
def test_observed_pass_with_changed_inputs_never_becomes_proof(repo, via_hook):
    src = "from pathlib import Path\nPath('shared/x').write_text('changed')\nprint('1 passed')\n"
    (repo / "api/test.py").write_text(src)
    if via_hook:
        hook(repo, CHECK, event="PreToolUse")
        (repo / "shared/x").write_text("changed")
        hook(repo, CHECK, report={"exit_code": 0, "stdout": "1 passed"})
    else:
        verify(repo, CHECK, code=1)
    row = explain(repo)
    assert row["reason"] == "changed_inputs" and row["status"] == "unverified"
    assert row["proof"] is None
    assert row["observation"]["result"] == "passed"
    assert row["observation"]["exit_code"] == 0


@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
@pytest.mark.parametrize(
    ("flags", "reason", "activity"),
    [
        ({"is_interrupt": True}, "cancelled", "cancelled"),
        ({"failure_type": "permission_denied"}, "declined", "host_denied"),
    ],
)
def test_host_stop_cannot_certify_runner(repo, event, flags, reason, activity):
    from agentlint.activity import snapshot

    hook(repo, UNIT, event="PreToolUse", call="one")
    invoke(
        repo,
        "check",
        "--adapter",
        "claude",
        "--event",
        event,
        payload=dict(
            tool_name="Bash",
            tool_input={"command": UNIT},
            session_id="active",
            agent_id="worker",
            tool_use_id="one",
            cwd=str(repo),
            tool_response={"exit_code": 0, "stdout": "1 passed"},
            **flags,
        ),
    )
    [action] = snapshot(str(repo))["actions"]
    assert action["state"] == activity
    row = explain(repo, UNIT)
    assert row["status"] == "unverified" and row["reason"] == reason
    assert row["observation"]["result"] == reason and row["proof"] is None


def test_selected_session_filters_before_invalidation(repo):
    for session, code in (("first", 0), ("second", 1)):
        hook(repo, UNIT, event="PreToolUse", session=session)
        hook(repo, UNIT, result=code, session=session)
    first = json.loads(invoke(repo, "evidence", "--explain", "--json", "--session-id", "first"))
    assert first["suites"][1]["status"] == "verified"
    assert len(first["receipts"]) == 1
    assert first["session_last_tests"][0]["result"] == "passed"
    combined = json.loads(invoke(repo, "evidence", "--explain", "--json"))
    assert combined["suites"][1]["reason"] == "failed"
    assert not combined["receipts"]


def test_drift_cannot_change_the_host_selected_by_available_receipts(repo, monkeypatch):
    from agentlint import review_store
    from agentlint.session import native_key

    hook(repo, UNIT, event="PreToolUse")
    hook(repo, UNIT)
    args = ("evidence", "--explain", "--json", "--session-id", "active")
    assert json.loads(invoke(repo, *args))["session_last_tests"]
    [path] = receipts_dir().glob("*.json")
    row = json.loads(path.read_text())
    path.write_text(json.dumps(dict(row, session_id=native_key("codex", "active"))))
    monkeypatch.setattr(review_store, "_path", lambda: repo.parent / "absent")
    selected = json.loads(invoke(repo, *args))
    assert selected["suites"][1]["status"] == "verified"
    assert not selected["session_last_tests"]


def test_completion_after_head_change_keeps_the_starting_revision(repo):
    from agentlint.evidence import git_head

    original = git_head(str(repo))
    hook(repo, UNIT, event="PreToolUse", call="first")
    git = GitRepo().git
    git(repo, "branch", "original")
    git(repo, "commit", "--allow-empty", "-qm", "second")
    hook(repo, UNIT, call="first")
    record = explain(repo, UNIT)
    assert record["reason"] == "stale_commit"
    assert record["observation"]["result"] == "passed"
    assert record["observation"]["revision"] == original
    git(repo, "switch", "-q", "original")
    assert explain(repo, UNIT)["reason"] == "changed_inputs"


def test_overlapping_stops_do_not_claim_a_commit(repo):
    for _ in range(2):
        hook(repo, UNIT, event="PreToolUse")
    for _ in range(2):
        hook(repo, UNIT, report={"status": "cancelled"})
        observation = explain(repo, UNIT)["observation"]
        assert observation["result"] == "cancelled"
        assert observation["revision"] is None


def _pass_unit(repo, *, session="active"):
    hook(repo, UNIT, event="PreToolUse", session=session)
    hook(repo, UNIT, session=session)
    assert explain(repo, UNIT)["status"] == "verified"


@pytest.mark.parametrize(
    "outcome", [{"exit_code": 1}, {"status": "cancelled"}, {"status": "skipped"}]
)
def test_overlapping_failures_invalidate_pass_but_never_guess_revision(repo, outcome):
    _pass_unit(repo)
    for _ in range(2):
        hook(repo, UNIT, event="PreToolUse")
    for _ in range(2):
        hook(repo, UNIT, report=outcome)
        row = explain(repo, UNIT)
        assert row["status"] == "unverified"
        assert row["proof"] is None and row["observation"]["revision"] is None
        assert not find_receipts(str(repo))
    _pass_unit(repo)


def test_ambiguous_rerun_only_invalidates_possible_start_commits(repo):
    git = GitRepo().git
    for name in ("one", "two", "three"):
        git(repo, "commit", "-qm", name, "--allow-empty")
        git(repo, "branch", name)
        _pass_unit(repo)
    for name in ("one", "two"):
        git(repo, "switch", "-q", name)
        hook(repo, UNIT, event="PreToolUse")
    for _ in range(2):
        hook(repo, UNIT, result=1)
    for name in ("one", "two", "three"):
        git(repo, "switch", "-q", name)
        assert bool(find_receipts(str(repo))) == (name == "three")
        assert (explain(repo, UNIT)["status"] == "verified") == (name == "three")


@pytest.mark.parametrize("output", [[], ["--json"]])
def test_evidence_never_combines_results_from_moving_head(repo, monkeypatch, output):
    from agentlint import proof

    _pass_unit(repo)
    records = proof.records

    def change_commit(*args):
        GitRepo().git(repo, "commit", "-qm", "moved", "--allow-empty")
        yield from records(*args)

    monkeypatch.setattr(proof, "records", change_commit)
    report = invoke(repo, "evidence", "--explain", "--command", UNIT, *output, exit_code=1)
    assert "HEAD changed" in report and "verified" not in report


@pytest.mark.parametrize(
    ("failure", "reason"), [(KeyboardInterrupt, "cancelled"), (OSError, "unknown")]
)
def test_interrupt_stops_suite_and_revokes_pass(repo, monkeypatch, failure, reason):
    from unittest.mock import MagicMock

    import agentlint.verification as verification

    _pass_unit(repo)
    proc = MagicMock()
    proc.__enter__.return_value = proc
    proc.stdout.read1.side_effect = failure
    # Only interrupt the suite. In a checkout with Git filters the initial
    # input capture also uses the offline launcher and must run normally.
    runner = MagicMock(spec=verification.offline)
    runner.popen_offline.return_value = proc
    monkeypatch.setattr(verification, "offline", runner)
    verify(repo, UNIT, code=1)
    runner.popen_offline.assert_called_once()
    assert runner.popen_offline.call_args.kwargs["start_new_session"]
    runner.stop_group.assert_called_once_with(proc)
    proc.__exit__.assert_called_once()
    assert explain(repo, UNIT)["reason"] == reason
    assert not find_receipts(str(repo))


@pytest.mark.parametrize(
    "response",
    [
        '"tool_response":{"exit_code":1,"exit_code":0,"stdout":"1 passed"}',
        '"tool_response":{"exit_code":1},"tool_response":{"exit_code":0}',
    ],
)
def test_duplicate_result_fields_never_create_passing_evidence(repo, response):
    _pass_unit(repo)
    hook(repo, UNIT, event="PreToolUse")
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": UNIT},
        "cwd": str(repo),
        "session_id": "active",
        "agent_id": "worker",
    }
    payload = json.dumps(event)[:-1] + "," + response + "}"
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", "claude", "--event", "PostToolUse", "--project-dir", str(repo)],
        input=payload,
    )
    assert result.exit_code == 0
    assert "duplicate" in result.stderr.lower()
    assert not find_receipts(str(repo))
    assert explain(repo, UNIT)["reason"] == "unknown"


@pytest.mark.parametrize(
    "partial",
    [
        "pytest api -k unit",
        "bash -lc 'pytest api -k unit'",
        "bash -lc 'pytest api -qk unit'",
        "pytest api -qk unit",
        "env MODE=local pytest api -k unit",
        "env MODE=local bash -lc 'pytest api -k unit'",
        "bash -lc 'pytest api --collect-only'",
        "go test ./... -test.list=HiddenName",
        "pytest api --ignore=api/integration",
        "uv run pytest api --ignore-glob api/integration",
        "env MODE=local python -m pytest --ignore api/integration",
        "python -m unittest -k smoke",
        "python3 -m unittest discover -ksmoke",
        "go test ./... -run TestSmoke",
        "go test -run=TestSmoke ./...",
        "go test ./... -skip TestDatabase",
        "env MODE=local go test ./... -test.run=TestSmoke",
    ],
)
def test_imported_filtered_pass_is_only_an_observation(repo, partial):
    from agentlint.evidence import command_id
    from tests.test_project_evidence import statuses

    settings = {
        "packs": ["universal"],
        "projects": {"api/": {}},
        "evidence": {"suites": [{"command": cmd, "projects": ["api"]} for cmd in (UNIT, partial)]},
    }
    (repo / "agentlint.yml").write_text(yaml.safe_dump(settings))
    (repo / "api/test.py").write_text("changed = 1\n")
    _pass_unit(repo)
    [path] = receipts_dir().glob("*.json")
    row = json.loads(path.read_text())
    assert statuses(json.loads(invoke(repo, "evidence", "--json")))["api"] == "verified"
    row.update(command=partial, producer="external")
    if partial.startswith("env"):
        row.update(command="[redacted]", command_id=command_id(partial))
    path.write_text(json.dumps(row))
    data = json.loads(invoke(repo, "evidence", "--explain", "--json", "--command", partial))
    suite = next(r for r in data["suites"] if r["command"] == partial)
    reason = (
        "not_executed" if "--collect-only" in partial or "-test.list" in partial else "filtered"
    )
    assert suite["reason"] == data["command_scope"]["reason"] == reason
    assert suite["proof"] is None and suite["observation"]["selection"] == reason
    assert statuses(json.loads(invoke(repo, "evidence", "--json")))["api"] == "unverified"
    assert statuses(json.loads(invoke(repo, "ci", "--format", "json")))["api"] == "unverified"


def test_lost_completion_cannot_reuse_prior_suite_success(repo, monkeypatch):
    from agentlint import verification

    verify(repo)
    observe = verification.observe_run

    def observe_start_only(context):
        if context.event == verification.HookEvent.PRE_TOOL_USE:
            return observe(context)
        return None

    monkeypatch.setattr(verification, "observe_run", observe_start_only)
    assert "Unknown test scope" in verify(repo, code=1)
    assert explain(repo)["reason"] == "unknown"
    assert not find_receipts(str(repo))


@pytest.mark.parametrize(
    ("failure", "reason"), [(KeyboardInterrupt, "cancelled"), (OSError, "unknown")]
)
@pytest.mark.parametrize("phase", ["assessment", "receipt"])
def test_interrupted_completion_revokes_prior_success(repo, monkeypatch, failure, reason, phase):
    from agentlint import evidence, verification

    verify(repo)
    observe = verification.observe_run

    def interrupt_completion(context=None, *args, **kwargs):
        if phase == "assessment" and context.event == verification.HookEvent.PRE_TOOL_USE:
            return observe(context)
        raise failure

    if phase == "assessment":
        monkeypatch.setattr(verification, "observe_run", interrupt_completion)
    else:
        monkeypatch.setattr(evidence, "write_receipt", interrupt_completion)
    verify(repo, code=1)
    assert explain(repo)["reason"] == reason
    assert not find_receipts(str(repo))


def test_selection_is_scoped_to_runner_and_does_not_include_arguments():
    from agentlint.runners import selection_detail

    for command in (
        "project-check --ignore inputs",
        "custom -run worker",
        "go build -run task",
        "python -m app -k keep",
    ):
        assert selection_detail(shlex.split(command)) == (None, None)
    assert selection_detail(["go", "test", "-list", "HiddenName"]) == ("not_executed", "-list")
    assert selection_detail(["go", "test", "-test.skip=HiddenName"]) == ("filtered", "-test.skip")
    assert selection_detail(["python", "-m", "unittest", "-kHiddenName"]) == ("filtered", "-k")


def test_unfiltered_wrapped_suite_still_certifies_its_project(repo):
    command = "bash -lc 'pytest api -q'"
    config = yaml.safe_load((repo / "agentlint.yml").read_text())
    config["evidence"]["suites"][1]["command"] = command
    (repo / "agentlint.yml").write_text(yaml.safe_dump(config))
    hook(repo, command, event="PreToolUse")
    hook(repo, command)
    assert explain(repo, command)["status"] == "verified"


def test_stale_session_copies_cannot_hide_overlapping_starts(repo, monkeypatch):
    from agentlint import cli

    # Both pre hooks loaded their session state before either saved it.
    with monkeypatch.context() as patches:
        patches.setattr(cli, "load_session", lambda *args, **kwargs: {})
        hook(repo, UNIT, event="PreToolUse")
        GitRepo().git(repo, "commit", "-qm", "second checkout", "--allow-empty")
        hook(repo, UNIT, event="PreToolUse")
    for _ in range(2):
        hook(repo, UNIT)
        assert explain(repo, UNIT)["status"] == "unverified"
        assert not find_receipts(str(repo))


def test_ambiguous_runs_with_different_project_lists_revoke_each_candidate(repo):
    git = GitRepo().git
    git(repo, "branch", "original")
    _pass_unit(repo)
    config = yaml.safe_load((repo / "agentlint.yml").read_text())
    config["evidence"]["suites"][1]["projects"] = ["shared"]
    (repo / "agentlint.yml").write_text(yaml.safe_dump(config))
    git(repo, "add", "agentlint.yml")
    git(repo, "commit", "-qm", "suite reassigned")
    git(repo, "branch", "other")
    _pass_unit(repo)
    for branch in ("original", "other"):
        git(repo, "switch", "-q", branch)
        hook(repo, UNIT, event="PreToolUse")
    for _ in range(2):
        hook(repo, UNIT, result=1)
    for branch in ("original", "other"):
        git(repo, "switch", "-q", branch)
        row = explain(repo, UNIT)
        assert row["status"] == "unverified"
        assert row["observation"]["revision"] is None
        assert not find_receipts(str(repo))


@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP"])
def test_termination_stops_child_and_records_cancellation(repo, name):
    import signal
    import subprocess
    import sys
    import time

    # Both runs have identical suite inputs. The second waits for cancellation.
    child = "import pathlib,time; pathlib.Path('ready').touch(); time.sleep(1.5); pathlib.Path('orphan').touch()"
    source = (
        "import pathlib,subprocess,sys\n"
        "if pathlib.Path('wait').exists():\n"
        f"    subprocess.run([sys.executable,'-I','-c',{child!r}],check=True)\n"
        "print('1 passed')\n"
    )
    (repo / "api/test.py").write_text(source)
    verify(repo)
    (repo / "wait").touch()
    signum = getattr(signal, name)
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from agentlint.cli import main; main()",
            "verify",
            "--project-dir",
            str(repo),
            "--",
            *shlex.split(CHECK),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as proc:
        limit = time.monotonic() + 12
        while not (repo / "ready").exists() and time.monotonic() < limit and proc.poll() is None:
            time.sleep(0.01)
        assert (repo / "ready").exists(), proc.communicate(timeout=3)
        proc.send_signal(signum)
        output = proc.communicate(timeout=5)
        assert proc.returncode in (-signum, 128 + signum), output
    assert explain(repo)["reason"] == "cancelled"
    assert not find_receipts(str(repo))
    time.sleep(1.6)
    assert not (repo / "orphan").exists()


@pytest.mark.parametrize("outcome", [0, 1])
def test_normalized_command_with_changed_host_spelling_cannot_borrow_proof(repo, outcome):
    _pass_unit(repo)
    hook(repo, UNIT, event="PreToolUse", call="identical")
    hook(repo, UNIT + "\n", result=outcome, call="identical")
    row = explain(repo, UNIT)
    assert row["status"] == "unverified" and not find_receipts(str(repo))
    assert row["observation"]["revision"] is None


def test_verify_signal_handlers_preserve_the_host(monkeypatch):
    import signal
    from concurrent.futures import ThreadPoolExecutor

    import click

    from agentlint.cli import _verify_signals

    original = {signal.SIGTERM: signal.SIG_DFL, signal.SIGHUP: signal.SIG_IGN}
    handlers = original.copy()

    def install(number, handler):
        previous = handlers[number]
        handlers[number] = handler
        return previous

    monkeypatch.setattr(signal, "signal", install)
    monkeypatch.setattr(signal, "getsignal", handlers.__getitem__)

    def background():
        with _verify_signals():
            assert handlers == original

    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(background).result()
    with pytest.raises(click.exceptions.Exit) as stop, _verify_signals():
        assert handlers[signal.SIGHUP] is signal.SIG_IGN
        handlers[signal.SIGTERM](signal.SIGTERM, None)
    assert stop.value.exit_code == 143
    assert handlers == original


def test_pending_runs_cleanup_keeps_sibling_session_and_rejects_corruption(tmp_path, monkeypatch):
    import sqlite3

    from agentlint import session

    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path))
    for identity in ("one", "two"):
        monkeypatch.setenv("AGENTLINT_SESSION_ID", identity)
        with session.pending_test_runs("repo", "agent", 10, 5) as pending:
            assert pending == {}
            pending["pending"] = {"id": identity}
    session.cleanup_session("one")
    for identity in ("one", "two"):
        monkeypatch.setenv("AGENTLINT_SESSION_ID", identity)
        with session.pending_test_runs("repo", "agent", 11, 5) as pending:
            assert pending == ({} if identity == "one" else {"pending": {"id": "two"}})
    with sqlite3.connect(tmp_path / "pending-tests.sqlite3") as db:
        db.execute("UPDATE runs SET data='[]'")
    db.close()
    with (
        pytest.raises(OSError, match="Invalid pending test state"),
        session.pending_test_runs("repo", "agent", 12, 5),
    ):
        pytest.fail("Corrupt state was treated as a new run")


@pytest.mark.parametrize(
    "command",
    [
        "pytest || true",
        'pytest "unterminated',
        "pytest &",
        "env PYTEST_ADDOPTS=-kchoice bash -lc 'pytest'",
        "PYTEST_ADDOPTS=--collect-only pytest",
    ],
)
def test_ambiguous_suite_words_cannot_certify_imported_proof(command):
    from agentlint.runners import selection_detail, suite_words

    assert selection_detail(suite_words(command)) == ("unknown", None)
