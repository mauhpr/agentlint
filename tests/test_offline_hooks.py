"""Exercise real entry points, with the legacy network settings deliberately enabled."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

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


@pytest.mark.parametrize("adapter", ["codex", "claude"])
def test_real_hooks_cannot_reenable_delivery(tmp_path, adapter):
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

    def invoke(*args, **payload):
        result = subprocess.run(
            [sys.executable, "-I", "-c", PROBE, *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            input=json.dumps(payload),
            timeout=20,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert env["AGENTCHUTE_LICENSE_KEY"] not in result.stdout + result.stderr
        return result.stdout

    def event(action, name, command):
        return invoke(
            action,
            "--event",
            name,
            "--adapter",
            adapter,
            "--project-dir",
            str(repo),
            session_id="test-only",
            cwd=str(repo),
            hook_event_name=name,
            tool_name="Bash",
            tool_input={"command": command},
        )

    event("observe", "PostToolUse", "ls")
    assert "deny" not in event("check", "PreToolUse", "ls")
    denied = event("check", "PreToolUse", "cp file.txt another.txt")
    assert "deny" in denied and "no-bash-file-write" in denied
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
