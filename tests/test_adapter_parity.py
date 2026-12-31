"""Exercise the same deterministic rule through public clients and hook payloads."""

import json
import subprocess

import pytest
from click.testing import CliRunner

from agentlint.adapters import get_adapter
from agentlint.adapters.normalize import activity_payload
from agentlint.cli import main
from agentlint.config import AgentLintConfig
from agentlint.engine import Engine
from agentlint.evidence import assess_test_run
from agentlint.models import AgentEvent
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite
from agentlint.packs.universal.max_file_size import MaxFileSize
from agentlint.utils.git import ignored_output


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        ("codex", "exec_command"),
        ("claude", "Bash"),
        ("cursor", "Shell"),
        ("gemini", "run_shell_command"),
        ("kimi", "Shell"),
        ("grok", "bash"),
        ("mcp", "shell"),
        ("openai", "shell"),
        ("generic", "shell"),
        ("continue", "Bash"),
    ],
)
@pytest.mark.parametrize(
    ("command", "blocked"), [("cp source.py other.py", True), ("wc -l source.py", False)]
)
def test_direct_adapter_engine_and_hook_agree(tmp_path, platform, name, command, blocked):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    event = {
        "cursor": "preToolUse",
        "gemini": "BeforeTool",
        "mcp": "pre_tool_use",
        "openai": "pre_tool_use",
        "generic": "pre_tool_use",
    }.get(platform, "PreToolUse")
    inputs = {"cmd": command, "workdir": "sub"}
    raw = {
        "tool_name": name,
        "tool_input": inputs,
        "cwd": str(tmp_path),
        "subagent_id": "alpha",
        "tool_call_id": "1",
    }
    before = json.dumps(raw)
    adapter = get_adapter(platform)
    ctx = adapter.build_rule_context(AgentEvent.PRE_TOOL_USE, raw, str(tmp_path), {})
    assert ctx.tool_name == name and ctx.command == command
    assert ctx.working_directory == str(tmp_path / "sub")
    assert (ctx.tool_use_id, ctx.agent_id) == ("1", "alpha")
    assert json.dumps(raw) == before
    result = Engine(AgentLintConfig(packs=["security"]), [NoBashFileWrite()]).evaluate(ctx)
    assert result.is_blocking is blocked
    response = CliRunner().invoke(
        main,
        ["check", "--adapter", platform, "--event", event, "--project-dir", str(tmp_path)],
        input=before,
    )
    assert response.exit_code == adapter.formatter.exit_code(result.violations, event), (
        response.output
    )
    assert ("no-bash-file-write" in response.output) is blocked, response.output


def test_cursor_flat_shell_events_cannot_hide_a_write(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    raw = {"cwd": str(tmp_path), "command": "cp source.py out.py", "conversation_id": "same"}
    adapter = get_adapter("cursor")
    ctx = adapter.build_rule_context(
        adapter.translate_event("beforeShellExecution"), raw, str(tmp_path), {}
    )
    assert ctx.command == raw["command"]
    assert (
        Engine(AgentLintConfig(packs=["security"]), [NoBashFileWrite()]).evaluate(ctx).is_blocking
    )
    response = CliRunner().invoke(
        main,
        [
            "check",
            "--adapter",
            "cursor",
            "--event",
            "beforeShellExecution",
            "--project-dir",
            str(tmp_path),
        ],
        input=json.dumps(raw),
    )
    assert "no-bash-file-write" in response.output
    edit = activity_payload(
        get_adapter("cursor"), {"file_path": "page.jsx"}, native_event="afterFileEdit"
    )
    assert edit["tool_name"] == "Edit" and edit["tool_input"] == {"file_path": "page.jsx"}


@pytest.mark.parametrize("key", ["path", "file_path", "filename"])
def test_shell_metadata_cannot_trigger_file_exemptions(tmp_path, key):
    raw = {"tool_name": "Bash", "tool_input": {"command": "cp a.py b.py", key: "out.log"}}
    ctx = get_adapter("claude").build_rule_context(AgentEvent.PRE_TOOL_USE, raw, str(tmp_path), {})
    ctx.config = {"ignore_paths": ["out.log"]}
    assert ctx.file_path is None
    assert (
        Engine(AgentLintConfig(packs=["security"]), [NoBashFileWrite()]).evaluate(ctx).is_blocking
    )
    assert raw["tool_input"][key] == "out.log"


@pytest.mark.parametrize("platform,tool", [("claude", "Write"), ("gemini", "write_file")])
def test_request_bytes_describe_a_proposal_only(tmp_path, platform, tool):
    adapter = get_adapter(platform)
    raw = {"tool_name": tool, "tool_input": {"path": "sample.py", "text": "x\n" * 501}}
    before = adapter.build_rule_context(AgentEvent.PRE_TOOL_USE, raw, str(tmp_path), {})
    result = Engine(AgentLintConfig(packs=["universal"]), [MaxFileSize()]).evaluate(before)
    assert [v.rule_id for v in result.violations] == ["max-file-size"]
    after = adapter.build_rule_context(AgentEvent.POST_TOOL_USE, raw, str(tmp_path), {})
    assert after.file_content is None


@pytest.mark.parametrize("platform", ["cursor", "grok", "kimi"])
def test_evidence_requires_a_host_result_from_a_shell(tmp_path, platform):
    adapter = get_adapter(platform)
    raw = {"tool_name": "other", "tool_input": {"command": "pytest"}, "command": "pytest"}

    def assessment(output):
        ctx = adapter.build_rule_context(
            AgentEvent.POST_TOOL_USE, {**raw, "tool_output": output}, str(tmp_path), {}
        )
        return assess_test_run(ctx)

    assert assessment('{"exit_code":0}') is None
    assert assessment({"exit_code": 0}) is None
    raw["tool_name"] = "bash" if platform == "grok" else "Shell"
    raw["tool_input"] = {"command": "adb shell am instrument -w app/Runner"}
    observed = assessment("OK (1 test)")
    assert observed.result == "unknown" and observed.summary_only
    assert assessment("FAILURES!!!").result == "failed"
    assert assessment({"stdout": "OK (1 test)"}).result == "passed"


@pytest.mark.parametrize(
    ("host", "tool"),
    [
        ("cursor", "Shell"),
        ("grok", "bash"),
        ("kimi", "Shell"),
        ("codex", "exec_command"),
        ("claude", "Bash"),
    ],
)
def test_json_printed_by_a_shell_cannot_become_exit_status(tmp_path, host, tool):
    key = "tool_output" if host in {"cursor", "grok", "kimi"} else "tool_response"
    raw = {"tool_name": tool, "tool_input": {"cmd": "pytest"}, key: json.dumps({"exit_code": 0})}
    adapter = get_adapter(host)

    def outcome():
        ctx = adapter.build_rule_context(AgentEvent.POST_TOOL_USE, raw, str(tmp_path), {})
        return assess_test_run(ctx).result

    assert outcome() == "unknown"
    raw[key] = {"exit_code": 0}
    assert outcome() == "passed"


def test_generic_hook_preserves_unknown_parser_status(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [react]\n")
    raw = {
        "tool_name": "Write",
        "tool_input": {"file_path": str(tmp_path / "view.tsx"), "content": "function C(){x.map("},
    }
    response = CliRunner().invoke(
        main,
        [
            "check",
            "--adapter",
            "generic",
            "--event",
            "pre_tool_use",
            "--project-dir",
            str(tmp_path),
        ],
        input=json.dumps(raw),
    )
    assert response.exit_code == 0, response.output
    issues = json.loads(response.output)["violations"]
    assert [v["certainty"] for v in issues if v["rule_id"] == "analysis-incomplete"] == ["unknown"]


def test_ignored_output_under_an_alias_of_the_checkout(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    alias = tmp_path / "linked"
    alias.symlink_to(repo, target_is_directory=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text("test-results/\n")
    folder = repo / "test-results"
    folder.mkdir()
    output = folder / "app.js"
    output.touch()
    assert ignored_output(str(repo), alias / "test-results/app.js", {"test-results"})
    assert not ignored_output(str(repo), tmp_path / "test-results/app.js", {"test-results"})
    subprocess.run(["git", "add", "-f", "--", "test-results/app.js"], cwd=repo, check=True)
    assert not ignored_output(str(repo), alias / "test-results/app.js", {"test-results"})


@pytest.mark.parametrize(
    ("platform", "raw", "message"),
    [
        ("codex", ["sensitive"], "malformed Codex hook input"),
        ("claude", {"tool_input": ["sensitive"]}, "malformed claude hook input"),
        (
            "generic",
            {"name": ["sensitive"], "arguments": {"cmd": "ls"}},
            "malformed generic tool call",
        ),
        ("codex", {"tool_name": "Bash", "arguments": "sensitive"}, "malformed codex tool call"),
        (
            "codex",
            {"tool_name": "Bash", "tool_input": {"cmd": "ls", "workdir": ["sensitive"]}},
            "malformed Codex working directory",
        ),
    ],
)
def test_invalid_envelopes_do_not_echo_data_or_emit_an_allow(tmp_path, platform, raw, message):
    event = "pre_tool_use" if platform == "generic" else "PreToolUse"
    response = CliRunner().invoke(
        main,
        ["check", "--project-dir", str(tmp_path), "--event", event, "--adapter", platform],
        input=json.dumps(raw),
    )
    assert response.exit_code == 2 and message in response.output
    assert not response.stdout and "sensitive" not in response.stderr


def test_unknown_tool_from_failing_adapter_keeps_its_identity(monkeypatch):
    adapter = get_adapter("generic")

    def unknown(name):
        raise ValueError("unavailable mapping")

    monkeypatch.setattr(adapter, "normalize_tool_name", unknown)
    raw = {"name": "preview", "arguments": {"cmd": "pytest"}}
    payload = activity_payload(adapter, raw)
    assert payload["tool_name"] == "preview"
    assert payload["tool_input"] == raw["arguments"]
    assert "command" not in payload["tool_input"]
