"""Guard policy and check provenance across filtering and failure paths."""

import json
import subprocess

import pytest
from click.testing import CliRunner

from agentlint import cli, offline
from agentlint.agentchute.policy import build_policy_rules
from agentlint.config import AgentLintConfig
from agentlint.core import Certainty, HookEvent, RuleContext
from agentlint.engine import Engine
from agentlint.packs.universal.cli_integration import CliIntegration
from agentlint.packs.universal.no_secrets import NoSecrets
from agentlint.tool_calls import evaluate_tool_call


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("control", ["session", "inline", "circuit"])
def test_command_findings_obey_parent_workspace_policy(tmp_path, monkeypatch, required, control):
    calls = []

    def failed(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, "problem", "")

    monkeypatch.setattr(offline, "run_offline", failed)
    item = {
        "name": "localcheck",
        "command": "demo {file.path}",
        "severity": "error" if control == "circuit" else "warning",
    }
    cfg = AgentLintConfig(
        packs=["universal"],
        required_rules=["cli-integration"] if required else [],
        rules={"cli-integration": {"commands": [item]}},
    )
    path = tmp_path / "file.py"
    path.write_text("# agentlint:ignore-file\n" if control == "inline" else "x = 1\n")
    state = {"suppressed_rules": ["cli-integration/localcheck"]} if control == "session" else {}
    ctx = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Write",
        {"file_path": str(path)},
        str(tmp_path),
        config=cfg.hook_rules,
        session_state=state,
    )
    for _ in range(12 if control == "circuit" else 1):
        result, _ = evaluate_tool_call(ctx, cfg, [CliIntegration()], patch=False)
    assert calls
    if required:
        assert [v.rule_id for v in result.violations] == ["cli-integration/localcheck"]
        assert result.is_blocking == (control == "circuit")
    else:
        assert not result.is_blocking
        if control != "circuit":
            assert result.violations == []


@pytest.mark.parametrize("setting", [False, True, {"enabled": False}, {"circuit_breaker": False}])
def test_boolean_settings_never_disable_a_locked_rule(tmp_path, setting):
    cfg = AgentLintConfig(packs=["python"], rules={"retention": setting})
    rules = build_policy_rules(
        {
            "rules": [
                {
                    "id": "retention",
                    "locked": True,
                    "severity": "error",
                    "match": {"field": "command", "operator": "equals", "value": "demo"},
                }
            ]
        }
    )
    ctx = RuleContext(
        HookEvent.PRE_TOOL_USE, "Bash", {"command": "demo"}, str(tmp_path), config=cfg.hook_rules
    )
    assert Engine(cfg, rules).evaluate(ctx).decision == "deny"


@pytest.mark.parametrize("required", [True, False])
def test_unavailable_check_has_unknown_certainty(tmp_path, monkeypatch, required):
    def refuse(*args, **kwargs):
        raise offline.OfflineUnavailable("Launch unavailable")

    monkeypatch.setattr(offline, "run_offline", refuse)
    item = {"name": "unavailable", "command": "demo", "required": required}
    cfg = AgentLintConfig(packs=["universal"], rules={"cli-integration": {"commands": [item]}})
    ctx = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Write",
        {"file_path": str(tmp_path / "demo.py")},
        str(tmp_path),
        config=cfg.hook_rules,
        file_content="x = 1",
    )
    result = Engine(cfg, [CliIntegration()]).evaluate(ctx)
    assert result.decision == ("deny" if required else "incomplete")
    assert result.violations[0].certainty == Certainty.UNKNOWN


@pytest.mark.parametrize("source", ["load_config", "load_project_rules"])
def test_stop_cleans_up_even_if_policy_load_fails(tmp_path, monkeypatch, source):
    cleaned = []

    def unavailable(*args, **kwargs):
        raise OSError("private details")

    monkeypatch.setattr(cli, source, unavailable)
    monkeypatch.setattr(cli, "cleanup_session", lambda: cleaned.append(True))
    runner = CliRunner()
    result = runner.invoke(cli.main, ["report", "--project-dir", str(tmp_path)], input="{}")
    assert cleaned == [True]
    assert result.exit_code == 0 and "private details" not in result.output
    data = json.loads(result.output)
    assert data["continue"] is True and "incomplete" in data["systemMessage"]
    runner.invoke(cli.main, ["report", "--summary", "--project-dir", str(tmp_path)])
    assert cleaned == [True]


@pytest.mark.parametrize("bad", [{"before"}, {"after"}, {"before", "after"}, set()])
def test_secret_diagnostics_name_the_unreadable_snapshot(tmp_path, bad):
    def content(side):
        return (
            "def missing(:\n    opts(hide_password=True)"
            if side in bad
            else "opts(hide_password=True)"
        )

    cfg = AgentLintConfig(packs=["universal"])
    ctx = RuleContext(
        HookEvent.PRE_TOOL_USE,
        "Edit",
        {"file_path": str(tmp_path / "demo.py"), "content": content("after")},
        str(tmp_path),
        file_content=content("after"),
        file_content_before=content("before"),
    )
    result = Engine(cfg, [NoSecrets()]).evaluate(ctx)
    assert {d.snapshot for d in result.analysis_diagnostics} == bad
    assert result.decision == ("incomplete" if bad else "allow")


def test_retries_never_downgrade_default_security_and_universal_errors():
    from agentlint.circuit_breaker import apply_circuit_breaker
    from agentlint.models import Severity, Violation
    from agentlint.packs import load_rules

    blocking = [r.id for r in load_rules(["security", "universal"]) if r.severity == Severity.ERROR]
    assert {"no-network-exfil", "no-force-push", "package-publish-guard"} <= set(blocking)
    state = {}
    for _ in range(12):
        findings = [Violation(name, "example", Severity.ERROR) for name in blocking]
        kept = apply_circuit_breaker(findings, state, {})
        assert [v.rule_id for v in kept if v.severity == Severity.ERROR] == blocking


@pytest.mark.parametrize(
    "failure", ["timeout", "signal", "launch", "snapshot", "skipped", "nonzero"]
)
@pytest.mark.parametrize("required", [False, True])
def test_required_commands_distinguish_missing_results_from_findings(
    tmp_path, monkeypatch, required, failure
):
    def run(args, **kwargs):
        if failure == "timeout":
            raise subprocess.TimeoutExpired(args, 1)
        if failure == "launch":
            raise OSError("unavailable")
        return subprocess.CompletedProcess(args, -15 if failure == "signal" else 1, "finding", "")

    monkeypatch.setattr(offline, "run_offline", run)
    command = "demo {file.snapshot}" if failure == "snapshot" else "demo {file.path}"
    if failure == "skipped":
        monkeypatch.setattr(
            "agentlint.packs.universal.cli_integration.checker_command", lambda *_: None
        )
    cfg = AgentLintConfig(
        packs=["universal"],
        required_rules=["cli-integration"] if required else [],
        rules={
            "cli-integration": {
                "commands": [{"name": "sample", "command": command, "required": False}]
            }
        },
    )
    path = tmp_path / "file.py"
    path.write_text("x=1\n")
    ctx = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Write",
        {"file_path": str(path)},
        str(tmp_path),
        config=cfg.hook_rules,
    )
    if failure == "snapshot":
        from agentlint.ci_changes import CIScan

        ctx.ci_scan = CIScan(str(tmp_path), None, True)
    result = Engine(cfg, [CliIntegration()]).evaluate(ctx)
    if failure == "nonzero":
        assert result.violations and not result.is_blocking
    elif required:
        assert result.is_blocking
        assert result.violations[0].certainty == Certainty.UNKNOWN
    else:
        assert not result.is_blocking
