"""Offline change impact. Inspect the requested Git inputs without executing repository code."""

from __future__ import annotations

import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path

from agentlint.ci_changes import _git, changes
from agentlint.config import AgentLintConfig
from agentlint.evidence import git_head
from agentlint.forecast import attach_forecast, describe_estimate
from agentlint.history import check_summary, job_history
from agentlint.project_tests import triggers
from agentlint.proof import Proof, describe_observation
from agentlint.receipt_stores import describe_sources, evidence_sources
from agentlint.review_origins import render_origins
from agentlint.review_scope import ReviewScope
from agentlint.session import drift_diagnostics
from agentlint.verification import ProjectChanges


def _requirements(
    rules: list[dict], paths: list[str], suites: list[dict], proof: Proof
) -> list[dict]:
    by_command = {s["command"]: s for s in suites}
    result = []
    for rule in rules:
        affected = [p for p in paths if triggers(rule, p)]
        if not affected:
            continue
        checks = [by_command[c] for c in rule.get("commands", [])]
        checks.extend(proof.review(name) for name in rule.get("reviews", []))
        result.append(
            dict(
                name=rule["name"],
                paths=affected,
                critical=rule.get("critical", False),
                verified=all(c["status"] == "verified" for c in checks),
                checks=checks,
            )
        )
    return result


def _stack(scope: dict, rules: list[dict]) -> None:
    stack = scope.get("stack")
    if not stack:
        return
    if stack["status"] != "complete":
        raise ValueError("Could not read every stack comparison.")
    last = {}
    for index, row in enumerate(stack["ranges"], 1):
        names = set(row["files"]) | set(row["renames"].values())
        row["depends_on"] = sorted({last[p] for p in names if p in last})
        row["requirements"] = [r["name"] for r in rules if any(triggers(r, p) for p in names)]
        last.update(dict.fromkeys(names, index))
    scope["recommendation"] = (
        "Review each range against its immediate parent. Keep tests, clients and design with the behavior they verify."
    )


def _dirty(tree: Path) -> set[str]:
    root = str(tree)
    rows = _git(
        root,
        "-c",
        "core.fsmonitor=false",
        "diff",
        "--name-only",
        "-z",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "HEAD",
        "--",
    )
    rows += _git(
        root, "-c", "core.fsmonitor=false", "ls-files", "--others", "--exclude-standard", "-z", "--"
    )
    return {os.fsdecode(p) for p in rows.split(b"\0") if p}


def _overlaps(proof: Proof, paths: list[str]) -> tuple[list[dict], list[str]]:
    """Observe current linked edits. Only an explicit session can supply agent names."""
    result = []
    unavailable = []
    for tree in proof.linked:
        here = str(tree) == proof.root
        if here and not proof.session:
            continue
        try:
            local = _dirty(tree).intersection(paths)
        except (OSError, subprocess.SubprocessError):
            unavailable.append(str(tree))
            continue
        owners = defaultdict(set)
        if proof.session and local:
            for group in drift_diagnostics(
                str(tree), proof.session, proof.platform, allowed=proof.keys
            ):
                for path in group["edited_files"]:
                    name = os.path.relpath(path, tree)
                    if name in local:
                        owners[group["agent_id"]].add(name)
        if here:
            # Attribute same-worktree overlap only when two known agents edited the same file.
            for actor, names in owners.items():
                shared = sorted(
                    p
                    for p in names
                    if actor and any(p in v for k, v in owners.items() if k and k != actor)
                )
                if shared:
                    result.append(dict(worktree=str(tree), agent_id=actor, paths=shared))
        else:
            for names in owners.values():
                local -= names
            if local:
                owners[None].update(local)
            result.extend(
                dict(worktree=str(tree), agent_id=a, paths=sorted(p)) for a, p in owners.items()
            )
    return result, unavailable


def impact(
    root: str,
    config: AgentLintConfig,
    *,
    diff: str | None = None,
    staged: bool = False,
    parents: tuple[str, ...] = (),
    session: str | None = None,
    adapter: str | None = None,
    agent: str | None = None,
    worktrees: bool = False,
    forecast: dict | list | None = None,
) -> dict:
    """Use the same comparisons and per-project input fingerprints as CI and the hooks."""
    if (agent is not None or adapter) and not session:
        raise ValueError("Choose --session-id when selecting an agent or adapter.")
    if session is not None and not session.strip() or agent is not None and not agent.strip():
        raise ValueError("Expected a nonempty session or agent identifier.")
    if staged and diff:
        raise ValueError("Choose either --staged or --diff.")
    head = git_head(root)
    if not head:
        raise ValueError("Run impact from a Git worktree with a commit.")
    if not diff and not staged and isinstance(forecast, dict):
        base = forecast.get("base")
        if not isinstance(base, str) or not re.fullmatch("[0-9a-f]{40}", base):
            raise ValueError(
                "The forecast has no usable base. Fetch the target and forecast again."
            )
        diff = f"{base}...HEAD"
    if not diff and (parents or forecast is not None):
        raise ValueError("Stack and forecast reports require --diff BASE...TIP.")
    settings = config.hook_rules.get("_evidence", {})
    rules = settings.get("requirements", [])
    review = None
    base = tip = head
    if diff:
        if not re.fullmatch(r"[^-\s]\S*?\.\.\.[^-\s]\S*", diff):
            raise ValueError("Use --diff BASE...TIP.")
        target, ref = diff.split("...", 1)
        review = ReviewScope(root, target, ref, config.projects, parents)
        tip = review.tip_sha
        base = _git(root, "merge-base", review.base_sha, tip).decode().strip()
        diff = f"{base}..{tip}"
    selected = ProjectChanges(root, settings)
    for change in changes(root, diff, staged):
        selected.add(change)
        if review:
            review.add(change)
    tested = selected
    if review:
        tested = ProjectChanges(root, settings)
        tested.checkout()
    proof = Proof(tested, tip, session, committed=bool(review), platform=adapter)
    if head != proof.head:
        raise ValueError("HEAD changed during impact analysis. Retry on a stable checkout.")
    paths = sorted({p for entries in selected.files.values() for p in entries})
    aligned = head == tip and (not review or not tested.files)
    if staged:
        working = ProjectChanges(root, settings)
        working.checkout()
        aligned = selected.files == working.files and all(
            None not in values.values() for values in working.files.values()
        )
    scope = review.report(None) if review else {}
    _stack(scope, rules)
    suites = proof.suites()
    requirements = _requirements(rules, paths, suites, proof)
    missing = [row["name"] for row in requirements if not row["verified"]]
    components = sorted(selected.files)
    projects = []
    unmapped = []
    needed = {
        c["command"]
        for row in requirements
        for c in row["checks"]
        if "command" in c and c["status"] != "verified"
    }
    required = needed.copy()
    for project in components:
        options = [s for s in suites if project in s["projects"]]
        status = "unmapped" if not options else "unverified"
        if any(s["status"] == "verified" for s in options):
            status = "verified"
        elif options:
            if not any(option["command"] in needed for option in options):
                needed.add(options[0]["command"])
        else:
            unmapped.extend(selected.files[project])
        projects.append(dict(project=project, status=status, options=options))
    summary = dict(
        base=base,
        tip=tip,
        checkout_matches=aligned,
        snapshot="commit" if diff else "staged" if staged else "checkout",
        components=components,
        evidence_sources=evidence_sources(settings.get("receipts_dirs")),
        unmapped_paths=sorted(set(unmapped)),
        paths=paths,
        projects=projects,
        requirements=requirements,
        missing=missing,
        next_command=next(
            (s["command"] for s in suites if s["command"] in (required or needed)), None
        )
        if aligned
        else None,
        review_scope=scope,
        unverified_projects=[p["project"] for p in projects if p["status"] != "verified"],
    )
    if session:
        from agentlint.session_review import attribution

        summary["session"] = attribution(
            root,
            session,
            paths,
            platform=adapter,
            agent=agent,
            aligned=aligned,
            committed=bool(review),
        )
    if forecast is not None:
        attach_forecast(summary, forecast)
    if worktrees:
        summary["overlaps"], summary["unavailable_worktrees"] = _overlaps(proof, paths)
        summary["worktrees_available"] = proof.worktrees_available
    if head != git_head(root):
        raise ValueError("HEAD changed during impact analysis. Retry on a stable checkout.")
    summary["readiness"] = _assessment(summary)
    return summary


def attach_reports(
    report: dict,
    ci: dict | None,
    history: dict | list | None,
    *,
    draft: bool = False,
    diagnosed: tuple[int, ...] = (),
) -> None:
    """Add local reports only when the reviewed Git comparison is unambiguous."""
    if (draft or diagnosed) and history is None:
        raise ValueError("Use --jobs to interpret draft or diagnosed job results.")
    if (ci is not None or history is not None) and not report["review_scope"]:
        raise ValueError("Local reports require a committed --diff BASE...TIP.")
    if ci is not None:
        report["ci"] = check_summary(ci, report["review_scope"])
    if history is not None:
        forecast = report.get("forecast", {})
        if "ranges" in forecast:
            raise ValueError("Reconcile jobs for one PR at a time.")
        report["history"] = job_history(
            history, report["tip"], forecast.get("jobs"), draft=draft, diagnosed=diagnosed
        )
    if ci is not None or history is not None:
        report["readiness"] = _assessment(report)


def _assessment(report: dict) -> dict:
    """Count relevant suites once. A local match cannot decide whether to merge."""
    required = {
        c["command"]: c for r in report["requirements"] for c in r["checks"] if "command" in c
    }
    options = {s["command"]: s for p in report["projects"] for s in p["options"]}
    options.update(required)
    risks = []
    if not report["checkout_matches"]:
        risks.append("checkout_differs")
    if report["unmapped_paths"]:
        risks.append("unmapped_paths")
    if report["missing"]:
        risks.append("missing_requirements")
    if report["unverified_projects"]:
        risks.append("unverified_projects")
    if report.get("session", {}).get("status") == "unavailable":
        risks.append("session_unavailable")
    if report.get("overlaps"):
        risks.append("overlapping_edits")
    if report.get("unavailable_worktrees") or not report.get("worktrees_available", True):
        risks.append("worktrees_unavailable")
    ci = report.get("ci", {})
    if ci.get("status") != "passed":
        risks.append("scan_" + ci.get("status", "unavailable"))
    if ci.get("warnings"):
        risks.append("review_warnings")
    if ci.get("external_input_issues"):
        risks.append("unverified_external_inputs")
    if ci.get("external_checks", {}).get("failed"):
        risks.append("failed_external_checks")
    history = report.get("history")
    if not history:
        risks.append("job_history_unavailable")
    else:
        if history["outstanding"]:
            risks.append("unsuccessful_jobs")
        if history["missing"] or not history["executions"]:
            risks.append("missing_jobs")
        if history["undiagnosed_retries"]:
            risks.append("undiagnosed_retries")
    observations = [
        dict(
            command=s["command"],
            required=s["command"] in required,
            status=s["status"],
            reason=s["reason"],
            proof=s["proof"],
            **s["observation"],
        )
        for s in options.values()
        if s["observation"]
    ]
    matched = (
        report["checkout_matches"] and not report["missing"] and not report["unverified_projects"]
    )
    return dict(
        local_evidence=(
            "no_changes" if not report["paths"] else "matched" if matched else "incomplete"
        ),
        risks=risks,
        required_suites=len(required),
        verified_suites=sum(s["status"] == "verified" for s in options.values()),
        observed_suites=len(observations),
        relevant_suites=len(options),
        missing_critical=[
            r["name"] for r in report["requirements"] if r["critical"] and not r["verified"]
        ],
        observations=observations,
    )


def _count(n: int, noun: str, plural: str | None = None) -> str:
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def _verification_lines(report: dict) -> list[str]:
    summary = report["readiness"]
    lines = [
        f"Local evidence · {summary['local_evidence']} · {summary['verified_suites']}/{summary['relevant_suites']} relevant suites verified · {summary['required_suites']} explicitly required",
    ]
    if summary["missing_critical"]:
        lines.append("  Critical evidence outstanding · " + ", ".join(summary["missing_critical"]))
    if session := report.get("session"):
        paths = session["paths"]
        target = "selected agent" if session["agent_selected"] else "session"
        lines.append(f"  Observed writes · {target} · {session['status']} · session-wide proof")
        for kind, names in paths.items():
            if names:
                lines.append(f"    {kind} · {_count(len(names), 'path')} · {names[:3]!r}")
        if session.get("truncated"):
            lines.append("    Write history truncated. Some paths cannot be attributed.")
    for row in summary["observations"]:
        note = f" · {row['reason']}" if row["reason"] else ""
        lines.append(f"  {row['command']} · {row['status']}{note}")
        lines.append("    " + describe_observation(row, row["proof"]))
    return lines


def _readiness(report: dict) -> list[str]:
    lines = []
    if ci := report.get("ci"):
        lines.append(
            f"Scan · {ci['status']} · {_count(ci['errors'], 'error')} · {_count(ci['warnings'], 'warning')} · {ci['new']} new, {ci['existing']} existing, {_count(ci['current'], 'unclassified finding')}"
        )
        sizes = set(ci["size_findings"])
        if sizes:
            lines.append(f"  {_count(len(sizes), 'size finding')} across the full comparison")
        lines.extend(render_origins(ci["finding_origins"]))
        for row in ci["findings"]:
            if row["severity"] == "error" or row["number"] not in sizes:
                lines.append(f"  #{row['number']} · {row['severity']} · {row['id']}")
        if checks := ci["external_checks"]:
            lines.append("  External checks · " + ", ".join(f"{n} {k}" for k, n in checks.items()))
        if issues := ci.get("external_input_issues"):
            detail = ", ".join(f"{n} {k}" for k, n in issues.items())
            lines.append(
                f"  Unverified external inputs · {detail} · rerun on the selected snapshot"
            )
    else:
        lines.append(
            "Scan unavailable. Attach an AgentLint --review-scope report with --ci-report."
        )
    if history := report.get("history"):
        lines.append(
            f"CI history · {history['prediction']} preview · {_count(history['executions'], 'job')} · {_count(history['retries'], 'retry', 'retries')} · {history['runner_total']:g}s runner time including {history['cancelled_seconds']:g}s canceled"
        )
        span = history["elapsed_span_seconds"]
        if span is not None:
            lines.append(f"  {span:g}s first start to last finish including gaps · billing unknown")
        for item in history["attempts"]:
            source = item["carried_from"]
            work = (
                f"carried from job {source} · 0s additional"
                if source
                else f"{item['runner_seconds']:g}s"
            )
            lines.append(
                f"  Attempt {item['attempt']} · job {item['id']} · {item['job'] or 'unknown'} · {item['result']} · {work}"
            )
        if history["missing"] or history["unexpected"]:
            lines.append(
                f"  Missing jobs {history['missing']!r} · unexpected job IDs {history['unexpected']!r}"
            )
        if failure := history["last_failure"]:
            lines.append(
                f"  Last failure · {failure['job'] or failure['id']} · step {failure['step'] or 'unknown'} · {failure['result']}"
            )
        if history["outstanding"]:
            lines.append(
                f"  Review {_count(len(history['outstanding']), 'unsuccessful job')} before retrying."
            )
        if history["undiagnosed_retries"]:
            lines.append(
                f"  {_count(history['undiagnosed_retries'], 'retry', 'retries')} after an undiagnosed timeout on this revision. Diagnose before rerunning."
            )
        if any(row["result"] == "timed_out" for row in history["outstanding"]):
            lines.append("  Check the timeout on this revision before another run.")
    return lines


def render(report: dict) -> str:
    """Render an advisory review note. Never infer readiness from missing checks."""
    lines = [
        f"Impact · {report['snapshot']} · {report['base'][:9]}...{report['tip'][:9]} · {_count(len(report['paths']), 'path')}",
        describe_sources(report["evidence_sources"]),
    ]
    lines.extend(_verification_lines(report))
    if not report["paths"]:
        lines.append("No changes in this snapshot. For a committed PR use --diff BASE...TIP.")
    for row in report["projects"]:
        lines.append(f"  {row['project']!r} · {row['status']}")
        if row["status"] == "unverified":
            lines.append("    " + row["options"][0]["explanation"])
    if paths := report["unmapped_paths"]:
        lines.append(
            f"No configured suite for {_count(len(paths), 'changed path')} · {', '.join(map(repr, paths[:3]))}"
        )
        lines.append(
            "  Map the directories in projects and declare exact commands in evidence.suites."
        )
    if report["requirements"]:
        lines.append("Required evidence")
        for row in report["requirements"]:
            lines.append(
                f"  {row['name']} · {'verified' if row['verified'] else 'outstanding'} · {row['paths'][0]!r}"
            )
            for check in row["checks"]:
                if check["status"] != "verified":
                    lines.append(
                        f"    {check.get('command') or check['review']} · {check['explanation']}"
                    )
    if plan := report.get("forecast"):
        lines.append("Expected CI")
        for stage in ("draft", "ready"):
            counts = ", ".join(f"{name} {count}" for name, count in plan[stage].items())
            estimate = describe_estimate(plan.get("estimates", {}).get(stage, {}))
            lines.append(
                f"  {stage} · {counts or 'no jobs'}" + (f" · {estimate}" if counts else "")
            )
        for job in plan.get("jobs", []):
            example = f" · {job['paths'][0]!r}" if job["paths"] else ""
            lines.append(f"    {job['name']} ({job['runner']}) · {job['reason']}{example}")
            if job.get("estimate"):
                lines.append("      " + describe_estimate(job["estimate"]))
        if plan.get("fallback"):
            lines.append(f"  Full suite fallback · {plan['fallback'][0]!r}")
    else:
        lines.append("Expected CI unknown. Supply --forecast with selector JSON.")
    scope = report["review_scope"]
    if rows := scope.get("component_reviews"):
        lines.append("Component reviews · confirm build and deployment boundaries")
        for row in rows:
            note = " · includes source and tests" if row["includes_source_and_tests"] else ""
            lines.append(f"  {row['component']!r} · {_count(row['file_count'], 'path')}{note}")
    if (parent := scope.get("immediate_parent")) and parent["status"] == "complete":
        lines.append(
            f"Tip vs first parent · {_count(parent['file_count'], 'path')} (+{parent['added']} -{parent['removed']})"
        )
    if stack := scope.get("stack"):
        lines.append(
            f"{_count(len(stack['ranges']), 'review')} · {_count(len(stack['shared_files']), 'shared path')}"
        )
        lines.append(scope["recommendation"])
        for i, row in enumerate(stack["ranges"], 1):
            lines.append(
                f"  {i}. {row['base_sha'][:8]}...{row['tip_sha'][:8]} · {_count(row['file_count'], 'path')} · prior touches {row['depends_on']}"
            )
    elif scope.get("advisory"):
        lines.append(scope["advisory"]["message"])
    lines.extend(_readiness(report))
    for item in report.get("overlaps", []):
        lines.append(
            f"Overlap · agent {item['agent_id'] or 'unknown'!r} · {item['worktree']!r} · {_count(len(item['paths']), 'path')} · {item['paths'][:3]!r}"
        )
    if report.get("unavailable_worktrees") or not report.get("worktrees_available", True):
        lines.append("Some worktrees were unavailable. See --json.")
    if not report["checkout_matches"]:
        lines.append("Checkout differs. Match the reviewed snapshot before running local checks.")
    elif command := report.get("next_command"):
        lines.append(f"Next local check · agentlint verify -- {command}")
    elif report["missing"] or report["unverified_projects"]:
        lines.append("Resolve missing reviews or unmapped projects before pushing.")
    return "\n".join(lines)
