"""The same runner outcomes must hold for default hooks and configured suites."""

from __future__ import annotations

import subprocess
import sys

import pytest

from agentlint.evidence import test_result_is_reliable as reliable
from tests.test_saved_status import assess

UNIT = "python -m unittest discover"
PLAY = "playwright test --pass-with-no-tests --reporter=list"
PASS = dict(passed=1, failed=0, skipped=0, unknown=0)


@pytest.fixture(params=[False, True], ids=["default", "suite"])
def verdict(request):
    def check(command, stdout="", **response):
        settings = {"suites": [{"command": command, "projects": ["."]}]} if request.param else {}
        return assess(command, {"exit_code": 0, "stdout": stdout, **response}, settings)

    return check


@pytest.mark.parametrize("marker", ["#", "ℹ"])
@pytest.mark.parametrize("command", ["node --test", "npm test", "pnpm run test:unit"])
@pytest.mark.parametrize("case", ["empty", "skipped", "todo", "pass", "fail", "cancelled"])
def test_node_test_counts_are_independent_of_titles(verdict, command, marker, case):
    summary = {
        "tests": int(case != "empty"),
        **{key: int(case == key) for key in ("pass", "fail", "cancelled", "skipped", "todo")},
    }
    output = "TAP version 13\n# Subtest: shows 2 skipped rows\nok 1 - shows 2 skipped rows\n"
    output += "\n".join(f"{marker} {key} {value}" for key, value in summary.items())
    output += f"\n{marker} duration_ms 24.0\n"
    expected = {"pass": "passed", "fail": "failed", "cancelled": "unknown"}.get(case, "skipped")
    result = verdict(command, output)
    assert result.result == expected
    if expected in {"skipped", "unknown"}:
        assert result.reason


@pytest.mark.parametrize(
    "summary,expected",
    [
        ("Ran 1 test in 0.01s\n\nOK (skipped=1)", "skipped"),
        ("Ran 3 tests in 0.01s\n\nOK (skipped=2, expected failures=1)", "skipped"),
        ("Ran 1 test in 0.01s\n\nOK (expected failures=1)", "skipped"),
        ("Ran 1 test in 0.01s\n\nOK", "passed"),
        ("Ran 1 test in 0.01s\n\nFAILED (failures=1)", "failed"),
        ("Ran 1 test in 0.01s\n\nFAILED (unexpected successes=1)", "failed"),
    ],
)
def test_unittest_counts_ignore_printed_prose(verdict, summary, expected):
    result = verdict(
        "uv run --locked python -m unittest discover",
        "Processed 2 skipped rows and 3 ignored items\n",
        stderr=summary,
    )
    assert result.result == expected


@pytest.mark.parametrize("skip", [False, True])
def test_real_unittest_discovery(verdict, tmp_path, skip):
    (tmp_path / "test_example.py").write_text(
        "import unittest\n"
        "class Example(unittest.TestCase):\n"
        f"    @unittest.skipIf({skip}, 'not available')\n"
        "    def test_example(self): print('Processed 2 skipped rows')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    result = verdict(UNIT, proc.stdout, stderr=proc.stderr, exit_code=proc.returncode)
    assert result.result == ("skipped" if skip else "passed")


@pytest.mark.parametrize(
    "command",
    [PLAY, "npx " + PLAY, "uv run --quiet " + PLAY, "npm test -- --pass-with-no-tests"],
)
def test_optional_empty_run_needs_actual_playwright_passes(verdict, command):
    assert not reliable(command)
    blank = verdict(command, "\n")
    assert blank.result == "unknown" and "pass" in blank.reason.lower()
    assert verdict(command, "  1 skipped\n").result == "skipped"
    assert verdict(command, "  0 passed (0ms)\n").result != "passed"
    assert verdict(command, "  1 passed (561ms)\n").result == "passed"
    assert verdict(command, "  1 passed (1.2s)\n", exit_code=1).result == "failed"
    assert verdict(command, "  1 passed (1.2s)\n", truncated=True).result == "unknown"
    assert verdict(command, test_report=PASS).result == "passed"
    assert verdict(command, test_report={**PASS, "passed": 0}).result == "unknown"


def test_playwright_line_reporter_rewrites_the_terminal(verdict):
    command = "npx playwright test --pass-with-no-tests --reporter=line"
    prefix = "\x1b[1A\x1b[2K"
    output = f"{prefix}[1/1] example.spec.js › shows 2 skipped rows\n{prefix}"
    assert verdict(command, output + "\x1b[32m  1 passed\x1b[39m (525ms)").result == "passed"
    assert verdict(command, output + "  1 skipped").result == "skipped"
    assert verdict(command, output + "  1 failed").result == "failed"
    assert verdict(command, prefix).result == "unknown"


@pytest.mark.parametrize(
    "command",
    [
        "echo '1 passed (1.2s)' && " + PLAY,
        PLAY + " && echo '1 passed (1.2s)'",
        PLAY + ' > new.log; code=$?; tail -5 previous.log; exit "$code"',
    ],
)
def test_other_commands_cannot_supply_the_playwright_summary(command):
    result = assess(command, {"exit_code": 0, "stdout": "  1 passed (1.2s)"})
    assert result is None or result.result != "passed"


@pytest.mark.parametrize(
    "cmd,text",
    [
        ("node --test", "# tests 2\n# pass 1\n# fail 0\n# skipped 1"),
        ("npm test", "ℹ tests 2\nℹ pass 1\nℹ fail 0\nℹ todo 1"),
        (UNIT, "Ran 2 tests in 0.002s\n\nOK (skipped=1)"),
    ],
)
def test_partial_native_counts_observe_activity_but_do_not_verify_a_suite(cmd, text):
    report = {"exit_code": 0, "stdout": text}
    assert assess(cmd, report).result == "passed"
    policy = {"suites": [{"command": cmd, "projects": ["."]}]}
    assert assess(cmd, report, policy).result == "skipped"


def test_test_titles_are_not_counts_and_failures_win(verdict):
    output = "\x1b[32mℹ pass 1\x1b[0m\nℹ fail 0\nℹ skipped 0\n"
    assert verdict("node --test", "✔ reports 2 ignored rows\n" + output).result == "passed"
    assert verdict("node --test", "\x1b[31mℹ fail 1\x1b[0m\n" + output).result == "failed"
    assert (
        verdict("node --test", "# pass 0\n# fail 0\n# todo 1", test_report=PASS).result == "skipped"
    )
    assert verdict(UNIT, "OK (skipped=1)", test_report={**PASS, "failed": 1}).result == "failed"
    assert verdict("pytest", "processed 2 skipped rows\n1 passed in 0.1s").result == "passed"
    assert verdict("pytest", "1 passed, 2 skipped in 0.1s").result == "skipped"
    assert verdict("pytest", "test shows 2 deselected rows\n1 passed in 0.1s").result == "passed"


@pytest.mark.parametrize(
    "command,output",
    [
        ("node --test", "ok 1 - rows shown, 2 skipped\n# tests 1\n# pass 1\n# skipped 0"),
        ("npm test", "✔ logs counters, 3 ignored (1ms)\nℹ pass 1\nℹ fail 0"),
        (UNIT, "2 skipped\nRan 1 test in 0.001s\n\nOK"),
        (UNIT, "Ran 1 test in 0.001s\n\nOK\n2 skipped"),
        ("pytest", "Processing records, 2 skipped\n1 passed in 0.2s"),
    ],
)
def test_only_runner_counts_can_override_success(verdict, command, output):
    assert verdict(command, output).result == "passed"


def test_unittest_incomplete_and_invalid_counts_are_not_proof(verdict):
    assert verdict(UNIT, "OK (skipped=1)").result == "skipped"
    assert verdict(UNIT, "OK (skipped=" + "1" * 5000 + ")").result == "unknown"
    assert verdict(UNIT, "OK (1 test)").result == "passed"


@pytest.mark.parametrize(
    "text",
    [
        "=== 1 passed, 2 skipped, 1 warning in 3.2s ===",
        "Tests: 1 passed, 1 skipped, 2 total",
        "Tests  2 passed | 1 skipped (3)",
        "test result: ok. 1 passed; 0 failed; 1 ignored; 0 measured; 0 filtered out",
    ],
)
def test_recognized_summary_counts_still_preserve_the_reminder(text):
    cmd = "npm test"
    policy = {"suites": [{"command": cmd, "projects": ["."]}]}
    assert assess(cmd, {"exit_code": 0, "stdout": text}, policy).result == "skipped"
