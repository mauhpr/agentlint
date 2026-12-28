"""Data-only, revision-bound CI imports with synthetic job attempts."""

from __future__ import annotations

import json

import pytest

from agentlint.history import check_summary, job_history

TIP = "f" * 40
BASE = "b" * 40
JOBS = [
    dict(name="lint", runner="linux", draft=True),
    dict(name="build", runner="gpu", draft=False),
]


def job(identity=1, name="lint", result="success", attempt=1, **changes):
    return {
        "name": name,
        "head_sha": TIP,
        "run_id": 22,
        "id": identity,
        "run_attempt": attempt,
        "started_at": f"2026-01-01T00:0{attempt}:00Z",
        "completed_at": f"2026-01-01T00:0{attempt}:10Z",
        "conclusion": result,
        "steps": [],
        **changes,
    }


def page(*jobs):
    return dict(total_count=len(jobs), jobs=list(jobs))


def test_carried_rows_and_concurrent_jobs():
    first = job()
    carried = dict(first, id=4, run_attempt=2)
    history = job_history(
        page(carried, first, job(2, "build", "cancelled"), job(3, "build", "cancelled", 2)),
        TIP,
        JOBS,
    )
    assert history["executions"] == 3 and history["carried_forward"] == 1
    assert history["runner_seconds"] == {"linux": 10, "gpu": 20}
    assert history["runner_executions"] == {"linux": 1, "gpu": 2}
    assert history["runner_cancellations"] == {"gpu": 2}
    assert history["cancelled_seconds"] == 20 and history["cancelled"] == 2
    assert history["runner_total"] == 30 and history["retries"] == 1
    assert history["repeated_timeouts"] == 0
    assert history["prediction"] == "matched"
    assert history["latest_interrupt"]["id"] == 3
    assert history["last_failure"] is None


def test_same_revision_timeouts_diagnosis_and_job_without_preview():
    steps = [dict(number=6, name="confidential step", conclusion="failure")]
    data = page(
        job(),
        job(2, "build", "timed_out", steps=steps),
        job(3, "build", "timed_out", 2, steps=steps),
        job(4, "build", "success", 3),
    )
    history = job_history(data, TIP, JOBS)
    assert history["first_failures"] == 1 and history["failures"] == 2
    assert history["repeated_timeouts"] == 1
    # Both the second timeout and eventual success retried a known timeout.
    assert history["undiagnosed_retries"] == 2
    assert history["last_failure"] == dict(id=3, job="build", step=6, result="timed_out")
    assert not history["outstanding"]
    assert "confidential" not in json.dumps(history)
    assert job_history(data, TIP, JOBS, diagnosed=(2, 3))["undiagnosed_retries"] == 0
    assert job_history(data, TIP, JOBS, diagnosed=(2,))["undiagnosed_retries"] == 1
    other = job_history(page(job(1, "private-content")), TIP)
    assert other["prediction"] == "unknown" and other["runner_seconds"] == {"unknown": 10}
    assert "private-content" not in json.dumps(other)


def test_draft_skip_missing_extra_and_missing_execution():
    skipped = job(3, "build", "skipped", started_at=None, completed_at=None)
    data = page(job(), skipped)
    assert job_history(data, TIP, JOBS, draft=True)["prediction"] == "matched"
    history = job_history(data, TIP, JOBS)
    assert history["prediction"] == "mismatch" and history["missing"] == ["build"]
    assert history["skipped"] == 1 and history["executions"] == 1
    assert job_history(page(skipped), TIP, JOBS)["prediction"] == "unknown"
    extra = job_history(page(job(), job(3, "private")), TIP, JOBS, draft=True)
    assert extra["unexpected"] == [3] and extra["prediction"] == "mismatch"
    assert "private" not in json.dumps(extra)
    assert job_history(page(job(1, "lint", "failure")), TIP, JOBS)["prediction"] == "incomplete"


def test_multiple_pages_and_ambiguous_executions():
    data = [dict(total_count=2, jobs=[j]) for j in (job(), job(2, "build"))]
    assert job_history(data, TIP, JOBS)["executions"] == 2
    with pytest.raises(ValueError):
        job_history(data[:1], TIP, JOBS)
    with pytest.raises(ValueError):
        job_history(data, TIP, JOBS, diagnosed=(1,))


@pytest.mark.parametrize(
    "data",
    [
        {},
        [],
        [None],
        page(),
        {"jobs": "text"},
        dict(total_count=True, jobs=[job()]),
        page(None),
        page(job(id=True)),
        page(job(run_attempt=0)),
        page(job(head_sha=BASE)),
        page(job(result=None)),
        page(job(name="")),
        page(job(completed_at=None)),
        page(job(started_at="2026-01-01")),
        page(job(started_at="2026-01-02T00:00:00Z")),
        page(job(steps=["private"])),
        page(job(steps=[{"conclusion": "failure", "number": True}])),
        page(job(), job(1, "build")),
        page(job(), job(2)),
        page(job(), job(2, run_id=33)),
        page(job(), dict(job(), run_attempt=2, conclusion="failure", id=10)),
    ],
)
def test_invalid_or_mismatched_history(data):
    with pytest.raises(ValueError):
        job_history(data, TIP, JOBS)


def report():
    return dict(
        snapshot="commit",
        review_scope=dict(base_sha=BASE, tip_sha=TIP, total_count=1),
        files_changed=1,
        files_incomplete=0,
        status="passed",
        new_findings=1,
        existing_findings=0,
        current_findings=0,
        violations=[
            dict(
                severity="warning",
                file_path="private.py",
                line=20,
                message="private",
                rule_id="a-rule",
                status="new",
            )
        ],
    )


def test_scope_checked_finding_handles():
    data = report()
    result = check_summary(data, data["review_scope"])
    row = result["findings"][0]
    assert len(row["id"]) == 16 and row["number"] == 1
    assert row["severity"] == "warning" and result["warnings"] == 1
    assert "private" not in json.dumps(result)
    assert check_summary(data, data["review_scope"]) == result
    data["violations"][0].update(severity="error")
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])
    data["status"] = "failed"
    assert check_summary(data, data["review_scope"])["errors"] == 1
    data["status"] = "incomplete"
    assert check_summary(data, data["review_scope"])["status"] == "incomplete"


@pytest.mark.parametrize(
    "invalid",
    [
        {"snapshot": "staged"},
        {"review_scope": {}},
        {"review_scope": None},
        {"status": "invalid"},
        {"files_changed": True},
        {"new_findings": 2},
        {"violations": [{}]},
        {"violations": "invalid"},
        {"files_incomplete": 1},
        {"current_findings": True},
    ],
)
def test_invalid_or_mismatched_scan(invalid):
    data = report()
    with pytest.raises(ValueError):
        check_summary({**data, **invalid}, data["review_scope"])


def test_skip_ambiguous_histories_and_honor_earliest_failure():
    for jobs in (
        page(job(attempt=2)),
        page(job(), job(2, attempt=3)),
        page(job(status="in_progress")),
    ):
        with pytest.raises(ValueError):
            job_history(jobs, TIP, JOBS)
    # A cleanup step can be cancelled after the actual failure.
    steps = [dict(number=3, conclusion="failure"), dict(number=4, conclusion="cancelled")]
    h = job_history(page(job(result="failure", steps=steps)), TIP, JOBS)
    assert h["last_failure"]["step"] == 3


def test_different_stack_parents_require_fresh_ci_data():
    data = report()
    data["review_scope"]["stack"] = dict(parents=["d" * 40])
    with pytest.raises(ValueError):
        check_summary(data, dict(data["review_scope"], stack=dict(parents=["c" * 40])))
