"""Offline policy enforcement and inspection of legacy queue files."""

from __future__ import annotations

import json
import time
from unittest.mock import patch

import pytest

from agentlint.agentchute import queue
from agentlint.models import HookEvent, RuleContext, Severity


def test_validate_policy_reports_shape_errors():
    from agentlint.agentchute import policy

    assert policy.validate_policy("bad") == ["policy must be an object"]
    assert policy.validate_policy({"version": "one", "rules": "bad"}) == [
        "version must be an integer",
        "rules must be a list",
    ]

    errors = policy.validate_policy(
        {
            "rules": [
                "bad",
                {
                    "id": "",
                    "tool": "Any",
                    "severity": "critical",
                    "event": "Nope",
                    "match": {
                        "operator": "nope",
                        "field": "",
                        "value": ["not scalar"],
                    },
                },
            ],
            "required_packs": "agentlint",
        }
    )

    assert "rules[0] must be an object" in errors
    assert "rules[1].id is required" in errors
    assert "rules[1].tool must be omitted to match any tool" in errors
    assert "rules[1].severity is invalid" in errors
    assert "rules[1].event is invalid" in errors
    assert "rules[1].match.operator is unsupported" in errors
    assert "rules[1].match.field is required" in errors
    assert "rules[1].match.value must be scalar" in errors
    assert "required_packs must be a list" in errors


def test_policy_status_reports_invalid_cached_policy_without_writes(tmp_path, monkeypatch):
    from agentlint.agentchute import policy

    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "policy.json").write_text("{not-json", encoding="utf-8")

    assert policy.load_cached_policy() is None
    assert policy.policy_status()["error"] == "Cannot read cached policy."
    assert not (tmp_path / "policy-meta.json").exists()


def test_declarative_policy_rules_match_supported_operators():
    from agentlint.agentchute.policy import build_policy_rules

    raw_rules = [
        {"id": "eq", "match": {"field": "tool_name", "operator": "equals", "value": "Bash"}},
        {"id": "contains", "match": {"field": "command", "operator": "contains", "value": "-rf"}},
        {
            "id": "starts",
            "match": {"field": "file_path", "operator": "starts_with", "value": "src/"},
        },
        {"id": "ends", "match": {"field": "file_path", "operator": "ends_with", "value": ".py"}},
        {"id": "glob", "match": {"field": "file_path", "operator": "glob", "value": "src/*.py"}},
        {"id": "under", "match": {"field": "file_path", "operator": "path_under", "value": "src"}},
        {"id": "verb", "match": {"field": "command", "operator": "command_verb", "value": "rm"}},
        {
            "id": "pkg",
            "match": {"field": "tool_input.name", "operator": "package_name", "value": "Requests"},
        },
        {
            "id": "disabled",
            "enabled": False,
            "match": {"field": "tool_name", "operator": "equals", "value": "Bash"},
        },
    ]
    rules = build_policy_rules({"rules": raw_rules})
    ctx = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Bash",
        tool_input={
            "command": "rm -rf src/app.py",
            "name": "requests",
            "file_path": "src/app.py",
        },
        project_dir="/repo",
    )

    fired = {rule.id for rule in rules for _ in rule.evaluate(ctx)}

    assert fired == {"eq", "contains", "starts", "ends", "glob", "under", "verb", "pkg"}
    assert all(
        v.severity in {Severity.WARNING, Severity.ERROR, Severity.INFO}
        for rule in rules
        for v in rule.evaluate(ctx)
    )


def test_declarative_policy_rules_skip_non_matches_and_invalid_rules():
    from agentlint.agentchute.policy import build_policy_rules

    policy_doc = {
        "rules": [
            {
                "id": "external",
                "source": "manual",
                "match": {"field": "tool_name", "operator": "equals", "value": "Bash"},
            },
            {
                "source": "declarative",
                "match": {"field": "tool_name", "operator": "equals", "value": "Bash"},
            },
            {
                "id": "tool-miss",
                "tool": "Write",
                "match": {"field": "tool_name", "operator": "equals", "value": "Bash"},
            },
            {"id": "prompt", "match": {"field": "prompt", "operator": "contains", "value": "ship"}},
            {
                "id": "missing",
                "match": {"field": "tool_input.deep.value", "operator": "equals", "value": "x"},
            },
            {
                "id": "unknown",
                "match": {"field": "tool_name", "operator": "unknown", "value": "Bash"},
            },
        ]
    }
    rules = build_policy_rules(policy_doc)
    ctx = RuleContext(
        event=HookEvent.USER_PROMPT_SUBMIT,
        tool_name="Bash",
        tool_input={"deep": "not-a-dict"},
        project_dir="/repo",
        prompt="please ship it",
    )

    fired = {rule.id for rule in rules for _ in rule.evaluate(ctx)}

    assert {rule.id for rule in rules} == {"tool-miss", "prompt", "missing", "unknown"}
    assert fired == {"prompt"}


def test_required_packs_filters_and_reports_missing(monkeypatch):
    from importlib.metadata import PackageNotFoundError

    from agentlint.agentchute import policy

    doc = {"required_packs": [{"name": "present"}, {}, "bad", {"name": "missing"}]}
    assert policy.required_packs(doc) == [{"name": "present"}, {"name": "missing"}]

    def fake_version(name: str) -> str:
        if name == "missing":
            raise PackageNotFoundError(name)
        return "1.0.0"

    monkeypatch.setattr(policy, "package_version", fake_version)
    assert policy.missing_required_packs(doc) == ["missing"]


def test_queue_mark_existing_events_delivered_preserves_future_pending(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_QUEUE_DIR", str(tmp_path))
    (tmp_path / "queue.jsonl").write_text(
        "\n".join(
            [
                json.dumps({"event_id": "old-1", "event": {"n": 1}}),
                json.dumps({"event_id": "old-2", "event": {"n": 2}}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    queue._save_json(tmp_path / "retry.json", {"failures": 2, "next_attempt_at": 123})

    skipped = queue.mark_existing_events_delivered()

    assert skipped == 2
    assert queue.queue_status()["pending"] == 0
    assert json.loads((tmp_path / "cursor.json").read_text())["offset"] == 2
    assert not (tmp_path / "retry.json").exists()
    assert queue.mark_existing_events_delivered() == 0

    with open(tmp_path / "queue.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"event_id": "new-1", "event": {"n": 3}}) + "\n")

    assert queue.queue_status()["pending"] == 1


def test_missing_required_packs_ignores_id_only_local_pack():
    from agentlint.agentchute.policy import missing_required_packs

    policy = {
        "version": 1,
        "required_packs": [
            {"id": "agentchute-compromised-packages"},
            {"name": ""},
        ],
        "rules": [],
    }

    assert missing_required_packs(policy) == []


def test_queue_status_preserves_legacy_health_and_files(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_QUEUE_DIR", str(tmp_path))
    now = time.time()
    lines = [
        json.dumps({"event_id": str(i), "queued_at": now - 3600 + i, "event": {}}) for i in range(3)
    ]
    queue._queue_path().write_text("\n".join(lines) + "\n")
    queue._save_json(queue._cursor_path(), {"offset": 1})
    queue._save_json(queue._retry_path(), {"failures": 2, "next_attempt_at": now + 120})
    queue._save_json(
        queue._health_path(), {"last_outcome": "rate_limited", "last_http_status": 429}
    )
    before = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    status = queue.queue_status(now=now)
    assert status["pending"] == 2
    assert status["oldest_pending_age_s"] == pytest.approx(3599)
    assert status["next_attempt_in_s"] == pytest.approx(120)
    assert status["last_outcome"] == "rate_limited"
    assert status["last_http_status"] == 429
    assert status["bytes"] > 0
    assert status["warnings"] == []
    monkeypatch.setattr(queue, "SOFT_CAP_EVENTS", 2)
    monkeypatch.setattr(queue, "SOFT_CAP_BYTES", 10)
    assert len(queue.queue_status(now=now)["warnings"]) == 2
    assert queue.queue_status(now=now)["queued"] == 3
    assert {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()} == before


def test_empty_or_unreadable_queue():
    status = queue.queue_status()
    assert status["pending"] == 0
    assert status["oldest_pending_age_s"] is None
    assert status["next_attempt_in_s"] is None
    queue._save_json(queue._queue_path(), {"event_id": "legacy"})
    with patch.object(queue, "open_snapshot", side_effect=OSError("cannot read")):
        with pytest.raises(ValueError, match="Cannot read legacy queue"):
            list(queue._read_lines())
        assert queue.queue_status()["pending"] is None
    with patch("pathlib.Path.unlink", side_effect=OSError("cannot unlink")):
        queue._clear_retry()


def test_policy_diagnostics_reports_local_rules_without_credentials(tmp_path, monkeypatch):
    from agentlint.agentchute import policy

    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    match = {"field": "tool_name", "operator": "equals", "value": "Bash"}
    snapshot = {
        "version": 6,
        "rules": [
            {"id": "local", "match": match},
            {"id": "disabled", "match": match, "enabled": False},
        ],
        "required_packs": [{"name": "old-feed", "type": "cloud_feed"}],
    }
    (tmp_path / "policy.json").write_text(json.dumps(snapshot), encoding="utf-8")
    assert policy.load_cached_policy_version() == "6"
    assert policy.policy_diagnostics()["active_rule_ids"] == ["local"]
    assert policy.policy_diagnostics(online=True)["connection"] == "local-only"
    from click.testing import CliRunner

    from agentlint.cli import main

    with patch.object(policy, "load_cached_policy", wraps=policy.load_cached_policy) as read:
        report = CliRunner().invoke(main, ["policy", "explain", "--format", "json"])
        assert report.exit_code == 0 and json.loads(report.output)["rule_ids"] == ["local"]
        read.assert_called_once_with(strict=True)
    assert policy.missing_required_packs() == []
    assert [rule.id for rule in policy.build_policy_rules()] == ["local"]


def test_queue_status_tolerates_damaged_legacy_data():
    queue._queue_root().mkdir(parents=True)
    queue._queue_path().write_text('[]\n{bad\n{"queued_at":"unknown"}\n')
    queue._cursor_path().write_text('{"offset": "bad"}')
    queue._health_path().write_text("[]")
    queue._retry_path().write_text('{"next_attempt_at": "bad"}')
    status = queue.queue_status()
    assert status["pending"] is None
    with pytest.raises(ValueError, match="cursor"):
        queue.mark_existing_events_delivered()
    assert queue._cursor_path().read_text() == '{"offset": "bad"}'
    queue._cursor_path().unlink()
    status = queue.queue_status()
    assert status["pending"] == 3
    assert status["oldest_pending_age_s"] is None
    assert status["next_attempt_at"] is None
    assert status["last_outcome"] is None
    assert queue.mark_existing_events_delivered() == 3
    assert queue.queue_status()["pending"] == 0


def test_invalid_policy_cannot_activate_rules_or_required_packs():
    from agentlint.agentchute import policy

    policy._policy_root().mkdir(parents=True)
    policy._policy_path().write_text('{"rules": [{"id": "missing-match"}]}')
    assert policy.build_policy_rules() == []
    assert policy.required_packs() == []
    assert "match is required" in policy.policy_status()["error"]
    errors = policy.validate_policy({"rules": [{}] * 201})
    assert errors[0] == "rules must contain at most 200 entries"
