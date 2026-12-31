"""Direct and embedded adapter calls must retain hook policy, input and diagnostics."""

import json

import pytest

from agentlint.adapters import get_adapter
from agentlint.config import AgentLintConfig
from agentlint.engine import Engine
from agentlint.models import AgentEvent, NormalizedTool
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite


def embedded(adapter, project, tool, args):
    client = get_adapter(adapter)
    if adapter == "openai":
        return client.evaluate_tool_call(tool, args, str(project))["violations"]
    return client.check_event("pre_tool_use", tool, args)


@pytest.mark.parametrize("adapter,tool", [("openai", "file_write"), ("mcp", "MCP:write")])
def test_check_helpers_use_actual_project_and_report_partial_analysis(
    tmp_path, monkeypatch, adapter, tool
):
    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal]\nprojects:\n  module/:\n    packs: [universal, python, react]\n"
    )
    (tmp_path / "module").mkdir()
    args = {"workdir": "module", "path": "file.py", "text": "try:\n    pass\nexcept:\n    pass\n"}
    findings = embedded(adapter, tmp_path, tool, args)
    assert any(v["rule_id"] == "no-bare-except" for v in findings)
    args.update(path="view.tsx", text="function Incomplete(){x.map(")
    partial = embedded(adapter, tmp_path, tool, args)
    assert any(
        v["rule_id"] == "analysis-incomplete" and v["certainty"] == "unknown" for v in partial
    )
    assert not embedded(adapter, tmp_path, tool, {**args, "text": "export const View = 1"})


@pytest.mark.parametrize("name", ["shell", "MCP:bash", "Bash"])
def test_mcp_content_shell_aliases_and_events(tmp_path, monkeypatch, name):
    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    client = get_adapter("mcp")
    findings = client.check_content("cp a.py b.py", "", name, "tools/call/request")
    assert [v["rule_id"] for v in findings] == ["no-bash-file-write"]
    assert not client.check_content("wc -l a.py", "", name)


async def test_mcp_server_recognizes_alias_and_input_keys(tmp_path, monkeypatch):
    from fastmcp import Client

    from agentlint.mcp_server import mcp

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    async with Client(mcp) as client:
        result = await client.call_tool(
            "check_event",
            {
                "event": "tools/call/request",
                "tool_name": "MCP:shell",
                "tool_input": {"cmd": "cp a b"},
            },
        )
    assert [v["rule_id"] for v in json.loads(result.data)] == ["no-bash-file-write"]


@pytest.mark.parametrize(
    "platform, name",
    [
        ("codex", "exec_command"),
        ("grok", "bash"),
        ("cursor", "Shell"),
        ("kimi", "Shell"),
        ("gemini", "run_shell_command"),
    ],
)
def test_custom_rules_keep_normalized_identity(tmp_path, platform, name):
    adapter = get_adapter(platform)
    context = adapter.build_rule_context(
        AgentEvent.PRE_TOOL_USE,
        {"tool_name": name, "tool_input": {"cmd": "pwd"}},
        str(tmp_path),
        {},
    )
    assert context.normalized_tool == NormalizedTool.SHELL

    class Custom(NoBashFileWrite):
        def evaluate(self, context):
            assert context.tool_name == "Bash"
            assert context.normalized_tool == NormalizedTool.SHELL
            return super().evaluate(context)

    # Test the rule body actually ran by also checking its denial on the control.
    context.tool_input["command"] = "cp a b"
    result = Engine(AgentLintConfig(packs=["security"]), [Custom()]).evaluate(context)
    assert [v.rule_id for v in result.violations] == ["no-bash-file-write"]
    assert context.tool_name == name


@pytest.mark.parametrize(
    "patch,expected",
    [
        ("*** Add File: new.py\n+x = 1", None),
        ("*** Add File: .env\n+# sample", "no-env-commit"),
        ("*** Add File: ok.py\n+pass\n*** Add File: sample/.env\n+# sample", "no-env-commit"),
        ("*** Update File: absent.py\n@@\n-x\n+y", "codex-patch-inspection"),
    ],
)
def test_codex_direct_patch_cannot_skip_validation_or_per_file_guards(tmp_path, patch, expected):
    from agentlint.packs import load_project_rules

    config = AgentLintConfig(packs=["universal"])
    rules = load_project_rules(config, str(tmp_path))
    raw = {
        "tool_name": "apply_patch",
        "tool_input": {"command": "*** Begin Patch\n" + patch + "\n*** End Patch"},
    }
    context = get_adapter("codex").build_rule_context(
        AgentEvent.PRE_TOOL_USE, raw, str(tmp_path), {}
    )
    result = Engine(config, rules).evaluate(context)
    if expected:
        assert result.is_blocking
        assert expected in {v.rule_id for v in result.violations}
        if expected == "codex-patch-inspection":
            assert result.violations[0].certainty.value == "unknown"
    else:
        assert result.rules_evaluated and not result.is_blocking
    assert not list(tmp_path.iterdir())


def test_cursor_translated_post_edit_preserves_the_file_without_a_native_event_key(tmp_path):
    raw = {"file_path": "src/Screen.tsx", "edits": []}
    adapter = get_adapter("cursor")
    ctx = adapter.build_rule_context(
        adapter.translate_event("afterFileEdit"), raw, str(tmp_path), {}
    )
    assert ctx.rule_tool_name == "Edit"
    assert ctx.file_path == str(tmp_path / raw["file_path"])
    shell = adapter.build_rule_context(
        AgentEvent.POST_TOOL_USE, {**raw, "command": "pytest"}, str(tmp_path), {}
    )
    assert shell.rule_tool_name == "Bash" and shell.file_path is None


@pytest.mark.parametrize("adapter", ["codex", "claude"])
def test_unknown_analysis_is_visible_without_operation_metadata(adapter):
    from agentlint.core import Certainty, Severity, Violation

    finding = Violation(
        "analysis-incomplete", "partial", Severity.INFO, certainty=Certainty.UNKNOWN
    )
    output = get_adapter(adapter).formatter.format([finding], "PreToolUse")
    assert "Certainty: unknown" in output


@pytest.mark.parametrize("adapter, tool", [("mcp", "shell"), ("openai", "shell")])
def test_project_boundary_reaches_public_shell_helpers(tmp_path, monkeypatch, adapter, tool):
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(repo))
    (repo / "agentlint.yml").write_text("packs: [security]\n")
    command = 'test -n "$(git status --porcelain)"'

    def blocked(path):
        args = {"command": command, "workdir": str(path)}
        return any(
            v["rule_id"] == "no-bash-file-write" for v in embedded(adapter, repo, tool, args)
        )

    assert not blocked(repo)
    assert blocked(tmp_path)
    if adapter == "openai":
        result = get_adapter(adapter).evaluate_tool_call(
            tool, {"command": command, "workdir": str(tmp_path)}, str(repo)
        )
        assert result["decision"] == "deny" and result["tripwire_triggered"]


@pytest.mark.parametrize("bad", ["\0", "\ud800"])
def test_direct_patch_invalid_text_is_a_controlled_denial(tmp_path, bad):
    patch = "*** Begin Patch\n*** Add File: " + bad + "\n+x\n*** End Patch"
    raw = {"tool_name": "apply_patch", "tool_input": {"command": patch}}
    context = get_adapter("codex").build_rule_context(
        AgentEvent.PRE_TOOL_USE, raw, str(tmp_path), {}
    )
    result = Engine(AgentLintConfig(), []).evaluate(context)
    assert result.is_blocking
    assert result.violations[0].rule_id == "codex-patch-inspection"
    assert bad not in result.violations[0].message


def test_non_regular_snapshot_is_not_source():
    import os

    from agentlint.utils.paths import read_snapshot

    with pytest.raises(OSError, match="regular source file"):
        read_snapshot(os.devnull)
