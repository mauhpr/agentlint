"""Evidence receipts (docs/approvals-and-evidence.md): what has actually been verified, by whom, when.

Receipts are small JSON files. AgentLint writes `test-run` receipts for
recognized test commands; other tools may write `test-run`, `review` or
`deploy-verified` receipts into configured directories. Receipts are advisory
evidence only and never unblock an ERROR.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agentlint.runners import GRADLE_TEST_TASK, identify_runner, runner_operations
from agentlint.utils.shell import Operation

if TYPE_CHECKING:
    from agentlint.verification import ScopedRun

KINDS = ("test-run", "review", "deploy-verified")
LEVEL_LABELS = {
    "test-run": "local tests",
    "review": "reviewed code",
    "deploy-verified": "verified deployment",
}
DEFAULT_MAX_AGE_S = 24 * 3600
_LEGACY_TEST_RUNNERS = ("pytest", "vitest", "jest", "npm test", "make test")


def receipts_dir() -> Path:
    return Path(
        os.environ.get("AGENTLINT_RECEIPTS_DIR", "~/.cache/agentlint/receipts")
    ).expanduser()


def find_test_command(command: str, commands: tuple[str, ...] = ()) -> str | None:
    """Return the test-runner part of a command, if one is present.

    Output redirection (`> log 2>&1`) and piping into a logger (`| tee log`)
    are fine. Display text such as `echo pytest` is not a test run. Commands the
    parser cannot model are discovery-only when they start with a known runner.
    """
    operations = runner_operations(command)
    if operations is None:
        return command if command.lstrip().startswith(_LEGACY_TEST_RUNNERS) else None
    for operation in operations:
        if operation.kind != "display" and identify_runner(list(operation.words), commands):
            return operation.text
    return None


def test_result_is_reliable(command: str, commands: tuple[str, ...] = ()) -> bool:
    """Instrumentation requires a runner report in addition to shell proof."""
    operations = runner_operations(command) or []
    runners = [identify_runner(list(op.words), commands) for op in operations]
    return _shell_reliable(operations, runners) and not any(
        r in {"instrumentation", "connected"} for r in runners
    )


def _shell_reliable(operations: list[Operation], runners: list[str | None]) -> bool:
    """Whether the shell's exit status can stand for the recognized test run.

    Recognizing a runner is weaker than observing its result. Background jobs,
    failure recovery, and later independent commands can hide failure. Pipelines
    qualify only after a literal, successful `set -o pipefail &&` in this call.
    """
    if sum(bool(r) for r in runners) != 1 or any(op.separator in {"&", "||"} for op in operations):
        return False
    pipefail = False
    test_index = None
    for index, op in enumerate(operations):
        words = list(op.words)
        if op.binary in {"eval", "source", "."}:
            return False
        if op.binary == "set" and len(words) == 3 and words[2] == "pipefail":
            flag = words[1]
            if flag.startswith("+") and "o" in flag:
                pipefail = False
            elif flag.startswith("-") and flag.endswith("o"):
                pipefail = op.separator == "&&"
        if runners[index]:
            test_index = index
            break
    assert test_index is not None
    if test_index and operations[test_index - 1].separator == "|":
        return False
    for index in range(test_index, len(operations)):
        separator = operations[index].separator
        if separator == "|" and not pipefail:
            return False
        if index < len(operations) - 1 and separator not in {"&&", "|"}:
            return False
        # A later set could disable pipefail before a later pipeline.
        if index > test_index and operations[index].binary == "set":
            return False
    return True


def exit_status(tool_response: object) -> int | None:
    """Extract an exit status from a hook payload's tool response, if present."""
    if not isinstance(tool_response, dict):
        return None
    for key in ("exit_code", "exitCode", "returncode", "return_code", "exit_status"):
        value = tool_response.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def outcome(*, failed_event: bool, tool_response: object) -> str:
    """Report observed completion or an explicit pending/unknown host state."""
    if failed_event:
        return "failed"
    status = exit_status(tool_response)
    if status is not None and status != 0:
        return "failed"
    if isinstance(tool_response, dict):
        host_status = tool_response.get("status")
        if (
            host_status in ("failed", "cancelled", "declined")
            or tool_response.get("error")
            or tool_response.get("isError") is True
        ):
            return "failed"
        if host_status in ("awaiting_approval", "running", "unknown"):
            return host_status
    if status is None:
        if isinstance(tool_response, dict) and tool_response.get("session_id") is not None:
            return "running"
        return "completed"
    return "passed"


@dataclass(frozen=True)
class TestAssessment:
    command: str
    result: str
    reason: str | None = None


def _report(command: str, response: dict, runner: str) -> TestAssessment | None:
    """Only use the result carried by this tool call. Never trust a stale report on disk."""
    output = "\n".join(
        v
        for k in ("stdout", "stderr", "output", "aggregated_output")
        if isinstance(v := response.get(k), str)
    )
    if re.search(
        r"(?im)^\s*(?:FAILURES!!!|INSTRUMENTATION_(?:FAILED|ABORTED)|INSTRUMENTATION_STATUS_CODE: -[12]\b|Tests run:.*(?:Failures|Errors):\s*[1-9]|BUILD FAILED|\*\* TEST FAILED \*\*)",
        output,
    ):
        return TestAssessment(command, "failed")
    if "test_report" in response:
        report = response["test_report"]
        if not isinstance(report, dict):
            return TestAssessment(command, "unknown", "Invalid test report")
        counts = [report.get(key) for key in ("passed", "failed", "skipped", "unknown")]
        if any(type(value) is not int or value < 0 for value in counts):
            return TestAssessment(command, "unknown", "Missing or invalid test counts")
        passed, failed, skipped, unknown = counts
        if failed:
            return TestAssessment(command, "failed")
        if unknown:
            return TestAssessment(command, "unknown", "Report contains unknown results")
        if passed:
            return TestAssessment(command, "passed")
        if skipped:
            return TestAssessment(command, "skipped", "Report marks all tests skipped")
        return TestAssessment(command, "unknown", "Empty test report")
    if runner == "instrumentation":
        if re.search(r"(?m)^INSTRUMENTATION_STATUS_CODE: -[34]\s*$", output) and not re.search(
            r"(?m)^INSTRUMENTATION_STATUS_CODE: 0\s*$", output
        ):
            return TestAssessment(command, "skipped", "Only ignored instrumentation tests reported")
        if re.search(r"(?m)^INSTRUMENTATION_CODE: (?!-1\s*$)", output):
            return TestAssessment(command, "unknown", "Unexpected instrumentation result code")
        summary = re.findall(r"(?m)^\s*OK \((\d+) tests?\)\s*$", output)
        if len(summary) != 1:
            return TestAssessment(
                command, "unknown", "Missing or ambiguous instrumentation summary"
            )
        if not int(summary[0]):
            return TestAssessment(command, "skipped", "Instrumentation ran zero tests")
        return TestAssessment(command, "passed")
    if runner in {"connected", "gradle"}:
        tasks = re.findall(
            r"(?m)^[ \t]*(?:> Task[ \t]+|(?=:))(\S+)[ \t]+([A-Z-]+)[ \t]*\r?$", output
        )
        for task, status in tasks:
            if GRADLE_TEST_TASK.fullmatch(task.split(":")[-1]) and status in {
                "NO-SOURCE",
                "SKIPPED",
                "UP-TO-DATE",
                "FROM-CACHE",
            }:
                return TestAssessment(command, "skipped", f"Gradle test task {status}")
        if runner == "connected":
            if re.search(r"(?i)\b[1-9]\d* failed\b", output):
                return TestAssessment(command, "failed")
            if re.search(
                r"(?im)\b0 tests? completed\b|\b(\d+) tests? completed, (?:0 failed, )?\1 skipped\b",
                output,
            ):
                return TestAssessment(command, "skipped", "No connected tests executed")
            if not re.search(
                r"(?im)\b[1-9]\d* tests? completed\b|^\s*OK \([1-9]\d* tests?\)\s*$", output
            ):
                return TestAssessment(command, "unknown", "No connected test summary")
    if re.search(
        r"(?im)^(?:[= ]*(?:no tests ran|\d+ skipped in )|.*\b0 tests completed\b|.*\bExecuted 0 tests\b)",
        output,
    ):
        return TestAssessment(command, "skipped", "Runner reported no tests executed")
    return None


def assess_test(context) -> tuple[str, str] | None:
    """Keep the command and result pair available to existing integrations."""
    assessment = assess_test_run(context)
    return (assessment.command, assessment.result) if assessment else None


def assess_test_run(context) -> TestAssessment | None:
    """Single verdict for reminders and receipts. Discovery alone is never proof."""
    from agentlint.models import HookEvent

    command = context.command or ""
    settings = context.config.get("_evidence", {})
    commands = settings.get("test_commands", [])
    commands = tuple(commands) if isinstance(commands, list) else ()
    suites = settings.get("suites", [])
    operations = runner_operations(command, suites) or []
    commands += tuple(
        suite["command"]
        for suite in suites
        if len(operations) == 1 and suite["command"] == operations[0].text
    )
    runners = [
        identify_runner(list(op.words), commands) if op.kind != "display" else None
        for op in operations
    ]
    runner = next((r for r in runners if r), None)
    if not runner:
        return None
    recognized = operations[runners.index(runner)].text
    response = context.tool_response or {}
    status = outcome(
        failed_event=context.event == HookEvent.POST_TOOL_USE_FAILURE, tool_response=response
    )
    if status == "failed":
        return TestAssessment(recognized, "failed")
    if status not in {"completed", "passed"}:
        return TestAssessment(recognized, "unknown", f"Host reported {status}")
    if not _shell_reliable(operations, runners):
        return TestAssessment(recognized, "unknown", "Shell command can mask the test result")
    # Combined output from another process cannot certify instrumentation.
    if runner in {"instrumentation", "connected"} and (
        "$?" in command or sum(op.binary not in {"cd", "set"} for op in operations) != 1
    ):
        return TestAssessment(
            recognized, "unknown", "Instrumentation output mixed with another command"
        )
    report = _report(recognized, response, runner)
    if report:
        return report
    if status == "passed":
        return TestAssessment(recognized, "passed")
    return TestAssessment(recognized, "unknown", "No exit code or conclusive test report")


def git_head(repo: str) -> str | None:
    """Read HEAD without running git (hook path must stay fast)."""
    try:
        git = Path(repo) / ".git"
        if git.is_file():
            pointer = git.read_text().strip()
            if not pointer.startswith("gitdir:"):
                return None
            git = (Path(repo) / pointer.split(":", 1)[1].strip()).resolve()
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head if re.fullmatch(r"[0-9a-f]{40}", head) else None
        ref = head.split(":", 1)[1].strip()
        common = git
        commondir = git / "commondir"
        if commondir.is_file():
            common = (git / commondir.read_text().strip()).resolve()
        for base in (git, common):
            ref_file = base / ref
            if ref_file.is_file():
                return ref_file.read_text().strip()
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text().splitlines():
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0]
    except OSError:
        return None
    return None


def write_receipt(
    kind: str,
    *,
    command: str,
    exit_code: int | None,
    repo: str,
    producer: str = "agentlint",
    agent_id: str | None = None,
    result: str | None = None,
    scoped_run: ScopedRun | None = None,
) -> Path:
    if kind not in KINDS:
        raise ValueError(f"unknown receipt kind '{kind}'")
    directory = receipts_dir()
    directory.mkdir(parents=True, exist_ok=True)
    from agentlint.session import _session_key

    receipt = {
        "v": 1,
        "kind": kind,
        "command": command[:500],
        "exit_code": exit_code,
        "repo": str(Path(repo).resolve()),
        "git_sha": git_head(repo),
        "created_at": datetime.now(UTC).isoformat(),
        "producer": producer,
        "session_id": _session_key(),
        "agent_id": agent_id,
    }
    if result is not None:
        receipt["result"] = result
    if scoped_run is not None:
        receipt.update(
            git_sha=scoped_run.revision,
            projects=list(scoped_run.projects),
            project_snapshots=scoped_run.snapshots,
            scope_reason=scoped_run.reason,
            capture=scoped_run.capture,
        )
    target = directory / f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps(receipt, sort_keys=True))
    os.replace(tmp, target)
    return target


def _parse_age(value: object) -> float:
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str):
        match = re.fullmatch(r"(\d+)([smhd])", value.strip())
        if match:
            return int(match.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[match.group(2)]
    return float(DEFAULT_MAX_AGE_S)


def _passed(receipt: dict) -> bool:
    """Accept an explicit successful report, or a numeric success with no contrary report."""
    status = receipt.get("exit_code")
    if status is None:
        return receipt.get("result") == "passed"
    return type(status) is int and status == 0 and receipt.get("result", "passed") == "passed"


def find_receipts(
    repo: str,
    *,
    kind: str | None = None,
    since: float | None = None,
    extra_dirs: list[str] | None = None,
    max_age: object = None,
    now: float | None = None,
    session_id: str | None = None,
    agent_id: str | None = None,
) -> list[dict]:
    """Valid receipts for this repo, newest first. Mismatched HEADs are excluded."""
    now = now or time.time()
    oldest = now - _parse_age(max_age)
    repo_path = str(Path(repo).resolve())
    head = git_head(repo)
    found: list[dict] = []
    for directory in [receipts_dir(), *(Path(d).expanduser() for d in extra_dirs or [])]:
        try:
            files = sorted(directory.glob("*.json"))[-500:]
        except OSError:
            continue
        for path in files:
            try:
                data = json.loads(path.read_text())
                created = datetime.fromisoformat(data["created_at"]).timestamp()
            except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
                continue
            if (
                not isinstance(data, dict)
                or data.get("v") != 1
                or data.get("kind") not in KINDS
                or (kind and data["kind"] != kind)
                or data.get("repo") != repo_path
                or (session_id is not None and data.get("session_id") != session_id)
                or (session_id is not None and data.get("agent_id") != agent_id)
                or (kind == "test-run" and not _passed(data))
                or created < oldest
                or created > now
                or (since is not None and created < since)
                or (data.get("git_sha") and head and data["git_sha"] != head)
                or (isinstance(data.get("exit_code"), int) and data["exit_code"] != 0)
            ):
                continue
            found.append({**data, "_created_ts": created, "_path": str(path)})
    return sorted(found, key=lambda r: r["_created_ts"], reverse=True)


def describe(receipt: dict) -> str:
    label = LEVEL_LABELS.get(str(receipt.get("kind")), str(receipt.get("kind", "evidence")))
    result = (
        "passed"
        if _passed(receipt)
        else "completed, result not reported"
        if receipt.get("exit_code") is None
        else f"exit {receipt.get('exit_code')}"
    )
    when = datetime.fromtimestamp(receipt["_created_ts"], UTC).strftime("%Y-%m-%d %H:%M UTC")
    sha = (receipt.get("git_sha") or "")[:8]
    return f"{label}: `{receipt.get('command', '')}` {result} at {when}" + (
        f" @ {sha}" if sha else ""
    )
