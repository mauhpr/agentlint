"""Exercise real entry points, with the legacy network settings deliberately enabled."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from tests.adapter_cases import SHELL_CASES

# Install before importing the CLI. A caught exception must still fail the test.
PROBE = """
import sys

attempts = []

def audit(name, args):
    if name == 'subprocess.Popen' and args[0] == 'git':
        return
    if name.startswith('socket.') or name in ('subprocess.Popen', 'os.system', 'os.exec'):
        attempts.append(name)
        raise RuntimeError(name)

sys.addaudithook(audit)
from agentlint.entry import main

try:
    main()
finally:
    if attempts:
        raise AssertionError(attempts)
    if sys.argv[1] == 'observe':
        assert 'agentlint.cli' not in sys.modules
        assert 'agentlint.engine' not in sys.modules
        assert 'agentlint.runner_results' not in sys.modules
        assert 'agentlint.evidence' not in sys.modules
    assert 'requests' not in sys.modules
    assert 'httpx' not in sys.modules
"""


@pytest.mark.parametrize("adapter,before,tool", SHELL_CASES)
def test_real_hooks_cannot_reenable_delivery(tmp_path, adapter, before, tool):
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "AGENTCHUTE_ENABLED": "true",
        "AGENTCHUTE_LICENSE_KEY": "ac_team_test_disabled",
        "AGENTCHUTE_API_URL": "https://example.invalid/v1",
        "AGENTLINT_AGENTCHUTE_QUEUE_DIR": str(tmp_path / "events"),
        "AGENTLINT_AGENTCHUTE_CREDENTIALS_FILE": str(tmp_path / "credentials.json"),
    }
    (tmp_path / "credentials.json").write_text(
        json.dumps({"license_key": env["AGENTCHUTE_LICENSE_KEY"], "enabled": True})
    )
    repo = tmp_path / "project"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    (repo / "agentlint.yml").write_text(
        "agentchute:\n  enabled: true\npacks: [universal, quality, security]\n"
    )

    def invoke(*args, expected=0, **payload):
        result = subprocess.run(
            [sys.executable, "-I", "-c", PROBE, *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            input=json.dumps(payload),
            timeout=20,
        )
        assert result.returncode == expected, result.stdout + result.stderr
        assert "Traceback" not in result.stderr, result.stderr
        assert env["AGENTCHUTE_LICENSE_KEY"] not in result.stdout + result.stderr
        return result.stdout

    def event(action, name, command, expected=0):
        return invoke(
            action,
            "--event",
            name,
            "--adapter",
            adapter,
            "--project-dir",
            str(repo),
            expected=expected,
            session_id="test-only",
            cwd=str(repo),
            hook_event_name=name,
            tool_name=tool,
            tool_input={"command": command},
        )

    assert "no-bash-file-write" not in event("check", before, "ls")
    # Assert the integrator's native denial contract independently of the formatter.
    if adapter in {"generic", "mcp", "openai"}:
        expected = 1
    elif adapter in {"cursor", "gemini"}:
        expected = 2
    else:
        expected = 0
    denied = event("check", before, "cp file.txt another.txt", expected)
    assert "no-bash-file-write" in denied
    data = json.loads(denied)
    if expected == 1:
        assert data["blocked"] is True
    elif adapter == "cursor":
        assert data["permission"] == "deny"
    elif adapter == "gemini":
        assert data["decision"] == "deny"
    else:
        assert data["hookSpecificOutput"]["permissionDecision"] == "deny"
    if adapter in {"codex", "claude"}:
        event("observe", "PostToolUse", "ls")
        event("check", "PostToolUse", "ls")
        event("check", "Stop", "ls")
        invoke("ci", "--staged", "--format", "json")
    assert not (tmp_path / "events").exists()


def test_lazy_entry_point_still_lists_and_resolves_all_commands():
    from click.testing import CliRunner

    from agentlint.entry import main

    runner = CliRunner()
    help_text = runner.invoke(main, ["--help"])
    assert help_text.exit_code == 0
    assert "observe" in help_text.output and "check" in help_text.output
    assert "impact" in help_text.output and "verify" in help_text.output
    unknown = runner.invoke(main, ["removed-command"])
    assert unknown.exit_code == 2
    assert "No such command" in unknown.output


def test_mcp_server_and_preview_make_no_network_requests(tmp_path):
    # Async transports can create a local socket pair. Prohibit resolution and
    # network activity before the first server import, including caught attempts.
    probe = r"""
import sys

attempts = []

def audit(event, args):
    # urllib3 tests IPv6 capability at import by binding the loopback address.
    if event == "socket.bind" and args[1] == ("::1", 0):
        return
    if event.startswith("socket.") and event != "socket.__new__":
        attempts.append(event)
        raise RuntimeError(event)

sys.addaudithook(audit)
import asyncio
import json

from agentlint.mcp_server import mcp
from fastmcp import Client

async def main():
    async with Client(mcp) as client:
        response = await client.call_tool("check_patch", {
            "patch": "*** Begin Patch\n*** Add File: demo.py\n+x = 1\n*** End Patch",
        })
        assert json.loads(response.data)["decision"] == "allow", response

asyncio.run(main())
assert "agentlint.cli" not in sys.modules
assert not attempts, attempts
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe],
        cwd=tmp_path,
        env={
            "HOME": str(tmp_path),
            "PATH": os.environ["PATH"],
            "AGENTCHUTE_ENABLED": "true",
            "AGENTCHUTE_LICENSE_KEY": "ac_team_test_disabled",
            "AGENTCHUTE_API_URL": "https://example.invalid/v1",
        },
        text=True,
        capture_output=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert not (tmp_path / "demo.py").exists()
