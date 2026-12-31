"""Summarize observations separately from human-confirmed intervention outcomes."""

from __future__ import annotations

import json
import re
import time
from collections import Counter
from uuid import uuid4

from agentlint.adapters.normalize import outcome
from agentlint.models import HookEvent, Severity
from agentlint.review_store import update
from agentlint.session import workspace_dir
from agentlint.session_scope import MAX_PATHS, Scope, digest, file_stamp, target

OUTCOMES = ("unreviewed", "prevented", "applied", "false-positive", "useful")
_MAX_EVENTS = 500
_SECURITY = {"no-secrets", "file-scope", "approval-self-grant"}


def _file_updates(data, root, context, checks, rules, actor, call, blocked):
    """Match a clean, stateless recheck to the actual bytes of a completed edit."""
    pending = data.setdefault("pending", {})
    writes = data.setdefault("writes", {})
    reviewable = {r.id for r in rules if getattr(r, "compare_snapshots", False)}
    watch = {}
    completed = context.event == HookEvent.POST_TOOL_USE and outcome(
        failed_event=False, tool_response=context.tool_response
    ) in {"completed", "passed"}
    for checked, ran, fired in checks:
        path = target(root, checked)
        if path is None:
            continue
        key = digest(str(path))
        preview = digest(checked.file_content) if isinstance(checked.file_content, str) else None
        tracking = digest(call + key) if call else None
        prior = pending.pop(tracking, None) if tracking else None
        clean = (ran - fired) & reviewable
        if completed:
            stamp = file_stamp(path)
            if not stamp or (
                stamp == "missing" and checked.tool_input.get("patch_action") != "delete"
            ):
                continue
            if key in writes or len(writes) < MAX_PATHS:
                writes[key] = stamp
                data.setdefault("write_actors", {})[key] = actor
            else:
                data["paths_truncated"] = True
            if preview and prior and prior["preview"] == preview:
                clean.update(set(prior["clean"]) - fired)
            if preview and clean:
                for entry in data.get("events", {}).values():
                    if entry["actor"] != actor:
                        continue
                    unresolved = entry.get("watch", {})
                    for rule in clean:
                        if key in unresolved.get(rule, []):
                            unresolved[rule].remove(key)
                            if not unresolved[rule]:
                                entry.setdefault("rechecked", []).append(rule)
                                del unresolved[rule]
        elif (
            context.event == HookEvent.PRE_TOOL_USE
            and not blocked
            and preview
            and tracking
            and clean
        ):
            pending[tracking] = {"preview": preview, "clean": sorted(clean)}
            if len(pending) > 128:
                pending.pop(next(iter(pending)))
        if preview:
            for rule in fired & reviewable:
                watch.setdefault(rule, []).append(key)
    return watch


def record(
    context, result, rules, checks, *, started, decision_id, call_id, test_run, prepared=None
):
    """Hook observations are advisory. No commands, paths, messages or output are retained."""
    root = workspace_dir(context.project_dir, context.working_directory)
    if test_run and test_run[0]:
        root = test_run[0]
    before = context.event in {
        HookEvent.SESSION_START,
        HookEvent.USER_PROMPT_SUBMIT,
        HookEvent.PRE_TOOL_USE,
    }
    actor = digest(str(context.agent_id or ""))
    call = digest(actor + str(call_id)) if call_id else None
    blocked = result.is_blocking and context.event == HookEvent.PRE_TOOL_USE
    pending = context.event == HookEvent.POST_TOOL_USE and outcome(
        failed_event=False, tool_response=context.tool_response
    ) in {"running", "awaiting_approval"}
    with update(root, before=before, prepared=prepared) as data:
        data["adapter"] = context.agent_platform
        if call and not pending:
            seen = data.setdefault("seen", {})
            decision = [(v.rule_id, v.severity.value) for v in result.violations]
            event = digest(
                json.dumps(
                    [call, context.event.value, context.tool_input, decision], sort_keys=True
                )
            )
            if event in seen:
                return seen[event]
            seen[event] = decision_id
            if len(seen) > 512:
                seen.pop(next(iter(seen)))
        watch = (
            _file_updates(data, root, context, checks, rules, actor, call, blocked)
            if checks and not pending
            else {}
        )
        if test_run and not pending:
            _, assessment = test_run
            counts = data.setdefault("tests", {})
            counts[assessment.result] = counts.get(assessment.result, 0) + 1
            if assessment.reason:
                reasons = data.setdefault("test_reasons", {})
                reasons[assessment.reason] = reasons.get(assessment.reason, 0) + 1
            if assessment.summary_only:
                data["summaries"] = data.get("summaries", 0) + 1
        elapsed = (time.perf_counter() - started) * 1000
        data["hooks"] = data.get("hooks", 0) + 1
        data["hook_ms"] = data.get("hook_ms", 0) + elapsed
        if not result.violations:
            return
        events = data.setdefault("events", {})
        security = _SECURITY | {r.id for r in rules if r.pack == "security"}
        ids = {v.rule_id for v in result.violations}
        severity = next(s for s in Severity if any(v.severity == s for v in result.violations))
        entry = {
            "rules": sorted(
                name if re.fullmatch(r"[\w.-]{1,96}", name) else "custom" for name in ids
            ),
            "severity": severity.value,
            "actor": actor,
            "blocked": blocked,
            "security": bool(security & ids),
            "outcome": "unreviewed",
            "seconds": None,
            "watch": {k: v for k, v in watch.items() if k in ids},
        }
        events[decision_id or uuid4().hex[:12]] = entry
        data["intervention_ms"] = data.get("intervention_ms", 0) + elapsed
        data["blocks"] = data.get("blocks", 0) + int(blocked)
        data["security"] = data.get("security", 0) + int(entry["security"])
        if len(events) > _MAX_EVENTS:
            events.pop(next(iter(events)))
            data["omitted"] = data.get("omitted", 0) + 1


def summarize(scope: Scope, data: dict) -> dict:
    events = [
        {"id": key, **{k: v for k, v in entry.items() if k not in {"watch", "actor"}}}
        for key, entry in data.get("events", {}).items()
    ]
    labels = Counter(e["outcome"] for e in events)
    seconds = [e["seconds"] for e in events if e["seconds"] is not None]
    measured = data.get("intervention_ms", 0)
    return dict(
        adapter=data.get("adapter"),
        files={**scope.counts(), "writes_truncated": data.get("paths_truncated", False)},
        tests={
            key: data.get("tests", {}).get(key, 0)
            for key in ("passed", "failed", "skipped", "unknown")
        },
        test_reasons=data.get("test_reasons", {}),
        summary_only=data.get("summaries", 0),
        hooks=data.get("hooks", 0),
        hook_ms=round(data.get("hook_ms", 0), 2),
        interventions=len(events) + data.get("omitted", 0),
        omitted=data.get("omitted", 0),
        blocked=data.get("blocks", 0),
        security_flags=data.get("security", 0),
        outcomes={key: labels[key] for key in OUTCOMES},
        no_longer_reported=sum(bool(e.get("rechecked")) for e in events),
        intervention_hook_ms=round(measured, 2),
        reported_seconds=sum(seconds) if seconds else None,
        estimated_seconds=round(measured / 1000 + sum(seconds), 3),
        events=events,
    )


def attribution(
    root: str,
    session: str,
    paths: list[str],
    *,
    platform: str | None = None,
    agent: str | None = None,
    aligned: bool = True,
    committed: bool = False,
) -> dict:
    """Describe observed completions for these paths, never infer authorship or proof."""
    from pathlib import Path

    from agentlint.review_store import read

    review = read(root, session_id=session, platform=platform)
    groups = {
        name: []
        for name in ("observed", "other_agent", "unknown_agent", "preexisting", "unattributed")
    }
    summary = dict(status="unavailable", paths=groups, agent_selected=bool(agent))
    if not review:
        groups["unattributed"] = paths
        return summary

    scope, data = review
    selected = digest(agent) if agent else None
    unknown = digest("")
    actors = data.get("write_actors", {})
    for name in paths:
        absolute = Path(root, name)
        key = digest(str(absolute))
        if not aligned:
            label = "unattributed"
        elif committed:
            # A clean commit drops the file from Git status. Never attribute a
            # historical absence using a matching "missing" sentinel alone.
            stamp = scope.writes.get(key)
            label = (
                "session"
                if stamp and stamp != "missing" and stamp == file_stamp(absolute)
                else "unattributed"
            )
        else:
            label = scope.label(name)
        if label == "session":
            actor = actors.get(key)
            if selected and actor in (None, unknown):
                label = "unknown_agent"
            elif selected and actor != selected:
                label = "other_agent"
            else:
                label = "observed"
        groups[label].append(name)

    stats = summarize(scope, data)
    summary.update(
        status="available" if aligned else "snapshot_mismatch",
        baseline=scope.status,
        truncated=stats["files"]["writes_truncated"],
        interventions=stats["interventions"],
        outcomes=stats["outcomes"],
        no_longer_reported=stats["no_longer_reported"],
        tests=stats["tests"],
    )
    return summary
