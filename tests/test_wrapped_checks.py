"""Recognize literal wrappers while keeping effects and outcomes independent."""

import shlex

import pytest

from agentlint.evidence import find_test_command
from agentlint.evidence import test_result_is_reliable as reliable
from agentlint.project_tests import validate_suites
from agentlint.session import operation_workspace
from tests.test_awk_writes import evaluate
from tests.test_saved_status import assess

BROWSER = "uv run --frozen python checks/browser.py"


@pytest.mark.parametrize(
    "prefix",
    [
        "uv run --frozen",
        "uv run --no-sync --python 3.13",
        "env CI=1 uv run --locked",
        "CI=1 uv run --offline",
        "/opt/bin/uv run --isolated",
    ],
)
@pytest.mark.parametrize("stdin", [False, True])
def test_wrapped_local_checks_are_inspected(prefix, stdin):
    def command(source, redirect=""):
        if stdin:
            return f"{prefix} python -I - <<'PY'{redirect}\n{source}\nPY"
        return f"{prefix} python -c " + shlex.quote(source) + redirect

    read = "from pathlib import Path; assert Path('data').read_text().strip()"
    assert not evaluate(command(read))
    assert not evaluate(command(read, " >/tmp/check.log 2>&1"))
    [redirect] = evaluate(command(read, " > result.txt"))
    assert redirect.file_path == "result.txt"
    for code in ("open('out','w')", "from pathlib import Path; Path('out').touch()"):
        [danger] = evaluate(command(code))
        assert "write" in danger.message
    [issue] = evaluate(command("open('private-name', mode)"))
    assert "open" in issue.message and "mode" in issue.suggestion
    assert "private-name" not in repr(issue)


@pytest.mark.parametrize(
    "body",
    [
        "uv run --bad python - <<'PY'\nprint(1)\nPY",
        "uv run --frozen python - <<PY\nprint(1)\nPY",
        "uv run python - <<'PY'\nassert True\nPY\ncp x y",
        "uv run python - <<'PY' > output\nassert True\nPY",
        "uv run python - <<'PY'\nimport subprocess\nsubprocess.run(args)\nPY",
        "uv run python -c \"import os; os.unlink('out')\"",
        "uv run python -c \"open('out', 'w')\" && true",
    ],
)
def test_wrappers_do_not_exempt_unknown_or_mutating_python(body):
    assert evaluate(body)


@pytest.mark.parametrize(
    "command",
    [
        "uv run --frozen python -m pytest -q",
        "CI=1 uv run --frozen python -m pytest -q",
        "env CI=1 /opt/tools/uv run --locked python3 -m pytest",
        "uv run --no-sync python -m unittest discover -s tests",
        "bash -lc 'uv run --frozen python -m pytest -q'",
        "sh -c 'cd ui && npx playwright test'",
        "zsh -c 'pytest -q' >/tmp/run.log 2>&1",
        "uv run --frozen python -m playwright test",
        "node --test tests/ui.test.js",
        "pnpm exec playwright test",
        "npx cypress run --browser chrome",
        "npm run test:browser",
    ],
)
def test_literal_test_dispatch_and_exit_are_independent(command):
    assert find_test_command(command) and reliable(command)
    assert assess(command, {"exit_code": 0}).result == "passed"
    assert assess(command, {"exit_code": 1}).result == "failed"
    assert assess(command, {}).result == "unknown"


@pytest.mark.parametrize(
    "command",
    [
        "bash -lc 'echo pytest'",
        "bash -n -c 'pytest'",
        "bash -c 'pytest || true'",
        "sh -c 'exit 0; pytest'",
        "bash -c 'pytest' || true",
        "bash -c 'pytest; true'",
        "bash -c 'pytest | cat'",
        "bash -c 'pytest --co'",
        "bash -c 'pytest' -- another",
        "sh -c 'cd missing; pytest'",
        "bash -c 'pytest $opts'",
        "env -S 'pytest'",
        "command -v pytest",
        "uv run --help pytest",
        "uv run --script pytest",
        "uv run --show-python pytest",
        "uv run --frozen python -m playwright install",
        "npx playwright test --list",
        "npx cypress open",
        "pytest || true",
        "env CI=1 echo pytest",
        "python -m unittest --help",
        "python smoke.py",
        "python checks/browser.py",
        "uv run --frozen python checks/browser.py --help",
        "pytest --collect-only",
        "PYTEST_ADDOPTS=--collect-only uv run pytest",
        "env PYTEST_ADDOPTS=--co pytest",
    ],
)
def test_discovery_is_never_proof_for_opaque_or_noop_wrappers(command):
    assert not reliable(command)
    run = assess(command, {"exit_code": 0})
    assert not run or run.result != "passed"


def test_exact_custom_browser_suite_retains_launcher_and_uses_its_own_settings():
    suites = [{"command": BROWSER, "projects": ["."]}]
    validate_suites(suites, {})
    run = assess(BROWSER, {"exit_code": 0}, {"suites": suites})
    assert run and run.command == BROWSER and run.result == "passed"
    for command in (
        "python checks/browser.py",
        BROWSER + " --other",
        "echo " + BROWSER,
        "bash -c " + shlex.quote(BROWSER),
    ):
        assert not assess(command, {"exit_code": 0}, {"suites": suites})
    result = assess(BROWSER, {"exit_code": 0}, {"test_commands": [BROWSER]})
    assert result and result.result == "passed"
    assert not assess("python checks/browser.py", {"exit_code": 0}, {"test_commands": [BROWSER]})
    assert not assess(
        BROWSER, {"exit_code": 0}, {"test_commands": ["python checks/browser.py --extra"]}
    )


def test_literal_wrapper_directory_cannot_credit_parent_workspace(tmp_path):
    from agentlint.models import HookEvent, RuleContext

    nested = tmp_path / "nested"
    (nested / ".git").mkdir(parents=True)
    for cmd in ["CI=1 uv run --directory nested python -m pytest", "bash -c 'cd nested && pytest'"]:
        ctx = RuleContext(
            event=HookEvent.POST_TOOL_USE,
            tool_name="Bash",
            tool_input={"command": cmd},
            project_dir=str(tmp_path),
        )
        assert operation_workspace(ctx, find_test_command(cmd)) == str(nested)


@pytest.mark.parametrize(
    "cmd", ["make smoke", "uv run --frozen python smoke.py", "python checks/smoke_browser.py"]
)
def test_smoke_conventions_explain_missing_evidence_without_granting_it(cmd):
    assert find_test_command(cmd) and not reliable(cmd)
    result = assess(cmd, {"exit_code": 0, "output": "1 passed in 0.1s"})
    assert result.result == "unknown" and "evidence.suites" in result.reason
    assert not result.summary_only
    assert assess(cmd, {"exit_code": 0}, {"test_commands": [cmd]}).result == "passed"
    assert not assess("echo " + cmd, {"exit_code": 0})


def test_assignment_values_do_not_leak_into_receipts(tmp_path):
    import json

    from agentlint.evidence import command_id, receipt_command_id, write_receipt
    from agentlint.verification import matching_receipt

    command = "env EXAMPLE=private-value uv run --locked pytest"
    path = write_receipt(
        "test-run", command=command, repo=str(tmp_path), exit_code=0, result="passed"
    )
    assert "private-value" not in path.read_text()
    row = json.loads(path.read_text())
    assert receipt_command_id(row) == command_id(command)
    row.update(project_snapshots={"api": "code"}, projects=["api"], git_sha="head", _created_ts=1)
    assert matching_receipt([row], "api", "code", "head", [command]) == row
    assert not matching_receipt([row], "api", "code", "head", ["pytest"])
    assert receipt_command_id(dict(row, command="pytest")) == command_id("pytest")


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ("--directory ui run --locked -- playwright test", "ui"),
        ("--directory=ui run --quiet pytest", "ui"),
        ("-q run --no-project --offline playwright test", "."),
        ("--project ui run --quiet pytest", "."),
        ("run --directory ui pytest --directory elsewhere", "ui"),
        ("run --directory ui npm --prefix docs test", "ui/docs"),
        ("run npm --prefix docs test", "docs"),
        ("run npm --prefix", None),
        ("run npm --prefix --offline test", None),
        ("run npm --prefix docs --prefix other test", None),
        ("run npx -p", None),
        ("run poetry run npm --prefix docs test", "docs"),
        ("run npx uv --directory nested run pytest", None),
        ("--directory ui run uv --directory nested run pytest", None),
        ("run --directory ui --directory other pytest", None),
        ("run --quiet --directory", None),
        ("run --quiet --", None),
        ("--directory", None),
        ("run --quiet --unknown playwright test", None),
        ("--directory ui run --help pytest", None),
    ],
)
def test_uv_options_stop_at_the_actual_runner(args, expected):
    from agentlint.runners import runner_directory

    assert runner_directory("uv", shlex.split(args)) == expected


def test_quiet_wrapper_cannot_exempt_writes_or_discovery_only_runs():
    assert evaluate("uv --directory app run -q python -c \"open('result', 'w')\"")
    assert evaluate("uv run --quiet cp a target")
    assert not reliable("uv --directory app run --quiet playwright test --list")
    assert not reliable("uv run -q python -m pytest --collect-only")
    assert reliable("uv --directory app run --quiet -- playwright test")


@pytest.mark.parametrize(
    ("options", "recognized"),
    [
        ("-p @playwright/test", True),
        ("--offline -p @playwright/test --", True),
        ("--unknown", False),
        ("-p", False),
    ],
)
def test_wrapped_npx_options_must_leave_a_real_runner(options, recognized):
    command = f"uv --directory ui run npx {options} playwright test"
    assert reliable(command) is recognized
    assert not reliable(command + " --list")
