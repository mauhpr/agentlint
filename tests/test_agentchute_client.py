"""Local-only boundary, recording redaction and legacy credential handling."""

from __future__ import annotations

import json
from importlib.util import find_spec

import pytest

from agentlint.agentchute import cloud_feed, policy, queue, settings
from agentlint.config import AgentLintConfig

SECRET_FILE_CONTENT = (
    "AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
    "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
    "DATABASE_URL=postgres://user:hunter2@db.example.com/prod\n"
)
LONG_BASH_COMMAND = "rm -rf " + ("/very/long/path/" * 100) + " --dangerous-flag"
LONG_PROMPT = (
    "Please refactor the entire codebase to use the new pattern. "
    "Here is the full diff that needs to be applied: "
) + ("DIFFLINE\n" * 200)


def test_summarize_strips_write_content():
    """Write summaries retain the length and a redacted path."""
    from agentlint.recorder import summarize_tool_input

    summary = summarize_tool_input(
        "Write",
        {"file_path": "/etc/secrets.env", "content": SECRET_FILE_CONTENT},
    )
    serialized = json.dumps(summary)
    assert "AKIAIOSFODNN" not in serialized
    assert "hunter2" not in serialized
    assert "DATABASE_URL" not in serialized
    assert summary["content_length"] == len(SECRET_FILE_CONTENT)


def test_summarize_strips_edit_old_and_new_strings():
    """Edit summaries retain lengths only."""
    from agentlint.recorder import summarize_tool_input

    summary = summarize_tool_input(
        "Edit",
        {
            "file_path": "/etc/secrets.env",
            "old_string": SECRET_FILE_CONTENT,
            "new_string": SECRET_FILE_CONTENT + "EXTRA_SECRET=topsecret",
        },
    )
    serialized = json.dumps(summary)
    assert "AKIAIOSFODNN" not in serialized
    assert "hunter2" not in serialized
    assert "EXTRA_SECRET" not in serialized
    assert "topsecret" not in serialized
    # Lengths are present and accurate.
    assert summary["content_length"] == len(SECRET_FILE_CONTENT) + len("EXTRA_SECRET=topsecret")
    assert summary["old_content_length"] == len(SECRET_FILE_CONTENT)


def test_summarize_truncates_long_bash_commands():
    """Bash commands must be capped at 200 chars even if the input is huge."""
    from agentlint.recorder import summarize_tool_input

    summary = summarize_tool_input("Bash", {"command": LONG_BASH_COMMAND})
    assert summary["command"] is not None
    assert len(summary["command"]) <= 200


def test_summarize_truncates_user_prompt_preview():
    """Prompt summaries must omit user input."""
    from agentlint.recorder import summarize_tool_input

    summary = summarize_tool_input(
        "UserPromptSubmit",
        {},
        prompt=LONG_PROMPT,
    )
    preview = summary.get("prompt_preview")
    assert preview is not None
    assert len(preview) <= 100
    assert "DIFFLINE" not in preview or preview.count("DIFFLINE") < 13  # tight bound


def test_installed_modules_expose_no_transport_or_queue_writers():
    import agentlint.agentchute as core

    assert find_spec("agentlint.agentchute.client") is None
    assert find_spec("agentlint.agentchute.sync") is None
    for module in (core, queue, policy, cloud_feed):
        for name in (
            "AgentChuteClient",
            "post_event_async",
            "sync_recordings",
            "enqueue_event",
            "trigger_background_flush",
            "flush_queue",
            "refresh_policy",
            "_fetch_feed_remote",
        ):
            assert not hasattr(module, name)


@pytest.mark.parametrize("enabled_by", ["environment", "credentials", "repository"])
def test_legacy_settings_cannot_trigger_network_or_queue_work(enabled_by, tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Local cache access attempted network or background work")

    for name in (
        "socket.getaddrinfo",
        "socket.socket.connect",
        "subprocess.Popen",
        "threading.Thread.start",
    ):
        monkeypatch.setattr(name, forbidden)
    monkeypatch.setenv("AGENTLINT_FEEDS_DIR", str(tmp_path / "feeds"))
    monkeypatch.setenv("AGENTCHUTE_API_URL", "https://example.invalid/v1")
    monkeypatch.setenv("AGENTCHUTE_LICENSE_KEY", "ac_team_test_x")
    config = AgentLintConfig(agentchute={"enabled": enabled_by == "repository"})
    if enabled_by == "environment":
        monkeypatch.setenv("AGENTCHUTE_ENABLED", "true")
    if enabled_by == "credentials":
        monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY")
        settings.save_local_credentials(
            api_url="https://example.invalid/v1", license_key="ac_team_test_stored"
        )

    diagnostics = policy.policy_diagnostics(config, online=True)
    assert diagnostics["configured_enabled"] is True
    assert diagnostics["credential_present"] is True
    assert diagnostics["connection"] == "local-only"
    assert "ac_team_test" not in json.dumps(diagnostics)
    assert cloud_feed.get("missing", default=["fallback"], allow_network=True) == ["fallback"]
    assert cloud_feed.get("missing") is None
    assert not (tmp_path / "feeds").exists()
    assert queue.queue_status()["pending"] == 0
    assert not queue._queue_root().exists()


def test_credentials_resolve_without_shell_and_environment_takes_precedence(monkeypatch):
    settings.save_local_credentials(api_url="https://stored.example/v1/", license_key="stored")
    assert settings.get_license_key() == "stored"
    assert settings.get_api_url() == "https://stored.example/v1"
    assert settings.get_enabled_value() is True
    monkeypatch.setenv("AGENTCHUTE_API_URL", "https://env.example/v1/")
    monkeypatch.setenv("AGENTCHUTE_LICENSE_KEY", "env")
    monkeypatch.setenv("AGENTCHUTE_ENABLED", "false")
    assert settings.get_license_key() == "env"
    assert settings.get_api_url() == "https://env.example/v1"
    assert settings.get_enabled_value() is False


def test_local_credentials_path_uses_xdg_config_home(tmp_path, monkeypatch):
    from agentlint.agentchute.settings import (
        ENV_AGENTCHUTE_CREDENTIALS_FILE,
        local_credentials_path,
    )

    monkeypatch.delenv(ENV_AGENTCHUTE_CREDENTIALS_FILE, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))

    assert local_credentials_path() == tmp_path / "xdg" / "agentlint" / "agentchute.json"


def test_load_local_credentials_ignores_invalid_files(tmp_path, monkeypatch):
    from agentlint.agentchute.settings import (
        ENV_AGENTCHUTE_CREDENTIALS_FILE,
        load_local_credentials,
    )

    credentials_file = tmp_path / "agentchute.json"
    monkeypatch.setenv(ENV_AGENTCHUTE_CREDENTIALS_FILE, str(credentials_file))

    credentials_file.write_text("not-json", encoding="utf-8")
    assert load_local_credentials() == {}

    credentials_file.write_text('["not", "a", "mapping"]', encoding="utf-8")
    assert load_local_credentials() == {}


def test_local_credentials_defaults_and_config_fallback(tmp_path, monkeypatch):
    from agentlint.agentchute.settings import (
        ENV_AGENTCHUTE_CREDENTIALS_FILE,
        get_api_url,
        get_enabled_value,
        has_agentchute_credentials,
        load_local_credentials,
    )

    credentials_file = tmp_path / "missing.json"
    monkeypatch.setenv(ENV_AGENTCHUTE_CREDENTIALS_FILE, str(credentials_file))
    monkeypatch.delenv("AGENTCHUTE_API_URL", raising=False)
    monkeypatch.delenv("AGENTCHUTE_ENABLED", raising=False)
    monkeypatch.delenv("AGENTCHUTE_LICENSE_KEY", raising=False)

    class Config:
        agentchute = {"enabled": True}

    assert load_local_credentials() == {}
    assert get_api_url() == "https://api.agentchute.com/v1"
    assert get_enabled_value(Config()) is True
    assert has_agentchute_credentials() is False


def test_save_local_credentials_tolerates_chmod_failure(tmp_path, monkeypatch):
    from agentlint.agentchute.settings import (
        ENV_AGENTCHUTE_CREDENTIALS_FILE,
        load_local_credentials,
        save_local_credentials,
    )

    credentials_file = tmp_path / "agentchute.json"
    monkeypatch.setenv(ENV_AGENTCHUTE_CREDENTIALS_FILE, str(credentials_file))
    monkeypatch.setattr(
        "pathlib.Path.chmod",
        lambda _self, _mode: (_ for _ in ()).throw(OSError("chmod")),
    )

    assert save_local_credentials(api_url="https://api.example/v1/", license_key="ac_team_x")
    assert load_local_credentials()["api_url"] == "https://api.example/v1"


def test_enabled_value_ignores_invalid_boolean_values(tmp_path, monkeypatch):
    from agentlint.agentchute.settings import (
        ENV_AGENTCHUTE_CREDENTIALS_FILE,
        get_enabled_value,
    )

    credentials_file = tmp_path / "agentchute.json"
    credentials_file.write_text('{"enabled": "maybe"}', encoding="utf-8")
    monkeypatch.setenv(ENV_AGENTCHUTE_CREDENTIALS_FILE, str(credentials_file))
    monkeypatch.setenv("AGENTCHUTE_ENABLED", "definitely")

    assert get_enabled_value() is False
