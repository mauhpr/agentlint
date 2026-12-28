"""Test shell proof against observed results and project-specific hook state."""

import shlex
import subprocess
import sys

import pytest

from agentlint.evidence import assess_test_run, find_test_command
from agentlint.evidence import test_result_is_reliable as reliable
from agentlint.models import HookEvent, RuleContext

DESIGN = "npm --prefix docs/design test"
MOBILE = (
    "xcodebuild -scheme Demo -destination 'platform=iOS Simulator,name=Phone' "
    "-only-testing:UITests/Login/one -only-testing:UITests/Login/two "
    "-only-testing:UITests/Login/three test-without-building"
)
SAVED = ' > run.log 2>&1; rc=$?; tail -n 5 run.log; exit "$rc"'


def assess(command, response, settings=None):
    return assess_test_run(
        RuleContext(
            event=HookEvent.POST_TOOL_USE,
            tool_name="Bash",
            tool_input={"command": command},
            tool_response=response,
            config={"_evidence": settings or {}},
            project_dir="/project",
        )
    )


@pytest.mark.parametrize("expected_code", [0, 7])
@pytest.mark.parametrize("mode", ["redirect", "saved", "pipe"])
def test_real_exit_code_and_log_visibility_are_independent(tmp_path, mode, expected_code):
    (tmp_path / "suite.py").write_text(f"print('test output')\nraise SystemExit({expected_code})\n")
    runner = f"{shlex.quote(sys.executable)} -I suite.py"
    suffix = {"redirect": " > run.log 2>&1", "saved": SAVED, "pipe": " | tail -n 5"}[mode]
    command = runner + suffix
    result = subprocess.run(
        ["/bin/sh", "-c", command], cwd=tmp_path, text=True, capture_output=True, timeout=5
    )
    assert result.returncode == (0 if mode == "pipe" else expected_code)
    assert ("test output" in result.stdout) == (mode != "redirect")
    report = assess(
        command,
        {"exit_code": result.returncode, "stdout": result.stdout},
        {"test_commands": [runner]},
    )
    assert report is not None
    assert report.result == (
        "unknown" if mode == "pipe" else "failed" if expected_code else "passed"
    )


@pytest.mark.parametrize("runner", [DESIGN, MOBILE, "cd api && python3 -m pytest"])
@pytest.mark.parametrize(
    "suffix",
    [
        SAVED,
        ' > "$log" 2>&1',
        " > log 2>&1\nstatus=$?\ntail -30 log\nexit $status\n",
        ' > "my log" 2>&1; code="$?"; tail -n 10 "my log"; exit "${code}";',
        ' > "$log" 2>&1; ec=$?; tail -20 "$log"; exit "$ec"',
        "; result=$?; exit $result",
    ],
)
def test_saved_status_does_not_hide_test_outcomes(runner, suffix):
    command = runner + suffix
    assert reliable(command)
    assert find_test_command(command)
    assert assess(command, {"exit_code": 0}).result == "passed"
    assert assess(command, {"exit_code": 65}).result == "failed"
    assert assess(command, {}).result == "unknown"


@pytest.mark.parametrize(
    "command",
    [
        "pytest --collect-only" + SAVED,
        "pytest || true" + SAVED,
        "pytest | tail" + SAVED,
        "pytest; echo done" + SAVED,
        "echo pytest" + SAVED,
        "false || pytest" + SAVED,
        "pytest; rc=$?; tail run.log; exit $other",
        'pytest; _=$?; tail -n 1 0; exit "$_"',
        'pytest; rç=$?; exit "$rç"',
        "pytest; rc=$?; rc=0; exit $rc",
        "pytest; rc=$?; tail run.log; exit 0",
        "pytest; rc=$?; tail run.log; exit '$rc'",
        "pytest; rc=$?; tail run.log; exit $rc || true",
        "pytest; rc=$?; echo ok; exit $rc",
        "pytest; rc=$?; tail $(other); exit $rc",
        "pytest; rc=$?; tail -10 run.log | head; exit $rc",
        "pytest; rc=$?; tail -10 run.log; exit $rc; true",
        "pytest & rc=$?; tail run.log; exit $rc",
        "echo '$?; rc=$?; tail run.log; exit $rc'",
        "pytest || true # ; rc=$?; tail run.log; exit $rc",
        "pytest; rc=$?; tail run.log; exit ${rc:-0}",
        "pytest ${filter}" + SAVED,
        "pytest > $(other)" + SAVED,
        "pytest > $unquoted" + SAVED,
    ],
)
def test_unproved_status_never_becomes_a_pass(command):
    assert not reliable(command)
    verdict = assess(command, {"exit_code": 0})
    assert not verdict or verdict.result != "passed"


def test_displayed_results_cannot_certify_instrumentation():
    command = "adb shell am instrument -w app/Runner" + SAVED
    assert assess(command, {"exit_code": 0, "stdout": "OK (9 tests)"}).result == "unknown"
    assert (
        assess(MOBILE + SAVED, {"exit_code": 0, "stdout": "** TEST FAILED **"}).result == "failed"
    )


@pytest.mark.parametrize(
    "group",
    [
        "(npm test)",
        "( npm test ) >/tmp/test.log 2>&1",
        '{ npm test; } > "$log" 2>&1',
        "{\n npm test\n} >> 'test log'",
        "(npm test)" + SAVED,
    ],
)
def test_whole_group_preserves_one_runner_and_its_exit(group):
    assert find_test_command(group) == "npm test"
    assert reliable(group)
    assert assess(group, {"exit_code": 0}).result == "passed"
    assert assess(group, {"exit_code": 1}).result == "failed"
    assert assess(group, {"session_id": "running"}).result == "unknown"


@pytest.mark.parametrize(
    "group",
    [
        "(pytest || true) > log",
        "(pytest; echo done)",
        "(echo pytest)",
        "(pytest | tail) > log",
        "(pytest &) > log",
        "(pytest) || true",
        "{ pytest; } < input",
        "{ pytest; } > $(lookup)",
        "{ pytest; } 2>&3",
        "(pytest) > log; true",
        "(exit 0; pytest) > log",
        "(command exit 0 && npm test)",
        "{ exec true; pytest; } > log",
        "(builtin exit 0; pytest)",
        "(set -n; pytest)",
        "(set -o noexec; pytest)",
        "(pytest) $(extra)",
        "(pytest --collect-only)",
        "((pytest))",
        "(pytest) | cat",
        "(pytest && npm test) > log",
        "(pytest; npm test)",
        "(pytest && npm test)" + SAVED,
        "(printf data | pytest)",
        "{ pytest } > log",
        "(pytest) > $log",
        "(adb shell am instrument -w app/Runner) > log",
    ],
)
def test_masking_substitution_and_multi_runner_groups_never_prove_success(group):
    assert not reliable(group)
    result = assess(group, {"exit_code": 0})
    assert not result or result.result != "passed"
