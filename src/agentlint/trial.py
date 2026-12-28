"""Local PR review notes. Keep counts and opaque references, never the input reports."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager

from agentlint.ci_changes import _git
from agentlint.forecast import forecast
from agentlint.history import job_history
from agentlint.session import _cache_dir

OUTCOMES = {
    "confirmed-correction": "confirmed_corrections",
    "useful-review": "useful_reviews",
    "noise": "noise",
    "unresolved": "unresolved",
}
_JOB_COUNTS = (
    "runner_total",
    "executions",
    "retries",
    "first_failures",
    "failures",
    "cancelled",
    "cancelled_seconds",
    "repeated_timeouts",
    "undiagnosed_retries",
    "skipped",
)
_TOTALS = (
    *_JOB_COUNTS,
    "review_minutes",
    "investigation_minutes",
    "incorrect_blocks",
    "avoided_reruns",
    "critical",
    "critical_verified",
    "missed_critical",
    "missing_scans",
    "incomplete_scans",
    "failed_scans",
    "unverified_groups",
)
_PREDICTIONS = {
    "matched": "predictions_matched",
    "mismatch": "prediction_mismatches",
    "incomplete": "predictions_incomplete",
    "unknown": "predictions_unknown",
}


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _revision(sha) -> str:
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Use a full Git commit ID.")
    return sha


def _selection(root: str, report: dict) -> list[dict]:
    """Check that a saved note belongs to an actual comparison in this repository."""
    if not isinstance(report, dict) or report.get("snapshot") != "commit":
        raise ValueError("Save an impact --diff BASE...TIP --json report for one PR.")
    base = _revision(report.get("base"))
    tip = _revision(report.get("tip"))
    review = report.get("review_scope")
    if (
        not isinstance(review, dict)
        or review.get("tip_sha") != tip
        or _git(root, "merge-base", _revision(review.get("base_sha")), tip).decode().strip() != base
    ):
        raise ValueError("Invalid review scope for this PR.")
    files = _git(
        root,
        "diff",
        "--name-only",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "-z",
        base,
        tip,
        "--",
    )
    paths = sorted(os.fsdecode(p) for p in files.split(b"\0") if p)
    if report.get("paths") != paths:
        raise ValueError("Saved impact paths disagree with the Git comparison.")
    plan = report.get("forecast")
    if plan is None:
        return []
    if not isinstance(plan, dict) or "ranges" in plan:
        raise ValueError("Record one PR forecast at a time.")
    return forecast(dict(plan, base=base, tip=tip, paths=paths), base, tip, paths)["jobs"]


def _evidence(report: dict) -> dict:
    groups = report.get("requirements")
    if not isinstance(groups, list):
        raise ValueError("Missing impact requirements.")
    critical = verified = missing = 0
    for group in groups:
        if (
            not isinstance(group, dict)
            or type(group.get("critical")) is not bool
            or not isinstance(group.get("checks"), list)
            or not group["checks"]
            or any(
                not isinstance(c, dict) or c.get("status") not in ("verified", "unverified")
                for c in group["checks"]
            )
            or group.get("verified") is not all(c["status"] == "verified" for c in group["checks"])
        ):
            raise ValueError("Invalid requirement or inconsistent verification status.")
        missing += not group["verified"]
        if group["critical"]:
            critical += 1
            verified += group["verified"]
    scan = report.get("ci")
    findings = []
    if scan is not None:
        if (
            not isinstance(scan, dict)
            or scan.get("status") not in ("passed", "failed", "incomplete")
            or not isinstance(scan.get("findings"), list)
        ):
            raise ValueError("Invalid impact scan.")
        seen = set()
        for item in scan["findings"]:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not re.fullmatch("[a-f0-9]{16}", item["id"])
                or item["id"] in seen
                or item.get("severity") not in ("error", "warning", "info")
                or item.get("status") not in ("new", "existing", "current")
            ):
                raise ValueError("Invalid impact finding.")
            seen.add(item["id"])
            findings.append(
                dict(
                    id=item["id"],
                    severity=item["severity"],
                    status=item["status"],
                    outcome="unresolved",
                    resolved_by=None,
                )
            )
    return dict(
        critical=critical,
        critical_verified=verified,
        unverified_groups=missing,
        findings=findings,
        missing_scans=int(scan is None),
        incomplete_scans=int(bool(scan and scan["status"] == "incomplete")),
        failed_scans=int(bool(scan and scan["status"] == "failed")),
    )


def make_note(
    root: str,
    report: dict,
    jobs: dict | list | None,
    *,
    pr: int,
    review_minutes: int,
    investigation_minutes: int,
    incorrect_blocks: int,
    missed_critical: int,
    avoided_rerun: bool,
    draft: bool,
    diagnosed: tuple[int, ...],
) -> dict:
    selected = _selection(root, report)
    summary = _evidence(report)
    profile = sorted((j["name"], j["runner"]) for j in selected if not draft or j["draft"])
    if jobs is None and (diagnosed or "history" in report):
        raise ValueError("Supply the original --jobs export to score execution history.")
    history = (
        job_history(jobs, report["tip"], selected, draft=draft, diagnosed=diagnosed)
        if jobs is not None
        else {}
    )
    return dict(
        pr=pr,
        tip=report["tip"],
        base=report["base"],
        draft=draft,
        profile=_hash([draft, profile]) if selected else None,
        selected_jobs=len(profile) if selected else None,
        run_id=history.get("run_id"),
        prediction=history.get("prediction", "unknown"),
        review_minutes=review_minutes,
        investigation_minutes=investigation_minutes,
        incorrect_blocks=incorrect_blocks,
        missed_critical=missed_critical,
        avoided_reruns=int(avoided_rerun),
        **summary,
        **{k: history.get(k) for k in _JOB_COUNTS},
    )


@contextmanager
def _ledger(root: str):
    common = os.fsdecode(
        _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").rstrip(b"\n")
    )
    path = _cache_dir() / "trial.sqlite3"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600))
    with closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS notes (repo TEXT, pr INTEGER, tip TEXT, draft INTEGER, "
            "run INTEGER, data TEXT, PRIMARY KEY(repo,pr,tip,draft), UNIQUE(repo,run))"
        )
        db.execute("BEGIN IMMEDIATE")
        yield db, _hash(common)


def record(root: str, note: dict) -> None:
    with _ledger(root) as (db, repo):
        try:
            db.execute(
                "INSERT INTO notes VALUES (?, ?, ?, ?, ?, ?)",
                (repo, note["pr"], note["tip"], note["draft"], note["run_id"], json.dumps(note)),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError(
                "This PR revision and stage or workflow run is already recorded."
            ) from exc


def label(root: str, pr: int, finding: str, outcome: str, resolved_by: str | None) -> None:
    if outcome == "confirmed-correction" and not resolved_by:
        raise ValueError("A confirmed correction needs a resolution commit via --resolved-by.")
    if resolved_by:
        _git(root, "cat-file", "-e", _revision(resolved_by) + "^{commit}")
    with _ledger(root) as (db, repo):
        matches = 0
        for identity, raw in db.execute(
            "SELECT rowid,data FROM notes WHERE repo=? AND pr=?", (repo, pr)
        ).fetchall():
            note = json.loads(raw)
            for row in note["findings"]:
                if row["id"] == finding:
                    if resolved_by == note["tip"]:
                        raise ValueError("Link a different commit that resolved this finding.")
                    row.update(outcome=outcome, resolved_by=resolved_by)
                    db.execute(
                        "UPDATE notes SET data=? WHERE rowid=?", (json.dumps(note), identity)
                    )
                    matches += 1
        if not matches:
            raise ValueError("Unknown finding for this PR.")


def _sum(rows: list[dict]) -> dict:
    totals = {key: sum(row[key] or 0 for row in rows) for key in _TOTALS}
    counts = Counter(_PREDICTIONS[r["prediction"]] for r in rows)
    outcomes = {(r["pr"], f["id"]): f["outcome"] for r in rows for f in r["findings"]}
    counts.update(OUTCOMES[o] for o in outcomes.values())
    totals.update({k: counts[k] for k in (*_PREDICTIONS.values(), *OUTCOMES.values())})
    totals["observed_runs"] = sum(row["run_id"] is not None for row in rows)
    known = totals["predictions_matched"] + totals["prediction_mismatches"]
    totals["prediction_accuracy_pct"] = (
        round(100 * totals["predictions_matched"] / known, 2) if known else None
    )
    sensitive = [r for r in rows if r["critical"] or r["missed_critical"]]
    proven = sum(
        r["critical"] == r["critical_verified"] and not r["missed_critical"] for r in sensitive
    )
    totals["critical_changes"] = len(sensitive)
    totals["critical_changes_verified"] = proven
    totals["critical_coverage_pct"] = round(100 * proven / len(sensitive), 2) if sensitive else None
    return totals


def report(root: str) -> dict:
    """Compare like job selections, keeping multiple observations of a PR in one batch."""
    with _ledger(root) as (db, repo):
        rows = [
            json.loads(raw)
            for (raw,) in db.execute("SELECT data FROM notes WHERE repo=? ORDER BY rowid", (repo,))
        ]
    prs = list(dict.fromkeys(row["pr"] for row in rows))
    first = [r for r in rows if r["pr"] in prs[:5]]
    second = [r for r in rows if r["pr"] in prs[5:10]]
    comparison = "collecting"
    if len(prs) >= 10:
        matched = Counter(r["profile"] for r in first) == Counter(r["profile"] for r in second)
        complete = all(r["prediction"] == "matched" for r in first + second)
        comparison = "comparable" if matched and complete else "keep-observing"
    return dict(
        prs=len(prs),
        comparison=comparison,
        totals=_sum(rows),
        baseline=_sum(first),
        followup=_sum(second),
        records=rows,
    )


def render(score: dict) -> str:
    t = score["totals"]

    def percent(key):
        return f"{t[key]:g}%" if t[key] is not None else "unknown"

    lines = [
        f"Private trial · {score['prs']} PRs · {score['comparison']}",
        f"Critical change coverage · {percent('critical_coverage_pct')} · prediction accuracy on comparable runs · {percent('prediction_accuracy_pct')}",
        f"Critical requirements · {t['critical_verified']}/{t['critical']} verified · {t['missed_critical']} missed scenarios",
        f"Predictions · {t['predictions_matched']} matched · {t['prediction_mismatches']} mismatches · {t['predictions_incomplete']} incomplete · {t['predictions_unknown']} unknown",
        f"Checks · {t['missing_scans']} missing scans · {t['incomplete_scans']} incomplete · {t['failed_scans']} failed",
        f"Findings · {t['confirmed_corrections']} confirmed corrections · {t['useful_reviews']} useful reviews · {t['noise']} noise · {t['unresolved']} unresolved",
        f"Interruptions · {t['incorrect_blocks']} mistaken blocks · {t['investigation_minutes']} min investigated",
        f"CI · {t['observed_runs']} observed runs · {t['first_failures']} first failures · {t['retries']} retries · {t['undiagnosed_retries']} after undiagnosed timeouts · {t['avoided_reruns']} avoided reruns",
    ]
    for key, title in (("baseline", "First five"), ("followup", "Next five")):
        batch = score[key]
        runner = (
            f"{batch['runner_total']:g}s observed runner time"
            if batch["observed_runs"]
            else "runner time unknown"
        )
        lines.append(f"{title} · {batch['review_minutes']} min review · {runner}")
    if score["comparison"] != "comparable":
        lines.append("Keep observing until two complete batches have matching job selections.")
    if t["critical_verified"] != t["critical"] or t["missed_critical"] or t["incorrect_blocks"]:
        lines.append(
            "Review outstanding critical evidence or mistaken blocks before expanding enforcement."
        )
    for row in score["records"]:
        lines.append(
            f"  PR #{row['pr']} · {row['tip'][:10]} · {row['prediction']} · {row['unverified_groups']} outstanding requirements"
        )
        for item in row["findings"]:
            resolution = f" · {item['resolved_by'][:10]}" if item["resolved_by"] else ""
            lines.append(f"    {item['id']} · {item['outcome']}{resolution}")
    return "\n".join(lines)
