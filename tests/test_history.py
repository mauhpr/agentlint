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


def test_attempt_breakdown_distinguishes_new_time_from_reused_successes():
    previous = [job(i, f"local-{i}") for i in range(1, 5)]
    carried = [dict(row, id=i + 10, run_attempt=2) for i, row in enumerate(previous, 1)]
    fresh = [job(5, "lint", attempt=2), job(6, "build", attempt=2)]
    history = job_history(page(*carried, *fresh, *previous), TIP, JOBS)
    assert history["runner_total"] == 60 and history["elapsed_span_seconds"] == 70
    assert history["executions"] == 6 and history["carried_forward"] == 4
    second = [r for r in history["attempts"] if r["attempt"] == 2]
    assert sum(r["runner_seconds"] for r in second) == 20
    assert [r["carried_from"] for r in second if r["carried_from"]] == [1, 2, 3, 4]
    assert all(r["job"] is None and r["runner"] == "unknown" for r in second if r["carried_from"])
    assert "local-" not in json.dumps(history)
    assert job_history(page(job(result="skipped")), TIP)["elapsed_span_seconds"] is None


def stack_scan():
    data = report()
    data["violations"][0]["rule_id"] = "no-large-diff"
    origin = dict(
        number=1,
        range=2,
        basis="first_crossing",
        certainty="confirmed",
        size=dict(metric="added", limit=200, total=227),
        cumulative=227,
        individual=28,
        largest=199,
    )
    data["review_scope"]["stack"] = dict(
        parents=["d" * 40], ranges=[{}, {}], finding_origins=[origin]
    )
    return data, origin


def test_check_summary_imports_aggregate_counts_and_numbers_only():
    data, origin = stack_scan()
    data["external_checks"] = [dict(status="passed", name="secret path"), dict(status="filtered")]
    expected = origin.copy()
    origin["message"] = "secret"
    result = check_summary(data, data["review_scope"])
    assert result["external_checks"] == {"filtered": 1, "passed": 1}
    assert result["size_findings"] == [1]
    assert result["finding_origins"] == [expected]
    assert "secret" not in json.dumps(result)
    for basis, certainty, status, index in (
        ("unknown", "unknown", "new", None),
        ("only_touch", "possible", "new", 1),
        ("existing", "confirmed", "existing", None),
    ):
        origin.clear()
        origin.update(number=1, basis=basis, certainty=certainty, range=index)
        data["violations"][0].update(status=status, rule_id="other")
        data["new_findings"], data["existing_findings"] = (
            int(status == "new"),
            int(status == "existing"),
        )
        assert check_summary(data, data["review_scope"])["finding_origins"] == [origin]


@pytest.mark.parametrize(
    "change",
    [
        dict(number=False),
        dict(range=3),
        dict(range=1),
        dict(cumulative=500),
        dict(range=0),
        dict(range=1.5),
        dict(certainty="possible"),
        dict(basis="private"),
        dict(size={}),
        dict(size=dict(metric="unknown", limit=1, total=3)),
        dict(size=dict(metric="lines", limit=3, total=99)),
        dict(individual=True),
        dict(largest=1),
        dict(cumulative=200),
        dict(size=dict(metric="added", limit=3, total=3)),
    ],
)
def test_reject_inconsistent_attribution(change):
    data, origin = stack_scan()
    origin.update(change)
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])


@pytest.mark.parametrize("checks", [{}, [None], [dict(status="private")], [dict(status="skipped")]])
def test_unknown_or_incomplete_external_results_cannot_support_a_completed_scan(checks):
    data = report()
    data["external_checks"] = checks
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])


def test_repeated_skips_are_not_reused_executions():
    data = page(job(result="skipped"), job(2, result="skipped", attempt=2))
    result = job_history(data, TIP)
    assert result["executions"] == result["carried_forward"] == 0
    assert result["skipped"] == 2
    assert not any(row["carried_from"] for row in result["attempts"])


def test_unknown_and_mismatched_inputs_preserve_check_counts_and_failures():
    data = report()
    data["external_checks"] = [
        dict(status="passed"),
        dict(status="passed", input_status="unknown"),
        dict(status="failed", input_status="mismatch"),
    ]
    row = check_summary(data, data["review_scope"])
    assert row["external_checks"] == {"passed": 1, "unverified": 1, "failed": 1}
    assert row["external_input_issues"] == {"unknown": 1, "mismatch": 1}
    data["external_checks"][1]["input_status"] = "private"
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])


def test_line_crossing_requires_an_in_range_parent():
    data, origin = stack_scan()
    data["violations"][0]["rule_id"] = "max-file-size"
    origin["size"] = dict(metric="lines", limit=200, total=227)
    del origin["largest"]
    for change in (2, 228):
        origin["individual"] = change
        with pytest.raises(ValueError):
            check_summary(data, data["review_scope"])
    for change in (27, 227):
        origin["individual"] = change
        assert check_summary(data, data["review_scope"])["finding_origins"] == [origin]


def test_origin_numbering_is_not_silently_repaired():
    data, origin = stack_scan()
    origin["number"] = 2
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])
    data["review_scope"]["stack"]["finding_origins"] = []
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])


def test_strict_import_preserves_failed_checkout_without_certifying_success():
    data = report()
    data["status"] = "incomplete"
    data["external_checks"] = [
        dict(status="incomplete", input_status="mismatch", checkout_status="failed"),
        dict(status="incomplete", input_status="unknown", checkout_status="passed"),
    ]
    summary = check_summary(data, data["review_scope"])
    assert summary["external_checks"] == {"failed": 1, "unverified": 1}
    assert summary["external_input_issues"] == {"unknown": 1, "mismatch": 1}
    data["status"] = "passed"
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])


@pytest.mark.parametrize(
    "invalid",
    [
        dict(status="passed", checkout_status="failed"),
        dict(status="incomplete", checkout_status="failed"),
        dict(status="incomplete", input_status="unknown", checkout_status="filtered"),
        dict(status="incomplete", input_status="mismatch", checkout_status=True),
    ],
)
def test_strict_import_rejects_inconsistent_checkout_status(invalid):
    data = report()
    data.update(status="incomplete", external_checks=[invalid])
    with pytest.raises(ValueError):
        check_summary(data, data["review_scope"])
