"""Read completed CI exports offline. Project text and step names stay out of the scorecard."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime

from agentlint.ci_changes import UNFINISHED_CHECKS
from agentlint.reports import check_version

_FAILURES = {"failure", "timed_out", "startup_failure", "action_required"}
_CONCLUSIONS = _FAILURES | {"success", "cancelled", "skipped", "neutral", "stale"}


def _natural(value, minimum=0) -> int:
    if type(value) is not int or value < minimum:
        raise ValueError("Expected a nonnegative integer count or positive identifier.")
    return value


_SIZE_RULES = {"lines": "max-file-size", "added": "no-large-diff", "removed": "no-large-diff"}
_CHECK_RESULTS = ("passed", "failed", "filtered", *UNFINISHED_CHECKS)


def _external(data: dict) -> tuple[dict, dict]:
    """Keep external check counts separate from independently matched suite receipts."""
    rows = data.get("external_checks", [])
    if not isinstance(rows, list):
        raise ValueError("Expected a list of external checks.")
    counts, inputs = Counter(), Counter()
    for row in rows:
        if not isinstance(row, dict) or row.get("status") not in _CHECK_RESULTS:
            raise ValueError("Invalid external check result.")
        status = row["status"]
        if status in UNFINISHED_CHECKS and data["status"] != "incomplete":
            raise ValueError("Unfinished checks require an incomplete scan.")
        if "checkout_status" in row:
            if (
                status != "incomplete"
                or "input_status" not in row
                or row["checkout_status"] not in ("passed", "failed")
            ):
                raise ValueError("Invalid external checkout result.")
            status = row["checkout_status"]
        if "input_status" in row:
            issue = row["input_status"]
            if issue not in ("mismatch", "unknown"):
                raise ValueError("Invalid external check input status.")
            inputs[issue] += 1
            if status == "passed":
                status = "unverified"
        counts[status] += 1
    return dict(sorted(counts.items())), dict(sorted(inputs.items()))


def _origins(reviewed: dict, scope: dict, items: list[dict]) -> list[dict]:
    """Import only bounded references and measurements. Do not copy paths or messages."""
    stack = reviewed.get("stack", {})
    if "finding_origins" not in stack:
        return []
    rows = stack["finding_origins"]
    ranges = scope.get("stack", {}).get("ranges", [])
    if not ranges or not isinstance(rows, list) or len(rows) != len(items):
        raise ValueError("Expected one origin per finding in this stack.")
    result = []
    for number, (row, item) in enumerate(zip(rows, items, strict=True), 1):
        if not isinstance(row, dict) or _natural(row.get("number")) != number:
            raise ValueError("Finding number does not match this scan.")
        basis = row.get("basis")
        index = row.get("range")
        certainty = row.get("certainty")
        if basis in ("unknown", "existing"):
            valid = index is None and (
                (basis == "unknown" and certainty == "unknown")
                or (
                    basis == "existing"
                    and item["status"] == "existing"
                    and certainty == "confirmed"
                )
            )
        elif basis == "only_touch":
            valid = (
                item["status"] == "new"
                and certainty == "possible"
                and _natural(index, 1) <= len(ranges)
            )
        elif basis == "first_crossing":
            valid = (
                item["status"] != "existing"
                and certainty == "confirmed"
                and _natural(index, 1) <= len(ranges)
            )
        else:
            valid = False
        if not valid:
            raise ValueError("Invalid finding origin for these stack boundaries.")
        clean = dict(number=number, range=index, basis=basis, certainty=certainty)
        if "size" in row or basis == "first_crossing":
            size = row.get("size")
            if not isinstance(size, dict) or not isinstance(size.get("metric"), str):
                raise ValueError("Invalid size measurement.")
            metric = size["metric"]
            limit, total = _natural(size.get("limit")), _natural(size.get("total"))
            if (
                metric not in _SIZE_RULES
                or item.get("rule_id") != _SIZE_RULES[metric]
                or total <= limit
                or basis == "only_touch"
            ):
                raise ValueError("Measurement does not match the size rule.")
            clean["size"] = dict(metric=metric, limit=limit, total=total)
            if basis == "first_crossing":
                individual = _natural(row.get("individual"))
                clean.update(
                    individual=individual, cumulative=_natural(row.get("cumulative"), limit + 1)
                )
                if index == len(ranges) and clean["cumulative"] != total:
                    raise ValueError("The final range must agree with the full comparison.")
                if metric == "lines":
                    if not 0 <= clean["cumulative"] - individual <= limit:
                        raise ValueError("The parent file must start within the size limit.")
                else:
                    if index == 1 and clean["cumulative"] != individual:
                        raise ValueError("The first range starts at the comparison base.")
                    clean["largest"] = _natural(row.get("largest"), individual)
        result.append(clean)
    return result


def check_summary(data: dict, scope: dict) -> dict:
    """Reference findings by their number in the original local report and a stable digest."""
    check_version(data, "ci")
    reviewed = data.get("review_scope")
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
    checks, issues = _external(data)
    return dict(
        status=status,
        errors=counts["error"],
        warnings=counts["warning"],
        new=counts["new"],
        existing=counts["existing"],
        current=counts["current"],
        findings=findings,
        finding_origins=_origins(reviewed, scope, items),
        external_checks=checks,
        external_input_issues=issues,
        size_findings=[
            i for i, item in enumerate(items, 1) if item.get("rule_id") in _SIZE_RULES.values()
        ],
    )


def _time(value) -> datetime:
    if not isinstance(value, str) or (stamp := datetime.fromisoformat(value)).tzinfo is None:
        raise ValueError("Expected job timestamps with time zones.")
    return stamp


def _executions(data: dict | list, revision: str) -> list[dict]:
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
    attempts.sort(key=lambda x: (x["attempt"], x["id"]))
    for row in attempts:
        pair = row["name"], row["attempt"]
        if row["id"] in ids or pair in names:
            raise ValueError("Duplicate job ID or ambiguous job name in an attempt.")
        ids.add(row["id"])
        names.add(pair)
        if row["result"] == "skipped":
            # No execution interval exists to identify a carried result.
            row["carried_from"] = None
            continue
        key = (row["name"], row["start"], row["end"])
        previous = seen.setdefault(key, row)
        if (row["result"], row["step"]) != (previous["result"], previous["step"]):
            raise ValueError("Conflicting results for one execution.")
        row["carried_from"] = previous["id"] if previous is not row else None
    return attempts


def job_history(
    data: dict | list,
    revision: str,
    jobs: list[dict] | None = None,
    *,
    draft: bool = False,
    diagnosed: tuple[int, ...] = (),
) -> dict:
    """Summarize actual work. A cancellation alone says nothing about a timeout."""
    attempts = _executions(data, revision)
    rows = [row for row in attempts if row["carried_from"] is None]
    if set(diagnosed) - {r["id"] for r in rows if r["result"] == "timed_out"}:
        raise ValueError("Only a timed-out execution in this history can be marked diagnosed.")
    classes = {job["name"]: job["runner"] for job in jobs or []}
    expected = {j["name"] for j in jobs or [] if not draft or j["draft"]}
    executed = [r for r in rows if r["result"] != "skipped"]
    span = (
        (max(r["end"] for r in executed) - min(r["start"] for r in executed)).total_seconds()
        if executed
        else None
    )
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
        carried_forward=len(attempts) - len(rows),
        elapsed_span_seconds=span,
        attempts=[
            dict(
                id=r["id"],
                attempt=r["attempt"],
                job=r["name"] if r["name"] in classes else None,
                runner=classes.get(r["name"], "unknown"),
                result=r["result"],
                carried_from=r["carried_from"],
                runner_seconds=0 if r["carried_from"] else r["seconds"],
            )
            for r in attempts
        ],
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
