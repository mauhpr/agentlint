"""Behavioral contracts for equivalent edits, project scope and CI completeness."""

from __future__ import annotations

import json
import subprocess

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.config import AgentLintConfig
from agentlint.engine import Engine
from agentlint.models import HookEvent, RuleContext
from agentlint.packs import load_project_rules
from agentlint.tool_calls import _edit_preview
from tests.test_ci import GitRepo

POLICY = """severity: strict
packs: [universal]
projects:
  backend/:
    packs: [python]
  frontend/:
    packs: [frontend]
"""


def hook(root, tool, inputs, *, event="PreToolUse", adapter="claude"):
    return CliRunner().invoke(
        main,
        ["check", "--adapter", adapter, "--project-dir", str(root), "--event", event],
        input=json.dumps(dict(tool_name=tool, tool_input=inputs, session_id=tool, cwd=str(root))),
    )


@pytest.mark.parametrize(
    "path,before,after,rule,line",
    [
        (
            "backend/foo.py",
            "try:\n    run()\nexcept ValueError:\n    recover()\n",
            "try:\n    run()\nexcept:\n    recover()\n",
            "no-bare-except",
            3,
        ),
        (
            "backend/foo.py",
            "from lib import Item\n",
            "from lib import *\n",
            "no-wildcard-import",
            1,
        ),
        ("frontend/App.tsx", '<img src="x" alt="x" />\n', '<img src="x" />\n', "a11y-image-alt", 1),
    ],
)
def test_native_changes_match_preview_and_scoped_ci(tmp_path, path, before, after, rule, line):
    repo = GitRepo()
    root = tmp_path / "project"
    root.mkdir()
    repo._run_ci(root, files={path: before}, config=POLICY)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    target = root / path
    patch = "\n".join(
        [
            "*** Begin Patch",
            f"*** Update File: {path}",
            "@@",
            *("-" + x for x in before.splitlines()),
            *("+" + x for x in after.splitlines()),
            "*** End Patch",
        ]
    )
    for result in [
        hook(root, "Write", dict(file_path=str(target), content=after)),
        hook(root, "Edit", dict(file_path=str(target), old_string=before, new_string=after)),
        hook(alias, "apply_patch", dict(command=patch), adapter="codex"),
    ]:
        assert result.exit_code == 0, result.output
        decision = json.loads(result.output)["hookSpecificOutput"]
        assert decision["permissionDecision"] == "deny"
        assert f"[{rule}]" in decision["permissionDecisionReason"]
        assert str(target) in decision["permissionDecisionReason"]
    assert target.read_text() == before
    preview = CliRunner().invoke(
        main, ["check-patch", "--project-dir", str(alias), "--json"], input=patch
    )
    target.write_text(after)
    repo.git(root, "add", path)
    staged = scan(root, "--staged", exit_code=1)
    repo.git(root, "commit", "-qm", "Changed")
    committed = scan(root, "--diff", "HEAD~1...HEAD", exit_code=1)
    assert preview.exit_code == 1
    for data in [json.loads(preview.output), staged, committed]:
        [finding] = [v for v in data["violations"] if v["rule_id"] == rule]
        assert (finding["file_path"], finding["line"], finding["severity"]) == (
            str(target),
            line,
            "error",
        )


def test_sibling_project_does_not_block_an_exception_type_edit(tmp_path):
    repo = GitRepo()
    before = "try:\n    work()\nexcept ValueError:\n    recover()\n"
    after = before.replace("except ValueError:", "except:")
    path = "backend-tools/app.py"
    repo._run_ci(tmp_path, files={path: before}, config=POLICY)
    preview = hook(
        tmp_path, "Edit", dict(file_path=str(tmp_path / path), old_string=before, new_string=after)
    )
    assert preview.exit_code == 0
    assert "deny" not in preview.output
    (tmp_path / path).write_text(after)
    repo.git(tmp_path, "add", path)
    assert scan(tmp_path, "--staged", exit_code=0)["violations"] == []
    repo.git(tmp_path, "commit", "-qm", "Changed type")
    assert scan(tmp_path, "--diff", "HEAD~1...HEAD", exit_code=0)["violations"] == []


def test_nested_projects_do_not_leak_packs_or_repeat_rules(tmp_path, monkeypatch):
    config = AgentLintConfig(
        packs=["universal"],
        projects={
            "api/": {"packs": ["python", "extra", "python"]},
            "api/docs/": {"packs": ["seo"]},
        },
    )
    from agentlint.packs.python.no_wildcard_import import NoWildcardImport

    extra = NoWildcardImport()
    extra.pack = "extra"
    extra.id = "extra-rule"
    monkeypatch.setattr("agentlint.packs.load_installed_rules", lambda: [extra])
    rules = load_project_rules(config, str(tmp_path))
    engine = Engine(config, rules)
    for path, ids in [
        ("api/app.py", ["no-wildcard-import", "extra-rule"]),
        ("api/docs/app.py", []),
        ("api-v2/app.py", []),
        ("api/../app.py", []),
    ]:
        context = RuleContext(
            HookEvent.PRE_TOOL_USE,
            "Edit",
            {"file_path": path},
            str(tmp_path),
            file_content="from x import *\n",
        )
        assert [v.rule_id for v in engine.evaluate(context).violations] == ids


def test_ambiguous_edit_is_deferred_and_verified_on_completion(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [python]\n")
    path = tmp_path / "foo.py"
    path.write_text("from lib import Item\n" * 2)
    inputs = dict(file_path=str(path), old_string="Item", new_string="*")
    preview = hook(tmp_path, "Edit", inputs)
    assert "edit-preview" in preview.output and "no-wildcard-import" not in preview.output
    path.write_text("from lib import *\nfrom lib import Item\n")
    response = hook(tmp_path, "Edit", inputs, event="PostToolUse")
    assert "no-wildcard-import" in response.output and "edit-preview" not in response.output
    path.unlink()
    assert "edit-preview" in hook(tmp_path, "Edit", inputs, event="PostToolUse").output
    assert _edit_preview(inputs, "missing") is None
    assert _edit_preview(dict(old_string="aa", new_string="x"), "aaa") is None
    assert _edit_preview({**inputs, "replace_all": True}, "Item Item") == "* *"


def scan(root, *args, exit_code=0):
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(root), "--format", "json", *args])
    assert result.exit_code == exit_code, (result.output, result.exception)
    return json.loads(result.stdout)


@pytest.mark.parametrize("prepend", [True, False])
def test_ci_findings_independent_of_source_order(tmp_path, prepend):
    old = "".join(f"from m{i} import *\n" for i in range(9))
    added = "".join(f"from m{i} import *\n" for i in range(9, 12))
    repo = GitRepo()
    repo._run_ci(tmp_path, files={"foo.py": old}, config="severity: strict\npacks: [python]\n")
    (tmp_path / "foo.py").write_text(added + old if prepend else old + added)
    report = scan(tmp_path, exit_code=1)
    assert report["status"] == "failed"
    assert (report["new_findings"], report["existing_findings"]) == (3, 9)
    matches = report["violations"]
    assert [v["status"] for v in matches] == ["new"] * 3 + ["existing"] * 9
    assert {v["severity"] for v in matches} == {"error"}
    assert {v["line"] for v in matches} == set(range(1, 13))


def test_grace_is_live_only_and_incomplete_can_be_required(tmp_path):
    GitRepo()._run_ci(tmp_path, config="packs: [python]\n")
    (tmp_path / "foo.py").write_text("import statistics\n")
    report = scan(tmp_path)
    assert report["status"] == "passed"
    assert [v["rule_id"] for v in report["violations"]] == ["no-dead-imports"]
    (tmp_path / "foo.py").write_text("def incomplete(\n")
    for extra, code in [([], 0), (["--require-complete"], 1)]:
        report = scan(tmp_path, *extra, exit_code=code)
        assert report["status"] == "incomplete" and report["files_incomplete"] == 1
        assert report["analysis_diagnostics"]


@pytest.mark.parametrize(
    "policy",
    [
        "packs: [pyhton]\n",
        "packs: [python\n",
        "packs: python\n",
        "projects: [backend]\n",
        "projects: {api: {packs: [pyhton]}}\n",
        "projects: {api: false}\n",
        "severity: permissive\n",
        "rules: {cli-integration: {commands: wrong}}\n",
        "rules: {cli-integration: {commands: [bad]}}\n",
        "rules: {cli-integration: {commands: [{name: foo}]}}\n",
        "rules: {cli-integration: {required: 'no'}}\n",
        "rules: {cli-integration: {severity: warn}}\n",
        "rules: {cli-integration: {scope: bad}}\n",
        "rules: {cli-integration: {timeout: -1}}\n",
        "rules: {cli-integration: {mode: unknown}}\n",
        "rules: {cli-integration: {glob: [bad]}}\n",
        "rules: {cli-integration: {max_output: -100}}\n",
        "rules: {cli-integration: {on: 'Write'}}\n",
    ],
)
def test_invalid_policy_does_not_produce_green_ci(tmp_path, policy):
    (tmp_path / "agentlint.yml").write_text(policy)
    data = scan(tmp_path, exit_code=2)
    assert data["status"] == "incomplete"
    assert data["configuration_error"] and data["rules_evaluated"] == 0
    text = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path)])
    assert "configuration error" in text.output and text.exit_code == 2


@pytest.mark.parametrize(
    "scope,placeholder", [("project", ""), ("file", "{file.path}"), ("file", "{file.snapshot}")]
)
@pytest.mark.parametrize(
    "options,code",
    [
        ({"severity": "error"}, 1),
        ({"required": True}, 1),
        ({"required": False, "severity": "error"}, 0),
        ({"severity": "warning"}, 0),
    ],
)
def test_external_timeouts_have_consistent_completion_policy(
    tmp_path, monkeypatch, scope, placeholder, options, code
):
    command = {"name": "checker", "command": f"external {placeholder}", "scope": scope, **options}
    cfg = {"packs": ["universal"], "rules": {"cli-integration": {"commands": [command]}}}
    repo = GitRepo()
    repo._run_ci(tmp_path, config=json.dumps(cfg))
    (tmp_path / "input.txt").write_text("hello")
    repo.git(tmp_path, "add", "input.txt")
    real_run = subprocess.run

    def timeout(argv, **kwargs):
        if argv[0] == "git":
            return real_run(argv, **kwargs)
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    data = scan(tmp_path, "--staged", exit_code=code)
    [row] = data["external_checks"]
    assert row["status"] == "timeout" and row["required"] is bool(code)
    assert data["status"] == "incomplete" and data["files_incomplete"] == int(scope == "file")
    assert data["violations"][0]["severity"] == ("error" if code else "warning")
    if not code:
        assert (
            scan(tmp_path, "--staged", "--require-complete", exit_code=1)["status"] == "incomplete"
        )


def test_required_unresolved_command_stays_incomplete(tmp_path):
    GitRepo()._run_ci(
        tmp_path,
        config="""packs: [universal]
rules:
  cli-integration:
    required: true
    commands:
      - name: unresolved
        command: echo {missing}
""",
    )
    (tmp_path / "input.txt").write_text("hello")
    report = scan(tmp_path, exit_code=1)
    assert report["status"] == "incomplete"
    [external] = report["external_checks"]
    assert external["status"] == "skipped" and external["required"]
    assert "placeholder" in external["reason"]
