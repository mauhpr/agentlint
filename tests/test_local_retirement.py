"""An offline upgrade must not send events, disarm policy or alter unrelated files."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint.agentchute import policy, queue, settings
from agentlint.cli import main

START = "# >>> agentlint agentchute >>>"
END = "# <<< agentlint agentchute <<<"


def cli(*args: str, code: int = 0):
    result = CliRunner().invoke(main, list(args))
    assert result.exit_code == code, (result.output, result.exception)
    return result.output


def test_clean_install_has_no_remote_prompts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for args in (["--help"], ["status"], ["status", "--summary"], ["policy", "status"]):
        output = cli(*args).lower()
        assert "agentchute" not in output
        assert "credential" not in output
    assert not settings.local_credentials_path().exists()
    assert not queue._queue_root().exists()
    assert not policy._policy_root().exists()


@pytest.mark.parametrize(
    "args",
    [
        ["login"],
        ["sync"],
        ["agentchute", "flush"],
        ["agentchute", "refresh"],
        ["env", "install"],
        ["queue", "flush"],
        ["policy", "refresh"],
    ],
)
def test_old_commands_never_send_or_redirect_to_the_retired_tool(args, monkeypatch):
    monkeypatch.setenv("AGENTCHUTE_ENABLED", "true")
    monkeypatch.setenv("AGENTCHUTE_API_URL", "https://example.invalid")
    output = cli(*args, code=1)
    assert "No data was sent" in output and "policy status" in output
    assert "integrations/" not in output and "http" not in output


@pytest.mark.parametrize(
    "data",
    [
        b"\n  export KEEP=1  \n\n",
        f"echo '{START}'\necho '{END}'\n".encode(),
    ],
)
def test_profile_without_a_managed_block_is_never_written(tmp_path, data):
    path = tmp_path / "profile"
    path.write_bytes(data)
    before = path.stat()
    cli("env", "remove", "--profile", str(path))
    assert path.read_bytes() == data
    assert path.stat().st_mtime_ns == before.st_mtime_ns


@pytest.mark.parametrize("sep", ["\n", "\r\n"])
def test_remove_only_exact_managed_lines(tmp_path, sep):
    profile = tmp_path / "profile"
    block = f"{START}{sep}export AGENTCHUTE_ENABLED=true{sep}{END}{sep}"
    contents = f"  # keep me  {sep}{sep}{block}# second{sep}{block}export KEEP=1  "
    profile.write_bytes(contents.encode())
    profile.chmod(0o640)
    cli("env", "remove", "--profile", str(profile))
    assert profile.read_bytes() == contents.replace(block, "").encode()
    assert stat.S_IMODE(profile.stat().st_mode) == 0o640


@pytest.mark.parametrize("broken", [START, END, START + "\n" + START + "\n" + END])
def test_partial_markers_leave_profile_intact(tmp_path, broken):
    path = tmp_path / "profile"
    data = broken + "\nexport KEEP=1\n"
    path.write_text(data)
    cli("env", "remove", "--profile", str(path), code=1)
    assert path.read_text() == data


def test_profile_io_error_keeps_previous_bytes(tmp_path, monkeypatch):
    profile = tmp_path / "profile"
    data = f"{START}\n{END}\nkeep\n"
    profile.write_text(data)

    def full(*args):
        raise OSError(28, "disk full")

    monkeypatch.setattr(os, "replace", full)
    cli("env", "remove", "--profile", str(profile), code=1)
    assert profile.read_text() == data
    assert sorted(tmp_path.iterdir()) == [profile]


def test_profile_link_is_not_replaced(tmp_path):
    path = tmp_path / "profile"
    data = f"{START}\n{END}\nkeep\n"
    path.write_text(data)
    link = tmp_path / "link"
    link.symlink_to(path)
    cli("env", "remove", "--profile", str(link), code=1)
    assert link.is_symlink() and path.read_text() == data


@pytest.mark.parametrize(
    "cursor",
    [
        "null",
        "{}",
        "bad",
        '{"offset":true}',
        '{"offset":1,"offset":0}',
        '{"offset":-1}',
        '{"offset":2}',
    ],
)
def test_damaged_cursor_never_certifies_or_discards_events(cursor):
    queue._queue_root().mkdir(parents=True)
    queue._queue_path().write_text("{}\n")
    queue._cursor_path().write_text(cursor)
    assert queue.queue_status()["pending"] is None
    cli("queue", "discard-pending", "--yes", code=1)
    assert queue._cursor_path().read_text() == cursor


def test_queue_summary_is_bounded_and_redacted():
    queue._queue_root().mkdir(parents=True)
    label = "private-marker"
    queue._queue_path().write_text(
        "\n".join(
            [
                "bad",
                "null",
                "[]",
                json.dumps(
                    {
                        "line_offset": label,
                        "session_key": label,
                        "event": {"event": label, "tool_name": label, "violations": label},
                    }
                ),
            ]
        )
    )
    assert label not in cli("queue", "inspect")
    cli("queue", "inspect", "--last", "0", code=2)


def test_queue_locked_and_bad_encoding_are_preserved():
    queue._queue_root().mkdir(parents=True)
    queue._queue_path().write_bytes(b"\xff")
    for args in (["status"], ["inspect"], ["discard-pending", "--yes"]):
        assert "Cannot read legacy queue" in cli("queue", *args, code=1)
    assert queue.queue_status()["pending"] is None and not queue._cursor_path().exists()
    assert queue._queue_path().read_bytes() == b"\xff"
    queue._queue_path().write_text("{}\n")
    with queue.cursor_lock():
        cli("queue", "discard-pending", "--yes", code=1)
    assert not queue._cursor_path().exists()


def test_broken_policy_is_diagnosed_without_metadata_writes():
    policy._policy_root().mkdir(parents=True)
    policy._policy_path().write_text("{{")
    assert policy.policy_status()["error"]
    assert policy.policy_diagnostics()["error"]
    assert not policy._meta_path().exists()
    policy._policy_path().write_text('{"version":3}')
    assert policy.policy_status()["error"] is None


def test_repository_has_no_delivery_client():
    root = Path(__file__).resolve().parents[1]
    assert not any((root / "integrations" / "agentchute").glob("*.py"))
    for obsolete in ("save_local_credentials", "get_api_url", "DEFAULT_API_URL"):
        assert not hasattr(settings, obsolete)


def test_changed_backlog_is_not_discarded(monkeypatch):
    queue._queue_root().mkdir(parents=True)
    path = queue._queue_path()
    path.write_text("{}\n")

    def confirm(*args, **kwargs):
        path.write_text("{}\n{}\n")
        return True

    monkeypatch.setattr("click.confirm", confirm)
    assert "changed" in cli("queue", "discard-pending", code=1)
    assert not queue._cursor_path().exists()
    assert queue.queue_status()["pending"] == 2


def test_queue_offsets_are_physical_lines_and_metadata_is_safe():
    queue._queue_root().mkdir(parents=True)
    contents = '{}\n\n{"queued_at":1}\u2028\n'
    queue._queue_path().write_text(contents)
    queue._cursor_path().write_text('{"offset":1}')
    queue._health_path().write_text(
        '{"last_http_status": [], "last_error_at": "private-marker", "last_outcome": "private-marker", "last_success_at": 1e999}'
    )
    queue._retry_path().write_text('{"failures": "private-marker", "next_attempt_at": 1e999}')
    status = queue.queue_status()
    assert status["pending"] == 2
    assert "private-marker" not in json.dumps(status, allow_nan=False)
    cli("queue", "discard-pending", "--yes")
    assert queue.queue_status()["pending"] == 0
    assert queue._queue_path().read_text() == contents


@pytest.mark.parametrize(
    "overrides",
    [
        {"source": "manual"},
        {"tool": ["Bash"]},
        {"tool": " "},
        {"tool": " Bash"},
        {"event": False},
        {"locked": "false"},
        {"enabled": 1},
    ],
)
def test_invalid_rule_never_claims_enforcement(overrides):
    rule = {
        "id": "guard",
        "match": {"field": "command", "operator": "contains", "value": "private-marker"},
    }
    policy._policy_root().mkdir(parents=True)
    policy._policy_path().write_text(json.dumps({"rules": [rule | overrides]}))
    data = policy.policy_diagnostics()
    assert data["error"] and not data["cached_rules_enforced"] and not data["active_rule_ids"]
    assert "private-marker" not in data["error"]
    assert not policy._meta_path().exists()


def test_duplicate_policy_keys_are_not_silently_overwritten():
    policy._policy_root().mkdir(parents=True)
    policy._policy_path().write_text('{"rules":[{}],"rules":[]}')
    with pytest.raises(ValueError):
        policy.load_cached_policy(strict=True)
    assert policy.policy_status()["error"]


@pytest.mark.parametrize(
    "tail", ["; export KEEP=1", " # local note", " && keep", " $(custom)", "'unterminated"]
)
def test_manually_extended_exports_leave_file_intact(tmp_path, tail):
    profile = tmp_path / "profile"
    data = f"{START}\nexport AGENTCHUTE_ENABLED=true{tail}\n{END}\n"
    profile.write_text(data)
    cli("env", "remove", "--profile", str(profile), code=1)
    assert profile.read_text() == data


def test_legacy_shell_quoting_is_recognized_without_evaluation(tmp_path):
    import shlex

    profile = tmp_path / "profile"
    quoted = shlex.quote("synthetic 'with spaces' ; marker")
    profile.write_text(f"{START}\nexport AGENTCHUTE_LICENSE_KEY={quoted}\n{END}\nkeep\n")
    assert settings.remove_profile_block(profile)
    assert profile.read_text() == "keep\n"


def test_diagnostics_do_not_include_legacy_delivery_message():
    policy._policy_root().mkdir(exist_ok=True, parents=True)
    marker = "private-old-response"
    policy._meta_path().write_text(
        json.dumps({"error": marker, "updated_at": marker, "version": marker})
    )
    assert marker not in json.dumps(policy.policy_status())
    assert marker not in cli("policy", "status")
    assert policy.policy_status()["error"]


def test_same_size_queue_replacement_is_not_discarded(monkeypatch):
    queue._queue_root().mkdir(parents=True)
    path = queue._queue_path()
    path.write_text('{"value":1}\n')

    def confirm(*args, **kwargs):
        path.write_text('{"value":2}\n')
        return True

    monkeypatch.setattr("click.confirm", confirm)
    assert "changed" in cli("queue", "discard-pending", code=1)
    assert not queue._cursor_path().exists()


def test_one_oversized_record_does_not_advance_the_queue(monkeypatch):
    queue._queue_root().mkdir(parents=True)
    monkeypatch.setattr(queue, "MAX_EVENT_CHARS", 128, raising=False)
    queue._queue_path().write_text('{"key":"' + "x" * 256 + '"}\n')
    for args in (["status"], ["inspect"], ["discard-pending", "--yes"]):
        assert "size limit" in cli("queue", *args, code=1)
    assert not queue._cursor_path().exists()


def test_profile_changed_during_removal_keeps_concurrent_edits(tmp_path, monkeypatch):
    path = tmp_path / "shell"
    before = f"{START}\n{END}\nkeep\n"
    path.write_text(before)
    original = settings.write_atomic

    def update(*args, **kw):
        path.write_text(before + "also keep\n")
        return original(*args, **kw)

    monkeypatch.setattr(settings, "write_atomic", update)
    cli("env", "remove", "--profile", str(path), code=1)
    assert path.read_text() == before + "also keep\n"
    assert list(tmp_path.iterdir()) == [path]


def test_managed_block_without_end_marker_is_refused(tmp_path):
    path = tmp_path / "shell"
    path.write_text(f"{START}\nexport AGENTCHUTE_ENABLED=true\n")
    with pytest.raises(ValueError, match="Incomplete"):
        settings.remove_profile_block(path)
    assert START in path.read_text()


def test_doctor_handles_missing_and_corrupt_profiles(monkeypatch, tmp_path):
    path = tmp_path / "shell"
    monkeypatch.setattr("agentlint.cli._default_shell_profile", lambda: path)
    assert "Managed profile block: missing" in cli("env", "doctor")
    path.write_bytes(b"\xff")
    assert "Cannot inspect" in cli("env", "doctor", code=1)


def test_failed_queue_update_preserves_the_current_cursor(tmp_path, monkeypatch):
    queue._queue_root().mkdir(parents=True)
    queue._queue_path().write_text("{}\n{}\n")
    queue._cursor_path().write_text('{"offset":1}')
    assert "Pending legacy events: 1" in cli("status", "--summary", "--project-dir", str(tmp_path))

    def no_space(*args, **kw):
        raise OSError(28, "private failure")

    monkeypatch.setattr(queue, "write_atomic", no_space)
    assert "Cannot update" in cli("queue", "discard-pending", "--yes", code=1)
    assert queue.queue_status()["pending"] == 1
    assert not (queue._queue_root() / "flush.lock").exists()


def test_duplicate_cached_ids_are_rejected_before_rule_selection():
    rule = {"id": "guard", "match": {"field": "tool_name", "operator": "equals", "value": "Bash"}}
    assert (
        "id must be unique"
        in policy.validate_policy({"rules": [rule, dict(rule, enabled=False)]})[0]
    )


def test_growing_file_cannot_bypass_the_snapshot_bound(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from agentlint.utils.paths import read_snapshot

    path = tmp_path / "data"
    path.write_text("ééé")
    fstat = os.fstat
    with monkeypatch.context() as m:
        m.setattr(os, "fstat", lambda fd: SimpleNamespace(st_size=1, st_mode=fstat(fd).st_mode))
        with pytest.raises(OSError, match="size limit"):
            read_snapshot(path, limit=5)


def test_retired_queue_ignores_overflowing_timestamps_without_losing_events():
    queue._queue_root().mkdir(parents=True)
    contents = json.dumps({"queued_at": 10**400}) + '\n{"queued_at": 25}\n'
    queue._queue_path().write_text(contents)
    queue._retry_path().write_text(json.dumps({"next_attempt_at": 10**400}))
    status = queue.queue_status(now=100)
    assert status["pending"] == 2
    assert status["oldest_pending_age_s"] == 75
    assert status["next_attempt_at"] is None
    assert queue._queue_path().read_text() == contents
    assert not queue._cursor_path().exists()


def test_profile_changed_during_fsync_is_preserved(tmp_path, monkeypatch):
    path = tmp_path / "shell"
    before = f"{START}\n{END}\nkeep\n"
    path.write_text(before)
    original = os.fsync

    def update(fd):
        path.write_text(before + "later\n")
        original(fd)

    monkeypatch.setattr(os, "fsync", update)
    cli("env", "remove", "--profile", str(path), code=1)
    assert path.read_text() == before + "later\n"
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("adapter", ["claude", "codex"])
@pytest.mark.parametrize("problem", ["missing", "syntax", "duplicate", "unsupported"])
def test_native_policy_failure_uses_the_host_protocol(tmp_path, adapter, problem):
    policy._policy_root().mkdir(parents=True)
    rule = {
        "id": "guard",
        "locked": True,
        "severity": "error",
        "match": {"field": "command", "operator": "contains", "value": "private-marker"},
    }
    if problem == "syntax":
        policy._policy_path().write_text("{")
    if problem == "unsupported":
        policy._policy_path().write_text(json.dumps({"rules": [dict(rule, source="unsupported")]}))
    if problem == "duplicate":
        policy._policy_path().write_text(json.dumps({"rules": [rule, dict(rule, enabled=False)]}))
    event = {
        "tool_name": "Bash",
        "tool_input": {"command": "pwd"},
        "cwd": str(tmp_path),
        "session_id": "cache-check",
    }
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", adapter, "--event", "PreToolUse", "--project-dir", str(tmp_path)],
        input=json.dumps(event),
    )
    assert result.exit_code == 0, result.output
    assert "private-marker" not in result.output
    if problem == "missing":
        assert "deny" not in result.output
    else:
        specific = json.loads(result.stdout)["hookSpecificOutput"]
        assert specific["permissionDecision"] == "deny"
        assert "policy explain" in specific["permissionDecisionReason"]


def test_policy_explain_rejects_unsupported_cached_rule():
    policy._policy_root().mkdir(parents=True)
    rule = {
        "id": "guard",
        "source": "legacy",
        "match": {"field": "command", "operator": "contains", "value": "private-marker"},
    }
    policy._policy_path().write_text(json.dumps({"rules": [rule]}))
    result = cli("policy", "explain", code=1)
    assert "Cache: valid" not in result and "Unsupported source" in result
    data = json.loads(cli("policy", "explain", "--format", "json", code=1))
    assert not data["cached_rules_enforced"] and data["error"]
    assert "private-marker" not in json.dumps(data)
