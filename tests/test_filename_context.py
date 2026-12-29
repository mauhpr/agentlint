"""Advise on new names, preserving the full audit of inherited conventions."""

from pathlib import Path

import pytest

from agentlint.config import AgentLintConfig
from agentlint.core.models import FileMove, HookEvent, RuleContext
from agentlint.engine import Engine
from agentlint.packs.quality.naming_conventions import NamingConventions
from tests.test_ci import GitRepo


def context(name="panel-name.js", tool="Write", prior=None, move=None, **rules):
    return RuleContext(
        HookEvent.PRE_TOOL_USE,
        tool,
        {"file_path": name},
        ".",
        file_content_before=prior,
        file_move=move,
        config={"naming-conventions": rules},
    )


def test_native_hook_only_advises_on_new_names():
    engine = Engine(AgentLintConfig(packs=["quality"]), [NamingConventions()])
    assert not engine.evaluate(context(tool="Edit")).violations
    assert not engine.evaluate(context(prior="")).violations
    [new] = engine.evaluate(context()).violations
    assert "panelName.js" in new.suggestion and new.status == "new"
    for name in ["other-name.js", "panel-name.js"]:
        move = FileMove("old/panel-name.js", "new/" + name, "a", "a", 0, 0)
        findings = engine.evaluate(context(name, move=move)).violations
        assert bool(findings) == (name == "other-name.js")


@pytest.mark.parametrize("protected", [False, True])
def test_strict_and_required_advice_preserves_history(protected):
    cfg = AgentLintConfig(
        packs=["quality"],
        severity="standard" if protected else "strict",
        required_rules=["naming-conventions"] if protected else [],
    )
    [old] = Engine(cfg, [NamingConventions()]).evaluate(context(prior="value")).violations
    assert old.status == "existing" and old.suggestion is None


@pytest.mark.parametrize("ext", ["js", "cjs", "mjs"])
def test_javascript_policy_can_differ_from_typescript(ext):
    rule = NamingConventions()
    name = "my-panel." + ext
    assert not rule.evaluate(context(name, typescript="kebab-case"))
    settings = {"javascript": "kebab-case", "typescript": "camelCase"}
    assert not rule.evaluate(context(name, **settings))
    assert rule.evaluate(context("panelView." + ext, **settings))
    assert rule.evaluate(context("my-panel.ts", **settings))
    assert rule.evaluate(context("my-panel.jsx", react_components="PascalCase"))


def test_git_basename_comparison_uses_index_even_if_checkout_changes(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        config="packs: [quality]\n",
        files={"old-panel.js": "first\n", "folder-name.js": "second\n", "panel.js": "third\n"},
    )
    (tmp_path / "old-panel.js").write_text("updated\n")
    (tmp_path / "new-view.js").write_text("created\n")
    (tmp_path / "src").mkdir()
    repo.git(tmp_path, "mv", "folder-name.js", "src/folder-name.js")
    repo.git(tmp_path, "mv", "panel.js", "renamed-panel.js")
    repo.git(tmp_path, "add", ".")
    (tmp_path / "old-panel.js").unlink()
    data = repo.scan(tmp_path, "--staged")
    names = {
        Path(v["file_path"]).name: v
        for v in data["violations"]
        if v["rule_id"] == "naming-conventions"
    }
    assert {key: v["status"] for key, v in names.items()} == {
        "folder-name.js": "existing",
        "old-panel.js": "existing",
        "renamed-panel.js": "new",
        "new-view.js": "new",
    }
    assert all(bool(v["suggestion"]) == (v["status"] == "new") for v in names.values())
