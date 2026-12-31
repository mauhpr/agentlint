"""Tests for the OpenAI Agents SDK adapter."""

from __future__ import annotations

import pytest

from agentlint.adapters.openai_agents import OpenAIAgentsAdapter
from agentlint.models import AgentEvent, NormalizedTool


class TestEventTranslation:
    def test_before_tool_call(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.translate_event("beforeToolCall") == AgentEvent.PRE_TOOL_USE

    def test_after_tool_call(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.translate_event("afterToolCall") == AgentEvent.POST_TOOL_USE

    def test_on_handoff(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.translate_event("onHandoff") == AgentEvent.SUB_AGENT_START

    def test_on_complete(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.translate_event("onComplete") == AgentEvent.SESSION_END

    def test_unknown_event_raises(self) -> None:
        adapter = OpenAIAgentsAdapter()
        with pytest.raises(ValueError, match="Unknown OpenAI Agents event"):
            adapter.translate_event("unknownEvent")


class TestToolNormalization:
    def test_shell(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.normalize_tool_name("shell") == NormalizedTool.SHELL.value

    def test_file_write(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.normalize_tool_name("file_write") == NormalizedTool.FILE_WRITE.value

    def test_unknown(self) -> None:
        adapter = OpenAIAgentsAdapter()
        assert adapter.normalize_tool_name("unknown_tool") == NormalizedTool.UNKNOWN.value


class TestEvaluateToolCall:
    def test_blocks_secrets(self, tmp_path) -> None:
        adapter = OpenAIAgentsAdapter()
        # Use "Write" as tool_name so existing rules recognize it
        result = adapter.evaluate_tool_call(
            "Write",
            {"file_path": str(tmp_path / "config.py"), "content": 'API_KEY = "sk_live_abc123"'},
            project_dir=str(tmp_path),
        )
        assert result["tripwire_triggered"] is True
        assert result["blocked_count"] > 0
        assert any(v["rule_id"] == "no-secrets" for v in result["violations"])

    def test_passes_clean_code(self, tmp_path) -> None:
        adapter = OpenAIAgentsAdapter()
        result = adapter.evaluate_tool_call(
            "Write",
            {"file_path": str(tmp_path / "hello.py"), "content": "def hello(): return 'world'\n"},
            project_dir=str(tmp_path),
        )
        assert result["tripwire_triggered"] is False
        assert result["blocked_count"] == 0

    def test_guardrail_dict_is_deprecated(self) -> None:
        adapter = OpenAIAgentsAdapter()
        with pytest.warns(DeprecationWarning, match="tool_input_guardrail"):
            guardrail = adapter.as_guardrail()
        assert guardrail["name"] == "agentlint"
        assert guardrail["type"] == "tool"
        assert callable(guardrail["handler"])


class TestOpenAIAdapterMisc:
    def test_formatter_is_plain_json(self) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter
        from agentlint.formats.plain_json import PlainJsonFormatter

        adapter = OpenAIAgentsAdapter()
        assert isinstance(adapter.formatter, PlainJsonFormatter)

    def test_resolve_project_dir_from_openai_env(self, monkeypatch) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        monkeypatch.setenv("OPENAI_PROJECT_DIR", "/openai/project")
        adapter = OpenAIAgentsAdapter()
        assert adapter.resolve_project_dir() == "/openai/project"

    def test_resolve_session_key_from_run_id(self, monkeypatch) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        monkeypatch.setenv("OPENAI_RUN_ID", "run-123")
        adapter = OpenAIAgentsAdapter()
        assert adapter.resolve_session_key() == "run-123"

    def test_resolve_session_key_from_thread_id(self, monkeypatch) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        monkeypatch.setenv("OPENAI_THREAD_ID", "thread-456")
        adapter = OpenAIAgentsAdapter()
        assert adapter.resolve_session_key() == "thread-456"

    def test_build_rule_context_with_arguments_fallback(self) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter
        from agentlint.models import AgentEvent, HookEvent

        adapter = OpenAIAgentsAdapter()
        context = adapter.build_rule_context(
            AgentEvent.PRE_TOOL_USE,
            {"arguments": {"file_path": "test.py"}, "function_name": "my_func"},
            "/project",
            {},
        )
        assert context.tool_input == {"file_path": "test.py"}
        assert context.tool_name == "my_func"
        assert context.event == HookEvent.PRE_TOOL_USE

    def test_install_hooks_prints_snippet(self, tmp_path) -> None:
        from unittest.mock import patch

        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        adapter = OpenAIAgentsAdapter()
        with patch("click.echo") as mock_echo:
            adapter.install_hooks(str(tmp_path))
        outputs = [str(call.args[0]) for call in mock_echo.call_args_list]
        combined = "\n".join(outputs)
        assert "guardrail" in combined.lower()

    def test_evaluate_tool_call_detects_secrets(self, tmp_path) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        adapter = OpenAIAgentsAdapter()
        result = adapter.evaluate_tool_call(
            tool_name="Write",
            tool_input={"file_path": "config.py", "content": 'API_KEY = "sk_live_abc"'},
            project_dir=str(tmp_path),
        )
        assert result["tripwire_triggered"] is True
        assert any("no-secrets" in v["rule_id"] for v in result["violations"])

    def test_evaluate_tool_call_with_custom_rules_dir(self, tmp_path) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        adapter = OpenAIAgentsAdapter()
        # Create agentlint.yml with custom_rules_dir pointing to non-existent path
        yml = tmp_path / "agentlint.yml"
        yml.write_text("custom_rules_dir: ./custom_rules\n")
        result = adapter.evaluate_tool_call(
            tool_name="Write",
            tool_input={"file_path": "config.py", "content": "x = 1"},
            project_dir=str(tmp_path),
        )
        assert result["tripwire_triggered"] is False
        assert result["violations"] == []

    def test_uninstall_hooks_noop(self, tmp_path) -> None:
        from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

        adapter = OpenAIAgentsAdapter()
        adapter.uninstall_hooks(str(tmp_path))  # should not raise


class _FakeOutput:
    def __init__(self, kind, message=None):
        self.kind, self.message = kind, message

    @classmethod
    def allow(cls):
        return cls("allow")

    @classmethod
    def reject_content(cls, message):
        return cls("reject", message)


@pytest.fixture
def fake_sdk(monkeypatch):
    """Minimal stand-in for the openai-agents package surface we use."""
    import sys
    import types

    agents = types.ModuleType("agents")
    agents.ToolGuardrailFunctionOutput = _FakeOutput
    decorators = types.ModuleType("agents.decorators")
    decorators.tool_input_guardrail = lambda fn: fn
    agents.decorators = decorators
    monkeypatch.setitem(sys.modules, "agents", agents)
    monkeypatch.setitem(sys.modules, "agents.decorators", decorators)


def _call(guardrail, arguments):
    import json
    import types

    data = types.SimpleNamespace(
        context=types.SimpleNamespace(tool_arguments=json.dumps(arguments))
    )
    return guardrail(data)


class TestToolInputGuardrail:
    def test_blocks_dangerous_shell_command(self, fake_sdk, tmp_path) -> None:
        guardrail = OpenAIAgentsAdapter().tool_input_guardrail("Bash", project_dir=str(tmp_path))
        out = _call(guardrail, {"command": "git push --force origin main"})
        assert out.kind == "reject" and "[no-force-push]" in out.message
        assert _call(guardrail, {"command": "ls"}).kind == "allow"

    def test_maps_tool_argument_names(self, fake_sdk, tmp_path) -> None:
        guardrail = OpenAIAgentsAdapter().tool_input_guardrail(
            "Write",
            arguments={"file_path": "path", "content": "text"},
            project_dir=str(tmp_path),
        )
        out = _call(
            guardrail,
            {"path": str(tmp_path / "c.py"), "text": 'API_KEY = "sk_live_abc123def456ghi789"'},
        )
        assert out.kind == "reject" and "no-secrets" in out.message

    def test_native_openai_tool_names_are_canonicalized(self, tmp_path) -> None:
        result = OpenAIAgentsAdapter().evaluate_tool_call(
            "shell", {"command": "git push --force origin main"}, str(tmp_path)
        )
        assert result["tripwire_triggered"] is True

    def test_setup_snippet_uses_the_real_sdk_api(self, tmp_path) -> None:
        from unittest.mock import patch

        with patch("click.echo") as echo:
            OpenAIAgentsAdapter().install_hooks(str(tmp_path))
        text = "\n".join(str(c.args[0]) for c in echo.call_args_list)
        assert "from agents.decorators import tool" in text
        assert "tool_input_guardrail(" in text
        assert "openai.agents" not in text and "as_guardrail" not in text


def test_sdk_refuses_an_unchecked_proposal(fake_sdk, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text("rules:\n  ignore_paths: [omitted.py]\n")
    adapter = OpenAIAgentsAdapter()
    guard = adapter.tool_input_guardrail("Write", project_dir=str(tmp_path))
    inputs = {"file_path": "omitted.py", "content": "x = 1"}
    row = adapter.evaluate_tool_call("Write", inputs, str(tmp_path))
    assert row["decision"] == "incomplete" and row["tripwire_triggered"]
    out = _call(guard, inputs)
    assert out.kind == "reject" and "No applicable policy checks" in out.message
    checked = {**inputs, "file_path": "checked.py"}
    assert _call(guard, checked).kind == "allow"
    (tmp_path / "policy.json").write_text('{"required_packs": ["private-marker"]}')
    masked = _call(guard, checked)
    assert masked.kind == "reject" and "private-marker" not in masked.message


@pytest.mark.parametrize(
    "arguments",
    [
        '["private-marker"]',
        '{"command": "private-marker", "command": "ls"}',
        '{"command": "private-marker", "operation": "ls"}',
        '{"command": "private-marker"',
    ],
)
def test_sdk_guardrail_rejects_ambiguous_input_before_evaluation(fake_sdk, tmp_path, arguments):
    import types

    guard = OpenAIAgentsAdapter().tool_input_guardrail(
        "Bash", arguments={"command": "operation"}, project_dir=str(tmp_path)
    )
    data = types.SimpleNamespace(context=types.SimpleNamespace(tool_arguments=arguments))
    response = guard(data)
    assert response.kind == "reject" and "private-marker" not in response.message
    assert _call(guard, {"operation": "ls", "description": "show files"}).kind == "allow"
    assert _call(guard, {"operation": "git push --force origin main"}).kind == "reject"


def test_unknown_sdk_operation_and_missing_root_cannot_verify(tmp_path):
    adapter = OpenAIAgentsAdapter()
    for name, root in (("not_a_tool", tmp_path), ("shell", tmp_path / "missing")):
        result = adapter.evaluate_tool_call(name, {"command": "pwd"}, str(root))
        assert result["decision"] == "incomplete" and result["tripwire_triggered"]


def test_invalid_sdk_input_object_is_incomplete(tmp_path):
    result = OpenAIAgentsAdapter().evaluate_tool_call("Bash", ["private-marker"], str(tmp_path))
    assert result["decision"] == "incomplete"
    assert "private-marker" not in str(result)


@pytest.mark.parametrize("alias", ["cmd", "command"])
def test_explicit_tool_mapping_is_authoritative(fake_sdk, tmp_path, alias):
    guard = OpenAIAgentsAdapter().tool_input_guardrail(
        "Bash", arguments={"command": "operation"}, project_dir=str(tmp_path)
    )
    assert _call(guard, {alias: "pwd"}).kind == "reject"
    assert _call(guard, {"operation": "pwd"}).kind == "allow"
    assert _call(guard, {"operation": "pwd", alias: "pwd"}).kind == "allow"


def test_unselected_edit_shape_needs_no_alias(fake_sdk, tmp_path):
    guard = OpenAIAgentsAdapter().tool_input_guardrail(
        "Edit",
        arguments={
            "file_path": "where",
            "old_string": "before",
            "new_string": "after",
            "content": "body",
        },
        project_dir=str(tmp_path),
    )
    (tmp_path / "file.py").write_text("x=0\n")
    assert _call(guard, {"where": "file.py", "body": "x=1\n"}).kind == "allow"
    assert _call(guard, {"where": "file.py", "before": "x=0", "after": "x=1"}).kind == "allow"
    assert _call(guard, {"where": "file.py", "content": "x=2\n"}).kind == "reject"
