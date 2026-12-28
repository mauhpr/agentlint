"""Read completed CI exports offline. Project text and step names stay out of the scorecard."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime

_FAILURES = {"failure", "timed_out", "startup_failure", "action_required"}
_CONCLUSIONS = _FAILURES | {"success", "cancelled", "skipped", "neutral", "stale"}


def _natural(value, minimum=0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError("Expected a nonnegative integer count or positive identifier.")
    return value


def check_summary(data: dict, scope: dict) -> dict:
    """Reference findings by their number in the original local report and a stable digest."""
    reviewed = data.get("review_scope") if isinstance(data, dict) else None
    if (
        not scope
        or not isinstance(reviewed, dict)
        or data.get("snapshot") != "commit"
        or any(reviewed.get(k) != scope[k] for k in ("base_sha", "tip_sha"))
        or not isinstance(reviewed.get("stack", {}), dict)
        or reviewed.get("stack", {}).get("parents") != scope.get("stack", {}).get("parents")
        or _natural(data.get("files_changed")) != scope["total_count"]
    ):
        raise ValueError("Supply CI JSON with --review-scope for the same PR base and tip.")
    status = data.get("status")
    items = data.get("violations")
    if not isinstance(items, list) or status not in ("passed", "failed", "incomplete"):
        raise ValueError("Expected a complete AgentLint CI report.")
    counts = Counter()
    findings = []
    for index, item in enumerate(items, 1):
        if (
            not isinstance(item, dict)
            or item.get("severity") not in ("error", "warning", "info")
            or item.get("status") not in ("new", "existing", "current")
        ):
            raise ValueError("Invalid CI finding.")
        counts[item["severity"]] += 1
        counts[item["status"]] += 1
        identity = [
            scope["tip_sha"],
            index,
            item["severity"],
            item.get("rule_id"),
            item.get("file_path"),
            item.get("line"),
            item.get("message"),
        ]
        digest = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:16]
        findings.append(
            dict(id=digest, number=index, severity=item["severity"], status=item["status"])
        )
    if (
        any(
            _natural(data.get(key + "_findings")) != counts[key]
            for key in ("new", "existing", "current")
        )
        or (_natural(data.get("files_incomplete")) and status != "incomplete")
        or (status != "incomplete" and (status == "failed") != bool(counts["error"]))
    ):
        raise ValueError("CI result and finding counts disagree.")
    return dict(
        status=status,
        errors=counts["error"],
        warnings=counts["warning"],
        new=counts["new"],
        existing=counts["existing"],
        current=counts["current"],
        findings=findings,
    )


def _time(value) -> datetime:
    if not isinstance(value, str) or (stamp := datetime.fromisoformat(value)).tzinfo is None:
        raise ValueError("Expected job timestamps with time zones.")
    return stamp


def _executions(data: dict | list, revision: str) -> tuple[list[dict], int]:
    """GitHub can copy successful jobs to the next attempt under fresh IDs."""
    pages = data if isinstance(data, list) else [data]
    rows = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("jobs"), list):
            raise ValueError("Expected a completed jobs response or a list of its pages.")
        rows.extend(page["jobs"])
    if not rows or any(_natural(p.get("total_count")) != len(rows) for p in pages):
        raise ValueError("Incomplete jobs export. Include every page and attempt of one run.")
    attempts = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.get("head_sha") != revision
            or row.get("status", "completed") != "completed"
            or not isinstance(row.get("name"), str)
            or not row["name"].strip()
            or not isinstance(row.get("conclusion"), str)
            or row["conclusion"] not in _CONCLUSIONS
            or not isinstance(row.get("steps", []), list)
        ):
            raise ValueError("Expected completed jobs on the exact reviewed revision.")
        identity = _natural(row.get("id"), 1)
        run = _natural(row.get("run_id"), 1)
        attempt = _natural(row.get("run_attempt"), 1)
        step = None
        cancelled_step = None
        for item in row.get("steps", []):
            if not isinstance(item, dict):
                raise ValueError("Invalid job step.")
            if item.get("conclusion") in ("failure", "timed_out"):
                step = _natural(item.get("number"), 1)
            elif item.get("conclusion") == "cancelled":
                cancelled_step = _natural(item.get("number"), 1)
        skipped = row["conclusion"] == "skipped"
        start = None if skipped else _time(row.get("started_at"))
        end = None if skipped else _time(row.get("completed_at"))
        seconds = 0 if skipped else (end - start).total_seconds()
        if seconds < 0:
            raise ValueError("Job end precedes start.")
        attempts.append(
            dict(
                id=identity,
                run=run,
                attempt=attempt,
                name=row["name"],
                result=row["conclusion"],
                step=step or cancelled_step,
                start=start,
                end=end,
                seconds=seconds,
            )
        )
    if len({a["run"] for a in attempts}) != 1:
        raise ValueError("Export attempts for a single run.")
    numbers = {a["attempt"] for a in attempts}
    if max(numbers) != len(numbers):
        raise ValueError("Missing workflow attempts. Request all jobs with filter=all.")
    seen = {}
    ids = set()
    names = set()
    for row in sorted(attempts, key=lambda x: x["attempt"]):
        pair = row["name"], row["attempt"]
        if row["id"] in ids or pair in names:
            raise ValueError("Duplicate job ID or ambiguous job name in an attempt.")
        ids.add(row["id"])
        names.add(pair)
        key = (row["name"], row["start"], row["end"])
        previous = seen.setdefault(key, row)
        if (row["result"], row["step"]) != (previous["result"], previous["step"]):
            raise ValueError("Conflicting results for one execution.")
    return list(seen.values()), len(rows) - len(seen)


def job_history(
    data: dict | list,
    revision: str,
    jobs: list[dict] | None = None,
    *,
    draft: bool = False,
    diagnosed: tuple[int, ...] = (),
) -> dict:
    """Summarize actual work. A cancellation alone says nothing about a timeout."""
    rows, carried = _executions(data, revision)
    if set(diagnosed) - {r["id"] for r in rows if r["result"] == "timed_out"}:
        raise ValueError("Only a timed-out execution in this history can be marked diagnosed.")
    classes = {job["name"]: job["runner"] for job in jobs or []}
    expected = {j["name"] for j in jobs or [] if not draft or j["draft"]}
    executed = [r for r in rows if r["result"] != "skipped"]
    seconds = Counter()
    by_runner = Counter()
    cancelled_by_runner = Counter()
    latest = {}
    first_failures = failures = cancelled = cancelled_seconds = 0
    repeated = unexplained = 0
    last_failure = interruption = None
    for row in sorted(executed, key=lambda x: x["end"]):
        name, result = row["name"], row["result"]
        runner = classes.get(name, "unknown")
        seconds[runner] += row["seconds"]
        by_runner[runner] += 1
        detail = dict(
            id=row["id"], job=name if name in classes else None, step=row["step"], result=result
        )
        previous = latest.get(name)
        if previous and previous["result"] == "timed_out":
            unexplained += int(previous["id"] not in diagnosed)
            repeated += int(result == "timed_out")
        if result in _FAILURES:
            first_failures += int(previous is None)
            failures += 1
            last_failure = detail
        if result in _FAILURES or result == "cancelled":
            interruption = detail
        if result == "cancelled":
            cancelled += 1
            cancelled_by_runner[runner] += 1
            cancelled_seconds += row["seconds"]
        latest[name] = detail
    missing = sorted(expected - latest.keys())
    extra = sorted({r["id"] for r in executed if jobs and r["name"] not in expected})
    prediction = "unknown"
    if jobs and executed:
        prediction = "matched"
        if extra or missing:
            prediction = "incomplete" if missing and not extra and interruption else "mismatch"
    return dict(
        run_id=rows[0]["run"],
        revision=revision,
        stage="draft" if draft else "ready",
        prediction=prediction,
        missing=missing,
        unexpected=extra,
        executions=len(executed),
        carried_forward=carried,
        skipped=len(rows) - len(executed),
        runner_executions=dict(by_runner),
        runner_cancellations=dict(cancelled_by_runner),
        runner_seconds=dict(seconds),
        runner_total=sum(seconds.values()),
        first_failures=first_failures,
        failures=failures,
        retries=len(executed) - len(latest),
        cancelled=cancelled,
        cancelled_seconds=cancelled_seconds,
        repeated_timeouts=repeated,
        undiagnosed_retries=unexplained,
        last_failure=last_failure,
        latest_interrupt=interruption,
        outstanding=[v for v in latest.values() if v["result"] != "success"],
    )
