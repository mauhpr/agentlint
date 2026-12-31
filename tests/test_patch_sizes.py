"""A live edit has its own identity and line counts, independent of the Git range."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from click.testing import CliRunner

from agentlint.adapters.codex import CodexAdapter
from agentlint.adapters.codex_patch import patch_contexts
from agentlint.cli import main
from agentlint.models import AgentEvent, HookEvent
from agentlint.utils.git import snapshot_counts
from tests.test_codex_patch import context, envelope


def test_common_interior_lines_are_not_additions_and_deletions():
    body = "same\n" * 1000
    assert snapshot_counts("a\n" + body + "b", "c\n" + body + "d") == (2, 2)
    assert snapshot_counts("a\n" + body + "b", "c\nc\n" + body + "d") == (3, 2)


def event(root, tool_input, *, pre=False, tool="apply_patch", call="a", agent="one", session="s"):
    event_name = "PreToolUse" if pre else "PostToolUse"
    raw = {
        "session_id": session,
        "tool_use_id": call,
        "agent_id": agent,
        "cwd": str(root),
        "tool_name": tool,
        "tool_input": {"command": tool_input} if tool == "apply_patch" else tool_input,
    }
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", "codex", "--event", event_name, "--project-dir", str(root)],
        input=json.dumps(raw),
    )
    assert result.exit_code == 0, result.output
    assert "codex-patch-inspection" not in result.output
    return result.output


@pytest.fixture
def sample(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "packs: [quality]\nrules:\n  no-large-diff: {max_lines_added: 1, max_lines_removed: 1}\n"
    )
    file = tmp_path / "Example.kt"
    file.write_text("a\nb\nc\nd\n")
    return file


@pytest.mark.parametrize("pre", [True, False])
@pytest.mark.parametrize(
    ("body", "after", "plus", "minus"),
    [
        ("-b\n-c\n+B\n+C", "a\nB\nC\nd\n", 2, 2),
        (" a\n+B\n+C\n b", "a\nB\nC\nb\nc\nd\n", 2, 0),
        ("-b\n-c", "a\nd\n", 0, 2),
        ("-a\n+A\n@@\n-d\n+D", "A\nb\nc\nD\n", 2, 2),
        ("-a\n+A", "A\nb\nc\nd\n", 0, 0),
    ],
)
def test_independent_hunk_counts(sample, body, after, plus, minus, pre):
    patch = envelope("*** Update File: Example.kt\n@@\n" + body)
    if pre:
        event(sample.parent, patch, pre=True)
    sample.write_text(after)
    output = event(sample.parent, patch)
    assert output.count("no-large-diff") == bool(plus) + bool(minus)
    assert "Git comparison" not in output
    if plus:
        assert f"{plus} lines added" in output
    if minus:
        assert f"{minus} lines removed" in output


def test_same_file_calls_cannot_consume_each_others_before(sample):
    first = envelope("*** Update File: Example.kt\n@@\n-a\n+A")
    second = envelope("*** Update File: Example.kt\n@@\n-d\n+D\n+E\n+F")
    event(sample.parent, first, pre=True)
    event(sample.parent, second, call="b", pre=True)
    sample.write_text("a\nb\nc\nD\nE\nF\n")
    assert "3 lines added" in event(sample.parent, second, call="b")
    sample.write_text("A\nb\nc\nD\nE\nF\n")
    assert "no-large-diff" not in event(sample.parent, first)


def test_duplicate_post_does_not_repeat_warnings_or_disable_the_next_call(sample):
    patch = envelope("*** Update File: Example.kt\n@@\n-b\n-c\n+B\n+C")
    event(sample.parent, patch, pre=True)
    sample.write_text("a\nB\nC\nd\n")
    assert event(sample.parent, patch).count("no-large-diff") == 2
    assert "no-large-diff" not in event(sample.parent, patch)
    assert event(sample.parent, patch, call="b").count("no-large-diff") == 2


def test_duplicate_post_never_hides_a_required_block(sample):
    patch = envelope("*** Update File: Example.kt\n@@\n-b\n-c\n+B\n+C")
    event(sample.parent, patch, pre=True)
    sample.write_text("a\nB\nC\nd\n")
    assert event(sample.parent, patch).count("no-large-diff") == 2
    with (sample.parent / "agentlint.yml").open("a") as policy:
        policy.write("severity: strict\n")
    replay = json.loads(event(sample.parent, patch))
    assert replay["decision"] == "block" and "no-large-diff" in replay["reason"]


def test_repeated_deletion_keeps_the_count_without_retaining_the_source(sample):
    patch = envelope("*** Delete File: Example.kt")
    event(sample.parent, patch, pre=True)
    sample.unlink()
    assert "Deleting file removes 4 lines" in event(sample.parent, patch)
    assert "no-large-diff" not in event(sample.parent, patch)
    with (sample.parent / "agentlint.yml").open("a") as policy:
        policy.write("severity: strict\n")
    replay = json.loads(event(sample.parent, patch))
    assert replay["decision"] == "block" and "Deleting file removes 4 lines" in replay["reason"]


@pytest.mark.parametrize("identity", [{"call": "b"}, {"agent": "two"}, {"session": "changed"}])
def test_unpaired_delete_never_drains_another_calls_cache(sample, identity):
    patch = envelope("*** Delete File: Example.kt")
    event(sample.parent, patch, pre=True)
    sample.unlink()
    unknown = event(sample.parent, patch, **identity)
    assert "edit size is unknown" in unknown
    assert "Deleting file" not in unknown
    assert "Deleting file removes 4 lines" in event(sample.parent, patch)


def test_existing_update_with_no_usable_evidence_does_not_look_like_creation(sample):
    patch = envelope("*** Update File: Example.kt\n@@\n-a\n+missing")
    output = event(sample.parent, patch)
    assert "edit size is unknown" in output and "lines added" not in output
    assert "Python" not in output and "agentlint ci --diff HEAD" in output


def test_ordinary_write_needs_evidence_of_creation_and_counts_replacements(sample):
    raw = {"file_path": str(sample), "content": "new\nother\nc\nd\n"}
    event(sample.parent, raw, tool="Write", pre=True)
    sample.write_text(raw["content"])
    orphan = event(sample.parent, raw, tool="Write", call="other")
    assert "edit size is unknown" in orphan and "lines added" not in orphan
    paired = event(sample.parent, raw, tool="Write")
    assert "2 lines added" in paired and "2 lines removed" in paired

    sample.unlink()
    event(sample.parent, raw, pre=True, tool="Write")
    sample.write_text(raw["content"])
    assert "4 lines added" in event(sample.parent, raw, tool="Write")


def test_size_crossing_for_an_update_without_a_pre_event(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, quality]\n")
    file = tmp_path / "Example.kt"
    file.write_text("x\n" * 499 + "a\nb\n")
    same = envelope("*** Update File: Example.kt\n@@\n-old\n+b")
    assert "max-file-size" not in event(tmp_path, same)
    crossing = envelope("*** Update File: Example.kt\n@@\n+a\n+b")
    assert event(tmp_path, crossing, call="next").count("max-file-size") == 1


@pytest.mark.parametrize("different", [False, True])
def test_size_threshold_warning_repeats_only_for_a_different_observed_file(tmp_path, different):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, quality]\n")
    file = tmp_path / "Example.kt"
    file.write_text("x\n" * 499)
    patch = envelope("*** Update File: Example.kt\n@@\n+a\n+b")
    assert event(tmp_path, patch, pre=True).count("max-file-size") == 1
    file.write_text("x\n" * 499 + ("c\nd\n" if different else "a\nb\n"))
    assert event(tmp_path, patch).count("max-file-size") == int(different)


@pytest.mark.parametrize("initial,actual", [(501, 499), (499, 501)])
def test_concurrent_size_change_uses_the_verified_patch_not_the_stale_preview(
    tmp_path, initial, actual
):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, quality]\n")
    path = tmp_path / "Example.kt"
    path.write_text("x\n" * initial)
    patch = envelope("*** Update File: Example.kt\n@@\n+a\n+b")
    assert event(tmp_path, patch, pre=True).count("max-file-size") == (initial == 499)
    path.write_text("x\n" * actual + "a\nb\n")
    assert event(tmp_path, patch).count("max-file-size") == (actual == 499)


def test_same_call_in_different_workspaces_is_not_a_duplicate(sample):
    other = sample.parent / "other"
    other.mkdir()
    (other / "agentlint.yml").write_bytes((sample.parent / "agentlint.yml").read_bytes())
    (other / sample.name).write_bytes(sample.read_bytes())
    patch = envelope("*** Add File: Example.kt\n+a\n+b\n+c\n+d")
    for root in (sample.parent, other):
        assert "4 lines added" in event(root, patch)
    sample.write_text("different\n")
    assert "edit size is unknown" in event(sample.parent, patch)


def test_post_only_move_cannot_invent_changes(sample):
    patch = envelope("*** Update File: Absent.kt\n*** Move to: Example.kt\n@@\n-a\n+x\n+y\n+z")
    output = event(sample.parent, patch)
    assert "edit size is unknown" in output and "lines added" not in output


def test_repeated_move_keeps_verified_threshold_evidence(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal, quality]\nrules:\n  no-large-diff: {max_lines_added: 1}\n"
    )
    path = tmp_path / "Example.kt"
    target = tmp_path / "Moved.kt"
    path.write_text("x\n" * 501)
    patch = envelope("*** Update File: Example.kt\n*** Move to: Moved.kt\n@@\n+a\n+b")
    assert "max-file-size" not in event(tmp_path, patch, pre=True)
    path.rename(target)
    target.write_text("x\n" * 501 + "a\nb\n")
    first = event(tmp_path, patch)
    assert "max-file-size" not in first and "2 lines added" in first
    duplicate = event(tmp_path, patch)
    assert "max-file-size" not in duplicate and "lines added" not in duplicate
    assert "unknown" not in duplicate


def test_overlapping_move_separates_hunks_from_other_changes(sample):
    patch = envelope("*** Update File: Example.kt\n*** Move to: Moved.kt\n@@\n-d\n+D")
    event(sample.parent, patch, pre=True)
    target = sample.with_name("Moved.kt")
    sample.rename(target)
    target.write_text("a\nb\nc\nD\nx\ny\n")
    output = event(sample.parent, patch)
    assert "3 lines added between move snapshots" in output
    assert "verified patch +1 -1" in output and "3 lines added during a file move" not in output
    assert "lines added" not in event(sample.parent, patch)


def test_move_requires_the_source_to_be_gone(sample):
    patch = envelope("*** Update File: Example.kt\n*** Move to: Moved.kt\n@@\n+d\n+e")
    sample.with_name("Moved.kt").write_text("d\ne\n")
    assert "edit size is unknown" in event(sample.parent, patch)


def test_unexpected_move_loss_does_not_verify_the_hunks(sample):
    patch = envelope("*** Update File: Example.kt\n*** Move to: Moved.kt\n@@\n-d\n+D")
    event(sample.parent, patch, pre=True)
    target = sample.with_name("Moved.kt")
    sample.rename(target)
    target.write_text("different\n")
    output = event(sample.parent, patch)
    assert "4 lines removed between move snapshots" in output
    assert "patch size unknown" in output and "edit size is unknown" in output


def test_post_only_must_reproduce_the_observed_result(sample):
    # With no context the patch implementation can only append to the end.
    patch = envelope("*** Update File: Example.kt\n@@\n+a\n+b")
    assert "edit size is unknown" in event(sample.parent, patch)


def test_dropped_call_history_is_unknown_not_a_new_file(sample):
    patch = envelope("*** Delete File: Example.kt")
    ctx = context(sample.parent, patch)
    for i in range(129):
        patch_contexts(replace(ctx, tool_use_id=str(i)))
    sample.unlink()
    post = replace(ctx, event=HookEvent.POST_TOOL_USE)
    (oldest,) = patch_contexts(replace(post, tool_use_id="0"))
    (latest,) = patch_contexts(replace(post, tool_use_id="128"))
    assert oldest.file_content_before is None and oldest.edit_counts == "unknown"
    assert latest.file_content_before and latest.edit_counts == (0, 4)


def test_direct_adapter_keeps_the_host_call_id_for_matching(sample):
    adapter = CodexAdapter()
    state = {}
    raw = {
        "tool_name": "apply_patch",
        "tool_input": {"command": envelope("*** Delete File: Example.kt")},
        "tool_call_id": "request",
    }

    def build(event, **fields):
        return adapter.build_rule_context(event, {**raw, **fields}, str(sample.parent), state)

    patch_contexts(build(AgentEvent.PRE_TOOL_USE))
    sample.unlink()
    (orphan,) = patch_contexts(build(AgentEvent.POST_TOOL_USE, tool_call_id="unrelated"))
    assert orphan.file_content_before is None
    (paired,) = patch_contexts(build(AgentEvent.POST_TOOL_USE))
    assert paired.file_content_before == "a\nb\nc\nd\n"


def test_offset_in_popular_rows_never_looks_like_a_full_replacement(tmp_path):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine
    from agentlint.models import RuleContext
    from agentlint.packs.quality.no_large_diff import NoLargeDiff

    body = "start()\nfinish()\n" * 100
    before = "old()\n" + body + "end()\n"
    after = "new()\nheader()\n" + body + "trailer()\nnewEnd()\n"
    assert snapshot_counts(before, after) == (4, 2)
    ctx = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Edit",
        {"file_path": "module.py"},
        str(tmp_path),
        file_content=after,
        file_content_before=before,
    )
    assert (
        Engine(AgentLintConfig(packs=["quality"], severity="strict"), [NoLargeDiff()])
        .evaluate(ctx)
        .decision
        == "allow"
    )


def test_large_bulk_replacement_keeps_exact_counts():
    before = "".join(f"# field {i}\nfield_{i} = legacy({i})\n" for i in range(4000))
    assert snapshot_counts(before, before.replace("legacy", "modern")) == (4000, 4000)


def test_unbounded_comparison_is_explicitly_unknown(tmp_path):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine
    from agentlint.models import RuleContext
    from agentlint.packs.quality.no_large_diff import NoLargeDiff

    before = "a\nb\n" * 10000
    after = "b\na\n" * 10000
    ctx = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Edit",
        {"file_path": "module.py"},
        str(tmp_path),
        file_content=after,
        file_content_before=before,
    )
    result = Engine(
        AgentLintConfig(packs=["quality"], severity="strict"), [NoLargeDiff()]
    ).evaluate(ctx)
    assert (
        result.decision == "incomplete"
        and result.analysis_diagnostics[0].rule_id == "no-large-diff"
    )


@pytest.mark.parametrize("tool", ["Edit", "apply_patch"])
@pytest.mark.parametrize("id_mode", ["distinct", "reused", "omitted"])
def test_denied_edit_retries_do_not_cache_originals_or_evict_approved_work(tmp_path, tool, id_mode):
    from agentlint.agentchute.policy import build_policy_rules
    from agentlint.config import AgentLintConfig
    from agentlint.models import RuleContext
    from agentlint.tool_calls import evaluate_tool_call

    file = tmp_path / "item.py"
    file.write_text("old\n")
    inputs = (
        {"command": envelope("*** Update File: item.py\n@@\n-old\n+new")}
        if tool == "apply_patch"
        else {"file_path": str(file), "old_string": "old", "new_string": "new"}
    )
    cache = {str(i): "unrelated" for i in range(128)}
    state = {"file_cache": dict(cache)}
    cfg = AgentLintConfig(packs=["universal"])
    rules = build_policy_rules(
        {
            "rules": [
                {
                    "id": "blocked",
                    "locked": True,
                    "severity": "error",
                    "match": {"field": "tool_name", "operator": "equals", "value": "Edit"},
                }
            ]
        }
    )
    for call in range(4):
        ctx = RuleContext(
            HookEvent.PRE_TOOL_USE,
            tool,
            inputs,
            str(tmp_path),
            session_state=state,
            tool_use_id=str(call)
            if id_mode == "distinct"
            else "same"
            if id_mode == "reused"
            else None,
        )
        if call == 0 and id_mode != "distinct":
            accepted, _ = evaluate_tool_call(ctx, cfg, [], patch=True)
            assert not accepted.is_blocking
            cache = dict(state["file_cache"])
            assert cache and len(cache) == 128
        result, _ = evaluate_tool_call(ctx, cfg, rules, patch=True)
        assert result.is_blocking
        assert state["file_cache"] == cache

    if id_mode != "distinct":
        file.write_text("new\n")
        checked = []
        evaluate_tool_call(
            replace(ctx, event=HookEvent.POST_TOOL_USE), cfg, [], patch=True, file_checks=checked
        )
        assert checked[0][0].file_content_before == "old\n"


def test_pending_snapshots_have_a_combined_utf8_budget(monkeypatch):
    from agentlint import session

    monkeypatch.setattr(session, "_MAX_PENDING_BYTES", 10, raising=False)
    entries = {}
    session.remember_edit(entries, "first", "ééé")
    session.remember_edit(entries, "next", {"example": {"before": "ééé"}})
    assert set(entries) == {"next"}
    session.remember_edit(entries, "large", "z" * 11)
    assert set(entries) == {"next"}


def test_distinct_patch_targets_release_analysis_after_evaluation(tmp_path):
    from agentlint.config import AgentLintConfig
    from agentlint.packs.react.react_empty_state import ReactEmptyState
    from agentlint.tool_calls import evaluate_tool_call

    bodies = [
        f"*** Add File: view{i}.tsx\n+function View{i}({{items}}){{if(!items.length)return <i>Empty</i>;return items.map(x=><p>{{x}}</p>)}}"
        for i in range(10)
    ]
    base = context(tmp_path, envelope("\n".join(bodies)))
    checks = []
    result, _ = evaluate_tool_call(
        base, AgentLintConfig(packs=["react"]), [ReactEmptyState()], patch=True, file_checks=checks
    )
    assert len(checks) == 10
    assert not base.analysis._roots
    assert not any(row.analysis._roots or row.analysis._scripts for row, _, _ in checks)
    assert len(result.verified_facts) == 10


def test_short_snapshot_counts_match_exhaustive_subsequences():
    from itertools import combinations, product

    sequences = [rows for n in range(5) for rows in product("ab", repeat=n)]
    options = {
        rows: {seq for size in range(len(rows) + 1) for seq in combinations(rows, size)}
        for rows in sequences
    }
    for before, after in product(sequences, repeat=2):
        matched = max(map(len, options[before] & options[after]))
        assert snapshot_counts("\n".join(before), "\n".join(after)) == (
            len(after) - matched,
            len(before) - matched,
        )


@pytest.mark.parametrize("threshold", [0, 10])
def test_unavailable_move_comparison_does_not_verify_the_file_or_hide_hunks(
    tmp_path, monkeypatch, threshold
):
    from agentlint.config import AgentLintConfig
    from agentlint.packs.quality.no_large_diff import NoLargeDiff
    from agentlint.tool_calls import evaluate_tool_call

    path = tmp_path / "before.kt"
    path.write_text("old\n")
    patch = envelope("*** Update File: before.kt\n*** Move to: after.kt\n@@\n-old\n+new")
    pre = replace(context(tmp_path, patch), tool_use_id="moving")
    cfg = AgentLintConfig(packs=["quality"], severity="strict")
    cfg.rules = {"no-large-diff": {"max_lines_added": threshold, "max_lines_removed": 10}}
    pre.config = cfg.hook_rules
    patch_contexts(pre)
    path.rename(tmp_path / "after.kt")
    (tmp_path / "after.kt").write_text("new\nconcurrent\n")
    monkeypatch.setattr("agentlint.adapters.codex_patch.snapshot_counts", lambda *_: None)
    post = replace(pre, event=HookEvent.POST_TOOL_USE)
    for _ in range(2):
        outcome, _ = evaluate_tool_call(post, cfg, [NoLargeDiff()], patch=True)
        assert (
            len(
                [
                    d
                    for d in outcome.analysis_diagnostics
                    if d.rule_id == "no-large-diff" and "budget" in d.reason
                ]
            )
            == 2
        )
        assert not outcome.verified_facts
        assert outcome.decision == ("deny" if threshold == 0 else "incomplete")


def test_over_budget_move_reports_certain_growth_on_first_post_and_replay(tmp_path):
    from agentlint.config import AgentLintConfig
    from agentlint.packs.quality.no_large_diff import NoLargeDiff
    from agentlint.tool_calls import evaluate_tool_call

    path = tmp_path / "old.py"
    lines = [f"x{i} = {i}\n" for i in range(8100)]
    path.write_text("".join(lines))
    patch = envelope("*** Update File: old.py\n*** Move to: new.py")
    pre = replace(context(tmp_path, patch), tool_use_id="moving")
    cfg = AgentLintConfig(
        packs=["quality"], severity="strict", rules={"no-large-diff": {"max_lines_added": 100}}
    )
    pre.config = cfg.hook_rules
    patch_contexts(pre)
    path.rename(tmp_path / "new.py")
    (tmp_path / "new.py").write_text("".join(reversed(lines)) + "more=1\n" * 220)
    post = replace(pre, event=HookEvent.POST_TOOL_USE)
    for _ in range(2):
        outcome, _ = evaluate_tool_call(post, cfg, [NoLargeDiff()], patch=True)
        assert outcome.is_blocking
        assert not outcome.verified_facts
        assert len(outcome.analysis_diagnostics) == 2
        assert any(
            "at least 220 lines added" in v.message.lower() and "concurrent" in v.message
            for v in outcome.violations
        )


def test_patch_indexes_guard_sites_once_per_changed_file(tmp_path, monkeypatch):
    import ast

    from agentlint.config import AgentLintConfig
    from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
    from agentlint.tool_calls import evaluate_tool_call

    targets = 12
    edits = []
    for i in range(targets):
        path = tmp_path / f"module_{i}.py"
        path.write_text(
            f"def validate_{i}(value):\n    if not value:\n        raise ValueError\n    if value<0:\n        return False\n    return True\n"
        )
        edits.append(
            f"*** Update File: {path.name}\n@@\n-    if not value:\n-        raise ValueError"
        )
    count = 0
    parse = ast.parse

    def tracked(source, *args, **kwargs):
        nonlocal count
        if isinstance(source, str) and source.startswith("def validate_"):
            count += 1
        return parse(source, *args, **kwargs)

    monkeypatch.setattr(ast, "parse", tracked)
    checks = []
    result, _ = evaluate_tool_call(
        context(tmp_path, envelope("\n".join(edits))),
        AgentLintConfig(packs=["quality"]),
        [NoErrorHandlingRemoval()],
        patch=True,
        file_checks=checks,
    )
    assert (
        len({v.file_path for v in result.violations if v.rule_id == "no-error-handling-removal"})
        == targets
    )
    assert count == 2 * targets
    assert all(not ctx.analysis._trees for ctx, _, _ in checks)


def test_combined_patch_budget_preserves_other_pending_work_and_counts_moves_once(
    tmp_path, monkeypatch
):
    from agentlint.adapters import codex_patch
    from agentlint.config import AgentLintConfig
    from agentlint.tool_calls import evaluate_tool_call

    # Each original and each result has three UTF-8 bytes.
    monkeypatch.setattr(codex_patch, "MAX_EXPANDED_BYTES", 6, raising=False)
    (tmp_path / "from.py").write_text("é\n")
    move = "*** Update File: from.py\n*** Move to: to.py"
    assert len(patch_contexts(context(tmp_path, envelope(move)))) == 2
    patch = envelope(move + "\n*** Add File: other.py\n+x")
    state = {"file_cache": {"previous": "approved"}}
    result, _ = evaluate_tool_call(
        context(tmp_path, patch, state=state), AgentLintConfig(packs=["quality"]), [], patch=True
    )
    assert result.decision == "deny"
    issue = result.violations[0]
    assert "budget" in issue.message and "Split" in issue.suggestion
    assert state["file_cache"] == {"previous": "approved"}
    assert not (tmp_path / "other.py").exists()
