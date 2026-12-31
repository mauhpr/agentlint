"""Installed CI must scan committed changes and preserve local workflow files."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from agentlint import __version__
from agentlint.cli import main


def setup(root: Path, *args):
    return CliRunner().invoke(main, ["ci-setup", "--project-dir", str(root), *args])


def test_workflow_compares_the_event_on_a_clean_checkout(tmp_path):
    def git(*args):
        return subprocess.check_output(
            ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Fixture", *args],
            cwd=tmp_path,
            text=True,
        ).strip()

    def commit(name: str) -> str:
        (tmp_path / name).write_text(f"value = {name!r}\n")
        git("add", ".")
        git("commit", "-qm", name)
        return git("rev-parse", "HEAD")

    git("init", "-q", "-b", "main")
    first = commit("initial.py")
    target = commit("other.py")
    git("checkout", "-q", "-b", "topic", first)
    tip = commit("changed.py")
    assert not git("status", "--porcelain")

    preview = setup(tmp_path, "--dry-run")
    assert preview.exit_code == 0
    workflow = yaml.load(preview.output, Loader=yaml.BaseLoader)
    assert workflow["permissions"] == {"contents": "read"}
    checkout, installer, check = workflow["jobs"]["agentlint"]["steps"]
    assert checkout["with"]["ref"] == "${{ github.event.pull_request.head.sha || github.sha }}"
    assert checkout["with"]["fetch-depth"] == "0"
    assert checkout["with"]["persist-credentials"] == "false"
    assert (
        check["env"]["BASE_SHA"]
        == "${{ github.event.pull_request.base.sha || github.event.before }}"
    )
    for step in checkout, installer:
        assert len(step["uses"].split("@")[1]) == 40

    for event, base, expected, changed, evaluated in (
        ("pull_request", target, f"{target}...HEAD", 1, 1),
        ("push", target, f"{target}..HEAD", 2, 1),
        ("push", "0" * len(tip), None, 2, 2),
    ):
        command = subprocess.check_output(
            ["bash", "-eu", "-c", "uvx() { printf '%s\\n' \"$@\"; }\n" + check["run"]],
            cwd=tmp_path,
            env={**os.environ, "BASE_SHA": base, "GITHUB_EVENT_NAME": event},
            text=True,
        ).splitlines()
        assert command[:6] == [
            "--no-config",
            "--python",
            "3.14",
            "--from",
            f"agentlint=={__version__}",
            "agentlint",
        ]
        assert command[6:8] == ["ci", "--diff"]
        if expected:
            assert command[8] == expected
        assert command[9:] == ["--format", "text"]
        summary = CliRunner().invoke(
            main, [*command[6:9], "--project-dir", str(tmp_path), "--format", "json"]
        )
        assert summary.exit_code == 0, summary.output
        result = json.loads(summary.output)
        assert result["snapshot"] == "commit"
        assert (result["files_changed"], result["files_evaluated"]) == (changed, evaluated)
    assert not git("status", "--porcelain")


def test_ci_setup_keeps_existing_pins_and_content(tmp_path):
    target = tmp_path / ".github/workflows/agentlint.yml"
    target.parent.mkdir(parents=True)
    previous = b"name: Custom\r\n# pinned by maintainers\r\n"
    target.write_bytes(previous)
    result = setup(tmp_path)
    assert result.exit_code == 1 and "--dry-run" in result.output
    assert target.read_bytes() == previous
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize(
    "level", [".github", ".github/workflows", ".github/workflows/agentlint.yml"]
)
def test_ci_setup_does_not_write_through_links(tmp_path, level):
    root = tmp_path / "checkout"
    path = root / level
    path.parent.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    path.symlink_to(outside / "workflow.yml" if level.endswith(".yml") else outside)
    assert setup(root).exit_code == 1
    assert path.is_symlink() and not list(outside.iterdir())


def test_ci_setup_disk_failure_keeps_the_destination_absent(monkeypatch, tmp_path):
    def out_of_space(fd):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", out_of_space)
    result = setup(tmp_path)
    assert result.exit_code == 1 and "No space" in result.output
    assert not list((tmp_path / ".github/workflows").iterdir())
