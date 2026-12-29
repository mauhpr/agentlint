"""Some native shells return runner output as text without a process status."""

import json

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.evidence import receipts_dir
from agentlint.models import HookEvent
from agentlint.session import load_session
from tests.test_evidence import _drift_state
from tests.test_saved_status import assess


@pytest.mark.parametrize(
    ("cmd", "output"),
    [
        ("uv run --frozen python -m pytest -q", ".... [100%]\n4 passed in 0.31s\n"),
        ("make check", "...\n======= 3 passed, 2 warnings in 1.54s ======="),
        ("npx playwright test", "Running 3 tests using 1 worker\n  3 passed (1.2s)"),
        ("python -m unittest", "Ran 4 tests in 0.001s\n\nOK\n"),
    ],
)
def test_passing_output_counts_as_activity_only(cmd, output, tmp_path):
    rule, ctx, state = _drift_state(tmp_path)
    rule.evaluate(ctx(HookEvent.POST_TOOL_USE, "Bash", {"command": cmd}, {"output": output}))
    assert state["_drift_last_test"]["result"] == "unknown"
    assert state["_drift_last_test"]["summary_only"]
    assert state["edited_files"] and not state["last_test_run"]
    commit = rule.evaluate(ctx(HookEvent.PRE_TOOL_USE, "Bash", {"command": "git commit"}))
    assert commit and "without running tests" not in commit[0].message
    assert "without an exit code" in commit[0].message
    assert not rule.evaluate(ctx(HookEvent.POST_TOOL_USE, "Edit", {"file_path": "/x/new.py"}))


@pytest.mark.parametrize(
    ("cmd", "output", "extra"),
    [
        ("pytest", "2 failed, 5 passed in 2.1s", {}),
        ("pytest", "2 skipped in 1.2s", {}),
        ("pytest", "8 passed, 2 deselected in 1.0s", {}),
        ("pytest", "1 passed in 0.1s", {"truncated": True}),
        ("pytest", "1 passed in 0.1s", {"status": "running"}),
        ("pytest", "1 passed in 0.1s", {"exit_code": 1}),
        ("pytest", "1 passed in 0.1s", {"test_report": {}}),
        ("pytest", "1 passed in 0.1s\ncleanup failed", {}),
        ("pytest", "Warning: truncated output (original token count: 9000)\n1 passed in 0.1s", {}),
        ("pytest", "1 failed in 1.2s\n3 passed in 1.2s", {}),
        ("pytest", "0 passed in 0.1s", {}),
        ("pytest -k subset", "1 passed in 1.0s", {}),
        ("pytest || true", "2 passed in 0.1s", {}),
        ("echo '2 passed in 0.1s' && pytest", "2 passed in 0.1s", {}),
        ("pytest && printf ok", "2 passed in 0.1s", {}),
        ("npx playwright test", "1 failed\n  1 passed (1.2s)", {}),
        ("npx playwright test", "0 passed (0.0s)", {}),
        ("python -m unittest", "Ran 0 tests in 0.02s\nOK", {}),
        ("python -m unittest", "Ran 1 test in 0.02s\nFAILED (failures=1)", {}),
        ("pytest", "process exited with code 0", {}),
    ],
)
def test_ambiguous_output_cannot_supply_a_positive_observation(cmd, output, extra):
    result = assess(cmd, {"output": output, **extra})
    assert result is None or (result.result != "passed" and not result.summary_only)


@pytest.mark.parametrize("platform", ["codex", "claude"])
def test_native_output_never_mints_a_receipt_or_stores_the_output(tmp_path, platform):
    (tmp_path / "agentlint.yml").write_text("packs: [universal]\n")
    for output in ('{"exit_code":0}', "private details\n4 passed in 0.3s"):
        result = CliRunner().invoke(
            main,
            [
                "check",
                "--event",
                "PostToolUse",
                "--adapter",
                platform,
                "--project-dir",
                str(tmp_path),
            ],
            input=json.dumps(
                dict(
                    tool_name="Bash",
                    tool_input={"command": "uv run --frozen python -m pytest -q"},
                    tool_response=output,
                )
            ),
        )
        assert result.exit_code == 0, result.output
        state = load_session()
        assert state["_drift_last_test"].get("summary_only", False) == output.startswith("private")
        assert "private details" not in json.dumps(state)
    assert not list(receipts_dir().glob("*.json"))


def test_failed_summary_disagrees_with_zero_exit():
    assert (
        assess("pytest", {"exit_code": 0, "output": "2 failed, 2 passed in 3s"}).result == "failed"
    )
    assert (
        assess(
            "npx playwright test", {"exit_code": 0, "stdout": "  1 failed\n  7 passed (0.4s)"}
        ).result
        == "failed"
    )


@pytest.mark.parametrize(
    "command",
    [
        "cd ui && uv run --frozen python -m pytest -q",
        "export CI=1; unset TEMP; python -m pytest",
        'pytest > log 2>&1; code=$?; tail -12 log; exit "$code"',
        'd=/tmp/work; export TMPDIR=$d/tmp; unset PROJECT; .venv/bin/python -m pytest -q > "/tmp/test.log" 2>&1; result=$?; tail -16 "/tmp/test.log"; exit $result',
    ],
)
def test_own_log_or_literal_setup_can_explain_activity(command):
    result = assess(command, {"output": "3 passed in 0.1s"})
    assert result.summary_only and result.result == "unknown"
    assert assess(command, {"exit_code": 1}).result == "failed"


@pytest.mark.parametrize(
    "command",
    [
        "pytest > out; code=$?; tail previous; exit $code",
        "pytest >> out; code=$?; tail out; exit $code",
        "pytest > out; code=$?; exit $code",
        "pytest; code=$?; tail previous; exit $code",
        "export PYTEST_ADDOPTS=--co; pytest",
        "export MAKEFLAGS=-n; make check",
        "export DEST=$unknown/work; pytest",
        "export DEST=/tmp/$other; pytest",
        "export TMPDIR=$(other); pytest",
        "sh -c 'pytest' >out",
        "cd ui && echo tests && pytest",
        "echo setup > out; pytest",
    ],
)
def test_unrelated_log_or_ambiguous_setup_never_restarts_counter(command):
    result = assess(command, {"output": "3 passed in 0.1s"})
    assert not result or (not result.summary_only and result.result != "passed")


def test_active_environment_cannot_turn_collection_into_evidence(monkeypatch):
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    assert assess("pytest", {"exit_code": 0}).result == "skipped"


@pytest.mark.parametrize("runner", ["pytest", "uv run --frozen python -m pytest", "make check"])
@pytest.mark.parametrize("response", [{}, {"exit_code": 0}])
def test_coverage_gate_failure_overrides_passing_test_summary(runner, response):
    output = (
        "FAIL Required test coverage of 95% not reached. Total coverage: 94.76%\n25 passed in 2.1s"
    )
    run = assess(runner, {**response, "output": output})
    assert run.result == "failed" and "coverage" in run.reason and not run.summary_only


def test_no_positive_observation_from_other_runners_or_zero_tests():
    assert not assess("npm test", {"output": "3 passed in 1s"}).summary_only
    assert assess("python -m unittest", {"output": "Ran 0 tests in 0s\nOK"}).result == "skipped"
    assert (
        assess(
            "pytest",
            {"exit_code": 0, "output": "Required test coverage of 95% reached.\n25 passed in 2.1s"},
        ).result
        == "passed"
    )
