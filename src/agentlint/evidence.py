"""Evidence receipts (docs/approvals-and-evidence.md): what has actually been verified, by whom, when.

Receipts are small JSON files. AgentLint writes `test-run` receipts for
recognized test commands; other tools may write `test-run`, `review` or
`deploy-verified` receipts into configured directories. Receipts are advisory
evidence only and never unblock an ERROR.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from agentlint.receipt_stores import receipt_stores, receipts_dir
from agentlint.runner_results import TestAssessment, passing_summary, runner_report
from agentlint.runner_shell import observed_group, summary_source
from agentlint.runners import (
    find_test_command as find_test_command,
)
from agentlint.runners import (
    identify_runner,
    runner_operations,
    selection_limit,
    shell_reliable,
)
from agentlint.runners import (
    test_result_is_reliable as test_result_is_reliable,
)

if TYPE_CHECKING:
    from agentlint.verification import ScopedRun

KINDS = ("test-run", "review", "deploy-verified")
LEVEL_LABELS = {
    "test-run": "local tests",
    "review": "reviewed code",
    "deploy-verified": "verified deployment",
}
DEFAULT_MAX_AGE_S = 24 * 3600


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
            host_status in ("failed", "cancelled", "declined", "interrupted", "timed_out")
            or tool_response.get("error")
            or tool_response.get("isError") is True
            or tool_response.get("is_error") is True
            or tool_response.get("success") is False
            or tool_response.get("interrupted") is True
            or tool_response.get("timed_out") is True
        ):
            return "failed"
        if host_status in ("awaiting_approval", "running", "unknown"):
            return host_status
    if status is None:
        if isinstance(tool_response, dict) and tool_response.get("session_id") is not None:
            return "running"
        return "completed"
    return "passed"


def assess_test(context) -> tuple[str, str] | None:
    """Keep the command and result pair available to existing integrations."""
    assessment = assess_test_run(context)
    return (assessment.command, assessment.result) if assessment else None


def superseding_gap(context, assessment: TestAssessment, run: ScopedRun | None) -> str | None:
    """Only a completed rerun can invalidate earlier evidence for this command."""
    if assessment.result == "passed" or (run and not run.projects):
        return None
    if assessment.result == "unknown":
        status = outcome(failed_event=False, tool_response=context.tool_response)
        if status in {"running", "awaiting_approval"}:
            return None
        # An unscoped hint about a group or a text-only observation cannot
        # establish which command finished. A declared suite has its own binding.
        if not run and (status != "passed" or assessment.command != context.command):
            return None
    return run.gap if run else assessment.result


def assess_test_run(context) -> TestAssessment | None:
    """Single verdict for reminders and receipts. Discovery alone is never proof."""
    from agentlint.models import HookEvent

    if (context.rule_tool_name or context.tool_name) != "Bash":
        return None
    command = context.command or ""
    settings = context.config.get("_evidence", {})
    commands = settings.get("test_commands", [])
    commands = tuple(commands) if isinstance(commands, list) else ()
    suites = settings.get("suites", [])
    operations = runner_operations(command, suites)
    observed_only = operations is None
    if observed_only:
        operations = observed_group(command, suites) or []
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
    operation = operations[runners.index(runner)]
    recognized = operation.text
    if observed_only:
        return TestAssessment(
            recognized,
            "unknown",
            "Grouped command has no independently verified exit status. Run each suite separately or return its captured status",
        )
    if runner == "candidate":
        return TestAssessment(
            recognized,
            "unknown",
            "Possible smoke test. Register its command under evidence.test_commands or evidence.suites",
        )
    response = context.tool_response or {}
    status = outcome(
        failed_event=context.event == HookEvent.POST_TOOL_USE_FAILURE, tool_response=response
    )
    if status == "failed":
        return TestAssessment(recognized, "failed")
    if status not in {"completed", "passed"}:
        return TestAssessment(recognized, "unknown", f"Host reported {status}")
    if sum(bool(r) for r in runners) > 1:
        return TestAssessment(
            recognized,
            "unknown",
            "Multiple test commands share one result. Run each suite separately",
        )
    if not shell_reliable(operations, runners):
        return TestAssessment(recognized, "unknown", "Shell command can mask the test result")
    # Combined output from another process cannot certify instrumentation.
    if runner in {"instrumentation", "connected"} and (
        "$?" in command or sum(op.binary not in {"cd", "set"} for op in operations) != 1
    ):
        return TestAssessment(
            recognized, "unknown", "Instrumentation output mixed with another command"
        )
    complete = any(s["command"] == recognized for s in suites)
    report = runner_report(recognized, response, runner, complete=complete)
    if (complete or runner in {"pytest", "py.test"}) and (not report or report.result == "passed"):
        limit = selection_limit(list(operation.words)) if complete else None
        if not limit and runner in {"pytest", "py.test"} and os.getenv("PYTEST_ADDOPTS"):
            try:
                limit = selection_limit(["pytest", *shlex.split(os.environ["PYTEST_ADDOPTS"])])
            except ValueError:
                return TestAssessment(recognized, "unknown", "Cannot interpret pytest options")
        if limit == "not_executed":
            return TestAssessment(recognized, "skipped", "Runner selected discovery only")
        if limit:
            return TestAssessment(recognized, "unknown", "Runner excluded tests")
    if report:
        if report.result == "passed" and response.get("text_only"):
            return TestAssessment(
                recognized,
                "unknown",
                "Runner text without a structured host result",
                summary_only=True,
            )
        return report
    if "--pass-with-no-tests" in operation.words and not (
        summary_source(command, operations) and passing_summary("playwright", response)
    ):
        return TestAssessment(
            recognized, "unknown", "Runner allows zero tests and reported no confirmed passes"
        )
    if status == "passed":
        return TestAssessment(recognized, "passed")
    if (
        not selection_limit(list(operations[-1].words))
        and summary_source(command, operations)
        and passing_summary(runner, response)
    ):
        return TestAssessment(
            recognized,
            "unknown",
            "Runner reported passing tests without an exit code",
            summary_only=True,
        )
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
    if kind == "test-run" and (
        len(command) > 500 or re.search(r"(?<![\w-])[A-Za-z_]\w*=", command)
    ):
        # Redaction and display truncation must not change the identity used
        # to match a later rerun. Inline assignments may contain credentials.
        receipt.update(command="[redacted]", command_id=command_id(command))
    if scoped_run is not None:
        receipt.update(
            git_sha=scoped_run.revision,
            projects=list(scoped_run.projects),
            project_snapshots=scoped_run.snapshots,
            scope_reason=scoped_run.reason,
            capture=scoped_run.capture,
            requirement_stamp=scoped_run.requirement_stamp,
        )
    return _save(receipts_dir(), receipt)


def command_id(command: str) -> str:
    return hashlib.sha256(command.encode()).hexdigest()


def receipt_command_id(row: dict) -> str:
    digest = row.get("command_id")
    if row.get("command") == "[redacted]" and isinstance(digest, str):
        return digest
    return command_id(str(row.get("command", "")))


def scope_id(digest: str, projects) -> str:
    """The same literal command can run in several inferred projects."""
    if (
        not isinstance(projects, (list, tuple))
        or not projects
        or not all(isinstance(item, str) for item in projects)
    ):
        return digest
    return command_id(json.dumps([digest, sorted(projects)]))


def observe_gap(
    repo: str,
    command: str,
    result: str,
    agent_id: str | None,
    revision: str | None,
    projects: tuple[str, ...] = (),
) -> None:
    """Store digests and a fixed verdict. A gap is never a passing receipt."""
    from agentlint.session import _session_key

    digest = command_id(command)
    _save(
        receipts_dir() / "observations",
        dict(
            v=1,
            kind="test-observation",
            repo=str(Path(repo).resolve()),
            command_id=digest,
            scope_id=scope_id(digest, projects),
            result=result,
            session_id=_session_key(),
            agent_id=agent_id,
            git_sha=revision,
            created_at=datetime.now(UTC).isoformat(),
        ),
    )


def _save(directory: Path, receipt: dict) -> Path:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / f"{int(time.time() * 1000)}-{uuid.uuid4().hex[:8]}.json"
    tmp = target.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(receipt, stream, sort_keys=True)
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


def records(extra_dirs: list[str] | None = None) -> Iterator[dict]:
    """Read bounded local history for both strict matching and rejection explanations."""
    directories = receipt_stores(extra_dirs)
    primary, root = directories[0]
    observations = root / "observations"
    for source, directory in [*directories, (primary, observations)]:
        kinds = ("test-observation",) if directory == observations else KINDS
        try:
            files = sorted(directory.glob("*.json"))[-500:]
        except OSError:
            continue
        for path in files:
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
                    continue
                data = json.loads(path.read_text())
                if not isinstance(data, dict) or type(data.get("v")) is not int or data["v"] != 1:
                    continue
                if data.get("kind") not in kinds:
                    continue
                created = datetime.fromisoformat(data["created_at"]).timestamp()
            except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
                continue
            yield {**data, "_created_ts": created, "_path": str(path), "_source": source}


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
    invalidated: dict[str, float] = {}
    for data in records(extra_dirs):
        created = data["_created_ts"]
        if (
            data.get("repo") != repo_path
            or created < oldest
            or created > now
            or (since is not None and created < since)
            or (data.get("git_sha") and head and data["git_sha"] != head)
            or (session_id is not None and data.get("session_id") != session_id)
            or (session_id is not None and data.get("agent_id") != agent_id)
        ):
            continue
        if data["kind"] == "test-observation" or (data["kind"] == "test-run" and not _passed(data)):
            key = (
                data.get("scope_id", data.get("command_id"))
                if data["kind"] == "test-observation"
                else scope_id(receipt_command_id(data), data.get("projects"))
            )
            if isinstance(key, str) and data.get("git_sha") == head:
                invalidated[key] = max(invalidated.get(key, 0), created)
            continue
        if (kind and data["kind"] != kind) or (
            isinstance(data.get("exit_code"), int) and data["exit_code"] != 0
        ):
            continue
        found.append(data)

    def current(row: dict) -> bool:
        if row["kind"] != "test-run":
            return True
        digest = receipt_command_id(row)
        scoped = scope_id(digest, row.get("projects"))
        # Older and worktree-wide observations only carry the command identity.
        return row["_created_ts"] > max(invalidated.get(digest, 0), invalidated.get(scoped, 0))

    found = [r for r in found if current(r)]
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
