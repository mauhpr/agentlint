"""Source-only companion. No test opens a socket or uses a real credential."""

from __future__ import annotations

import json
import sys
import time
import types
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

from agentlint.agentchute import cloud_feed, policy, queue
from integrations.agentchute.__main__ import main
from integrations.agentchute.client import parse_retry_after

_URL = "https://mock.example.test/v1"


@pytest.fixture(autouse=True)
def http(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Attempted a real network connection")

    monkeypatch.setattr("socket.getaddrinfo", forbidden)
    monkeypatch.setattr("socket.socket.connect", forbidden)
    monkeypatch.setenv("AGENTCHUTE_LICENSE_KEY", "ac_team_test_x")
    monkeypatch.setenv("AGENTCHUTE_API_URL", _URL)
    monkeypatch.setenv("AGENTCHUTE_ENABLED", "true")
    monkeypatch.setenv("AGENTLINT_FEEDS_DIR", str(tmp_path / "feeds"))
    module = types.ModuleType("requests")
    module.get = MagicMock(return_value=MagicMock(status_code=200, headers={}, content=b"{}"))
    module.post = MagicMock(return_value=MagicMock(status_code=200, headers={}))
    module.exceptions = types.SimpleNamespace(RequestException=OSError)
    monkeypatch.setitem(sys.modules, "requests", module)
    return module


def invoke(*args):
    return CliRunner().invoke(main, list(args))


def legacy_entry(index=0):
    return json.dumps(
        {
            "v": 1,
            "event_id": f"{index:032x}",
            "session_key": "private-session",
            "line_offset": index,
            "queued_at": 123456.0,
            "private_extra": "never copied",
            "event": {
                "v": 1,
                "ts": 123455.0,
                "event": "PolicySimulation",
                "tool_name": "Bash",
                "tool_input": {"command": "private-command", "content": "private-content"},
                "tool_summary": {"prompt_preview": "private-prompt"},
                "violations": [
                    {"rule_id": "no-secrets", "severity": "error", "message": "private-path"}
                ],
                "rules_evaluated": 10,
                "is_blocking": True,
                "project_dir": "/private-project",
            },
        }
    )


def seed_queue(*lines):
    queue._queue_root().mkdir(parents=True, exist_ok=True)
    queue._queue_path().write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    ("value", "expected"),
    [("120", 120.0), ("0", 0.0), ("99999", 3600.0), ("soon", None), (None, None), ("", None)],
)
def test_parse_retry_after_seconds(value, expected):
    assert parse_retry_after(value) == expected


def test_parse_retry_after_http_date():
    from email.utils import formatdate

    now = time.time()
    assert parse_retry_after(formatdate(now + 60, usegmt=True), now=now) == pytest.approx(60, abs=1)
    assert parse_retry_after(formatdate(now - 60, usegmt=True), now=now) == 0.0
    assert parse_retry_after("NaN") is None


def test_preview_never_writes_sends_or_imports_http(http, monkeypatch):
    seed_queue(legacy_entry(), "", "{bad", legacy_entry(3))
    queue._save_json(queue._cursor_path(), {"offset": 1})
    monkeypatch.setitem(sys.modules, "requests", None)
    monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY")
    before = {p: p.read_bytes() for p in queue._queue_root().iterdir()}
    preview = invoke("flush")
    assert preview.exit_code == 0
    assert "Local preview only" in preview.output
    assert "Would send 1" in preview.output
    assert "Skipped 2" in preview.output
    assert "private" not in preview.output
    assert invoke("flush", "--se").exit_code != 0
    assert invoke("flush", "--send", "--limit", "51").exit_code != 0
    assert {p: p.read_bytes() for p in queue._queue_root().iterdir()} == before
    http.post.assert_not_called()
    http.get.assert_not_called()


def test_send_exports_only_bounded_metadata_and_advances_after_ack(http, tmp_path):
    seed_queue(legacy_entry(0), "{bad", legacy_entry(2), legacy_entry(3))
    queue._save_json(queue._cursor_path(), {"offset": 1})
    queue._save_json(queue._retry_path(), {"failures": 1})
    (tmp_path / "recordings").mkdir()
    (tmp_path / "recordings" / "extra.jsonl").write_text(legacy_entry(99))
    http.post.return_value.json.return_value = {"accepted": 1, "duplicates": 0, "failed": []}
    result = invoke("flush", "--limit", "2", "--send")
    assert result.exit_code == 0, result.output
    assert "Sent 1" in result.output
    assert "Skipped 1" in result.output
    assert "ac_team_test" not in result.output
    http.get.assert_not_called()
    http.post.assert_called_once()
    args, kwargs = http.post.call_args
    assert args == (f"{_URL}/events/batch",)
    assert kwargs["allow_redirects"] is False
    assert kwargs["headers"]["Authorization"] == "Bearer ac_team_test_x"
    assert kwargs["timeout"] == (1.0, 2.0)
    assert "private" not in json.dumps(kwargs["json"])
    (exported,) = kwargs["json"]["events"]
    assert exported["event_id"] == f"{2:032x}"
    assert exported["event"]["violations"] == [{"rule_id": "no-secrets", "severity": "error"}]
    assert len(exported["session_key"]) == 64
    status = queue.queue_status()
    assert status["delivered_cursor"] == 3
    assert status["pending"] == 1
    assert status["last_outcome"] == "ok"
    assert status["last_success_at"] is not None
    assert status["failures"] == 0
    assert not (queue._queue_root() / "flush.lock").exists()


def test_send_ignores_recordings_and_malformed_envelopes(tmp_path, http):
    (tmp_path / "recordings").mkdir()
    (tmp_path / "recordings" / "session.jsonl").write_text(legacy_entry())
    assert invoke("flush", "--send").exit_code == 0
    seed_queue("[]", "null", '{"event": {"v": 1}}', "x" * 65_537)
    assert invoke("flush", "--send").exit_code == 0
    assert queue.queue_status()["pending"] == 0
    http.post.assert_not_called()


@pytest.mark.parametrize("cursor", ["{bad", "[]", '{"offset": -1}', '{"offset": "0"}'])
def test_invalid_cursor_never_replays_history(http, cursor):
    seed_queue(legacy_entry())
    queue._cursor_path().write_text(cursor)
    assert invoke("flush", "--send").exit_code != 0
    assert queue._cursor_path().read_text() == cursor
    http.post.assert_not_called()


def test_concurrent_export_refused(http):
    seed_queue(legacy_entry())
    lock = queue._queue_root() / "flush.lock"
    lock.write_text("other")
    assert "locked" in invoke("flush", "--send").output
    assert lock.read_text() == "other"
    http.post.assert_not_called()


@pytest.mark.parametrize(
    ("status", "outcome"),
    [
        (429, "rate_limited"),
        (503, "server_error"),
        (500, "server_error"),
        (401, "auth_error"),
        (400, "client_error"),
    ],
)
def test_failure_preserves_cursor_and_health(http, status, outcome):
    seed_queue(legacy_entry())
    http.post.return_value.status_code = status
    http.post.return_value.headers = {"Retry-After": "1200"}
    before = time.time()
    result = invoke("flush", "--send")
    assert result.exit_code != 0
    assert outcome in result.output
    http.post.assert_called_once()
    health = queue.queue_status()
    assert health["pending"] == 1
    assert health["last_outcome"] == outcome
    assert health["last_http_status"] == status
    assert health["last_error_at"] >= before
    if status in (429, 503):
        assert health["next_attempt_at"] >= before + 1200


@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"accepted": 0, "duplicates": 0, "failed": []},
        {"accepted": 1, "failed": ["e1"]},
        {"accepted": True},
        {"accepted": -1, "duplicates": 2},
    ],
)
def test_incomplete_acknowledgement_never_advances(http, body):
    seed_queue(legacy_entry())
    http.post.return_value.json.return_value = body
    assert invoke("flush", "--send").exit_code != 0
    assert queue.queue_status()["pending"] == 1
    assert not queue._cursor_path().exists()


def test_transfer_errors_do_not_advance_cursor_or_leak_details(http):
    seed_queue(legacy_entry())
    http.post.side_effect = TimeoutError("private-detail")
    result = invoke("flush", "--send")
    assert result.exit_code != 0
    assert "private-detail" not in result.output
    assert not queue._cursor_path().exists()
    assert not (queue._queue_root() / "flush.lock").exists()
    http.post.side_effect = None
    http.post.return_value.json.side_effect = ValueError
    assert "invalid_response" in invoke("flush", "--send").output
    assert not queue._cursor_path().exists()


@pytest.mark.parametrize(
    "url", ["http://example.test", "https://user:key@example.test", "https://example.test/?x=y"]
)
def test_insecure_destination_is_refused(http, monkeypatch, url):
    monkeypatch.setenv("AGENTCHUTE_API_URL", url)
    seed_queue(legacy_entry())
    assert invoke("flush", "--send").exit_code != 0
    assert invoke("refresh-policy").exit_code != 0
    http.post.assert_not_called()
    http.get.assert_not_called()


def test_missing_http_dependency_only_affects_manual_transfers(monkeypatch):
    seed_queue(legacy_entry())
    monkeypatch.setitem(sys.modules, "requests", None)
    assert invoke("flush").exit_code == 0
    for args in (["flush", "--send"], ["refresh-policy"], ["refresh-feed", "example"]):
        assert "Install requests" in invoke(*args).output
    assert not queue._cursor_path().exists()


def test_unreadable_queue_fails_closed(http):
    seed_queue(legacy_entry())
    queue._queue_path().write_bytes(b"\xff\xfe")
    assert "Cannot read legacy queue" in invoke("flush", "--send").output
    assert not queue._cursor_path().exists()
    http.post.assert_not_called()


def test_only_duplicates_acknowledges_success_and_retires_one_batch(http):
    seed_queue(*(legacy_entry(i) for i in range(51)))
    http.post.return_value.json.return_value = {"accepted": 0, "duplicates": 50}
    result = invoke("flush", "--send")
    assert result.exit_code == 0
    assert "Sent 50" in result.output
    assert queue.queue_status()["pending"] == 1
    assert len(http.post.call_args.kwargs["json"]["events"]) == 50
    http.post.assert_called_once()


def test_no_license_no_transfer(http, monkeypatch):
    monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY")
    seed_queue(legacy_entry())
    for args in (["flush", "--send"], ["refresh-policy"], ["refresh-feed", "example"]):
        assert "AGENTCHUTE_LICENSE_KEY not set" in invoke(*args).output
    http.post.assert_not_called()
    http.get.assert_not_called()
    assert not queue._cursor_path().exists()


def test_manual_policy_refresh_reuses_cache_and_etag(http):
    response = http.get.return_value
    response.headers = {"ETag": "v7"}
    response.json.return_value = {"version": 7, "rules": [], "required_packs": []}
    result = invoke("refresh-policy")
    assert result.exit_code == 0, result.output
    assert policy.load_cached_policy_version() == "7"
    assert policy._read_meta()["etag"] == "v7"
    assert http.get.call_args.args == (f"{_URL}/policy",)
    assert http.get.call_args.kwargs["headers"]["Authorization"] == "Bearer ac_team_test_x"
    response.status_code = 304
    assert invoke("refresh-policy").exit_code == 0
    assert http.get.call_args.kwargs["headers"]["If-None-Match"] == "v7"
    assert policy.load_cached_policy_version() == "7"
    http.post.assert_not_called()


def test_manual_refresh_rejects_bad_responses_and_retains_last_policy(http):
    policy._policy_root().mkdir(parents=True)
    policy._policy_path().write_text('{"version": 5}')
    response = http.get.return_value
    response.json.return_value = {"rules": [{"id": "", "match": {"operator": "nope"}}]}
    assert "rules[0].id is required" in invoke("refresh-policy").output
    response.content = b"x" * (512 * 1024 + 1)
    assert "payload too large" in invoke("refresh-policy").output
    response.content = b"x"
    response.json.side_effect = ValueError
    assert "not JSON" in invoke("refresh-policy").output
    response.status_code = 500
    assert "HTTP 500" in invoke("refresh-policy").output
    http.get.side_effect = TimeoutError
    assert "request failed" in invoke("refresh-policy").output
    assert policy.load_cached_policy_version() == "5"


def test_manual_feed_refresh_sends_only_feed_headers_and_updates_local_snapshot(http):
    response = http.get.return_value
    response.headers = {"ETag": "v1", "X-Feed-TTL": "0"}
    response.json.return_value = ["cached"]
    name = "compromised-packages"
    assert invoke("refresh-feed", name).exit_code == 0
    assert cloud_feed.get(name) == ["cached"]
    assert not cloud_feed._read_cache(name).is_fresh
    assert http.get.call_count == 1
    response.status_code = 304
    assert invoke("refresh-feed", name).exit_code == 0
    args, kwargs = http.get.call_args
    assert args == (f"{_URL}/feeds/{name}",)
    assert kwargs["headers"]["If-None-Match"] == "v1"
    assert kwargs["headers"]["Authorization"] == "Bearer ac_team_test_x"
    assert kwargs["allow_redirects"] is False
    assert "json" not in kwargs and "data" not in kwargs
    assert cloud_feed.get(name) == ["cached"]
    assert http.get.call_count == 2
    http.post.assert_not_called()


def test_unknown_feed_path_and_bad_ttl_do_not_modify_cache(http):
    cloud_feed._write_cache("example", ["old"], etag="v1", ttl=0)
    assert invoke("refresh-feed", "../policy").exit_code != 0
    http.get.assert_not_called()
    http.get.return_value.headers = {"X-Feed-TTL": "bad"}
    http.get.return_value.json.return_value = ["new"]
    assert invoke("refresh-feed", "example").exit_code != 0
    assert cloud_feed.get("example") == ["old"]


def test_oversized_serialized_feed_preserves_cached_snapshot(http, monkeypatch):
    cloud_feed._write_cache("example", ["old"], etag="v1", ttl=0)
    monkeypatch.setattr(cloud_feed, "_MAX_FEED_BYTES", 16)
    http.get.return_value.json.return_value = ["large" * 5]
    result = invoke("refresh-feed", "example")
    assert "Feed payload too large" in result.output
    assert cloud_feed.get("example") == ["old"]


def test_manual_policy_refresh_keeps_the_previous_policy_on_a_full_disk(http, monkeypatch):
    import errno
    import os

    policy._policy_root().mkdir(parents=True, exist_ok=True)
    policy._policy_path().write_text('{"version":7}')
    http.get.return_value.json.return_value = {"version": 8}

    def full(src, dst):
        assert policy.load_cached_policy_version() == "7"
        raise OSError(errno.ENOSPC, "private detail")

    monkeypatch.setattr(os, "replace", full)
    result = invoke("refresh-policy")
    assert result.exit_code != 0
    assert "Cannot store" in result.output and "private detail" not in result.output
    assert policy.load_cached_policy_version() == "7"
    assert list(policy._policy_root().iterdir()) == [policy._policy_path()]


def test_discard_and_export_serialize_the_cursor(http):
    from agentlint.cli import main as engine

    seed_queue(legacy_entry(), legacy_entry(1))

    def acknowledge(*args, **kwargs):
        result = CliRunner().invoke(engine, ["queue", "discard-pending", "--yes"])
        assert result.exit_code and "locked" in result.output
        assert not queue._cursor_path().exists()
        response = MagicMock(status_code=200)
        response.json.return_value = {"accepted": 1}
        return response

    http.post.side_effect = acknowledge
    export = invoke("flush", "--limit", "1", "--send")
    assert export.exit_code == 0, export.exception
    assert queue.queue_status()["pending"] == 1
    result = CliRunner().invoke(engine, ["queue", "discard-pending", "--yes"])
    assert result.exit_code == 0
    assert queue.queue_status()["pending"] == 0


def test_supported_external_rule_id_survives_export_but_paths_do_not(http):
    event = json.loads(legacy_entry())
    violations = event["event"]["violations"]
    violations[0]["rule_id"] = "cli-integration/ruff"
    violations.append({"rule_id": "cli-integration/private/path", "severity": "error"})
    seed_queue(json.dumps(event))
    http.post.return_value.json.return_value = {"accepted": 1}
    assert invoke("flush", "--send").exit_code == 0
    [payload] = http.post.call_args.kwargs["json"]["events"]
    assert payload["event"]["violations"] == [
        {"rule_id": "cli-integration/ruff", "severity": "error"}
    ]


def test_unreadable_queue_is_unknown_and_never_discarded():
    from agentlint.cli import main as engine

    seed_queue(legacy_entry())
    queue._queue_path().write_bytes(b"\xff")
    for command in (["status"], ["inspect"], ["discard-pending", "--yes"]):
        result = CliRunner().invoke(engine, ["queue", *command])
        assert result.exit_code and "Cannot read legacy queue" in result.output
    status = queue.queue_status()
    assert status["pending"] is None and status["error"]
    assert not queue._cursor_path().exists()


@pytest.mark.parametrize(("platform", "name"), [("cursor", "preToolUse"), ("gemini", "BeforeTool")])
def test_native_event_names_keep_a_decision_in_the_manual_export(http, platform, name):
    event = json.loads(legacy_entry())
    event["event"].update(agent_platform=platform, event=name)
    seed_queue(json.dumps(event))
    assert "Would send 1" in invoke("flush").output
    http.post.assert_not_called()
    http.post.return_value.json.return_value = {"accepted": 1}
    assert invoke("flush", "--send").exit_code == 0
    [payload] = http.post.call_args.kwargs["json"]["events"]
    assert payload["event"]["event"] == "PreToolUse"
    assert queue.queue_status()["pending"] == 0
