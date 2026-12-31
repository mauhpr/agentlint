"""Tool expansion, snapshot pairing and diagnostics shared by hooks and embedded clients."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from dataclasses import replace
from pathlib import Path
from platform import python_version

from agentlint.core.analysis import AnalysisDiagnostic, Certainty, PatchAnalysis
from agentlint.engine import Engine, EvaluationResult
from agentlint.models import HookEvent, Severity, Violation
from agentlint.packs.file_patterns import JS_TS_EXTENSIONS, NATIVE_HANDLERS
from agentlint.template import is_path_within_project
from agentlint.utils.paths import MAX_FILE_BYTES, read_snapshot

logger = logging.getLogger("agentlint")
_INVALIDATE = object()  # None represents the original state of a new file.


def analysis_gap(message: str, path: str | None = None) -> Violation:
    """Represent an incomplete tool evaluation without inventing a policy outcome."""
    return Violation(
        "analysis-incomplete", message, Severity.INFO, file_path=path, certainty=Certainty.UNKNOWN
    )


def _edit_preview(tool_input: dict, before: str | None) -> str | None:
    """Return the exact result only for a uniquely determined native replacement."""
    old, new = tool_input.get("old_string"), tool_input.get("new_string")
    if before is None or not isinstance(old, str) or not old or not isinstance(new, str):
        return None
    pos = before.find(old)
    if pos < 0:
        return None
    if tool_input.get("replace_all") is not True:
        return before.replace(old, new, 1) if before.find(old, pos + 1) < 0 else None

    # Count exactly the non-overlapping replacements str.replace would make.
    # A short proposal can otherwise expand into gigabytes before any rule runs.
    if len(new) > MAX_FILE_BYTES:
        return None
    delta = len(new.encode("utf-8", "surrogatepass")) - len(old.encode("utf-8", "surrogatepass"))
    if delta > 0 and (
        len(before) > MAX_FILE_BYTES
        or len(before.encode("utf-8")) + before.count(old) * delta > MAX_FILE_BYTES
    ):
        return None
    return before.replace(old, new)


def _pair_size_advice(context, result, required):
    """Collapse only identical advice for an explicitly paired call and snapshot."""
    if not context.tool_use_id or not context.file_path or context.file_content is None:
        return
    from agentlint.session import edit_key, remember_edit

    advice = [
        v
        for v in result.violations
        if v.rule_id in {"max-file-size", "no-large-diff"}
        and v.severity == Severity.WARNING
        and v.rule_id not in required
    ]
    cache = context.session_state.setdefault("_size_advice", {})
    key = edit_key(context, context.file_path)
    previous = cache.pop(key, None)
    if not advice:
        return
    digest = hashlib.sha256(context.file_content.encode()).hexdigest()
    messages = [hashlib.sha256(f"{v.rule_id}\0{v.message}".encode()).hexdigest() for v in advice]
    if context.event == HookEvent.POST_TOOL_USE and previous and previous["digest"] == digest:
        for finding, fingerprint in zip(advice, messages, strict=True):
            if fingerprint in previous["messages"]:
                result.violations.remove(finding)
    remember_edit(cache, key, {"digest": digest, "messages": messages})


def _evaluate_tool_context(
    context,
    config,
    rules,
    *,
    pending_edits,
    file_checks=None,
    expanded_patch=False,
    guard_index=None,
):
    """Evaluate one translated tool context, retaining file evidence and exceptions."""
    session_state = context.session_state
    project_dir = context.project_dir
    hook_event = context.event
    tool_input = context.tool_input
    native_edit = (
        context.tool_name == "Edit"
        and "old_string" in tool_input
        and "new_string" in tool_input
        and tool_input.get("content") is None
    )
    preview_pending = False
    snapshot_unavailable = False
    # Track files touched during the session for the Stop report
    if context.file_path:
        touched = session_state.setdefault("files_touched", [])
        if context.file_path not in touched:
            touched.append(context.file_path)

    # Codex expansion already read and paired its snapshots. Reopening the path
    # here could overwrite that evidence with content from a concurrent edit.
    if (
        not expanded_patch
        and hook_event == HookEvent.PRE_TOOL_USE
        and context.tool_name in ("Write", "Edit")
    ):
        file_path = context.file_path
        file_content_before = None
        original = os.path.realpath(file_path) if file_path else None
        if original and is_path_within_project(original, project_dir):
            from agentlint.session import edit_key

            key = edit_key(context, file_path)
            pending_edits[key] = _INVALIDATE
            try:
                file_content_before = read_snapshot(original)
            except FileNotFoundError:
                if context.tool_name == "Write":
                    pending_edits[key] = None
            except (OSError, UnicodeError):
                snapshot_unavailable = True
            else:
                pending_edits[key] = file_content_before

        # Preview only a deterministic native edit. Ambiguous edits retain the
        # post-tool check; the hook must not guess which occurrence will change.
        content = context.proposed_content
        if native_edit and context.file_content is None:
            content = _edit_preview(tool_input, file_content_before)
            preview_pending = content is None
        if isinstance(content, str):
            context = replace(
                context,
                file_content=content,
                file_content_before=file_content_before,
                session_state=session_state,
            )

    if not expanded_patch and hook_event == HookEvent.POST_TOOL_USE and context.file_path:
        file_path = context.file_path
        file_content = context.file_content
        if file_content is None:
            target = os.path.realpath(file_path)
            try:
                if not is_path_within_project(target, project_dir):
                    logger.warning("Path traversal blocked: %s", file_path)
                else:
                    file_content = read_snapshot(target, errors="replace")
            except OSError:
                file_content = None

        # Retrieve cached pre-edit content for diff-based rules
        from agentlint.session import edit_key

        file_cache = session_state.get("file_cache", {})
        key = edit_key(context, file_path)
        paired = key in file_cache
        file_content_before = file_cache.pop(key, context.file_content_before)

        if file_content is not None:
            context = replace(
                context,
                file_content=file_content,
                file_content_before=file_content_before,
                edit_counts=context.edit_counts
                if paired or file_content_before is not None or context.edit_counts is not None
                else "unknown",
                deferred_edit=native_edit
                and _edit_preview(tool_input, file_content_before) != file_content,
                session_state=session_state,
            )

    engine = Engine(config=config, rules=rules)
    start_time = time.time()
    result = engine.evaluate(context)
    elapsed_ms = (time.time() - start_time) * 1000
    if not isinstance(result, EvaluationResult):
        raise RuntimeError("Missing hook decision")
    # Collect related sites before formatting so a malformed helper remains visible.
    if guard_index is not None and "no-error-handling-removal" in result.rule_ids_evaluated:
        analysis = context.analysis
        prior = len(analysis.diagnostics)
        guard_index.add(
            context.file_path or "",
            analysis,
            context.file_content_before,
            context.file_content or "",
        )
        result.analysis_diagnostics.extend(analysis.diagnostics[prior:])
    if file_checks is not None and context.file_path and context.tool_name in {"Write", "Edit"}:
        # Capture before inline filtering. Ignored or incomplete analysis
        # cannot count as a clean recheck of a previous recommendation.
        completed = set(result.rule_ids_evaluated) - {
            d.rule_id for d in result.analysis_diagnostics
        }
        completed.difference_update(result.failed_rule_ids)
        if hook_event == HookEvent.POST_TOOL_USE and context.file_content is None:
            completed.clear()
        completed.difference_update(context.analysis.skipped_rules)
        completed.difference_update(session_state.get("suppressed_rules", []))
        file_checks.append((context, completed, {v.rule_id for v in result.violations}))

    # Apply inline ignore directives (# agentlint:ignore-file, etc.).
    # Pass file_path + session_state so reasons surface in the summary.
    from agentlint.filters import filter_inline_ignores

    protected = engine.protected_rule_ids
    result.violations = filter_inline_ignores(
        result.violations,
        context.file_content if context.tool_name in {"Write", "Edit"} else None,
        file_path=context.file_path,
        session_state=session_state,
        required_rules=list(protected),
    )
    if snapshot_unavailable:
        result.violations.append(
            Violation(
                rule_id="file-snapshot",
                severity=Severity.INFO,
                certainty=Certainty.UNKNOWN,
                file_path=context.file_path,
                message="Cannot read the original as a regular UTF-8 file. Comparison checks are incomplete.",
            )
        )
    elif preview_pending or (
        native_edit and hook_event == HookEvent.POST_TOOL_USE and context.file_content is None
    ):
        result.violations.append(
            Violation(
                rule_id="edit-preview",
                certainty=Certainty.UNKNOWN,
                severity=Severity.INFO,
                file_path=context.file_path,
                message=(
                    "Cannot preview the replacement. Check the match and split large edits "
                    f"to keep replace-all previews within {MAX_FILE_BYTES:,} UTF-8 bytes."
                    if preview_pending and tool_input.get("replace_all") is True
                    else "Cannot determine the exact edit. File checks are pending the completed tool result."
                    if preview_pending
                    else "Cannot read the completed edit. File checks are incomplete."
                ),
            )
        )

    elif (
        hook_event == HookEvent.POST_TOOL_USE
        and context.tool_name in ("Edit", "Write")
        and context.file_content is None
    ):
        result.violations.append(
            Violation(
                rule_id="file-snapshot",
                severity=Severity.INFO,
                certainty=Certainty.UNKNOWN,
                file_path=context.file_path,
                message="Cannot read the completed file. File checks are incomplete.",
            )
        )

    represented = {issue.rule_id for issue in result.analysis_diagnostics}
    represented.update(v.rule_id for v in result.violations)
    for failed in result.failed_rule_ids:
        if failed not in represented:
            result.violations.append(
                analysis_gap(f"[{failed}] Check failed. Verification is incomplete.")
            )

    _pair_size_advice(context, result, protected)
    if result.analysis_diagnostics:
        from agentlint.python_guidance import python_guidance

        result.analysis_diagnostics = python_guidance(result.analysis_diagnostics, project_dir)
    for issue in result.analysis_diagnostics:
        # Failures with a specific recovery message retain their structured diagnostic.
        if issue.rule_id in result.failed_rule_ids and any(
            v.rule_id == issue.rule_id and v.certainty == Certainty.UNKNOWN
            for v in result.violations
        ):
            continue
        if issue.rule_id == "no-large-diff":
            result.violations.append(
                Violation(
                    rule_id="analysis-incomplete",
                    severity=Severity.INFO,
                    certainty=issue.certainty,
                    message=f"[{issue.rule_id}] {issue.reason}",
                    file_path=issue.file_path,
                    suggestion="Review the full Git comparison with agentlint ci --diff HEAD.",
                )
            )
            continue
        module_language = NATIVE_HANDLERS.get(Path(issue.file_path).suffix)
        if issue.file_path.endswith(JS_TS_EXTENSIONS):
            module_language = "JavaScript/TypeScript"
        language = module_language or f"Python {python_version()}"
        result.violations.append(
            Violation(
                rule_id="analysis-incomplete",
                severity=Severity.INFO,
                certainty=issue.certainty,
                message=(
                    f"{language}  [{issue.rule_id}] "
                    f"{issue.status} ({issue.snapshot}, {issue.reason})"
                ),
                file_path=issue.file_path,
                line=issue.line,
                suggestion=(
                    issue.python_project.describe()
                    if issue.python_project
                    else "Check the module syntax and file suffix."
                    if module_language
                    else "Check the source syntax and run AgentLint with the project's Python version."
                ),
            )
        )

    return result, elapsed_ms


def _patch_violation(exc) -> Violation:
    """Turn a patch inspection failure into an actionable, located denial."""
    return Violation(
        rule_id="codex-patch-inspection",
        certainty=Certainty.UNKNOWN,
        message=f"{exc.describe()} (patch inspection error)",
        severity=Severity.ERROR,
        file_path=exc.path,
        line=exc.line,
        operation=f"apply_patch hunk {exc.hunk}" if exc.hunk else "apply_patch",
        policy_source="Codex patch inspection (built-in, always on)",
        suggestion=exc.correction() + " No files were changed by AgentLint.",
    )


def evaluate_tool_call(context, config, rules, *, patch: bool, file_checks=None):
    """Evaluate a tool call, expanding apply_patch into per-file contexts when enabled.

    Shared by the live hook (`check`) and the read-only preview (`check-patch`)
    so both apply the exact same patch validator and rules.
    """
    if context.rule_tool_name is not None:
        # Public adapters retain the host name. Clear the marker before
        # expansion so each prepared file runs through the rules exactly once.
        context = replace(
            context,
            tool_name=context.rule_tool_name,
            rule_tool_name=None,
            config={**config.hook_rules, **context.config},
        )
    contexts = [context]
    result = EvaluationResult()
    elapsed_ms = 0.0
    pending_edits = {}
    expanded_patch = patch and context.tool_name == "apply_patch"
    if expanded_patch:
        from agentlint.adapters.codex_patch import PatchError, patch_contexts

        try:
            contexts = patch_contexts(context, pending_edits=pending_edits)
        except PatchError as exc:
            contexts = []
            result.violations.append(_patch_violation(exc))
    shared = PatchAnalysis() if expanded_patch else None
    guard_index = None
    if expanded_patch and any((item.file_path or "").endswith(".py") for item in contexts):
        from agentlint.packs.quality.guard_sites import GuardIndex

        guard_index = GuardIndex()
    for file_context in contexts:
        if shared is not None:
            file_context.analysis.patch = shared
        evaluated, elapsed = _evaluate_tool_context(
            file_context,
            config,
            rules,
            pending_edits=pending_edits,
            file_checks=file_checks,
            expanded_patch=expanded_patch,
            guard_index=guard_index,
        )
        if expanded_patch:
            file_context.analysis.release_parses()
        if not evaluated.rules_evaluated and file_context.file_path:
            result.analysis_diagnostics.append(
                AnalysisDiagnostic(
                    "file-coverage",
                    file_context.file_path,
                    "after",
                    "skipped",
                    "No applicable policy checks ran for this file.",
                )
            )
        result.violations.extend(evaluated.violations)
        result.analysis_diagnostics.extend(evaluated.analysis_diagnostics)
        result.verified_facts.extend(evaluated.verified_facts)
        result.failed_rule_ids.extend(evaluated.failed_rule_ids)
        result.rules_evaluated += evaluated.rules_evaluated
        result.rule_ids_evaluated.extend(evaluated.rule_ids_evaluated)
        elapsed_ms += elapsed
    if guard_index is not None:
        guard_index.annotate(result.violations, context.project_dir)
    # A denied request has no post event. Wait for the entire patch's
    # decision before allowing it to displace an in-flight edit.
    if pending_edits and not result.is_blocking:
        from agentlint.session import remember_edit

        cache = context.session_state.setdefault("file_cache", {})
        for key, value in pending_edits.items():
            if value is _INVALIDATE:
                cache.pop(key, None)
            else:
                remember_edit(cache, key, value)
    return result, elapsed_ms
