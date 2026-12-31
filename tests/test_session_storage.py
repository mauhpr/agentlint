"""Exercise full-volume handling without consuming real disk space."""

import errno
import json
import sqlite3
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint import cli, session
from agentlint.engine import Engine
from agentlint.utils import storage


def disk_full(*args, **kwargs):
    raise OSError(errno.ENOSPC, "private OS detail")


@pytest.mark.parametrize("fault", ["create", "write", "flush", "sync", "replace"])
def test_writer_never_damages_previous_snapshot_or_leaves_a_partial_file(
    tmp_path, monkeypatch, fault
):
    folder = tmp_path / "state"
    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(folder))
    session.save_session({"last": "valid"})
    path = session._session_path()
    old = path.read_bytes()
    if fault == "create":
        monkeypatch.setattr(storage.tempfile, "NamedTemporaryFile", disk_full)
    elif fault in {"write", "flush"}:
        original = storage.tempfile.NamedTemporaryFile

        def inject(*args, **kwargs):
            stream = original(*args, **kwargs)
            setattr(stream, fault, disk_full)
            return stream

        monkeypatch.setattr(storage.tempfile, "NamedTemporaryFile", inject)
    else:
        monkeypatch.setattr(storage.os, "fsync" if fault == "sync" else "replace", disk_full)
    with pytest.raises(OSError, match="private OS detail"):
        session.save_session({"last": "partial"})
    assert path.read_bytes() == old
    assert list(folder.iterdir()) == [path]
    assert session.load_session(strict=True) == {"last": "valid"}


def invoke(root, adapter, command="df -h"):
    response = CliRunner().invoke(
        cli.main,
        ["check", "--event", "PreToolUse", "--adapter", adapter, "--project-dir", str(root)],
        input=json.dumps(
            dict(session_id="private-host", tool_name="Bash", tool_input={"command": command})
        ),
    )
    assert response.exit_code == 0, (response.output, response.exception)
    assert "Traceback" not in response.output and "private OS detail" not in response.output
    assert "private-host" not in response.output
    return json.loads(response.output or "{}").get("hookSpecificOutput", {})


@pytest.mark.parametrize("platform", ["claude", "codex"])
@pytest.mark.parametrize("write", [False, True])
def test_full_after_evaluation_preserves_the_real_decision(tmp_path, monkeypatch, platform, write):
    from agentlint import activity

    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "private-host")
    session.save_session({"last": "preserve"})
    monkeypatch.setattr(cli, "save_session", disk_full)
    monkeypatch.setattr(activity, "observe", disk_full)
    out = invoke(tmp_path, platform, "cp in maintained.py" if write else "df -h")
    text = json.dumps(out)
    assert text.count("Storage full") == 1 and "Free disk space" in text
    assert str(session._cache_dir()) in text
    assert session.load_session() == {"last": "preserve"}
    if write:
        assert out["permissionDecision"] == "deny"
        assert "no-bash-file-write" in out["permissionDecisionReason"]
    else:
        assert "permissionDecision" not in out and "session-storage" in out["additionalContext"]


@pytest.mark.parametrize(
    "fault", ["io", "no-verdict", "no-call", "read", "malformed", "wrong-type"]
)
def test_missing_evaluation_fails_closed_without_replacing_state(tmp_path, monkeypatch, fault):
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "private-host")
    session.save_session({"last": "preserve"})
    path = session._session_path()
    if fault == "io":
        monkeypatch.setattr(Engine, "evaluate", disk_full)
    if fault == "no-verdict":
        monkeypatch.setattr(Engine, "evaluate", lambda *a: None)
    if fault == "no-call":
        monkeypatch.setattr(cli, "_evaluate_tool_call", lambda *a, **kw: None)
    if fault == "read":
        monkeypatch.setattr(cli, "load_session", disk_full)
    if fault in {"malformed", "wrong-type"}:
        path.write_text("[" if fault == "malformed" else "[]")
        assert session.load_session() == {}
    prior = path.read_bytes()
    out = invoke(tmp_path, "codex")
    assert out["permissionDecision"] == "deny"
    assert "hook-evaluation" in out["permissionDecisionReason"]
    assert "No approval issued" in out["permissionDecisionReason"]
    assert prior == path.read_bytes()


def test_protected_policy_stays_enforced_when_multiple_stores_are_full(tmp_path, monkeypatch):
    from agentlint import coverage, session_review

    repo = tmp_path / "child"
    repo.mkdir()
    policy = tmp_path / "agentlint.yml"
    policy.write_text("packs: [security]\nworkspace: {required_rules: [no-bash-file-write]}\n")
    monkeypatch.setenv("AGENTLINT_WORKSPACE_CONFIG", str(policy))
    (repo / "agentlint.yml").write_text("rules:\n  no-bash-file-write: {enabled: false}\n")
    for module, func in [
        (cli, "save_session"),
        (coverage, "record_heartbeat"),
        (session_review, "record"),
    ]:
        monkeypatch.setattr(module, func, disk_full)
    output = invoke(repo, "claude", "cp a b")
    assert (
        output["permissionDecision"] == "deny"
        and "no-bash-file-write" in output["permissionDecisionReason"]
    )
    assert json.dumps(output).count("Free disk space") == 1


def test_activity_store_full_independently(tmp_path, monkeypatch):
    from agentlint import session_review

    def sqlite_full(*a, **kw):
        exc = sqlite3.OperationalError("private OS detail")
        exc.sqlite_errorcode = sqlite3.SQLITE_FULL
        raise exc

    monkeypatch.setattr(session_review, "record", sqlite_full)
    assert invoke(tmp_path, "codex")["additionalContext"].count("Free disk space") == 1


def test_storage_error_wording_is_sanitized(monkeypatch):
    exc = sqlite3.OperationalError("hidden")
    exc.sqlite_errorcode = sqlite3.SQLITE_FULL
    assert "Storage full" in session.storage_guidance(exc)
    assert "permissions" in session.storage_guidance(PermissionError("private"))
    monkeypatch.setattr(Path, "read_text", disk_full)
    assert session.load_session() == {}
    with pytest.raises(OSError):
        session.load_session(strict=True)
