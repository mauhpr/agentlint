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


def _streams(response: dict) -> list[str]:
    """Strip colors and Playwright's cursor-up/clear-line reporter prefix."""
    return [
        re.sub(r"\x1b\[(?:[\d;]*m|1A|2K)", "", text).strip()
        for key in ("stdout", "stderr", "output", "aggregated_output")
        if isinstance(text := response.get(key), str) and text.strip()
    ]


def passing_summary(runner: str, response: dict) -> bool:
    """Recognize test activity in text-only host output. This is never proof of success."""
    streams = _streams(response)
    if len(streams) != 1 or not streams[0] or "Warning: truncated output" in streams[0]:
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


def _structured_report(command: str, report: object, complete: bool) -> TestAssessment:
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


def _native_gap(command: str, output: str, complete: bool) -> TestAssessment | None:
    """Node and unittest count skipped cases among the tests they ran."""
    if re.search(r"(?m)^[ \t]*[ℹ#] cancelled [1-9]\d*\s*$", output):
        return TestAssessment(command, "unknown", "Node reported cancelled tests")
    if re.search(r"(?m)^[ \t]*[ℹ#] (?:tests|pass) 0\s*$", output):
        return TestAssessment(command, "skipped", "Node reported no passing tests")
    if re.search(r"(?m)^[ \t]*[ℹ#] (?:skipped|todo) [1-9]\d*\s*$", output) and (
        complete or not re.search(r"(?m)^[ \t]*[ℹ#] pass [1-9]\d*\s*$", output)
    ):
        return TestAssessment(command, "skipped", "Node reported skipped or TODO tests")
    # A log tail may include the OK line but omit the count. Do not infer a pass.
    for match in re.finditer(
        r"(?m)(?:^Ran (\d+) tests? in [\d.]+s\s+)?^OK \(([^()\n]+)\)[ \t\r]*$", output
    ):
        total, detail = match.groups()
        counts = re.findall(r"(?:skipped|expected failures)=(\d+)", detail)
        if not counts:
            continue
        if any(len(count) > 12 for count in [total or "", *counts]):
            return TestAssessment(command, "unknown", "Invalid unittest counts")
        skipped = sum(map(int, counts))
        if skipped and (complete or skipped >= int(total or 0)):
            return TestAssessment(
                command, "skipped", "unittest reported skips or expected failures"
            )
    return None


# A count must be a summary item, not part of a test name or a sentence.
_COUNT = (
    r"(?im)^[= \t]*(?:Tests?:?[ \t]+|test result: \w+\. )?"
    r"(?:\d+ (?:[a-z]+|tests? completed)[ \t]*[,;|][ \t]*)*"
    r"[1-9]\d* (?:tests? )?"
    r"{}(?=[ \t]*(?:[,;|=(]|\r?$|in \d))"
)


def runner_report(
    command: str, response: dict, runner: str, *, complete: bool = False
) -> TestAssessment | None:
    """Only use the result carried by this tool call. Never trust a stale report on disk."""
    output = "\n".join(_streams(response))
    report = (
        _structured_report(command, response["test_report"], complete)
        if "test_report" in response
        else None
    )
    if report and report.result == "failed":
        return report
    if re.search(
        r"(?im)^\s*(?:FAILURES!!!|INSTRUMENTATION_(?:FAILED|ABORTED)|INSTRUMENTATION_STATUS_CODE: -[12]\b|Tests run:.*(?:Failures|Errors):\s*[1-9]|BUILD FAILED|\*\* TEST FAILED \*\*)",
        output,
    ):
        return TestAssessment(command, "failed")
    if complete or runner in {
        "pytest",
        "py.test",
        "make",
        "unittest",
        "playwright",
        "cypress",
        "node",
        "npm",
        "pnpm",
        "yarn",
        "bun",
        "project",
    }:
        if re.search(
            r"(?im)^[= ]*FAIL(?:URE:)? Required test coverage of [\d.]+% not reached\b", output
        ):
            return TestAssessment(command, "failed", "The coverage gate failed")
        if re.search(
            r"(?im)^[= ]*(?:\d+ (?:passed|skipped|xfailed), )*[1-9]\d* (?:failed|errors?)\b"
            r"|^[ \t]*[ℹ#] fail [1-9]\d*\s*$|^FAILED \((?:failures|errors|unexpected successes)=[1-9]",
            output,
        ):
            return TestAssessment(command, "failed")
        if re.search(
            r"(?im)^\s*Ran 0 tests?\b|^\s*Test run with 0 tests\b"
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
        if gap := _native_gap(command, output, complete):
            return gap
        if runner not in {"unittest", "node"}:
            if re.search(_COUNT.format("(?:deselected|filtered out)"), output):
                return TestAssessment(command, "unknown", "Runner excluded tests")
            if re.search(_COUNT.format("(?:skipped|ignored)"), output):
                return TestAssessment(command, "skipped", "Runner skipped tests")
    if report:
        return report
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
