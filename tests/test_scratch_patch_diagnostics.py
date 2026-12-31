"""Scratch creation guidance must preserve the patch inspection boundary."""

from __future__ import annotations

import pytest

from agentlint.adapters.codex_patch import PatchError, patch_contexts
from agentlint.models import HookEvent, RuleContext
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite


@pytest.mark.parametrize("label", ["commit ", 'BASE_COMMIT = "', "git_sha: ", "git show "])
def test_excerpt_preserves_typed_git_object_ids(label):
    from agentlint.adapters.codex_patch import _excerpt

    sha = "abcdef0123456789" * 2 + "abcdef01"
    assert sha in _excerpt(label + sha)
    assert sha not in _excerpt("token" + "=" + sha)
    assert sha not in _excerpt(sha)
    assert sha not in _excerpt("password" + "=" + repr("several words commit " + sha))


@pytest.mark.parametrize("path", ["/tmp/diagnostic.txt", "/private/tmp/diagnostic.txt"])
def test_scratch_creation_explains_shell_alternative_without_expanding_patch_scope(tmp_path, path):
    context = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="apply_patch",
        tool_input={"command": f"*** Begin Patch\n*** Add File: {path}\n+data\n*** End Patch"},
        project_dir=str(tmp_path),
    )
    with pytest.raises(PatchError) as error:
        patch_contexts(context)
    assert error.value.reason == "boundary"
    assert "exec_command" in error.value.describe()
    assert "/tmp/diagnostic.txt" in error.value.describe()
    correction = error.value.correction()
    assert "scratch" in correction
    assert "shell" in correction
    assert "inspection boundary" in correction
    context.tool_name = "Bash"
    context.tool_input = {"command": f"printf '%s' data > {path}"}
    assert NoBashFileWrite().evaluate(context) == []


@pytest.mark.parametrize("reason", ["missing", "anchor-missing"])
def test_missing_context_redacts_before_truncation_and_preserves_input(tmp_path, reason):
    source = tmp_path / "target.py"
    source.write_text("original = 1\n")
    marker = "m" * 32
    missing = f"# {marker} " + "public context " * 12
    hunk = "@@\n-" + missing if reason == "missing" else f"@@ {missing}\n-original = 1"
    patch = f"*** Begin Patch\n*** Update File: target.py\n{hunk}\n+new = 2\n*** End Patch"
    context = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="apply_patch",
        tool_input={"command": patch},
        project_dir=str(tmp_path),
    )
    with pytest.raises(PatchError) as error:
        patch_contexts(context)
    detail = error.value
    assert detail.reason == reason
    assert marker not in detail.describe()
    assert detail.excerpt.startswith("# [redacted] public context")
    assert detail.excerpt.endswith("…") and len(detail.excerpt) == 120
    assert "Re-read the file" in detail.correction()
    assert source.read_text() == "original = 1\n"
