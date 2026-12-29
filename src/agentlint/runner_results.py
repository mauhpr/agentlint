"""Interpret runner output separately from shell status and receipt storage."""

from __future__ import annotations

import re
from dataclasses import dataclass

from agentlint.runners import GRADLE_TEST_TASK


@dataclass(frozen=True)
class TestAssessment:
    command: str
    result: str
    reason: str | None = None
    summary_only: bool = False


def passing_summary(runner: str, response: dict) -> bool:
    """Recognize test activity in text-only host output. This is never proof of success."""
    streams = [
        text.strip()
        for key in ("stdout", "stderr", "output", "aggregated_output")
        if isinstance(text := response.get(key), str) and text.strip()
    ]
    if len(streams) != 1 or "Warning: truncated output" in streams[0]:
        return False
    text = streams[0]
    if runner in {"pytest", "py.test", "make"}:
        return bool(
            re.fullmatch(
                r"[= ]*[1-9]\d* passed(?:, \d+ warnings?)? in \d+(?:\.\d+)?s(?: \(\d+:\d+:\d+\))?[= ]*",
                text.splitlines()[-1],
            )
        )
    if runner == "unittest":
        return bool(re.search(r"(?m)^Ran [1-9]\d* tests? in \d+(?:\.\d+)?s\s+OK\Z", text))
    if runner == "playwright":
        return bool(
            re.fullmatch(
                r"[1-9]\d* passed \(\d+(?:\.\d+)?(?:ms|s|m)\)", text.splitlines()[-1].strip()
            )
        )
    return False


def runner_report(
    command: str, response: dict, runner: str, *, complete: bool = False
) -> TestAssessment | None:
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
    if complete or runner in {"pytest", "py.test", "make", "unittest", "playwright", "cypress"}:
        # Match runner summaries rather than individual test names that mention failures.
        if re.search(
            r"(?im)^[= ]*FAIL(?:URE:)? Required test coverage of [\d.]+% not reached\b", output
        ):
            return TestAssessment(command, "failed", "The coverage gate failed")
        if re.search(
            r"(?im)^[= ]*(?:\d+ (?:passed|skipped|xfailed), )*[1-9]\d* (?:failed|errors?)\b"
            r"|^\s*(?:ℹ|#)\s+fail\s+[1-9]|^FAILED \((?:failures|errors)=[1-9]",
            output,
        ):
            return TestAssessment(command, "failed")
        if re.search(
            r"(?im)^\s*(?:ℹ|#)\s+tests\s+0\b|^\s*Ran 0 tests?\b|^\s*Test run with 0 tests\b"
            r"|^[= ]*\d+ tests? collected in \d|^Tests run:\s*0\b",
            output,
        ):
            return TestAssessment(command, "skipped", "Runner reported no tests executed")
        if re.search(r"(?m)^INSTRUMENTATION_STATUS_CODE: -[34]\s*$", output):
            return TestAssessment(command, "skipped", "Runner skipped tests")
        if (
            response.get("truncated")
            or response.get("output_truncated")
            or "Warning: truncated output" in output
        ):
            return TestAssessment(command, "unknown", "Incomplete runner output")
        if re.search(r"(?i)\b[1-9]\d* (?:deselected|filtered out)\b", output):
            return TestAssessment(command, "unknown", "Runner excluded tests")
        if re.search(
            r"(?im)\b[1-9]\d* (?:tests? )?(?:skipped|ignored)\b|^\s*(?:ℹ|#)\s+skipped\s+[1-9]",
            output,
        ):
            return TestAssessment(command, "skipped", "Runner skipped tests")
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
        if complete and skipped:
            return TestAssessment(command, "skipped", "Report contains skipped tests")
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
    if runner in {"connected", "gradle"} or complete:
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
