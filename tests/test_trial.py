"""Human labels and local trial counts. No private messages or automatic credits."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.test_history import job, page
from tests.test_impact import commit, forecast, git, impact
from tests.test_project_evidence import invoke
from tests.test_proof import repo as repo


def record_data(repo):
    base = git(repo, "rev-parse", "HEAD")
    tip = commit(repo, value=f"revision = '{base}'\n")
    data = forecast(base, tip, ["api/a.py"])
    (repo.parent / "plan.json").write_text(json.dumps(data))
    doc = impact(repo, "--forecast", str(repo.parent / "plan.json"))
    doc["requirements"][0]["critical"] = True
    doc["requirements"][0]["checks"][0]["command"] = "private-command"
    doc["ci"] = dict(
        status="passed",
        findings=[dict(id="1a" * 8, severity="warning", status="new", message="private-text")],
    )
    return doc


def record(repo, doc, pr=1, *, code=0, extra=(), include_jobs=True, runner="build"):
    jobs = repo.parent / "jobs.json"
    jobs.write_text(
        json.dumps(
            page(
                job(name="check", run_id=pr, head_sha=doc["tip"]),
                job(2, runner, head_sha=doc["tip"], run_id=pr),
            )
        )
    )
    note = repo.parent / "before.json"
    note.write_text(json.dumps(doc))
    args = [
        "trial",
        "record",
        "--impact",
        str(note),
        "--pr",
        str(pr),
        "--review-minutes",
        str(30 - pr),
        "--investigation-minutes",
        "2",
        "--incorrect-blocks",
        "0",
    ]
    if include_jobs:
        args += ["--jobs", str(jobs)]
    return invoke(repo, *args, *extra, exit_code=code)


def score(repo):
    return json.loads(invoke(repo, "trial", "report", "--json"))


def test_private_note_requires_human_judgment_and_a_resolution(repo):
    doc = record_data(repo)
    assert "0 PRs" in invoke(repo, "trial", "report")
    record(
        repo,
        doc,
        extra=(
            "--missed-critical",
            "1",
        ),
    )
    assert "already" in record(repo, doc, code=1)
    data = score(repo)
    assert data["totals"]["confirmed_corrections"] == 0
    assert data["totals"]["unresolved"] == 1
    assert data["totals"]["critical_verified"] == 0
    assert data["totals"]["critical_coverage_pct"] == 0
    assert data["totals"]["missed_critical"] == 1
    assert data["totals"]["predictions_matched"] == 0
    assert data["totals"]["prediction_mismatches"] == 1
    assert data["totals"]["prediction_accuracy_pct"] == 0
    label = ["trial", "label", "--pr", "1", "--finding", "1a" * 8]
    assert "resolution" in invoke(repo, *label, "confirmed-correction", exit_code=1)
    assert "different" in invoke(
        repo, *label, "confirmed-correction", "--resolved-by", doc["tip"], exit_code=1
    )
    assert "Unknown" in invoke(repo, *label[:-1], "2b" * 8, "noise", exit_code=1)
    invoke(repo, *label, "useful-review")
    assert score(repo)["totals"]["useful_reviews"] == 1
    resolution = commit(repo, value="updated")
    invoke(repo, *label, "confirmed-correction", "--resolved-by", resolution)
    result = score(repo)
    assert result["totals"]["confirmed_corrections"] == 1
    assert result["totals"]["useful_reviews"] == 0
    assert result["records"][0]["findings"][0]["resolved_by"] == resolution
    assert "private" not in json.dumps(result)
    db = Path(os.environ["AGENTLINT_CACHE_DIR"]) / "trial.sqlite3"
    assert db.stat().st_mode & 0o077 == 0
    for word in [b"private", b"api/a.py", b"recovery", b"build", str(repo).encode()]:
        assert word not in db.read_bytes()


def test_ten_pr_batches_match_only_like_selections(repo):
    for index in range(1, 11):
        doc = record_data(repo)
        record(repo, doc, index, runner="tests", extra=("--avoided-rerun",) if index == 5 else ())
        if index < 10:
            assert score(repo)["comparison"] == "collecting"
    data = score(repo)
    assert data["comparison"] == "comparable"
    assert data["prs"] == 10
    assert data["totals"]["predictions_matched"] == 10
    assert data["totals"]["prediction_accuracy_pct"] == 100
    assert data["totals"]["avoided_reruns"] == 1
    assert data["totals"]["runner_total"] == 200
    assert data["baseline"]["review_minutes"] == 135
    assert data["followup"]["review_minutes"] == 110
    assert "10 PRs" in invoke(repo, "trial", "report")


def test_different_selections_and_unobserved_work(repo):
    for index in range(1, 11):
        doc = record_data(repo)
        if index >= 6:
            doc["forecast"]["jobs"][0]["runner"] = "gpu"
        if index == 1:
            doc.pop("ci")
        record(repo, doc, index, include_jobs=index > 1, runner="tests")
    data = score(repo)
    assert data["comparison"] == "keep-observing"
    assert data["totals"]["predictions_unknown"] == 1 and data["totals"]["missing_scans"] == 1
    assert data["totals"]["confirmed_corrections"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        dict(tip="token"),
        dict(snapshot="checkout"),
        dict(forecast={"jobs": [None]}),
        dict(requirements=[{"critical": True, "verified": True, "checks": []}]),
        dict(ci={"status": "passed", "findings": [{"id": "private-message"}]}),
        dict(review_scope={}),
        dict(paths=["not-in-diff"]),
    ],
)
def test_malformed_input_is_never_stored(repo, bad):
    doc = record_data(repo)
    assert "Error" in record(repo, {**doc, **bad}, code=1)
    assert not score(repo)["records"]


def test_verified_critical_evidence_without_forecast_stays_unmeasured(repo):
    doc = record_data(repo)
    doc.pop("forecast")
    req = doc["requirements"][0]
    req["checks"][0]["status"] = "verified"
    req["verified"] = True
    record(repo, doc, include_jobs=False)
    data = score(repo)["totals"]
    assert data["critical_coverage_pct"] == 100 and data["prediction_accuracy_pct"] is None
    assert "runner time unknown" in invoke(repo, "trial", "report")
    invoke(repo, "trial", "label", "--pr", "1", "--finding", "1a" * 8, "noise")
    assert score(repo)["totals"]["noise"] == 1
    other = repo.parent / "linked"
    git(repo, "worktree", "add", "-q", "--detach", str(other), "HEAD")
    assert score(other) == score(repo)


def test_ledger_rejects_unscorable_or_multi_pr_notes(repo):
    doc = record_data(repo)
    for bad in [
        dict(requirements=None),
        dict(ci={"status": "unknown"}),
        dict(forecast={"ranges": 3}),
        dict(history={}),
        dict(requirements=[dict(critical=True, checks=[None])]),
    ]:
        assert "Error" in record(repo, doc | bad, code=1, include_jobs=False)
    assert "Error" in record(repo, doc, code=1, include_jobs=False, extra=("--diagnosed", "2"))
    assert "Error" in invoke(
        repo,
        "trial",
        "label",
        "--pr",
        "1",
        "--finding",
        "1a" * 8,
        "confirmed-correction",
        "--resolved-by",
        "9" * 40,
        exit_code=1,
    )
    assert score(repo)["prs"] == 0
