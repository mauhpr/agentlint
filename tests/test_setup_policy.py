"""Project policy must survive every documented setup path."""

from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.config import CONFIG_FILENAMES, load_config

POLICY = "packs: [security]\nseverity: strict\n"


def invoke(root, *args):
    return CliRunner().invoke(main, [*args, "--project-dir", str(root)])


@pytest.mark.parametrize("name", CONFIG_FILENAMES)
@pytest.mark.parametrize(
    "args",
    [
        ("init",),
        ("setup", "claude"),
        ("onboard", "--platform", "claude"),
        ("doctor", "--fix"),
        ("import-agents-md",),
    ],
)
def test_existing_policy_is_neither_replaced_nor_shadowed(tmp_path, name, args):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    (tmp_path / name).write_text(POLICY)
    result = invoke(tmp_path, *args)
    if args[0] in {"init", "import-agents-md"}:
        assert result.exit_code == 1 and name in result.output
    elif args[0] == "doctor":
        assert "Config file: " in result.output and "created agentlint.yml" not in result.output
    else:
        assert result.exit_code == 0, result.output
        assert (tmp_path / ".claude/settings.json").exists()
    assert [p for p in CONFIG_FILENAMES if (tmp_path / p).exists()] == [name]
    assert (tmp_path / name).read_text() == POLICY
    config = load_config(str(tmp_path), strict=True)
    assert "security" in config.packs and config.severity == "strict"


@pytest.mark.parametrize("platform", ["generic", "openai", "mcp"])
def test_instructions_only_setup_has_no_project_side_effects(tmp_path, platform):
    result = invoke(tmp_path, "setup", platform)
    assert result.exit_code == 0 and "No files were changed" in result.output
    removed = invoke(tmp_path, "uninstall", platform)
    assert removed.exit_code == 0 and "No files were changed" in removed.output
    assert not list(tmp_path.iterdir())


def test_user_setup_only_touches_user_settings(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    project = tmp_path / "project"
    project.mkdir()
    result = invoke(project, "setup", "claude", "--global")
    assert result.exit_code == 0, result.output
    assert (home / ".claude/settings.json").exists()
    assert not list(project.iterdir())


def test_preview_matches_project_writes(tmp_path):
    preview = invoke(tmp_path, "setup", "claude", "--dry-run")
    assert preview.exit_code == 0 and "Installed AgentLint" not in preview.output
    assert "Would create" in preview.output and "agentlint.yml" in preview.output
    assert not list(tmp_path.iterdir())
    assert invoke(tmp_path, "setup", "claude").exit_code == 0
    path = tmp_path / "agentlint.yml"
    assert path.exists()
    next_preview = invoke(tmp_path, "setup", "claude", "--dry-run")
    assert "Would create" not in next_preview.output
    assert "agentlint.yml" in next_preview.output


@pytest.mark.parametrize("args", [("init",), ("import-agents-md", "--merge")])
@pytest.mark.parametrize("target_exists", [True, False])
def test_setup_never_writes_through_a_policy_link(tmp_path, args, target_exists):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    target = tmp_path / "shared.yml"
    if target_exists:
        target.write_text(POLICY)
    link = tmp_path / "agentlint.yml"
    link.symlink_to(target)
    result = invoke(tmp_path, *args)
    assert result.exit_code == 1 and link.name in result.output
    assert link.is_symlink()
    assert target.read_text() == POLICY if target_exists else not target.exists()


def test_init_refuses_concurrent_creation(tmp_path, monkeypatch):
    import os

    link = os.link

    def race(src, dst):
        Path(dst).write_text(POLICY)
        link(src, dst)

    monkeypatch.setattr(os, "link", race)
    result = invoke(tmp_path, "init")
    assert result.exit_code == 1 and "agentlint.yml" in result.output
    assert [p.name for p in tmp_path.iterdir()] == ["agentlint.yml"]
    assert (tmp_path / "agentlint.yml").read_text() == POLICY


def test_merge_only_updates_selected_policy_after_preview(tmp_path):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    config = tmp_path / ".agentlint.yml"
    config.write_text(POLICY)
    args = ("import-agents-md", "--merge")
    preview = invoke(tmp_path, *args, "--dry-run")
    assert preview.exit_code == 0 and "security" in preview.output
    assert config.read_text() == POLICY
    result = invoke(tmp_path, *args)
    assert result.exit_code == 0 and str(config) in result.output
    assert not (tmp_path / "agentlint.yml").exists()
    data = yaml.safe_load(config.read_text())
    assert {"security", "python"}.issubset(data["packs"])
    assert data["severity"] == "strict"


@pytest.mark.parametrize(
    "policy",
    [
        "packs: [",
        "rules: null",
        "packs: invalid",
        "false",
        "packs: [security]\npacks: [python]",
        "rules: {custom: {limit: 4, limit: 8}}",
    ],
)
def test_merge_refuses_invalid_policy(tmp_path, policy):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    config = tmp_path / "agentlint.yml"
    config.write_text(policy)
    result = invoke(tmp_path, "import-agents-md", "--merge")
    assert result.exit_code == 1 and config.name in result.output
    assert config.read_text() == policy


@pytest.mark.parametrize("existing", [True, False])
def test_import_keeps_detected_packs(tmp_path, existing):
    (tmp_path / "package.json").write_text('{"dependencies": {"react": "latest"}}')
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    if existing:
        (tmp_path / "agentlint.yml").write_text("stack: auto\n")
    before = load_config(str(tmp_path), strict=True)
    assert "react" in before.packs
    result = invoke(tmp_path, "import-agents-md", "--merge")
    assert result.exit_code == 0, result.output
    assert set(before.packs) <= set(load_config(str(tmp_path), strict=True).packs)


def test_merge_does_not_edit_aliased_rule_settings(tmp_path):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    config = tmp_path / "agentlint.yaml"
    config.write_text("defaults: &shared {custom: {limit: 4}}\nrules: *shared\n")
    result = invoke(tmp_path, "import-agents-md", "--merge")
    assert result.exit_code == 0, result.output
    data = yaml.safe_load(config.read_text())
    assert "drift-detector" in data["rules"]
    assert data["defaults"] == {"custom": {"limit": 4}}


def test_merge_supports_empty_policy(tmp_path):
    (tmp_path / "AGENTS.md").write_text("## Testing\nRun pytest\n")
    config = tmp_path / "agentlint.yaml"
    config.touch()
    result = invoke(tmp_path, "import-agents-md", "--merge")
    assert result.exit_code == 0 and "python" in load_config(str(tmp_path), strict=True).packs


def test_init_refuses_unreadable_policy_directory(tmp_path, monkeypatch):
    def inaccessible(_root):
        raise PermissionError("cannot inspect")

    monkeypatch.setattr("agentlint.cli.find_config_path", inaccessible)
    result = invoke(tmp_path, "init")
    assert result.exit_code == 1 and "cannot inspect" in result.output
    assert not list(tmp_path.iterdir())
