"""Native hook decisions and synthetic replays. Never run the shell commands."""

from __future__ import annotations

import hashlib
import json
import re
import stat

import pytest
from click.testing import CliRunner

from agentlint import __version__
from agentlint.cli import main


def check(root, adapter, payload, *extra):
    (root / "agentlint.yml").write_text("packs: [universal, security]\n")
    result = CliRunner().invoke(
        main,
        [
            "check",
            "--event",
            "PreToolUse",
            "--adapter",
            adapter,
            "--project-dir",
            str(root),
            *extra,
        ],
        input=json.dumps(payload),
    )
    assert result.exit_code == 0, (result.exception, result.output)
    return json.loads(result.stdout or "{}").get("hookSpecificOutput", {})


def shell(adapter, command):
    if adapter == "codex":
        return {"tool_name": "exec_command", "tool_input": {"cmd": command}}
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize("adapter", ["codex", "claude"])
def test_substitution_diagnostic_uses_position_and_omits_arguments(tmp_path, adapter):
    read = """python3 -c 'print(open("private-guide").read())'"""
    check_head = 'test "$(git rev-parse HEAD)" = expected'
    assert check(tmp_path, adapter, shell(adapter, read + "\n" + check_head)) == {}

    path = tmp_path / "diagnostic.json"
    payload = shell(adapter, read + '\ntest "$(helper private-argument)" = expected')
    fields = check(tmp_path, adapter, payload, "--diagnostic-bundle", str(path), "--replay-sample")
    assert fields["permissionDecision"] == "deny"
    reason = fields["permissionDecisionReason"]
    assert "command substitution" in reason and "line 2, column 7" in reason
    assert "private-" not in reason + path.read_text()
    assert json.loads(path.read_text())["replay_sample"]["status"] == "unavailable"


@pytest.mark.parametrize("adapter", ["codex", "claude"])
def test_denial_and_bundle_share_source_and_decision_id(tmp_path, adapter):
    command = "printf '%s' 'private-customer-text' > output.txt"
    payload = shell(adapter, command)
    path = tmp_path / "diagnostic.json"
    fields = check(tmp_path, adapter, payload, "--diagnostic-bundle", str(path))
    assert set(fields) == {"hookEventName", "permissionDecision", "permissionDecisionReason"}
    assert fields["permissionDecision"] == "deny"
    reason = fields["permissionDecisionReason"]
    assert "[no-bash-file-write]" in reason and "private-customer-text" not in reason
    bundle = json.loads(path.read_text())
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert bundle["adapter"] == adapter and bundle["agentlint_version"] == __version__
    assert bundle["tool_name"] == "Bash"
    assert bundle["input_sha256"] == hashlib.sha256(command.encode()).hexdigest()
    assert bundle["decision"] == "deny"
    assert re.fullmatch("[0-9a-f]{12}", bundle["decision_id"])
    assert f"AgentLint {__version__} · {adapter} · decision {bundle['decision_id']}" in reason
    assert "replay_sample" not in bundle
    assert "private-customer-text" not in path.read_text()
    plain = check(tmp_path, adapter, payload)
    assert f"AgentLint {__version__} · {adapter}" in plain["permissionDecisionReason"]
    assert check(tmp_path, adapter, shell(adapter, "head example.txt")) == {}


@pytest.mark.parametrize("adapter", ["codex", "claude"])
@pytest.mark.parametrize(
    "command,marker,denied",
    [
        (
            "sed -n '1,5p' /private/demo; rg -n -i 'private-query' /private/example; cat /private/{one,two}.txt; head -14 /private/log",
            "{",
            False,
        ),
        ("sed -n '1p' /private/input | grep -i 'private-query'", "|", False),
        ("sed -n '1p' /private/input\nrg -i 'private-query' /private/data", "\n", False),
        ("sed -i 's/private/from/' /private/input.txt", "-i", True),
        ("echo 'private-text' >&2; exit 1", ">&2", False),
        ("echo 'private-text' >&2 && printf data > /private/result", "&&", True),
        ("printf '%s' 'private-token' > /private/.env", ".env", True),
        ("awk 'NR > 7 {print $1}' /private/sample", ">", False),
        ("""awk '{if ($1 > 7) print $2 >> "/private/result"}' /private/input""", ">>", True),
    ],
)
def test_opt_in_replay_is_synthetic_and_preserves_decision(
    tmp_path, adapter, command, marker, denied
):
    path = tmp_path / "bundle.json"
    payload = shell(adapter, command)
    payload.update(prompt="prompt-sentinel", session_id="private-session", agent_id="private-agent")
    payload["tool_input"].update(extra="token-sentinel")
    fields = check(tmp_path, adapter, payload, "--diagnostic-bundle", str(path), "--replay-sample")
    assert (fields.get("permissionDecision") == "deny") == denied
    text = path.read_text()
    assert all(value not in text for value in ("private", "sentinel", "from/", str(tmp_path)))
    bundle = json.loads(text)
    sample = bundle["replay_sample"]
    assert sample["status"] == "partial" and sample["reason"]
    assert marker in next(iter(sample["payload"]["tool_input"].values()))
    assert sample["payload"]["tool_name"] == payload["tool_name"]
    replay = check(tmp_path, adapter, sample["payload"])
    assert (replay.get("permissionDecision") == "deny") == denied
    for rule in ("no-bash-file-write", "no-env-commit"):
        assert (rule in str(fields)) == (rule in str(replay))
    assert not (tmp_path / "output.txt").exists()


@pytest.mark.parametrize(
    "command",
    [
        "curl -H 'Authorization: Bearer private-token' https://private.invalid",
        "python -c 'print(\"private-text\")'",
        'echo "$private_value" > private-path',
        'cat "${private_file}" | grep -E "=>" > private-path',
        "env PRIVATE_TEST_KEY=$(printenv private_name) pytest",
        "echo private > $(complex command)",
        "awk -f private-file input",
        "echo private | unknown-tool",
        "echo private 9999>&2",
        "echo private;" * 33,
    ],
)
def test_unsupported_syntax_omits_replay_payload(tmp_path, command):
    bundle = tmp_path / "diagnostic.json"
    check(
        tmp_path,
        "codex",
        shell("codex", command),
        "--diagnostic-bundle",
        str(bundle),
        "--replay-sample",
    )
    assert "private" not in bundle.read_text()
    replay = json.loads(bundle.read_text())["replay_sample"]
    assert replay["status"] == "unavailable" and "payload" not in replay


def test_replay_needs_explicit_destination():
    result = CliRunner().invoke(main, ["check", "--event", "PreToolUse", "--replay-sample"])
    assert result.exit_code == 2 and "requires --diagnostic-bundle" in result.output


def test_diagnostic_is_private_and_does_not_write_through_symlink(tmp_path):
    original = tmp_path / "original"
    original.write_text("unchanged")
    bundle = tmp_path / "link"
    bundle.symlink_to(original)
    check(tmp_path, "claude", shell("claude", "echo hello"), "--diagnostic-bundle", str(bundle))
    assert not bundle.is_symlink()
    assert original.read_text() == "unchanged"
    assert stat.S_IMODE(bundle.stat().st_mode) == 0o600


def test_other_protocol_fields_and_invalid_output_are_preserved():
    from agentlint.diagnostics import label_denial

    for invalid in ("invalid", "null", "[]"):
        assert label_denial(invalid, "codex", "1", "abc") == invalid
    data = json.loads(label_denial('{"violations": [], "blocked": true}', "generic", "1", "abc"))
    assert data["adapter"] == "generic" and data["decision_id"] == "abc" and data["blocked"]
    cursor = '{"permission":"deny","agent_message":"rule","user_message":"denied"}'
    denial = json.loads(label_denial(cursor, "cursor", "1", "abc"))
    assert set(denial) == set(json.loads(cursor)) and denial["permission"] == "deny"
    assert all("cursor · decision abc" in denial[key] for key in ("user_message", "agent_message"))


@pytest.mark.parametrize(
    "command,expected",
    [
        ("tee /private/person/.env.production", "tee example/.env"),
        ("tee", "tee"),
        ("cp /private/one /private/two", "cp input.txt output.txt"),
        ("sed -n 'w /private/output' /private/input", "sed -n 'w output.txt' input.txt"),
        ('echo "private" > /dev/null', 'echo "sample" > /dev/null'),
        (
            """awk '{print > "/private/.env"}' /private/input""",
            "awk 'NR > 1 {print $1 > \"example/.env\"}' input.tsv",
        ),
    ],
)
def test_synthetic_examples_never_copy_arguments(command, expected):
    from agentlint.shell_sample import synthetic_sample

    assert synthetic_sample(command, "codex", "PreToolUse", "Bash")["payload"] == shell(
        "codex", expected
    )
    assert synthetic_sample(command, "claude", "PostToolUse", "Bash")["status"] == "unavailable"


@pytest.mark.parametrize("adapter", ["codex", "claude"])
def test_repeated_actual_writes_do_not_turn_into_notices(tmp_path, adapter):
    payload = shell(adapter, "printf 'data' > application.py")
    payload["session_id"] = "single-session"
    for _ in range(12):
        decision = check(tmp_path, adapter, payload)
        assert decision.get("permissionDecision") == "deny"
        assert "[no-bash-file-write]" in decision["permissionDecisionReason"]
    assert not (tmp_path / "application.py").exists()
