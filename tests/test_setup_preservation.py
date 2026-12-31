"""Installation and removal must preserve the host's other settings."""

import json
import shlex
import tomllib

import pytest
from click.testing import CliRunner

from agentlint.adapters import get_adapter
from agentlint.cli import main

NESTED = ["claude", "codex", "gemini", "grok", "continue"]
NATIVE = [*NESTED, "cursor", "kimi"]


@pytest.mark.parametrize("platform", NESTED)
@pytest.mark.parametrize("reinstall", [True, False])
def test_only_owned_command_removed_from_shared_matcher(tmp_path, platform, reinstall):
    adapter = get_adapter(platform)
    adapter.install_hooks(str(tmp_path), cmd="agentlint")
    (path,) = tmp_path.glob(".*/*.json")
    data = json.loads(path.read_text())
    event = next(iter(data["hooks"]))
    original = data["hooks"][event][0]
    extra = {"type": "command", "command": "format-project"}
    original["hooks"].append(extra)
    original["description"] = "shared group"
    expected = dict(original, hooks=[extra])
    path.write_text(json.dumps(data))
    if reinstall:
        adapter.install_hooks(str(tmp_path), cmd="agentlint")
        current = json.loads(path.read_text())
        assert expected in current["hooks"][event]
    adapter.uninstall_hooks(str(tmp_path))
    assert json.loads(path.read_text())["hooks"] == {event: [expected]}


@pytest.mark.parametrize("platform", NATIVE)
def test_command_paths_are_single_arguments_and_reinstall_is_stable(tmp_path, platform):
    adapter = get_adapter(platform)
    command = str(tmp_path / "My Tools" / "agentlint")
    adapter.install_hooks(str(tmp_path), cmd=command)
    (config,) = tmp_path.glob(".*/*")
    content = config.read_text()
    adapter.install_hooks(str(tmp_path), cmd=command)
    assert config.read_text() == content
    if platform == "kimi":
        hooks = tomllib.loads(content)["hooks"]
    else:
        definitions = json.loads(content)["hooks"]
        hooks = [item for group in definitions.values() for item in group]
        if platform in NESTED:
            hooks = [hook for entry in hooks for hook in entry["hooks"]]
    assert hooks
    assert all(shlex.split(hook["command"])[0] == command for hook in hooks)


def test_kimi_preserves_existing_types_and_values(tmp_path):
    path = tmp_path / ".kimi/config.toml"
    path.parent.mkdir()
    text = 'models = ["one", "two"]\n[editor]\nline_numbers = true\n[editor.font]\nsize = 14\n'
    path.write_text(text)
    result = CliRunner().invoke(main, ["setup", "kimi", "--project-dir", str(tmp_path)])
    assert result.exit_code == 0, result.output
    updated = tomllib.loads(path.read_text())
    assert updated.pop("hooks")
    assert updated == tomllib.loads(text)
    get_adapter("kimi").uninstall_hooks(str(tmp_path))
    assert path.read_text() == text


def test_generic_setup_shell_example_handles_spaces(tmp_path):
    root = tmp_path / "project files"
    root.mkdir()
    result = CliRunner().invoke(main, ["setup", "generic", "--dry-run", "--project-dir", str(root)])
    assert result.exit_code == 0
    line = next(line for line in result.output.splitlines() if "--project-dir" in line)
    parts = shlex.split(line)
    assert parts[parts.index("--project-dir") + 1] == str(root)


@pytest.mark.parametrize(
    "text",
    [
        "[features\n",
        "features = { custom = true }\n",
        "features = 2\n",
        '[features]\nnotes = """\nhooks = false\n"""\n',
    ],
)
def test_codex_cannot_corrupt_user_toml(tmp_path, monkeypatch, text):
    monkeypatch.setenv("HOME", str(tmp_path))
    path = tmp_path / ".codex/config.toml"
    path.parent.mkdir()
    path.write_text(text)
    result = CliRunner().invoke(main, ["setup", "codex", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "config.toml" in result.output
    assert path.read_text() == text
    assert not (tmp_path / ".codex/hooks.json").exists()


@pytest.mark.parametrize(
    "content",
    [
        '{"hooks": {}, "hooks": {}}',
        '{"hooks": []}',
        '{"hooks": {"PreToolUse": [1]}}',
        '{"hooks": {"PreToolUse": [{"hooks": "invalid"}]}}',
        '{"hooks": {"PreToolUse": [{"hooks": [42]}]}}',
        '{"timeout": NaN}',
    ],
)
def test_json_setup_refuses_lossy_updates(tmp_path, content):
    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    path.write_text(content)
    result = CliRunner().invoke(main, ["setup", "claude", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "will not overwrite" in result.output
    assert path.read_text() == content
    result = CliRunner().invoke(main, ["uninstall", "claude", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "will not overwrite" in result.output
    assert "Removed AgentLint hooks" not in result.output
    assert path.read_text() == content


@pytest.mark.parametrize("platform", NATIVE)
def test_reinstall_never_follows_a_settings_link(tmp_path, platform):
    from agentlint.adapters._utils import UnreadableSettingsError

    adapter = get_adapter(platform)
    adapter.install_hooks(str(tmp_path))
    (path,) = tmp_path.glob(".*/*")
    target = path.rename(tmp_path / "user-settings")
    original = target.read_bytes()
    path.symlink_to(target)
    for operation in (adapter.install_hooks, adapter.uninstall_hooks):
        with pytest.raises(UnreadableSettingsError, match="linked"):
            operation(str(tmp_path))
        assert path.is_symlink() and target.read_bytes() == original


def test_uninstall_ignores_command_mentions(tmp_path):
    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    hooks = [
        {"command": text}
        for text in [
            "echo agentlint report",
            "my-agentlint report",
            "echo 'agentlint check --event Stop'",
            "agentlint check --event Stop && audit",
            "agentlint 'unfinished",
        ]
    ]
    content = json.dumps({"hooks": {"Stop": [{"hooks": hooks}]}})
    path.write_text(content)
    get_adapter("claude").uninstall_hooks(str(tmp_path))
    assert path.read_text() == content


@pytest.mark.parametrize("platform", [*NESTED, "cursor"])
def test_json_preview_omits_unrelated_settings_and_commands(tmp_path, monkeypatch, platform):
    monkeypatch.setenv("HOME", str(tmp_path))
    get_adapter(platform).install_hooks(str(tmp_path))
    (path,) = tmp_path.glob(".*/*.json")
    data = json.loads(path.read_text())
    data["env"] = {"ACCOUNT": "private-account"}
    event = next(iter(data["hooks"]))
    hooks = data["hooks"][event]
    if platform != "cursor":
        hooks = hooks[0]["hooks"]
    hooks.append({"type": "command", "command": "private-program"})
    original = json.dumps(data)
    path.write_text(original)
    preview = CliRunner().invoke(
        main, ["setup", platform, "--dry-run", "--project-dir", str(tmp_path)]
    )
    assert preview.exit_code == 0 and "--event" in preview.output
    assert "private-program" not in preview.output and "private-account" not in preview.output
    assert path.read_text() == original


def test_kimi_preserves_neighbor_comments(tmp_path):
    adapter = get_adapter("kimi")
    adapter.install_hooks(str(tmp_path))
    path = tmp_path / ".kimi/config.toml"
    settings = '# Display settings\n[display]\nname = "local"\n'
    path.write_text(path.read_text() + "\n" + settings)
    adapter.install_hooks(str(tmp_path))
    adapter.uninstall_hooks(str(tmp_path))
    assert path.read_text().strip() == settings.strip()


@pytest.mark.parametrize("text", ['hooks = "bad"\n', "hooks = [1]\n", "[bad\n"])
def test_kimi_uninstall_reports_unreadable_settings(tmp_path, text):
    path = tmp_path / ".kimi/config.toml"
    path.parent.mkdir()
    path.write_text(text)
    result = CliRunner().invoke(main, ["uninstall", "kimi", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "will not overwrite" in result.output
    assert path.read_text() == text


@pytest.mark.parametrize("version", [2, True])
def test_cursor_refuses_unknown_settings_version(tmp_path, version):
    path = tmp_path / ".cursor/hooks.json"
    path.parent.mkdir()
    text = json.dumps({"version": version})
    path.write_text(text)
    for operation in ["setup", "uninstall"]:
        result = CliRunner().invoke(main, [operation, "cursor", "--project-dir", str(tmp_path)])
        assert result.exit_code == 1 and "Unsupported Cursor" in result.output
        assert path.read_text() == text


def test_settings_changed_during_install_are_preserved(tmp_path, monkeypatch):
    from agentlint.adapters import _utils

    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    path.write_text("{}")
    update = _utils.update_hooks
    concurrent = '{"editor": "other settings"}'

    def competing_update(*args, **kwargs):
        path.write_text(concurrent)
        return update(*args, **kwargs)

    monkeypatch.setattr(_utils, "update_hooks", competing_update)
    result = CliRunner().invoke(main, ["setup", "claude", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "changed during update" in result.output
    assert path.read_text() == concurrent
    assert list(path.parent.iterdir()) == [path]
    assert not (tmp_path / "agentlint.yml").exists()


def test_bad_settings_encoding_is_a_clean_cli_error(tmp_path):
    path = tmp_path / ".claude/settings.json"
    path.parent.mkdir()
    path.write_bytes(b"\xff")
    result = CliRunner().invoke(main, ["setup", "claude", "--project-dir", str(tmp_path)])
    assert result.exit_code == 1 and "UTF-8" in result.output
    assert path.read_bytes() == b"\xff"


def test_kimi_preview_reports_unsafe_layout_without_changing_it(tmp_path):
    path = tmp_path / ".kimi/config.toml"
    path.parent.mkdir()
    text = 'hooks = [{ event = "Stop", command = "other-program" }]'
    path.write_text(text)
    for options in [["--dry-run"], []]:
        result = CliRunner().invoke(
            main, ["setup", "kimi", "--project-dir", str(tmp_path), *options]
        )
        assert result.exit_code == 1 and "Cannot safely edit" in result.output
        assert "other-program" not in result.output
        assert ("[[hooks]]" in result.output) == bool(options)
        assert path.read_text() == text


def test_kimi_keeps_other_commands_on_removal_and_handles_missing_newline(tmp_path):
    path = tmp_path / ".kimi/config.toml"
    path.parent.mkdir()
    text = '[[hooks]]\nevent = "Stop"\ncommand = "other-program"'
    path.write_text(text)
    adapter = get_adapter("kimi")
    adapter.uninstall_hooks(str(tmp_path))
    assert path.read_text() == text
    adapter.install_hooks(str(tmp_path))
    adapter.uninstall_hooks(str(tmp_path))
    assert path.read_text() == text + "\n"


def test_hook_command_quotes_interpreter_for_module_fallback(monkeypatch):
    import sys

    from agentlint.adapters._utils import hook_command

    monkeypatch.setattr(sys, "executable", "/My Tools/python")
    assert shlex.split(hook_command(f"{sys.executable} -m agentlint")) == [
        sys.executable,
        "-m",
        "agentlint",
    ]
