"""Native runner outcomes and parallel session attribution at the hook boundary."""

from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.evidence import (
    describe,
    find_receipts,
    find_test_command,
    receipts_dir,
    write_receipt,
)
from tests.test_evidence import _drift_state, _hook


@pytest.mark.parametrize(
    "command",
    [
        "./gradlew :app:testDebugUnitTest",
        "gradle test",
        "xcodebuild -workspace App.xcworkspace -scheme App test",
        "swift test --filter AppTests",
        "npx playwright test",
        "node --test test.js",
        "npm --prefix docs/design test",
        "npm --prefix=docs/design run test:unit",
        "pnpm --filter web test",
        "yarn --cwd site test",
        "uv run --directory api --locked pytest -q",
    ],
)
def test_native_runners(command):
    from agentlint.evidence import test_result_is_reliable

    assert find_test_command(command) == command
    assert test_result_is_reliable(command)


@pytest.mark.parametrize(
    "command",
    [
        "pytest --collect-only",
        "swift test list",
        "./gradlew -p test assemble",
        "xcodebuild -scheme test build",
        "adb shell am instrument -w -e log true app/Runner",
        "python -m pytest --co",
        "./gradlew test -m",
        "./gradlew :app:connectedDebugAndroidTest --dry-run",
        "npx playwright test --list",
        "node -e 'console.log(1)' --test",
        "swift test --list-tests",
        "make -n test",
        "npm --prefix web test --dry-run",
        "echo pytest",
        "npm run testimony",
        "xcodebuild -scheme App build-for-testing",
        "pytest || true",
        "cargo test --no-run",
    ],
)
def test_discovery_does_not_prove_execution(command, tmp_path):
    from agentlint.evidence import test_result_is_reliable

    assert not test_result_is_reliable(command)
    _hook(tmp_path, "PostToolUse", command, {"exit_code": 0})
    assert not list(receipts_dir().glob("*.json"))


def test_explicit_argv_prefix_from_project_config(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        'packs: [universal]\nevidence:\n  test_commands: ["python mobile/check.py", "mobile/check.py"]\n'
    )
    for command in (
        "python mobile/check.py --dry-run",
        "echo mobile/check.py",
        "mobile/check.py || true",
        "python mobile/check.py.fake",
    ):
        _hook(tmp_path, "PostToolUse", command, {"exit_code": 0})
    assert not list(receipts_dir().glob("*.json"))
    _hook(tmp_path, "PostToolUse", "python mobile/check.py --unit", {"exit_code": 0})
    assert len(find_receipts(str(tmp_path))) == 1


ADB = "adb -s emulator-5554 shell am instrument -w com.example.test/Runner"
CONNECTED = "./gradlew :app:connectedDebugAndroidTest"


@pytest.mark.parametrize(
    ("command", "response", "expected"),
    [
        (ADB, {"stdout": "FAILURES!!!\nTests run: 1, Failures: 1"}, "failed"),
        (ADB, {"output": "OK (1 test)\nINSTRUMENTATION_STATUS_CODE: -2"}, "failed"),
        (ADB, {"stdout": "INSTRUMENTATION_CODE: -1"}, "unknown"),
        (ADB, {"stdout": "OK (0 tests)"}, "skipped"),
        (ADB, {"stdout": "INSTRUMENTATION_STATUS_CODE: -3\nOK (1 test)"}, "skipped"),
        (CONNECTED, {"stdout": "2 tests completed, 2 skipped"}, "skipped"),
        (ADB, {"stdout": "OK (3 tests)\nINSTRUMENTATION_CODE: -1"}, "passed"),
        (ADB, {"stdout": "OK (3 tests)\nINSTRUMENTATION_CODE: 0"}, "unknown"),
        (ADB + " && echo 'OK (1 test)'", {"stdout": "OK (1 test)"}, "unknown"),
        (ADB, {"test_report": dict(passed=2, failed=0, skipped=1, unknown=0)}, "passed"),
        (ADB, {"test_report": dict(passed=1, failed=1, skipped=0, unknown=0)}, "failed"),
        (ADB, {"test_report": dict(passed=1, failed=0, skipped=0, unknown=1)}, "unknown"),
        (ADB, {"test_report": dict(passed=0, failed=0, skipped=4, unknown=0)}, "skipped"),
        (ADB, {"test_report": dict(passed=True)}, "unknown"),
        (ADB, {"test_report": "ok"}, "unknown"),
        (CONNECTED, {"stdout": "BUILD SUCCESSFUL"}, "unknown"),
        (CONNECTED, {"stdout": "> Task :app:connectedDebugAndroidTest SKIPPED"}, "skipped"),
        (CONNECTED, {"stdout": "5 tests completed, 1 failed"}, "failed"),
        (CONNECTED, {"stdout": "5 tests completed, 0 failed"}, "passed"),
        ("pytest", {"stdout": "=== 2 skipped in 0.1s ==="}, "skipped"),
    ],
)
def test_only_conclusive_success_clears_reminder(tmp_path, command, response, expected):
    from agentlint.evidence import assess_test, test_result_is_reliable
    from agentlint.models import HookEvent

    rule, ctx, state = _drift_state(tmp_path)
    if command != "pytest":
        assert not test_result_is_reliable(command)
    response["exit_code"] = 0
    call = ctx(HookEvent.POST_TOOL_USE, "Bash", {"command": command}, response)
    recognized, result = assess_test(call)
    assert recognized == find_test_command(command) and result == expected
    rule.evaluate(call)
    assert state["_drift_last_test"]["result"] == expected
    assert bool(state["_drift_last_test"]["reason"]) == (expected in {"skipped", "unknown"})
    assert bool(state["edited_files"]) == (expected != "passed")
    assert state["_test_results"][expected] == 1
    result = _hook(tmp_path, "PostToolUse", command, response)
    assert result.exit_code == 0, result.output
    assert bool(find_receipts(str(tmp_path))) == (expected == "passed")


def test_agent_and_command_directory_isolation(tmp_path):
    from dataclasses import replace

    from agentlint.models import HookEvent

    root = tmp_path / "main"
    other = tmp_path / "scratch repo"
    for directory in (root, other):
        (directory / ".git").mkdir(parents=True)
    rule, ctx, state = _drift_state(root, n=0)
    for i in range(5):
        rule.evaluate(
            replace(
                ctx(HookEvent.POST_TOOL_USE, "Edit", {"file_path": str(root / f"edit{i}.swift")}),
                agent_id="alice",
            )
        )
    commit = replace(
        ctx(HookEvent.PRE_TOOL_USE, "Bash", {"command": "git commit -m test"}), agent_id="alice"
    )
    assert rule.evaluate(replace(commit, agent_id="bob")) == []
    for command in (
        "cd '../scratch repo' && git commit",
        "git -C .. -C 'scratch repo' commit",
        "echo git commit",
    ):
        assert rule.evaluate(replace(commit, tool_input={"command": command})) == []
    rule.evaluate(
        replace(
            commit,
            event=HookEvent.POST_TOOL_USE,
            tool_input={"command": "cd '../scratch repo' && pytest"},
            tool_response={"exit_code": 0},
        )
    )
    write_receipt("test-run", command="pytest", exit_code=0, repo=str(root), agent_id="bob")
    [warning] = rule.evaluate(commit)
    assert "alice" in warning.message and str(root) in warning.message
    assert (
        warning.message.count(".swift") == 3
        and "+2 more" in warning.message
        and "--diagnostics" in warning.message
    )
    assert len(state["edited_files"]) == 5


def test_native_agent_diagnostics_show_all_paths_and_outcomes(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [universal]\n")

    def run(tool, inputs, response=None):
        payload = dict(
            session_id="example",
            subagent_id="child",
            tool_name=tool,
            tool_input=inputs,
            tool_response=response,
            cwd=str(tmp_path),
        )
        result = CliRunner().invoke(
            main,
            [
                "check",
                "--adapter",
                "claude",
                "--project-dir",
                str(tmp_path),
                "--event",
                "PostToolUse",
            ],
            input=json.dumps(payload),
        )
        assert result.exit_code == 0, result.output

    run("Bash", {"command": "npm --prefix docs/design test"}, {"exit_code": 0})
    for i in range(4):
        path = tmp_path / f"file{i}.py"
        path.write_text("pass")
        run("Edit", {"file_path": str(path)})
    for output in ["FAILURES!!!", "OK (0 tests)", "device offline"]:
        run("Bash", {"command": ADB}, {"stdout": output, "exit_code": 0})
    args = ["status", "--session-id", "example", "--project-dir", str(tmp_path)]
    assert "file3.py" not in CliRunner().invoke(main, args).output
    details = CliRunner().invoke(main, args + ["--diagnostics"])
    assert "file3.py" in details.output and "1 skipped" in details.output
    [group] = json.loads(CliRunner().invoke(main, args + ["--diagnostics", "--json"]).output)[
        "drift"
    ]
    assert group["agent_id"] == "child" and len(group["edited_files"]) == 4
    assert group["test_results"] == dict(passed=1, failed=1, skipped=1, unknown=1)
    evidence = CliRunner().invoke(main, ["evidence", *args[1:], "--json"])
    assert json.loads(evidence.output)["session_test_runs"] == group["test_results"]
    assert json.loads(evidence.output)["session_test_reasons"] == group["test_reasons"]
    assert "Instrumentation ran zero tests" in details.output
    assert "Missing or ambiguous instrumentation summary" in evidence.output
    assert "device offline" not in evidence.output + details.output


def test_reasons_for_inconclusive_runs_are_aggregated_without_raw_logs(tmp_path):
    from agentlint import __version__

    (tmp_path / "agentlint.yml").write_text("packs: [universal]\n")
    for command, response in [
        ("./gradlew test", {"exit_code": 0, "stdout": "> Task :private:test FROM-CACHE"}),
        ("./gradlew test", {"exit_code": 0, "stdout": "> Task :private:test FROM-CACHE"}),
        ("pytest || true", {"exit_code": 0}),
        ("pytest", {"status": "running"}),
        ("pytest", {}),
        (ADB, {"exit_code": 0, "test_report": dict(passed=0, failed=0, skipped=0, unknown=0)}),
    ]:
        assert _hook(tmp_path, "PostToolUse", command, response).exit_code == 0
    args = ["evidence", "--project-dir", str(tmp_path)]
    data = json.loads(CliRunner().invoke(main, [*args, "--json"]).output)
    assert data["engine_version"] == __version__
    assert data["session_test_runs"] == dict(passed=0, failed=0, skipped=2, unknown=4)
    assert data["session_test_reasons"] == {
        "skipped": {"Gradle test task FROM-CACHE": 2},
        "unknown": {
            "Shell command can mask the test result": 1,
            "Host reported running": 1,
            "No exit code or conclusive test report": 1,
            "Empty test report": 1,
        },
    }
    text = CliRunner().invoke(main, args).output
    assert "2 skipped — Gradle test task FROM-CACHE" in text and ":private:test" not in text
    assert "agentlint.yml" in text and __version__ in text
    assert not list(receipts_dir().glob("*.json"))


def test_parallel_hook_processes_keep_each_agents_drift(tmp_path):
    import sys

    from agentlint.session import cleanup_session, drift_diagnostics, native_key

    (tmp_path / "agentlint.yml").write_text("packs: [universal]\n")
    processes = []
    for i in range(5):
        path = tmp_path / f"edit{i}.swift"
        path.write_text("let value = 1")
        payload = dict(
            session_id="parent",
            agent_id=f"child{i}",
            tool_name="Edit",
            tool_input={"file_path": str(path)},
            cwd=str(tmp_path),
        )
        child = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "agentlint.cli",
                "check",
                "--adapter",
                "claude",
                "--event",
                "PostToolUse",
                "--project-dir",
                str(tmp_path),
            ],
            stdin=subprocess.PIPE,
            text=True,
        )
        child.stdin.write(json.dumps(payload))
        child.stdin.close()
        processes.append(child)
    assert [child.wait(timeout=15) for child in processes] == [0] * 5
    groups = drift_diagnostics(str(tmp_path), "parent", "claude")
    assert {g["agent_id"]: g["edited_files"] for g in groups} == {
        f"child{i}": [str(tmp_path / f"edit{i}.swift")] for i in range(5)
    }
    cleanup_session(native_key("claude", "parent"))
    assert drift_diagnostics(str(tmp_path), "parent", "claude") == []


def test_unknown_external_receipt_does_not_clear_drift(tmp_path):
    from agentlint.models import HookEvent

    rule, ctx, state = _drift_state(tmp_path)
    write_receipt("test-run", command="pytest", exit_code=None, repo=str(tmp_path))
    assert rule.evaluate(ctx(HookEvent.PRE_TOOL_USE, "Bash", {"command": "git commit -m change"}))


def test_report_success_without_host_exit_code_keeps_provenance(tmp_path):
    _hook(tmp_path, "PostToolUse", ADB, {"stdout": "OK (1 test)"})
    [receipt] = find_receipts(str(tmp_path), kind="test-run")
    assert receipt["result"] == "passed" and receipt["exit_code"] is None
    assert "passed" in describe(receipt)
