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
