"""An incomplete target or stale policy must not become a portable approval."""

from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from agentlint.agentchute import policy
from agentlint.cli import main
from tests.test_decision_contract import portable, proposal


@pytest.mark.parametrize("directive", ["ignore-file", "ignore file-snapshot"])
def test_inline_comments_cannot_certify_an_unreadable_original(tmp_path, directive):
    (tmp_path / "folder").mkdir()
    report = portable(
        tmp_path, "file_write", {"path": "folder", "content": f"# agentlint:{directive}"}, code=2
    )
    assert report["decision"] == "incomplete"
    assert any(v["rule_id"] == "file-snapshot" for v in report["violations"])


def test_relative_project_is_resolved_once_across_adapters(tmp_path, monkeypatch):
    root = tmp_path / "src"
    root.mkdir()
    (root / "target.py").write_text("x = 1\n")
    monkeypatch.chdir(tmp_path)
    request = {"path": "target.py", "old_string": "x = 1", "new_string": "x = 2"}
    for adapter in ("codex", "claude"):
        data = portable("src", "Edit", request, adapter=adapter, event="PreToolUse")
        assert data["decision"] == "allow"
    monkeypatch.chdir(root)
    (root / "agentlint.yml").write_text("packs: [universal]\nrules:\n  ignore_paths: ['sub/*']\n")
    for adapter in ("codex", "claude"):
        result = portable(
            ".",
            "Write",
            {"path": "sub/new.py", "content": "pass\n"},
            code=2,
            adapter=adapter,
            event="PreToolUse",
        )
        assert result["decision"] == "incomplete"


def test_patch_keeps_every_unchecked_target_and_denial_wins(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal]\nrules:\n  ignore_paths: [ignore.py, second.py]\n"
    )
    skipped = "*** Add File: ignore.py\n+x = 1\n*** Add File: second.py\n+y = 2\n"
    for extra, code, status in [
        ("", 2, "incomplete"),
        ("*** Add File: ok.py\n+pass\n", 2, "incomplete"),
        ("*** Add File: .env\n+# sample\n", 1, "deny"),
    ]:
        patch = "*** Begin Patch\n" + skipped + extra + "*** End Patch"
        result = CliRunner().invoke(
            main, ["check-patch", "--project-dir", str(tmp_path), "--json"], input=patch
        )
        assert result.exit_code == code, result.output
        report = json.loads(result.stdout)
        assert report["decision"] == status
        assert {row["file_path"] for row in report["analysis_diagnostics"]} == {
            str(tmp_path.resolve() / name) for name in ("ignore.py", "second.py")
        }


@pytest.mark.parametrize("value", ["\0", "\ud800"])
def test_invalid_patch_text_has_a_controlled_denial(tmp_path, value):
    patch = (
        "*** Begin Patch\n*** Add File: hidden-filename-probe"
        + value
        + ".py\n+x = 1\n*** End Patch"
    )
    result = portable(
        tmp_path, "apply_patch", {"command": patch}, adapter="codex", event="PreToolUse", code=1
    )
    assert result["decision"] == "deny"
    assert "hidden-filename-probe" not in json.dumps(result)


def test_bad_event_and_malformed_tool_text_have_safe_errors(tmp_path):
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert not proposal(tmp_path, raw, event="unsupported", code=2).stdout
    assert not proposal(tmp_path, raw, adapter="unsupported", code=2).stdout
    for tool, inputs in (
        ("Bash", {"command": "ls\udc00"}),
        ("Write", {"path": "bad.py", "content": "\ud800"}),
        ("Edit", {"path": "bad.py", "old_string": "ok", "new_string": "\ud800"}),
    ):
        assert not proposal(tmp_path, {"tool_name": tool, "tool_input": inputs}, code=2).stdout


@pytest.mark.parametrize("cached", [None, {}, {"version": 1}])
def test_header_and_rule_share_the_evaluated_policy_snapshot(tmp_path, monkeypatch, cached):
    seen = []
    match = {"field": "tool_name", "operator": "equals", "value": "Bash"}

    def load(*, strict=False):
        seen.append(strict)
        if len(seen) > 1:
            return {"version": 2}
        if not cached:
            return cached
        return {**cached, "rules": [{"id": "local", "match": match, "locked": True}]}

    monkeypatch.setattr(policy, "load_cached_policy", load)
    (tmp_path / "agentlint.yml").write_text("packs: [universal]\nrecording:\n  enabled: true\n")
    report = portable(tmp_path, "Bash", {"command": "ls"})
    assert seen == [True]
    sources = [r for r in report["policy_sources"] if r["kind"] == "AgentChute cache"]
    if cached is None:
        assert not sources
    else:
        assert len(sources) == 1 and sources[0]["version"] == cached.get("version")
    if cached:
        (finding,) = [v for v in report["violations"] if v["rule_id"] == "local"]
        assert "v1 " in finding["policy_source"]


@pytest.mark.parametrize(
    ("tool", "args", "meta"),
    [
        ("Bash", {"command": "ls"}, {"agent_id": {"unexpected": True}}),
        ("apply_patch", {"command": "anything", "cmd": "something else"}, {}),
        ("apply_patch", {"command": None}, {}),
        ("apply_patch", {"command": "anything", "workdir": "\ud800"}, {}),
        ("Edit", {"path": "old", "old_string": "x", "new_string": "y", "replace_all": 1}, {}),
    ],
)
def test_proposal_metadata_never_selects_a_different_operation(tmp_path, tool, args, meta):
    result = proposal(
        tmp_path,
        {"tool_name": tool, "tool_input": args, **meta},
        adapter="codex",
        event="PreToolUse",
        code=2,
    )
    assert not result.stdout
    assert "something else" not in result.stderr


def test_unchecked_target_in_plain_preview_names_the_file(tmp_path):
    (tmp_path / "agentlint.yml").write_text("rules:\n  ignore_paths: [ignored.py]\n")
    patch = "*** Begin Patch\n*** Add File: ignored.py\n+x = 1\n*** End Patch"
    result = CliRunner().invoke(main, ["check-patch", "--project-dir", str(tmp_path)], input=patch)
    assert result.exit_code == 2
    assert "ignored.py" in result.output and "No applicable policy checks" in result.output


def test_malformed_import_and_nonregular_source_are_explicit():
    import os

    from agentlint.history import check_summary
    from agentlint.utils.paths import read_snapshot

    with pytest.raises(ValueError, match="Expected an AgentLint ci report"):
        check_summary([], {})
    with pytest.raises(OSError, match="regular source file"):
        read_snapshot(os.devnull)


def test_invalid_cached_rule_construction_cannot_grant_approval(tmp_path, monkeypatch):
    match = {"field": "tool_name", "operator": "equals", "value": "Bash"}
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "policy.json").write_text(json.dumps({"rules": [{"id": "local", "match": match}]}))

    def broken_rule(*args, **kwargs):
        raise RuntimeError("private-policy-field")

    monkeypatch.setattr(policy, "DeclarativePolicyRule", broken_rule)
    result = proposal(tmp_path, {"tool_name": "Bash", "tool_input": {"command": "ls"}}, code=2)
    assert not result.stdout and "private-policy-field" not in result.stderr


@pytest.mark.parametrize("available", [True, False])
def test_native_warning_or_metadata_failure_never_removes_an_independent_guard(
    tmp_path, monkeypatch, available
):
    def local_packs(_snapshot):
        if available:
            return ["uninstalled"]
        raise OSError("private metadata")

    monkeypatch.setattr(policy, "missing_required_packs", local_packs)
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", "claude", "--event", "PreToolUse", "--project-dir", str(tmp_path)],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "cp before.py after.py"}}),
    )
    assert result.exit_code == 0
    assert json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert ("uninstalled" in result.stdout) is available
    assert "policy explain" in result.stdout
    assert "private metadata" not in result.output


@pytest.mark.parametrize(
    "fields",
    [
        {"session_id": "\ud800"},
        {"agent_id": "\ud800"},
        {"agent_id": []},
        {"tool_use_id": "\0"},
        {"agent_id": "first", "subagent_id": "second"},
        {"tool_call_id": "first", "call_id": "second"},
        {"cwd": "bad\udfff"},
        {"workdir": ".."},
        {"file_path": "another-file"},
        {"path": "another-file"},
        {"old_string": "unrelated"},
        {"tool_response": {"exit_code": 0}},
        {"hook_event_name": "PostToolUse"},
    ],
)
def test_portable_envelope_rejects_ambiguous_or_invalid_metadata(tmp_path, fields):
    data = {"tool_name": "Write", "tool_input": {"file_path": "new.txt", "content": "ok"}}
    out = proposal(tmp_path, {**data, **fields}, adapter="codex", event="PreToolUse", code=2)
    assert not out.stdout and "another-file" not in out.stderr


def test_portable_envelope_accepts_scoped_unicode_identifiers(tmp_path):
    fields = {
        "session_id": "会話-1",
        "agent_id": "réviseur",
        "tool_call_id": "call-1",
        "hook_event_name": "PreToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "ls"},
    }
    out = proposal(tmp_path, fields, adapter="codex", event="PreToolUse")
    assert json.loads(out.stdout)["decision"] == "allow"


def test_replacement_flags_need_a_replacement_pair(tmp_path):
    args = {"file_path": "new.py", "content": "pass", "replace_all": True}
    out = proposal(tmp_path, {"tool_name": "Edit", "tool_input": args}, code=2)
    assert not out.stdout


@pytest.mark.parametrize("directive", ["ignore-file", "ignore retention"])
@pytest.mark.parametrize("locked", [True, False])
def test_inline_exceptions_only_hide_optional_policy_findings(
    tmp_path, monkeypatch, directive, locked
):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    match = {"field": "tool_name", "operator": "equals", "value": "Write"}
    rule = {"id": "retention", "locked": locked, "severity": "error", "match": match}
    (tmp_path / "policy.json").write_text(json.dumps({"version": 1, "rules": [rule]}))
    content = f"# agentlint:{directive}\nvalue = 1"
    report = portable(
        tmp_path, "Write", {"path": "sample.py", "content": content}, code=int(locked)
    )
    assert report["decision"] == ("deny" if locked else "allow")
    assert ("retention" in [v["rule_id"] for v in report["violations"]]) == locked
    patch = (
        "*** Begin Patch\n*** Add File: sample.py\n+"
        + content.replace("\n", "\n+")
        + "\n*** End Patch"
    )
    preview = CliRunner().invoke(
        main, ["check-patch", "--project-dir", str(tmp_path), "--json"], input=patch
    )
    assert preview.exit_code == int(locked)
    assert json.loads(preview.stdout)["decision"] == report["decision"]


@pytest.mark.parametrize("required", [True, False])
@pytest.mark.parametrize("manual", [True, False])
def test_protected_advice_stays_visible_across_session_suppression(tmp_path, required, manual):
    from agentlint.config import AgentLintConfig
    from agentlint.core import HookEvent, RuleContext
    from agentlint.engine import Engine

    config = AgentLintConfig(packs=["universal"], required_rules=["retention"] if required else [])
    match = {"field": "tool_name", "operator": "equals", "value": "Write"}
    rules = policy.build_policy_rules(
        {
            "rules": [
                {"id": "retention", "match": match, "locked": not required},
                {"id": "optional", "match": match},
            ]
        }
    )
    engine = Engine(config, rules)
    state = {"suppressed_rules": ["retention", "optional"]} if manual else {}
    context = RuleContext(
        HookEvent.PRE_TOOL_USE,
        "Write",
        {"file_path": "sample.py", "content": "ok"},
        project_dir=str(tmp_path),
        session_state=state,
        config={"auto_suppress_after": 1},
    )
    engine.evaluate(context)
    assert [v.rule_id for v in engine.evaluate(context).violations] == ["retention"]
    if not manual:
        assert state["suppressed_rules"] == ["optional"]


def test_failed_locked_policy_guard_still_blocks(tmp_path, monkeypatch):
    from agentlint.config import AgentLintConfig
    from agentlint.core import HookEvent, RuleContext
    from agentlint.engine import Engine

    def failure(*args):
        raise ValueError("private-policy-detail")

    rule = policy.DeclarativePolicyRule({"id": "retention", "locked": True, "severity": "error"})
    monkeypatch.setattr(rule, "evaluate", failure)
    result = Engine(AgentLintConfig(), [rule]).evaluate(
        RuleContext(
            HookEvent.PRE_TOOL_USE, "Bash", {"command": "wc -l a"}, project_dir=str(tmp_path)
        )
    )
    assert result.decision == "deny"
    assert result.failed_rule_ids == [rule.id]
    assert "private-policy-detail" not in json.dumps(result.to_dict())


@pytest.mark.parametrize("field", ["file_path", "tool_input.file_path"])
@pytest.mark.parametrize(
    ("path", "cwd", "blocked"),
    [
        ("src/main.py", ".", True),
        ("main.py", "src", True),
        ("../src/main.py", "tools", True),
        ("linked/main.py", ".", True),
        ("src/main.py", "tools", False),
        ("src-backup/main.py", ".", False),
    ],
)
def test_cached_policy_paths_match_the_project_after_normalization(
    tmp_path, monkeypatch, field, path, cwd, blocked
):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    for name in ("src", "tools", "tools/src", "src-backup"):
        (tmp_path / name).mkdir()
    (tmp_path / "linked").symlink_to(tmp_path / "src", target_is_directory=True)

    def inspect(expected):
        match = {"field": field, "operator": "path_under", "value": expected}
        rule = {"id": "project-path", "match": match, "locked": True, "severity": "error"}
        (tmp_path / "policy.json").write_text(json.dumps({"version": 9, "rules": [rule]}))
        report = portable(
            tmp_path, "Write", {"path": path, "cwd": cwd, "content": "pass\n"}, code=int(blocked)
        )
        assert ("project-path" in [v["rule_id"] for v in report["violations"]]) == blocked

    inspect(str(tmp_path / "src"))
    inspect("src")


@pytest.mark.parametrize("value", [False, 0])
def test_cached_rule_checks_the_declared_scalar_without_erasing_zero_or_false(tmp_path, value):
    from agentlint.core import HookEvent, RuleContext

    match = {"field": "tool_input.flag", "operator": "equals", "value": value}
    rule = policy.DeclarativePolicyRule({"id": "flag", "match": match})
    for data, expected in (({"flag": value}, True), ({"flag": ""}, False), ({}, False)):
        context = RuleContext(HookEvent.PRE_TOOL_USE, "Write", data, str(tmp_path))
        assert bool(rule.evaluate(context)) == expected


def test_git_snapshot_policy_never_follows_live_links(tmp_path):
    from agentlint.core import HookEvent, RuleContext

    (tmp_path / "src").mkdir()
    (tmp_path / "linked").symlink_to(tmp_path / "src", target_is_directory=True)
    match = {"field": "file_path", "operator": "path_under", "value": "src"}
    rule = policy.DeclarativePolicyRule({"id": "project-path", "match": match})
    for directory in ("linked", "src"):
        path = str(tmp_path / directory / "main.py")
        context = RuleContext(
            HookEvent.PRE_TOOL_USE, "Write", {"file_path": path}, str(tmp_path), ci_scan=object()
        )
        assert bool(rule.evaluate(context)) == (directory == "src")


@pytest.mark.parametrize("alias", ["plain.py", ".env"])
@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_portable_file_symlink_never_loses_either_protection(tmp_path, alias, tool):
    target = ".env" if alias == "plain.py" else "plain.py"
    (tmp_path / target).write_text("ok = 1\n")
    (tmp_path / alias).symlink_to(target)
    args = {"old_string": "1", "new_string": "2"} if tool == "Edit" else {"content": "ok = 2\n"}
    response = proposal(
        tmp_path, {"tool_name": tool, "tool_input": {"path": alias, **args}}, code=2
    )
    assert not response.stdout and "symlink" in response.stderr
    assert (tmp_path / target).read_text() == "ok = 1\n"


@pytest.mark.parametrize("tool", ["Edit", "Write"])
@pytest.mark.parametrize("via", ["workdir", "path"])
def test_portable_directory_alias_respects_the_physical_policy(tmp_path, tool, via):
    (tmp_path / "sub").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "sub", target_is_directory=True)
    (tmp_path / "agentlint.yml").write_text("rules:\n  ignore_paths: [sub/omitted.py]\n")
    (tmp_path / "sub" / "omitted.py").write_text("ok = 1\n")
    args = {"old_string": "1", "new_string": "2"} if tool == "Edit" else {"content": "ok = 2\n"}
    if via == "workdir":
        args.update(workdir="alias", path="omitted.py")
    else:
        args["path"] = "alias/omitted.py"
    report = portable(tmp_path, tool, args, code=2)
    assert report["decision"] == "incomplete"
    assert report["analysis_diagnostics"][0]["file_path"].endswith("sub/omitted.py")


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_non_utf8_original_cannot_certify_a_portable_replacement(tmp_path, tool):
    file = tmp_path / "before.py"
    file.write_bytes(b"# caf\xe9\nvalue = 1\n")
    args = {"old_string": "1", "new_string": "2"} if tool == "Edit" else {"content": "ok = 2\n"}
    report = portable(tmp_path, tool, {"file_path": str(file), **args}, code=2)
    assert report["decision"] == "incomplete"
    assert any(row["rule_id"] == "file-snapshot" for row in report["violations"])
    assert "caf" not in json.dumps(report)


@pytest.mark.parametrize("adapter", ["claude", "codex", "generic"])
@pytest.mark.parametrize(
    "broken",
    [
        "",
        "private-marker",
        '{"hidden":"private-marker","count":' + "1" * 5000 + "}",
        '{"tool_name":"private-marker","tool_name":"Bash","tool_input":{"command":"ls"}}',
    ],
    ids=["empty", "invalid", "oversized", "duplicate"],
)
def test_unparseable_native_pre_tool_input_uses_host_denial(tmp_path, adapter, broken):
    event = "pre_tool_use" if adapter == "generic" else "PreToolUse"
    args = ["check", "--project-dir", str(tmp_path), "--adapter", adapter, "--event", event]
    response = CliRunner().invoke(main, args, input=broken)
    assert response.exit_code == int(adapter == "generic"), response.output
    assert "private-marker" not in response.output
    data = json.loads(response.stdout)
    if adapter == "generic":
        assert data["blocked"] is True
        assert data["violations"][0]["certainty"] == "unknown"
    else:
        assert data["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "hook-input" in response.stdout and adapter in response.stdout
    assert not proposal(tmp_path, broken, code=2).stdout


@pytest.mark.parametrize("directive", ["ignore-file", "ignore approval-self-grant"])
def test_an_inline_directive_cannot_grant_approvals(tmp_path, monkeypatch, directive):
    path = tmp_path / "protected.jsonl"
    monkeypatch.setenv("AGENTLINT_APPROVALS_FILE", str(path))
    content = f"# agentlint:{directive}\n"
    report = portable(tmp_path, "Write", {"path": str(path), "content": content}, code=1)
    assert any(v["rule_id"] == "approval-self-grant" for v in report["violations"])
    assert not path.exists()


@pytest.mark.parametrize("cwd", ["backend", "alias", "tools/../backend"])
def test_physical_cwd_selects_the_same_pack_for_writes_and_patches(tmp_path, cwd):
    (tmp_path / "backend").mkdir()
    (tmp_path / "tools").mkdir()
    (tmp_path / "alias").symlink_to("backend", target_is_directory=True)
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal]\nseverity: strict\nprojects:\n  backend/:\n    packs: [python]\n"
    )
    line = "from example import *"
    report = portable(tmp_path, "Write", {"path": "main.py", "content": line, "cwd": cwd}, code=1)
    patch = f"*** Begin Patch\n*** Add File: main.py\n+{line}\n*** End Patch"
    args = ["check-patch", "--project-dir", str(tmp_path), "--cwd", cwd, "--json"]
    response = CliRunner().invoke(main, args, input=patch)
    assert response.exit_code == 1, response.output
    for data in (report, json.loads(response.stdout)):
        assert any(row["rule_id"] == "no-wildcard-import" for row in data["violations"])


@pytest.mark.parametrize(
    "bad",
    [
        {"required_packs": ["private-marker"]},
        {"required_packs": [None]},
        {"required_packs": [{"id": "private-marker"}]},
        {"required_packs": [{"name": " "}]},
        {"required_packs": [{"name": True}]},
        {"required_packs": [{"type": "cloud_feed"}]},
        {"required_packs": None},
        {"required_packs": {}},
        {"version": True},
    ],
)
def test_a_malformed_cached_requirement_never_approves_a_proposal(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "policy.json").write_text(json.dumps({"version": 1, **bad}))
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    check = proposal(tmp_path, raw, code=2)
    patch = "*** Begin Patch\n*** Add File: ok.py\n+pass\n*** End Patch"
    preview = CliRunner().invoke(
        main, ["check-patch", "--project-dir", str(tmp_path), "--json"], input=patch
    )
    for response in (check, preview):
        assert response.exit_code == 2
        assert not response.stdout
        assert "Cannot load all configured policy rules" in response.stderr
        assert "private-marker" not in response.output
    ci = CliRunner().invoke(main, ["ci", "--format", "json", "--project-dir", str(tmp_path)])
    assert ci.exit_code == 2 and json.loads(ci.stdout)["status"] == "incomplete"
    assert "private-marker" not in ci.output


def test_policy_cache_may_be_absent_or_linked_but_never_silently_broken(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert json.loads(proposal(tmp_path, raw).stdout)["decision"] == "allow"
    cache = tmp_path / "policy.json"
    cache.symlink_to("managed.json")
    assert not proposal(tmp_path, raw, code=2).stdout
    # A required installed distribution, even when running from a source tarball.
    packs = [
        {"name": "click"},
        {"type": "cloud_feed", "id": "managed"},
        {"managed_by": "agentchute", "id": "linked"},
    ]
    match = {"field": "tool_name", "operator": "equals", "value": "Bash"}
    rule = {"id": "test-cache", "match": match, "locked": True, "severity": "error"}
    doc = {"version": 1, "required_packs": packs, "rules": [rule]}
    (tmp_path / "managed.json").write_text(json.dumps(doc))
    assert json.loads(proposal(tmp_path, raw, code=1).stdout)["decision"] == "deny"
    rule["source"] = "unsupported"
    (tmp_path / "managed.json").write_text(json.dumps(doc))
    assert not proposal(tmp_path, raw, code=2).stdout
    rule["enabled"] = False
    (tmp_path / "managed.json").write_text(json.dumps(doc))
    assert json.loads(proposal(tmp_path, raw).stdout)["decision"] == "allow"


@pytest.mark.parametrize(
    ("filename", "code"),
    [
        ("policy.json", 2),
        ("agentlint.yml", 2),
        ("policy-meta.json", 0),
        ("package.json", 0),
        ("AGENTS.md", 0),
    ],
)
def test_policy_and_detection_reads_never_wait_for_a_writer(tmp_path, monkeypatch, filename, code):
    import os
    import subprocess
    import sys

    if not hasattr(os, "mkfifo"):
        pytest.skip("Named pipes require POSIX")
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    os.mkfifo(tmp_path / filename)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "agentlint",
            "check",
            "--adapter",
            "generic",
            "--event",
            "pre_tool_use",
            "--format",
            "decision",
        ],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
        text=True,
        capture_output=True,
        cwd=tmp_path,
        timeout=4,
    )
    assert result.returncode == code, result.stderr
    if code == 0:
        assert json.loads(result.stdout)["decision"] == "allow"
    else:
        assert not result.stdout and "policy" in result.stderr


def test_unreadable_repository_policy_is_not_an_absent_policy(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "agentlint.yml").symlink_to("missing.yml")
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert not proposal(root, raw, code=2).stdout
    workspace = tmp_path / "agentlint.yml"
    workspace.write_text("workspace: {}\n")
    monkeypatch.setenv("AGENTLINT_WORKSPACE_CONFIG", str(workspace))
    assert not proposal(root, raw, code=2).stdout
    (root / "missing.yml").write_text("packs: [universal]\n")
    assert json.loads(proposal(root, raw).stdout)["decision"] == "allow"


def test_kimi_same_file_edits_remain_paired_by_the_supplied_call_id(tmp_path):
    from agentlint.adapters import get_adapter
    from agentlint.adapters.normalize import activity_payload, hook_context, validate_proposal
    from agentlint.models import HookEvent
    from agentlint.session import edit_key

    def key(**identity):
        raw = {"tool_name": "Write", "tool_input": {"path": "x.py", "content": "pass"}, **identity}
        native = activity_payload(get_adapter("kimi"), raw, native_event="PreToolUse")
        if len(identity) == 1:
            validate_proposal(raw, native, "kimi", "PreToolUse")
        context = hook_context("kimi", HookEvent.PRE_TOOL_USE, native, str(tmp_path), {}, None)
        return edit_key(context, context.file_path)

    assert key(call_id="first") != key(call_id="second")
    assert key(call_id="first") == key(tool_call_id="first") == key(tool_use_id="first")
    assert key(tool_call_id="first", tool_use_id="other") == key(call_id="first")


def test_replace_all_previews_budget_the_exact_utf8_growth(tmp_path, monkeypatch):
    from agentlint import tool_calls

    monkeypatch.setattr(tool_calls, "MAX_FILE_BYTES", 8)
    args = {"path": "a.txt", "old_string": "aa", "new_string": "áá", "replace_all": True}
    assert tool_calls._edit_preview(args, "aaaa") == "áááá"
    assert tool_calls._edit_preview(args, "aaaaa") is None
    assert tool_calls._edit_preview({**args, "new_string": "x" * 9}, "aa") is None
    assert tool_calls._edit_preview({**args, "new_string": "X"}, "aaaaa") == "XXa"
    (tmp_path / "a.txt").write_text("aaaaa")
    report = portable(tmp_path, "Edit", args, code=2)
    assert report["decision"] == "incomplete"
    assert any(v["rule_id"] == "edit-preview" for v in report["violations"])
    assert (tmp_path / "a.txt").read_text() == "aaaaa"


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("Bash", {}),
        ("shell", {"command": "pwd", "cmd": "cp a b"}),
        ("Write", {"path": "main.py"}),
        ("file_write", {"content": "x = 1"}),
        ("Write", {"path": "main.py", "content": "pass", "cwd": "missing/.."}),
        ("Edit", {"path": "main.py", "old_string": "x"}),
        ("Write", {"path": "main.py", "file_path": "other.py", "content": "pass"}),
        ("Bash", {"command": "pwd", "cwd": ".."}),
        ("Write", {"path": "main.py", "content": "pass", "workdir": ""}),
    ],
)
def test_embedded_file_and_shell_calls_require_one_complete_operation(
    tmp_path, monkeypatch, name, args
):
    from agentlint.adapters.mcp import MCPAdapter
    from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    request = {"tool_name": name, "tool_input": args}
    assert not proposal(tmp_path, request, code=2).stdout
    violations = MCPAdapter().check_event("pre_tool_use", name, args)
    row = OpenAIAgentsAdapter().evaluate_tool_call(name, args, str(tmp_path))
    assert row["decision"] == "incomplete" and row["tripwire_triggered"]
    assert violations[0]["certainty"] == row["violations"][0]["certainty"] == "unknown"


@pytest.mark.parametrize("conflict", [False, True])
def test_embedded_content_agrees_with_the_proposed_write(tmp_path, monkeypatch, conflict):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    args = {"file_path": "new.py"}
    if conflict:
        args["text"] = "other = True"
    result = MCPAdapter().check_event("pre_tool_use", "Write", args, file_content="x = 1")
    assert bool(result) == conflict
    if conflict:
        assert result[0]["certainty"] == "unknown"


def test_previews_respect_locked_paths_after_resolving_the_patch_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    (tmp_path / "src").mkdir()
    (tmp_path / "linked").symlink_to("src", target_is_directory=True)
    match = {"field": "file_path", "operator": "path_under", "value": "src"}
    rule = {"id": "review-src", "match": match, "locked": True, "severity": "error"}
    (tmp_path / "policy.json").write_text(json.dumps({"version": 2, "rules": [rule]}))
    patch = "*** Begin Patch\n*** Add File: clean.py\n+pass\n*** End Patch"
    args = ["check-patch", "--json", "--project-dir", str(tmp_path), "--cwd", "linked"]
    response = CliRunner().invoke(main, args, input=patch)
    assert response.exit_code == 1
    assert "review-src" in {v["rule_id"] for v in json.loads(response.stdout)["violations"]}


def test_ci_resolves_the_repository_before_loading_policy(tmp_path):
    real = tmp_path / "repo"
    (real / "child").mkdir(parents=True)
    (tmp_path / "alias").symlink_to(real / "child", target_is_directory=True)
    (real / "agentlint.yml").write_text("severity: malformed\n")
    (tmp_path / "agentlint.yml").write_text("packs: [universal]\n")
    args = ["ci", "--format", "json", "--project-dir", str(tmp_path / "alias" / "..")]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 2
    report = json.loads(result.stdout)
    assert report["status"] == "incomplete" and "severity" in report["configuration_error"]


def test_policy_link_loop_is_an_error_on_all_supported_python_versions(tmp_path, monkeypatch):
    from agentlint.utils.paths import read_local_text

    policy = tmp_path / "policy.json"
    policy.symlink_to(policy.name)
    with pytest.raises(OSError):
        read_local_text(policy)

    def legacy_loop(*args, **kwargs):
        raise RuntimeError("synthetic link loop")

    monkeypatch.setattr(type(policy), "resolve", legacy_loop)
    with pytest.raises(OSError, match="Cannot resolve"):
        read_local_text(policy)


def test_embedded_reports_bad_paths_and_zero_dispatch_explicitly(tmp_path, monkeypatch):
    from agentlint.adapters.mcp import MCPAdapter
    from agentlint.proposals import load_proposal_config

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    adapter = MCPAdapter()
    invalid = adapter.check_event("pre_tool_use", "Read", {"file_path": "\0bad"})
    assert invalid[0]["certainty"] == "unknown" and "bad" not in invalid[0]["message"]
    config = load_proposal_config(str(tmp_path))
    monkeypatch.setattr("agentlint.proposals.load_proposal_rules", lambda *_: [])
    monkeypatch.setattr("agentlint.proposals.load_proposal_config", lambda *_: config)
    empty = adapter.check_event("pre_tool_use", "Bash", {"command": "ls"})
    assert empty[0]["certainty"] == "unknown" and "No applicable" in empty[0]["message"]


@pytest.mark.parametrize("tool", ["Bash", "shell", "MCP:shell"])
def test_mcp_shell_never_uses_inline_directives_from_file_metadata(tmp_path, monkeypatch, tool):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    payload = {"command": "cp before.py after.py"}
    adapter = MCPAdapter()
    baseline = adapter.check_event("pre_tool_use", tool, payload)
    assert any(v["rule_id"] == "no-bash-file-write" for v in baseline)
    assert adapter.check_event("pre_tool_use", tool, payload, "# agentlint:ignore-file") == baseline


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_mcp_post_tool_requires_a_supplied_or_observed_result(tmp_path, monkeypatch, tool):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    adapter = MCPAdapter()
    payload = {"file_path": "missing.py", "content": "# agentlint:ignore-file"}
    gap = adapter.check_event("post_tool_use", tool, payload)
    assert any(v["rule_id"] == "file-snapshot" and v["certainty"] == "unknown" for v in gap)
    malformed = adapter.check_event("post_tool_use", tool, payload, file_content=123)
    assert any(
        v["rule_id"] == "analysis-incomplete" and v["certainty"] == "unknown" for v in malformed
    )
    checked = adapter.check_event("post_tool_use", tool, payload, file_content="pass\n")
    assert all(v["rule_id"] != "file-snapshot" for v in checked)


def test_unpaired_mcp_write_has_identical_size_evidence_for_either_content_source(
    tmp_path, monkeypatch
):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    (tmp_path / "agentlint.yml").write_text(
        "severity: strict\nrules:\n  no-large-diff: {max_lines_added: 2}\n"
    )
    code = "x = 1\n" * 5
    (tmp_path / "other.py").write_text(code)
    inputs = {"file_path": "other.py", "content": code}
    adapter = MCPAdapter()
    disk = adapter.check_event("post_tool_use", "Write", inputs)
    supplied = adapter.check_event("post_tool_use", "Write", inputs, file_content=code)
    assert any("no-large-diff" in v["message"] and v["certainty"] == "unknown" for v in disk)
    assert supplied == disk


@pytest.mark.parametrize("tool", ["write_file", "", "Read"])
def test_unmapped_mcp_content_operation_is_never_an_empty_success(tmp_path, monkeypatch, tool):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    adapter = MCPAdapter()
    assert adapter.check_content("data", "settings/.env", tool)[0]["certainty"] == "unknown"
    assert "no-env-commit" in {
        v["rule_id"] for v in adapter.check_content("data", "settings/.env", "file_write")
    }


@pytest.mark.parametrize("adapter", ["claude", "codex"])
def test_native_pack_selection_matches_aliased_checkout(tmp_path, adapter):
    root = tmp_path / "checkout"
    (root / "backend").mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    (root / "through").symlink_to("backend", target_is_directory=True)
    (root / "agentlint.yml").write_text(
        "packs: [universal]\nprojects:\n  backend/: {packs: [python]}\n"
    )
    for path in (
        alias / "backend/module.py",
        root / "backend/module.py",
        "through/module.py",
        "backend/module.py",
    ):
        payload = {
            "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": "from sample import *\n"},
            "cwd": str(alias),
        }
        result = CliRunner().invoke(
            main,
            ["check", "--project-dir", str(alias), "--adapter", adapter, "--event", "PreToolUse"],
            input=json.dumps(payload),
        )
        assert "no-wildcard-import" in result.output, (result.output, result.exception)


@pytest.mark.parametrize(
    "adapter,event,tool",
    [
        ("claude", "PreToolUse", "Bash"),
        ("codex", "PreToolUse", "Bash"),
        ("generic", "pre_tool_use", "shell"),
    ],
)
def test_native_failed_shell_check_remains_visible(tmp_path, monkeypatch, adapter, event, tool):
    from agentlint.packs.security.no_bash_file_write import NoBashFileWrite

    def fail(*args):
        raise ValueError("private payload")

    monkeypatch.setattr(NoBashFileWrite, "evaluate", fail)
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    payload = {"tool_name": tool, "tool_input": {"command": "pwd"}}
    result = CliRunner().invoke(
        main,
        ["check", "--project-dir", str(tmp_path), "--adapter", adapter, "--event", event],
        input=json.dumps(payload),
    )
    assert result.exit_code == 0, result.output
    assert "no-bash-file-write" in result.stdout and "failed" in result.stdout
    assert "private payload" not in result.output


def test_mcp_unknown_pre_operation_cannot_imply_write_coverage(tmp_path, monkeypatch):
    from agentlint.adapters.mcp import MCPAdapter

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    adapter = MCPAdapter()
    for rows in (
        adapter.check_content("demo", ".env", "write_file"),
        adapter.check_event("pre_tool_use", "write_file", {"file_path": ".env", "content": "demo"}),
    ):
        assert any(v["certainty"] == "unknown" and "Write" in v["message"] for v in rows)
    assert any(
        v["rule_id"] == "no-env-commit" for v in adapter.check_content("demo", ".env", "Write")
    )


@pytest.mark.parametrize("event", ["pre_tool_use", "post_tool_use"])
@pytest.mark.parametrize("tool", ["Read", "custom_preview"])
def test_embedded_non_shell_rules_receive_text_but_not_implied_exceptions(
    tmp_path, monkeypatch, event, tool
):
    from agentlint.adapters.mcp import MCPAdapter
    from agentlint.models import HookEvent, Rule, Severity, Violation

    class Marker(Rule):
        id = "marker-rule"
        severity = Severity.WARNING
        events = [HookEvent.PRE_TOOL_USE, HookEvent.POST_TOOL_USE]
        pack = "universal"
        tool_names = (tool,)

        def evaluate(self, context):
            if "marker" in (context.file_content or ""):
                return [Violation(rule_id=self.id, message="review", severity=self.severity)]
            return []

    monkeypatch.setenv("AGENTLINT_PROJECT_DIR", str(tmp_path))
    monkeypatch.setattr("agentlint.proposals.load_proposal_rules", lambda *_: [Marker()])
    adapter = MCPAdapter()
    args = {"file_path": "demo.txt"}
    rows = adapter.check_event(event, tool, args, "# agentlint:ignore-file\nmarker")
    assert [v["rule_id"] for v in rows] == ["marker-rule"]
    assert not adapter.check_event(event, tool, args, "ok")
    assert adapter.check_event(event, tool, args, ["invalid"])[0]["certainty"] == "unknown"
