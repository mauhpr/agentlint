"""Observe native approval waits without becoming an approval controller."""

from __future__ import annotations

import json
from contextlib import closing

import pytest
from click.testing import CliRunner

from agentlint.cli import main


def _hook(root, event, *, adapter, **changes):
    payload = {
        "session_id": "parent-session",
        "agent_id": "child-agent",
        "turn_id": "turn-1",
        "tool_use_id": "call-1",
        "tool_name": "Bash",
        "tool_input": {"command": "printf private-command-value"},
        "cwd": str(root),
        **changes,
    }
    command = (
        "observe" if event in {"PermissionRequest", "SubagentStart", "SubagentStop"} else "check"
    )
    result = CliRunner().invoke(
        main,
        [command, "--event", event, "--adapter", adapter, "--project-dir", str(root)],
        input=json.dumps(payload),
    )
    assert result.exit_code == 0, result.output
    return result


@pytest.fixture(params=["codex", "claude"])
def hook(request):
    from functools import partial

    return partial(_hook, adapter=request.param)


def status(root):
    result = CliRunner().invoke(main, ["status", "--json", "--project-dir", str(root)])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)["activity"]


def test_parent_sees_pending_child_and_resume_preserves_one_request(tmp_path, hook):
    hook(tmp_path, "PreToolUse")
    pending = hook(tmp_path, "PermissionRequest", approval_owner="human")
    assert not pending.output
    hook(tmp_path, "PermissionRequest", approval_owner="human")
    before = status(tmp_path)
    assert len(before["actions"]) == 1
    action = before["actions"][0]
    assert action["state"] == "awaiting_approval"
    assert action["approval_status"] == "observed_only"
    assert action["needs_click"] is None and action["actionable"] is None
    assert "only if the host" in action["next_action"]
    assert action["agent_id"] == "child-agent"
    assert action["approval_owner"] == "human"
    assert action["action_fingerprint"]
    resume = hook(tmp_path, "SessionStart", source="resume", tool_input={})
    assert "awaiting_approval" in resume.output
    assert "observed earlier" in resume.output
    assert "do not interrupt or resubmit" in resume.output
    after = status(tmp_path)["actions"][0]
    assert {k: v for k, v in after.items() if k != "age_seconds"} == {
        k: v for k, v in action.items() if k != "age_seconds"
    }
    assert "private-command-value" not in json.dumps(before)


def test_completion_and_duplicate_notifications_do_not_reopen_approval(tmp_path, hook):
    hook(tmp_path, "PermissionRequest")
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    hook(tmp_path, "PermissionRequest")
    actions = status(tmp_path)["actions"]
    assert len(actions) == 1
    assert actions[0]["state"] == "completed"
    assert actions[0]["approval_status"] == "resolved"
    assert actions[0]["needs_click"] is False
    details = CliRunner().invoke(main, ["status", "--history", "--project-dir", str(tmp_path)])
    assert "actionable=no" in details.output and "No approval click needed" in details.output


def test_block_failure_and_unknown_are_distinct(tmp_path, hook):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    hook(tmp_path, "PreToolUse", tool_input={"command": "cp src maintained.py"})
    assert status(tmp_path)["actions"][0]["state"] == "agentlint_blocked"
    hook(tmp_path, "PostToolUse", tool_use_id="call-2", tool_response={"exit_code": 1})
    hook(tmp_path, "PreToolUse", tool_use_id="call-3")
    states = {a["state"] for a in status(tmp_path)["actions"]}
    assert states == {"agentlint_blocked", "tool_failed", "unknown"}


def test_missing_attribution_is_unknown_and_projects_are_isolated(tmp_path, hook):
    hook(tmp_path, "PermissionRequest", agent_id=None)
    action = status(tmp_path)["actions"][0]
    assert action["agent_id"] is None
    assert action["approval_owner"] is None
    other = tmp_path / "other"
    other.mkdir()
    assert status(other)["actions"] == []


def test_subagent_without_tool_state_is_unknown(tmp_path, hook):
    hook(tmp_path, "SubagentStart", tool_input={})
    assert status(tmp_path)["agents"][0]["state"] == "unknown"


def test_idless_late_notification_does_not_resurrect_completed_request(tmp_path, hook):
    hook(tmp_path, "PreToolUse")
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    actions = status(tmp_path)["actions"]
    assert "awaiting_approval" not in {item["state"] for item in actions}
    assert {item["state"] for item in actions} == {"completed", "unknown"}


def test_missing_permission_metadata_does_not_leave_an_attributed_wait(tmp_path, hook):
    hook(tmp_path, "PreToolUse")
    hook(tmp_path, "PermissionRequest", tool_use_id=None, turn_id=None, agent_id=None)
    assert status(tmp_path)["actions"][0]["agent_id"] is None
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    actions = status(tmp_path)["actions"]
    assert len(actions) == 1
    assert actions[0]["state"] == "completed"


def test_orphan_approval_with_missing_metadata_binds_to_known_completion(tmp_path, hook):
    hook(tmp_path, "PermissionRequest", tool_use_id=None, turn_id=None, agent_id=None)
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    actions = status(tmp_path)["actions"]
    assert len(actions) == 1 and actions[0]["state"] == "completed"


def test_exact_tool_return_without_exit_keeps_history_without_repeating_clicks(tmp_path, hook):
    hook(tmp_path, "PermissionRequest")
    changed = hook(tmp_path, "PostToolUse", tool_response={"status": "unknown"})
    assert "click" not in changed.output and "awaiting_approval" not in changed.output
    item = status(tmp_path)["actions"][0]
    assert item["state"] == "unknown"
    assert item["approval_observed"] is True
    assert item["approval_status"] == "returned"
    assert item["needs_click"] is False and item["live_state_confirmed"] is False
    assert "outcome unknown" in item["next_action"]
    resume = hook(tmp_path, "SessionStart", source="resume", tool_input={})
    assert "do not interrupt or resubmit" not in resume.output


def test_streaming_command_is_not_a_completed_process(tmp_path, hook):
    from agentlint.activity import pending_context

    hook(tmp_path, "PermissionRequest")
    hook(tmp_path, "SessionStart", source="resume", tool_input={})
    update = hook(tmp_path, "PostToolUse", tool_response={"session_id": 811, "output": "private"})
    [entry] = status(tmp_path)["actions"]
    assert entry["state"] == "running" and entry["needs_click"] is False
    assert "still running" in entry["next_action"]
    assert "still running" in update.output and "click" not in update.output
    assert "private" not in update.output and "811" not in json.dumps(entry.get("next_action"))
    assert pending_context(str(tmp_path), "parent-session", platform=entry["platform"]) is None
    hook(tmp_path, "PostToolUse", tool_response={"session_id": 811, "exit_code": 2})
    [entry] = status(tmp_path)["actions"]
    assert entry["state"] == "tool_failed"


def test_non_command_session_metadata_does_not_prove_a_running_process(tmp_path):
    _hook(tmp_path, "PermissionRequest", adapter="codex", tool_name="Edit")
    _hook(
        tmp_path,
        "PostToolUse",
        adapter="codex",
        tool_name="Edit",
        tool_response={"session_id": "other"},
    )
    [item] = status(tmp_path)["actions"]
    assert item["approval_status"] == "returned" and item["state"] == "unknown"


def test_only_exact_returns_stop_routine_reminders(tmp_path):
    from agentlint.activity import observe, pending_context, snapshot

    root = str(tmp_path)
    data = {"session_id": "user", "tool_use_id": "one", "tool_name": "Bash"}
    observe(data, event="PermissionRequest", project_dir=root)
    assert "only if the host" in pending_context(root, "user")
    observe(data, event="PostToolUse", project_dir=root)
    assert pending_context(root, "user") is None
    assert snapshot(root)["actions"][0]["approval_status"] == "returned"
    observe(
        {**data, "tool_response": {"status": "awaiting_approval"}},
        event="PostToolUse",
        project_dir=root,
    )
    assert "only if the host" in pending_context(root, "user")
    observe(
        {**data, "tool_use_id": None, "tool_name": "Edit"},
        event="PermissionRequest",
        project_dir=root,
    )
    observe(
        {**data, "tool_use_id": "two", "tool_name": "Edit"}, event="PostToolUse", project_dir=root
    )
    notice = pending_context(root, "user")
    assert "unique_action_match" in notice and "only if the host" in notice
    observe(
        {**data, "tool_use_id": "two", "tool_name": "Edit"}, event="PostToolUse", project_dir=root
    )
    assert snapshot(root)["actions"][0]["approval_status"] == "observed_only"
    assert pending_context(root, "user") is None


def test_status_is_readonly_without_observations(tmp_path, monkeypatch):
    cache = tmp_path / "absent-cache"
    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(cache))
    assert status(tmp_path)["state"] == "unknown"
    assert not cache.exists()


def test_real_permission_payload_without_invocation_id_correlates_to_completion(tmp_path, hook):
    hook(tmp_path, "PreToolUse")
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    actions = status(tmp_path)["actions"]
    assert len(actions) == 1
    assert actions[0]["state"] == "awaiting_approval"
    assert actions[0]["correlation"] == "unique_action_match"
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    assert len(status(tmp_path)["actions"]) == 1
    assert status(tmp_path)["actions"][0]["state"] == "completed"


def test_approval_without_pre_hook_binds_to_later_exact_completion(tmp_path, hook):
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    assert len(status(tmp_path)["actions"]) == 1
    assert status(tmp_path)["actions"][0]["state"] == "completed"


@pytest.mark.parametrize("different", [{"agent_id": "other"}, {"turn_id": "other"}])
def test_idless_prompt_only_matches_a_compatible_actor_and_turn(tmp_path, hook, different):
    hook(tmp_path, "PreToolUse", tool_use_id="target")
    hook(tmp_path, "PreToolUse", tool_use_id="unrelated", **different)
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    actions = {item["state"]: item for item in status(tmp_path)["actions"]}
    assert actions["awaiting_approval"]["correlation"] == "unique_action_match"
    assert actions["unknown"]["tool_use_id"] == "unrelated"
    hook(tmp_path, "PostToolUse", tool_use_id="target", tool_response={"exit_code": 0})
    assert {item["state"] for item in status(tmp_path)["actions"]} == {"completed", "unknown"}


def test_idless_prompt_can_match_missing_actor_and_turn(tmp_path, hook):
    hook(tmp_path, "PreToolUse", agent_id=None, turn_id=None)
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    [item] = status(tmp_path)["actions"]
    assert item["state"] == "awaiting_approval" and item["correlation"] == "unique_action_match"


def test_ambiguous_parallel_actions_do_not_guess_which_child_is_waiting(tmp_path, hook):
    hook(tmp_path, "PreToolUse", tool_use_id="call-a")
    hook(tmp_path, "PreToolUse", tool_use_id="call-b")
    hook(tmp_path, "PermissionRequest", tool_use_id=None)
    uncertain = [a for a in status(tmp_path)["actions"] if a["correlation"] == "ambiguous"]
    assert len(uncertain) == 1
    assert uncertain[0]["state"] == "unknown"


def test_platforms_do_not_share_pending_requests(tmp_path):
    _hook(tmp_path, "PermissionRequest", adapter="claude")
    resume = _hook(tmp_path, "SessionStart", adapter="codex", source="resume", tool_input={})
    assert "awaiting_approval" not in resume.output


def test_approval_changes_delivered_once_and_status_does_not_consume(tmp_path, monkeypatch):
    from agentlint.activity import observe, pending_context, snapshot

    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path / "cache"))
    raw = {
        "session_id": "s",
        "tool_use_id": "a",
        "tool_name": "Bash",
        "tool_input": {"command": "git status"},
    }
    observe(raw, event="PermissionRequest", project_dir=str(tmp_path))
    first = snapshot(str(tmp_path))["actions"][0]
    assert pending_context(str(tmp_path), "s")
    assert pending_context(str(tmp_path), "s") is None
    observe(raw, event="PermissionRequest", project_dir=str(tmp_path))
    assert pending_context(str(tmp_path), "s") is None
    refreshed = snapshot(str(tmp_path))["actions"][0]
    assert refreshed["observed_at"] >= first["observed_at"]
    assert refreshed["changed_at"] == first["changed_at"]
    assert refreshed["observation_id"] == first["observation_id"]
    observe(
        {**raw, "tool_response": {"exit_code": 0}}, event="PostToolUse", project_dir=str(tmp_path)
    )
    notice = pending_context(str(tmp_path), "s")
    assert "completed" in notice and "no approval click needed" in notice
    assert "live state unconfirmed" not in notice
    assert pending_context(str(tmp_path), "s") is None


def test_approval_delivery_is_atomic_and_session_filter_works(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from agentlint.activity import observe, pending_context, snapshot

    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path / "cache"))
    for session in ("one", "two"):
        observe(
            {"session_id": session, "tool_use_id": "call"},
            event="PermissionRequest",
            project_dir=str(tmp_path),
        )
    assert len(snapshot(str(tmp_path), session_id="one")["actions"]) == 1
    with ThreadPoolExecutor(max_workers=4) as pool:
        notices = list(pool.map(lambda _: pending_context(str(tmp_path), "one"), range(4)))
    assert len([n for n in notices if n]) == 1
    assert pending_context(str(tmp_path), "two")


@pytest.mark.parametrize(("state", "notified"), [("unknown", False), ("awaiting_approval", True)])
def test_native_check_and_observe_post_hooks_do_not_duplicate_context(tmp_path, state, notified):
    _hook(tmp_path, "PermissionRequest", adapter="codex")
    first = _hook(tmp_path, "PostToolUse", adapter="codex", tool_response={"status": state})
    assert ("Native host approval observations" in first.output) is notified
    payload = {
        "session_id": "parent-session",
        "tool_use_id": "call-1",
        "tool_name": "Bash",
        "tool_input": {"command": "printf private-command-value"},
        "tool_response": {"status": state},
        "agent_id": "child-agent",
    }
    duplicate = CliRunner().invoke(
        main,
        ["observe", "--adapter", "codex", "--event", "PostToolUse", "--project-dir", str(tmp_path)],
        input=json.dumps(payload),
    )
    assert duplicate.exit_code == 0
    assert "Native host approval observations" not in duplicate.output


def test_status_history_is_explicit_paged_and_separates_approval_systems(tmp_path):
    for index in range(6):
        _hook(tmp_path, "PermissionRequest", adapter="codex", tool_use_id=f"call-{index}")
    compact = CliRunner().invoke(main, ["status", "--project-dir", str(tmp_path)])
    assert "6 retained observations" in compact.output
    assert "actionable=" not in compact.output
    details = CliRunner().invoke(
        main,
        [
            "status",
            "--history",
            "--limit",
            "2",
            "--session-id",
            "parent-session",
            "--project-dir",
            str(tmp_path),
        ],
    )
    assert details.exit_code == 0
    assert details.output.count("AgentLint=no recorded block; host=awaiting_approval") == 2
    assert "--offset 2 --limit 2" in details.output
    assert "private-command-value" not in details.output
    assert "tool_call=call-" in details.output
    assert "correlation=tool_use_id" in details.output
    other = CliRunner().invoke(
        main, ["status", "--json", "--session-id", "other", "--project-dir", str(tmp_path)]
    )
    assert json.loads(other.output)["activity"]["total"] == 0


def test_legacy_approval_id_survives_refresh_and_environment_identity(tmp_path, monkeypatch):
    import sqlite3

    from agentlint.activity import _path, observe, pending_context, snapshot

    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("CODEX_SESSION_ID", "legacy")
    raw = {"tool_name": "Bash", "tool_input": {"command": "git status"}, "tool_use_id": "call"}
    observe(raw, event="PermissionRequest", project_dir=str(tmp_path))
    with closing(sqlite3.connect(_path())) as db, db:
        record = json.loads(db.execute("SELECT payload FROM observations").fetchone()[0])
        for key in ("observation_id", "approval_seen", "first_observed_at", "changed_at"):
            record.pop(key, None)
        db.execute("UPDATE observations SET payload=?", (json.dumps(record),))
    before = snapshot(str(tmp_path))["actions"][0]["observation_id"]
    assert pending_context(str(tmp_path), None)
    observe(raw, event="PermissionRequest", project_dir=str(tmp_path))
    assert snapshot(str(tmp_path))["actions"][0]["observation_id"] == before
    assert pending_context(str(tmp_path), None) is None


def test_legacy_approval_keeps_identity_when_correlated_to_completion(tmp_path, monkeypatch):
    import sqlite3

    from agentlint.activity import _path, observe, pending_context, snapshot

    monkeypatch.setenv("AGENTLINT_CACHE_DIR", str(tmp_path / "cache"))
    raw = {"session_id": "legacy", "tool_name": "Bash", "tool_input": {"command": "git status"}}
    observe(raw, event="PermissionRequest", project_dir=str(tmp_path))
    with closing(sqlite3.connect(_path())) as db, db:
        record = json.loads(db.execute("SELECT payload FROM observations").fetchone()[0])
        record.pop("observation_id")
        db.execute("UPDATE observations SET payload=?", (json.dumps(record),))
    before = snapshot(str(tmp_path))["actions"][0]["observation_id"]
    assert pending_context(str(tmp_path), "legacy")
    observe(
        {**raw, "tool_use_id": "correlated-call", "tool_response": {"exit_code": 0}},
        event="PostToolUse",
        project_dir=str(tmp_path),
    )
    after = snapshot(str(tmp_path))["actions"][0]
    assert after["observation_id"] == before
    assert after["correlation"] == "unique_action_match"
    assert "completed" in pending_context(str(tmp_path), "legacy")
    assert pending_context(str(tmp_path), "legacy") is None


def test_status_json_summary_and_sections_are_conversation_scoped(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    _hook(tmp_path, "PermissionRequest", adapter="codex")
    _hook(
        tmp_path,
        "PreToolUse",
        adapter="codex",
        tool_use_id="blocked-call",
        tool_input={"command": "cp source maintained.py"},
    )
    result = CliRunner().invoke(
        main,
        [
            "status",
            "--json",
            "--summary",
            "--section",
            "activity",
            "--conversation",
            "parent-session",
            "--project-dir",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert set(data) == {"version", "project_dir", "scope", "activity"}
    assert len(data["activity"]["observed_blockers"]) == 1
    assert data["activity"]["confirmed_pending"] is None
    assert data["activity"]["observed_blockers"][0]["needs_click"] is None
    assert len(data["activity"]["recent_agentlint_decisions"]) == 1
    assert data["activity"]["recent_agentlint_decisions"][0]["historical"] is True
    assert data["activity"]["live_host_state"] == "unconfirmed"
    assert len(result.output) < 2000


def test_claude_installs_passive_approval_and_failure_hooks():
    from agentlint.adapters.claude import _build_hooks

    hooks = _build_hooks("agentlint")
    assert (
        "observe --event PermissionRequest --adapter claude"
        in hooks["PermissionRequest"][0]["hooks"][0]["command"]
    )
    assert "SessionStart" in hooks
    assert any("observe" in entry["hooks"][0]["command"] for entry in hooks["PostToolUseFailure"])


def test_pending_observer_abstains_and_duplicate_events_keep_one_observation(tmp_path, hook):
    def notify_request():
        response = hook(tmp_path, "PermissionRequest")
        decision = json.loads(response.output) if response.output else {}
        assert "decision" not in decision
        assert "hookSpecificOutput" not in decision

    notify_request()
    for index in range(2):
        resume = hook(tmp_path, "SessionStart", source="resume", tool_input={})
        assert ("do not interrupt or resubmit" in resume.output) == (index == 0)
        notify_request()
    for _ in range(2):
        hook(tmp_path, "PostToolUse", tool_response={"exit_code": 0})
    assert len(status(tmp_path)["actions"]) == 1
    assert status(tmp_path)["actions"][0]["state"] == "completed"


def test_approval_correlates_native_aliases_and_ignores_transport_options(tmp_path):
    _hook(
        tmp_path,
        "PermissionRequest",
        adapter="codex",
        tool_use_id=None,
        tool_name="exec_command",
        tool_input={
            "cmd": "pwd",
            "sandbox_permissions": "require_escalated",
            "justification": "private",
        },
    )
    _hook(
        tmp_path,
        "PostToolUse",
        adapter="codex",
        tool_use_id=None,
        call_id="done",
        tool_name="Bash",
        tool_input={"command": "pwd"},
        tool_response={"exit_code": 0},
    )
    [item] = status(tmp_path)["actions"]
    assert item["state"] == "completed" and item["approval_seen"] and item["tool_use_id"] == "done"
    assert "private" not in json.dumps(item)


def test_stale_request_is_history_only(tmp_path, monkeypatch):
    from agentlint.activity import observe, pending_context, snapshot

    monkeypatch.setattr("agentlint.activity.time.time", lambda: 1000)
    observe(
        {"session_id": "s", "tool_use_id": "one"},
        event="PermissionRequest",
        project_dir=str(tmp_path),
    )
    monkeypatch.setattr("agentlint.activity.time.time", lambda: 2000)
    assert pending_context(str(tmp_path), "s") is None
    [item] = snapshot(str(tmp_path))["actions"]
    assert item["stale"] and item["approval_seen"] and not item["live_state_confirmed"]
    assert item["approval_status"] == "stale" and item["needs_click"] is None
    observe(
        {"session_id": "s", "tool_use_id": "one"},
        event="PermissionRequest",
        project_dir=str(tmp_path),
    )
    [refreshed] = snapshot(str(tmp_path))["actions"]
    assert refreshed["approval_status"] == "stale"
    summary = CliRunner().invoke(main, ["status", "--summary", "--project-dir", str(tmp_path)])
    assert "Observed host requests: 0" in summary.output


@pytest.mark.parametrize(
    ("response", "state"),
    [
        ({"exit_code": 0, "returncode": 2}, "tool_failed"),
        ({"exit_code": 0, "success": False}, "tool_failed"),
        ({"exit_code": 0, "return_code": "0"}, "unknown"),
        ({"exit_code": 0, "status": "canceled"}, "cancelled"),
        ({"exit_code": 0, "status": "skipped"}, "skipped"),
    ],
)
def test_host_result_is_consistent_with_receipts(tmp_path, hook, response, state):
    hook(tmp_path, "PermissionRequest")
    hook(tmp_path, "PostToolUse", tool_response=response)
    [action] = status(tmp_path)["actions"]
    assert action["state"] == state and not action["needs_click"]
