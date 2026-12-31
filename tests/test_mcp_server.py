"""Tests for agentlint MCP server."""

from __future__ import annotations

import json

import pytest
from fastmcp import Client

from agentlint.mcp_server import mcp


@pytest.fixture
async def client(tmp_path, monkeypatch):
    """Create an MCP client connected to the agentlint server."""
    (tmp_path / "agentlint.yml").write_text("packs:\n  - universal\n")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    async with Client(mcp) as c:
        yield c


class TestCheckContent:
    async def test_finds_secret(self, client):
        result = await client.call_tool(
            "check_content",
            {"content": 'API_KEY = "sk_live_abc123def456ghi789"', "file_path": "app.py"},
        )
        violations = json.loads(result.data)
        assert len(violations) > 0
        assert any(v["rule_id"] == "no-secrets" for v in violations)

    async def test_clean_content(self, client):
        result = await client.call_tool(
            "check_content",
            {"content": "def hello():\n    return 'world'\n", "file_path": "app.py"},
        )
        assert json.loads(result.data) == []

    async def test_custom_event(self, client):
        result = await client.call_tool(
            "check_content",
            {
                "content": "x = 1\n" * 600,
                "file_path": "big.py",
                "event": "PostToolUse",
            },
        )
        violations = json.loads(result.data)
        assert any(v["rule_id"] == "max-file-size" for v in violations)

    async def test_respects_config(self, tmp_path, monkeypatch):
        """Disabled rule should not fire."""
        (tmp_path / "agentlint.yml").write_text(
            "packs:\n  - universal\nrules:\n  no-secrets:\n    enabled: false\n"
        )
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        async with Client(mcp) as c:
            result = await c.call_tool(
                "check_content",
                {"content": 'SECRET = "sk_live_abc123def456ghi789"', "file_path": "app.py"},
            )
            violations = json.loads(result.data)
            assert not any(v["rule_id"] == "no-secrets" for v in violations)

    async def test_invalid_event_returns_error(self, client):
        """Invalid event string should return error, not crash."""
        result = await client.call_tool(
            "check_content",
            {"content": "x = 1", "file_path": "app.py", "event": "NotAValidEvent"},
        )
        data = json.loads(result.data)
        assert len(data) == 1
        assert "error" in data[0]

    async def test_bash_tool_name(self, client):
        """tool_name=Bash should check command against Bash rules."""
        result = await client.call_tool(
            "check_content",
            {
                "content": "git push --force origin main",
                "file_path": "",
                "tool_name": "Bash",
            },
        )
        violations = json.loads(result.data)
        assert any("no-force-push" in v["rule_id"] for v in violations)


class TestCheckEvent:
    async def test_generic_event_evaluates_rules(self, client):
        result = await client.call_tool(
            "check_event",
            {
                "event": "pre_tool_use",
                "tool_name": "Write",
                "tool_input": {
                    "file_path": "app.py",
                    "content": 'API_KEY = "sk_live_abc123def456ghi789"',
                },
                "file_content": 'API_KEY = "sk_live_abc123def456ghi789"',
            },
        )

        violations = json.loads(result.data)
        assert any(violation["rule_id"] == "no-secrets" for violation in violations)


class TestListRules:
    async def test_all_rules(self, client):
        result = await client.call_tool("list_rules", {})
        rules = json.loads(result.data)
        assert len(rules) >= 60
        assert all("id" in r and "pack" in r and "severity" in r for r in rules)

    async def test_filter_by_pack(self, client):
        result = await client.call_tool("list_rules", {"pack": "security"})
        rules = json.loads(result.data)
        # 3 + 2 (Phase 19B) + 2 (Phase 19C)
        assert len(rules) == 7
        assert all(r["pack"] == "security" for r in rules)


class TestGetConfig:
    async def test_returns_structure(self, client):
        result = await client.call_tool("get_config", {})
        config = json.loads(result.data)
        assert "severity" in config
        assert "packs" in config
        assert "universal" in config["packs"]


class TestGetSession:
    async def test_returns_current_session(self, client, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path))
        monkeypatch.setenv("CLAUDE_SESSION_ID", "test-mcp-session")

        result = await client.call_tool("get_session", {})

        assert json.loads(result.data) == {}


class TestWithCustomRules:
    async def test_check_content_with_custom_rules(self, tmp_path, monkeypatch):
        """check_content should evaluate custom rules when custom_rules_dir is set."""
        rules_dir = tmp_path / "rules"
        rules_dir.mkdir()
        (rules_dir / "my_rule.py").write_text(
            "from agentlint.models import Rule, RuleContext, Violation, HookEvent, Severity\n"
            "\n"
            "class AlwaysWarn(Rule):\n"
            "    id = 'custom-always-warn'\n"
            "    description = 'Always warns'\n"
            "    severity = Severity.WARNING\n"
            "    events = [HookEvent.PRE_TOOL_USE]\n"
            "    pack = 'universal'\n"
            "\n"
            "    def evaluate(self, context):\n"
            "        return [Violation(rule_id=self.id, message='custom fired', severity=self.severity)]\n"
        )
        (tmp_path / "agentlint.yml").write_text("packs:\n  - universal\ncustom_rules_dir: rules/\n")
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        async with Client(mcp) as c:
            result = await c.call_tool(
                "check_content",
                {"content": "x = 1", "file_path": "app.py"},
            )
            violations = json.loads(result.data)
            assert any(v["rule_id"] == "custom-always-warn" for v in violations)

    async def test_list_rules_includes_custom(self, tmp_path, monkeypatch):
        """list_rules should include custom rules."""
        rules_dir = tmp_path / "rules"
        rules_dir.mkdir()
        (rules_dir / "my_rule.py").write_text(
            "from agentlint.models import Rule, RuleContext, Violation, HookEvent, Severity\n"
            "\n"
            "class MyRule(Rule):\n"
            "    id = 'custom-test-rule'\n"
            "    description = 'Test rule'\n"
            "    severity = Severity.INFO\n"
            "    events = [HookEvent.PRE_TOOL_USE]\n"
            "    pack = 'mypack'\n"
            "\n"
            "    def evaluate(self, context):\n"
            "        return []\n"
        )
        (tmp_path / "agentlint.yml").write_text(
            "packs:\n  - universal\n  - mypack\ncustom_rules_dir: rules/\n"
        )
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        async with Client(mcp) as c:
            result = await c.call_tool("list_rules", {})
            rules = json.loads(result.data)
            assert any(r["id"] == "custom-test-rule" for r in rules)


class TestMonorepoMCP:
    async def test_check_content_resolves_project_packs(self, tmp_path, monkeypatch):
        """MCP check_content should use project-specific packs."""
        (tmp_path / "agentlint.yml").write_text(
            "packs:\n  - universal\nprojects:\n  backend/:\n    packs: [universal, python]\n"
        )
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
        (tmp_path / "backend").mkdir()
        async with Client(mcp) as c:
            result = await c.call_tool(
                "check_content",
                {
                    "content": "try:\n    pass\nexcept:\n    pass\n",
                    "file_path": str(tmp_path / "backend" / "app.py"),
                },
            )
            violations = json.loads(result.data)
            assert any(v["rule_id"] == "no-bare-except" for v in violations)


class TestSuppressRule:
    async def test_suppress_rule_tool(self, client, monkeypatch, tmp_path):
        monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path))
        monkeypatch.setenv("CLAUDE_SESSION_ID", "test-mcp-suppress")
        result = await client.call_tool("suppress_rule", {"rule_id": "drift-detector"})
        data = json.loads(result.data)
        assert data["suppressed"] == "drift-detector"
        assert data["total_suppressed"] == 1

    async def test_suppress_rule_idempotent(self, client, monkeypatch, tmp_path):
        monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path))
        monkeypatch.setenv("CLAUDE_SESSION_ID", "test-mcp-suppress-idem")
        await client.call_tool("suppress_rule", {"rule_id": "drift-detector"})
        result = await client.call_tool("suppress_rule", {"rule_id": "drift-detector"})
        data = json.loads(result.data)
        assert data["total_suppressed"] == 1


class TestResources:
    async def test_rules_resource(self, client):
        result = await client.read_resource("agentlint://rules")
        assert len(result) > 0
        # Resource returns TextResourceContents; parse the text
        text = result[0].text if hasattr(result[0], "text") else str(result[0])
        rules = json.loads(text)
        assert len(rules) >= 60

    async def test_config_resource(self, client):
        result = await client.read_resource("agentlint://config")
        assert len(result) > 0
        text = result[0].text if hasattr(result[0], "text") else str(result[0])
        config = json.loads(text)
        assert "packs" in config

    async def test_session_resource(self, client, tmp_path, monkeypatch):
        monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path))
        monkeypatch.setenv("CLAUDE_SESSION_ID", "test-mcp-session-resource")

        result = await client.read_resource("agentlint://session")

        text = result[0].text if hasattr(result[0], "text") else str(result[0])
        assert json.loads(text) == {}


def test_run_starts_fastmcp(monkeypatch):
    from agentlint import mcp_server

    calls = []
    monkeypatch.setattr(mcp_server.mcp, "run", lambda **kwargs: calls.append(kwargs))

    mcp_server.run()

    assert calls == [{"transport": "stdio", "show_banner": False}]


class TestViolationSchemaContract:
    """v1.7.0 — Violation dicts from check_content contain all documented fields."""

    REQUIRED_FIELDS = {"rule_id", "message", "severity", "file_path", "line", "suggestion"}

    async def test_violation_dict_has_all_documented_fields(self, client):
        """Every violation dict returned by check_content must include all 6 documented fields."""
        result = await client.call_tool(
            "check_content",
            {"content": 'API_KEY = "sk_live_abc123def456ghi789"', "file_path": "app.py"},
        )
        violations = json.loads(result.data)
        assert len(violations) > 0, "Expected at least one violation for schema check"
        for v in violations:
            missing = self.REQUIRED_FIELDS - set(v.keys())
            assert not missing, f"Violation missing fields {missing}: {v}"


class TestCheckPatch:
    async def test_ambiguous_patch_is_located(self, client, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\ny = 2\nx = 1\n")
        patch = "*** Begin Patch\n*** Update File: mod.py\n@@\n-x = 1\n+x = 3\n*** End Patch"
        result = await client.call_tool("check_patch", {"patch": patch})
        data = json.loads(result.data)
        assert data["decision"] == "deny"
        [v] = data["violations"]
        assert (v["file_path"], v["line"]) == ("mod.py", 1)
        assert "lines 1, 3" in v["message"]
        assert (tmp_path / "mod.py").read_text() == "x = 1\ny = 2\nx = 1\n"

    async def test_clean_patch_allowed(self, client, tmp_path):
        (tmp_path / "mod.py").write_text("x = 1\n")
        patch = "*** Begin Patch\n*** Update File: mod.py\n@@\n-x = 1\n+x = 2\n*** End Patch"
        data = json.loads((await client.call_tool("check_patch", {"patch": patch})).data)
        assert data == {"decision": "allow", "violations": []}


class TestPatchCoverage:
    @pytest.mark.parametrize("policy", ["packs: [missing-pack]\n", "packs: [invalid\n"])
    async def test_absent_or_malformed_policy_is_never_approval(self, client, tmp_path, policy):
        (tmp_path / "agentlint.yml").write_text(policy)
        patch = "*** Begin Patch\n*** Add File: new.py\n+x = 1\n*** End Patch"
        data = json.loads((await client.call_tool("check_patch", {"patch": patch})).data)
        assert data["decision"] == "incomplete"
        assert data["error"] and "missing-pack" not in data["error"]
        assert not (tmp_path / "new.py").exists()

    @pytest.mark.parametrize("blocked", [False, True])
    @pytest.mark.parametrize("relative", [False, True])
    async def test_patch_gaps_and_deny_match_cli(
        self, client, tmp_path, monkeypatch, blocked, relative
    ):
        from click.testing import CliRunner

        from agentlint.cli import main

        (tmp_path / "sub").mkdir()
        (tmp_path / "agentlint.yml").write_text(
            "packs: [universal]\nrules:\n  ignore_paths: [sub/omitted.py]\n"
        )
        # The CLI can be invoked from a different folder with a same-named subdirectory.
        (tmp_path / "tools" / "sub").mkdir(parents=True)
        monkeypatch.chdir(tmp_path / "tools")
        other = ".env" if blocked else "ok.py"
        patch = (
            "*** Begin Patch\n*** Add File: omitted.py\n+x = 1\n"
            f"*** Add File: {other}\n+# sample\n*** End Patch"
        )
        args = {"patch": patch, "cwd": "sub"}
        data = json.loads((await client.call_tool("check_patch", args)).data)
        result = CliRunner().invoke(
            main,
            [
                "check-patch",
                "--json",
                "--project-dir",
                str(tmp_path),
                "--cwd",
                "sub" if relative else str(tmp_path / "sub"),
            ],
            input=patch,
        )
        assert result.exit_code == (1 if blocked else 2)
        report = json.loads(result.stdout)
        assert data["decision"] == report["decision"]
        assert data["analysis_diagnostics"] == report["analysis_diagnostics"]
        assert data["analysis_diagnostics"][0]["file_path"].endswith("sub/omitted.py")
        assert not list((tmp_path / "sub").iterdir())

    @pytest.mark.parametrize("cwd", ["", "missing", "missing/..", "agentlint.yml"])
    async def test_patch_requires_an_existing_directory(self, client, tmp_path, cwd):
        from click.testing import CliRunner

        from agentlint.cli import main

        patch = "*** Begin Patch\n*** Add File: ok.py\n+x = 1\n*** End Patch"
        args = {"patch": patch, "cwd": cwd}
        data = json.loads((await client.call_tool("check_patch", args)).data)
        assert data["decision"] == "incomplete"
        result = CliRunner().invoke(
            main,
            ["check-patch", "--json", "--project-dir", str(tmp_path), "--cwd", cwd],
            input=patch,
        )
        assert result.exit_code == 2 and not result.stdout
        assert "directory" in result.stderr

    async def test_patch_uses_the_physical_directory_like_the_hook(self, client, tmp_path):
        from tests.test_decision_contract import proposal

        (tmp_path / "sub" / "child").mkdir(parents=True)
        (tmp_path / "link").symlink_to(tmp_path / "sub" / "child", target_is_directory=True)
        (tmp_path / "agentlint.yml").write_text("rules:\n  ignore_paths: [sub/omitted.py]\n")
        patch = "*** Begin Patch\n*** Add File: omitted.py\n+x = 1\n*** End Patch"
        args = {"patch": patch, "cwd": "link/.."}
        data = json.loads((await client.call_tool("check_patch", args)).data)
        raw = {"tool_name": "apply_patch", "tool_input": {"command": patch}, "cwd": args["cwd"]}
        response = proposal(tmp_path, raw, adapter="codex", event="PreToolUse", code=2)
        assert data["decision"] == json.loads(response.stdout)["decision"] == "incomplete"
        assert data["analysis_diagnostics"][0]["file_path"].endswith("sub/omitted.py")

    @pytest.mark.parametrize("exists", [True, False])
    async def test_project_root_is_checked_before_collapsing_parents(
        self, client, tmp_path, monkeypatch, exists
    ):
        from click.testing import CliRunner

        from agentlint.cli import main
        from tests.test_decision_contract import proposal

        (tmp_path / "sub" / "child").mkdir(parents=True)
        (tmp_path / "sub" / "agentlint.yml").write_text("rules:\n  ignore_paths: [omitted.py]\n")
        if exists:
            (tmp_path / "link").symlink_to(tmp_path / "sub" / "child", target_is_directory=True)
        project = tmp_path / "link" / ".."
        monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(project))
        raw = {
            "tool_name": "Write",
            "tool_input": {"file_path": "omitted.py", "content": "x = 1\n"},
        }
        patch = "*** Begin Patch\n*** Add File: omitted.py\n+x = 1\n*** End Patch"
        mcp = json.loads((await client.call_tool("check_patch", {"patch": patch})).data)
        assert mcp["decision"] == "incomplete"
        check = proposal(project, raw, code=2)
        preview = CliRunner().invoke(
            main, ["check-patch", "--json", "--project-dir", str(project)], input=patch
        )
        assert preview.exit_code == 2
        for result in [check, preview]:
            if exists:
                report = json.loads(result.stdout)
                assert report["decision"] == mcp["decision"]
                assert report["analysis_diagnostics"] == mcp["analysis_diagnostics"]
            else:
                assert not result.stdout and "directory" in result.stderr


@pytest.mark.parametrize("method", ["check_content", "check_event"])
async def test_unchecked_content_is_never_an_empty_success(client, tmp_path, method):
    (tmp_path / "agentlint.yml").write_text("rules:\n  ignore_paths: [omitted.py]\n")
    inputs = {"file_path": "omitted.py", "content": "x = 1\n"}
    args = (
        inputs
        if method == "check_content"
        else {"event": "pre_tool_use", "tool_name": "Write", "tool_input": inputs}
    )
    gaps = json.loads((await client.call_tool(method, args)).data)
    assert len(gaps) == 1
    assert gaps[0]["certainty"] == "unknown"
    assert "No applicable policy checks" in gaps[0]["message"]
    assert gaps[0]["file_path"].endswith("omitted.py")


async def test_failed_shell_rule_has_explicit_mcp_uncertainty(client, tmp_path, monkeypatch):
    from agentlint.packs.security.no_bash_file_write import NoBashFileWrite

    def fail(self, context):
        raise RuntimeError("sensitive example")

    (tmp_path / "agentlint.yml").write_text("packs: [universal, security]\n")
    monkeypatch.setattr(NoBashFileWrite, "evaluate", fail)
    args = {"content": "cp input.txt file.txt", "file_path": "", "tool_name": "Bash"}
    data = json.loads((await client.call_tool("check_content", args)).data)
    assert any(
        "no-bash-file-write" in v["message"] and v["certainty"] == "unknown" for v in data
    ), data
    assert "sensitive example" not in json.dumps(data)


async def test_missing_cached_requirements_cannot_pass_mcp(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "policy.json").write_text('{"required_packs": [{"id": "private-marker"}]}')
    inputs = {"file_path": "clean.py", "content": "pass"}
    for method, args in (
        ("check_patch", {"patch": "*** Begin Patch\n*** Add File: clean.py\n+pass\n*** End Patch"}),
        ("check_content", inputs),
        ("check_event", {"tool_name": "Write", "event": "pre_tool_use", "tool_input": inputs}),
    ):
        data = json.loads((await client.call_tool(method, args)).data)
        assert "private-marker" not in json.dumps(data)
        if method == "check_patch":
            assert data["decision"] == "incomplete"
        else:
            assert data[0]["certainty"] == "unknown"


async def test_patch_preview_uses_the_normal_approval_audit(client, tmp_path, monkeypatch):
    from agentlint.approvals import create_grant

    audit = tmp_path / "test-audit.jsonl"
    monkeypatch.setenv("AGENTLINT_APPROVALS_FILE", str(tmp_path / "test-grants.jsonl"))
    monkeypatch.setenv("AGENTLINT_APPROVAL_AUDIT_FILE", str(audit))
    create_grant("cicd-edit", repository=str(tmp_path), reason="isolated preview test")
    target = ".github/workflows/demo.yml"
    patch = f"*** Begin Patch\n*** Add File: {target}\n+name: demo\n*** End Patch"
    data = json.loads((await client.call_tool("check_patch", {"patch": patch})).data)
    assert data["decision"] == "allow"
    assert not (tmp_path / target).exists()
    assert json.loads(audit.read_text())["rule_id"] == "cicd-pipeline-guard"
