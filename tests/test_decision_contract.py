"""The portable decision surface must preserve policy independently of a hook protocol."""

from __future__ import annotations

import json
import sys

import pytest
from click.testing import CliRunner

from agentlint import __version__
from agentlint.cli import main
from agentlint.config import AgentLintConfig
from agentlint.core import Certainty, EvaluationResult, HookEvent, RuleContext
from agentlint.engine import Engine
from agentlint.history import check_summary
from tests.adapter_cases import SHELL_CASES
from tests.test_ci import GitRepo
from tests.test_engine import FailRule, PassRule
from tests.test_history import report
from tests.test_project_evidence import invoke
from tests.test_proof import repo as repo
from tests.test_trial import record, record_data


def proposal(root, raw, *, adapter="generic", event="pre_tool_use", code=0):
    response = CliRunner().invoke(
        main,
        [
            "check",
            "--project-dir",
            str(root),
            "--adapter",
            adapter,
            "--event",
            event,
            "--format",
            "decision",
        ],
        input=raw if isinstance(raw, str) else json.dumps(raw),
    )
    assert response.exit_code == code, (response.output, response.exception)
    return response


def portable(root, tool, inputs, **options):
    return json.loads(proposal(root, {"tool_name": tool, "tool_input": inputs}, **options).stdout)


def check_header(data, kind):
    assert data["report_type"] == kind
    assert data["schema_version"] == 1 and type(data["schema_version"]) is int
    assert data["engine_version"] == __version__
    assert data["python_version"] == sys.version.split()[0]
    assert data["policy_sources"]


@pytest.mark.parametrize(
    "adapter,event,tool",
    SHELL_CASES,
)
def test_portable_shell_contract_is_independent_of_native_exit_codes(
    tmp_path, adapter, event, tool
):
    (tmp_path / "agentlint.yml").write_text("packs: [security]\n")
    opts = {"adapter": adapter, "event": event}
    read = portable(tmp_path, tool, {"command": "wc -l main.py"}, **opts)
    check_header(read, "decision")
    assert read["adapter"] == adapter and read["event"] == "PreToolUse"
    assert not read["blocked"] and read["decision"] == "allow" and not read["violations"]
    assert read["rules_evaluated"] == len(read["rule_ids_evaluated"]) > 0
    assert not read["verified_facts"] and not read["analysis_diagnostics"]
    search = r"rg -n '(<<<<<<<|=======|>>>>>>>|\|{7})' files/* | head -30"
    assert portable(tmp_path, tool, {"cmd": search}, **opts)["decision"] == "allow"
    for command, certainty in [
        ("cp before.py after.py", "confirmed"),
        (search + " > review.md", "confirmed"),
        ('test -n "$(unknown)"', "unknown"),
    ]:
        blocked = portable(tmp_path, tool, {"cmd": command}, code=1, **opts)
        check_header(blocked, "decision")
        assert blocked["decision"] == "deny" and blocked["blocked"]
        finding = next(v for v in blocked["violations"] if v["rule_id"] == "no-bash-file-write")
        assert finding["certainty"] == certainty and finding["severity"] == "error"
        assert finding["operation"] and finding["policy_source"]
        assert command not in json.dumps(blocked)


@pytest.mark.parametrize(
    "raw",
    [
        "not-json",
        "[]",
        {},
        '{"tool_name":"Bash","tool_input":{"command":"one","command":"ls"}}',
        {"tool_name": "shell", "tool_input": {}},
        {"tool_name": "shell", "tool_input": {"command": 1}},
        {"tool_name": "shell", "tool_input": {"command": "ls", "cmd": "conflicting-value"}},
        {"tool_name": "file_write", "tool_input": {"file_path": ""}},
        {"tool_name": "file_write", "tool_input": {"file_path": "a.py"}},
        {"tool_name": "file_edit", "tool_input": {"file_path": "a.py", "new_string": "text"}},
        {
            "tool_name": "file_edit",
            "tool_input": {
                "file_path": "a.py",
                "new_string": "text",
                "old_string": "a",
                "content": "b",
            },
        },
        {
            "tool_name": "file_edit",
            "tool_input": {"path": "a.py", "file_path": "b.py", "content": "x"},
        },
        {"tool_name": "unknown", "tool_input": {"command": "ls"}},
    ],
)
def test_bad_proposals_cannot_become_an_allow(tmp_path, raw):
    response = proposal(tmp_path, raw, code=2)
    assert "allow" not in response.stdout and "conflicting-value" not in response.output


def test_invalid_policy_and_post_event_do_not_authorize_a_proposal(tmp_path):
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert "pre-tool" in proposal(tmp_path, raw, code=2, event="post_tool_use").output
    for settings in ("packs: [missing]", "packs: [\n"):
        (tmp_path / "agentlint.yml").write_text(settings)
        assert "allow" not in proposal(tmp_path, raw, code=2).stdout


def test_repeated_predictions_show_positive_facts_and_parse_gaps(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [react, quality]\n")
    src = "function Menu({items}) {return items.length ? items.map(render) : <p>Empty</p>}"
    path = tmp_path / "Menu.tsx"
    request = {"path": str(path), "text": src}
    first = portable(tmp_path, "file_write", request)
    second = portable(tmp_path, "file_write", request)
    assert first == second and first["decision"] == "allow"
    assert any(
        f["rule_id"] == "react-empty-state" and f["certainty"] == "verified"
        for f in first["verified_facts"]
    )
    bad = portable(
        tmp_path, "file_write", dict(request, text="function broken(items){items.map("), code=2
    )
    assert bad["decision"] == "incomplete" and not bad["blocked"]
    assert all(row["certainty"] == "unknown" for row in bad["analysis_diagnostics"])
    assert any(row["rule_id"] == "react-empty-state" for row in bad["analysis_diagnostics"])
    assert not path.exists()


def test_relative_proposal_pairs_with_live_working_directory(tmp_path, monkeypatch):
    project = tmp_path / "checkout"
    nested = project / "src"
    nested.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("old = 1\nold = 1\n")
    (nested / "a.py").write_text("old = 1\n")
    raw = {
        "tool_name": "Edit",
        "cwd": str(nested),
        "tool_input": {"path": "a.py", "old_string": "old = 1", "new_string": "new = 1"},
    }
    assert json.loads(proposal(project, raw).stdout)["decision"] == "allow"
    (nested / "a.py").write_text("old = 1\nold = 1\n")
    result = json.loads(proposal(project, raw, code=2).stdout)
    assert result["decision"] == "incomplete"
    assert any(v["rule_id"] == "edit-preview" for v in result["violations"])


def test_rule_failure_stays_unknown_and_does_not_leak_exception_data(tmp_path, caplog):
    class Broken(PassRule):
        def evaluate(self, context):
            raise RuntimeError("private-rule-payload")

    context = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "ls"}, str(tmp_path))
    assert EvaluationResult().decision == "incomplete"
    engine = Engine(AgentLintConfig(packs=["test"]), [Broken()])
    data = engine.evaluate(context).to_dict()
    assert data["decision"] == "incomplete" and data["failed_rule_ids"] == ["pass-rule"]
    assert "private-rule-payload" not in caplog.text + json.dumps(data)
    engine.rules.append(FailRule())
    assert engine.evaluate(context).decision == "deny"
    assert {c.value for c in Certainty} == {"unknown", "possible", "verified", "confirmed"}


def test_versioned_ci_impact_evidence_and_patch(repo):
    check_header(GitRepo().scan(repo, "--staged"), "ci")
    for command in ("impact", "evidence"):
        check_header(json.loads(invoke(repo, command, "--json")), command)
    patch = "*** Begin Patch\n*** Add File: new.py\n+value = 1\n*** End Patch"
    preview = CliRunner().invoke(
        main, ["check-patch", "--json", "--project-dir", str(repo)], input=patch
    )
    assert preview.exit_code == 0, preview.output
    data = json.loads(preview.stdout)
    check_header(data, "patch")
    decision = portable(
        repo, "apply_patch", {"command": patch}, adapter="codex", event="PreToolUse"
    )
    for k in ("rule_ids_evaluated", "verified_facts", "decision", "violations"):
        assert data[k] == decision[k]
    assert not (repo / "new.py").exists()


@pytest.mark.parametrize(
    "fields",
    [
        {"schema_version": True, "report_type": "ci"},
        {"schema_version": 2, "report_type": "ci"},
        {"schema_version": 1, "report_type": "impact"},
        {"schema_version": 1},
        {"report_type": "ci"},
    ],
)
def test_import_cannot_mistake_new_or_incomplete_contract_for_legacy(fields):
    data = report()
    with pytest.raises(ValueError, match="Unsupported"):
        check_summary({**data, **fields}, data["review_scope"])
    assert check_summary(data, data["review_scope"]) == check_summary(
        dict(data, schema_version=1, report_type="ci"), data["review_scope"]
    )


def test_trial_rejects_unrecognized_versions_before_recording(repo):
    data = record_data(repo)
    assert "Unsupported" in record(repo, dict(data, schema_version=9), code=1)
    assert "Unsupported" in record(repo, dict(data, report_type="ci"), code=1)


@pytest.mark.parametrize(
    ("adapter", "event", "fields"),
    [
        ("generic", "pre_tool_use", {"arguments": {"command": "conflicting-value"}}),
        ("generic", "pre_tool_use", {"name": "Write"}),
        ("generic", "pre_tool_use", {"cwd": False}),
        ("generic", "pre_tool_use", {"cwd": ".."}),
        ("generic", "pre_tool_use", {"tool_input": {"command": "ls", "cwd": 1}}),
        ("generic", "pre_tool_use", {"tool_input": {"command": "ls", "workdir": ".."}}),
        (
            "generic",
            "pre_tool_use",
            {"tool_input": {"command": "ls", "cwd": ".", "workdir": "sub"}},
        ),
        ("cursor", "beforeShellExecution", {"command": "conflicting-value"}),
        ("cursor", "beforeShellExecution", {"cmd": "conflicting-value"}),
        ("codex", "PreToolUse", {"tool_input": {"command": "ls", "input": "conflicting-value"}}),
    ],
)
def test_ambiguous_envelopes_and_uncertain_directories_are_rejected(
    tmp_path, adapter, event, fields
):
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}, **fields}
    response = proposal(tmp_path, raw, adapter=adapter, event=event, code=2)
    assert not response.stdout and "conflicting-value" not in response.stderr


def test_unambiguous_alternate_envelopes_are_still_supported(tmp_path):
    raw = {"function_name": "shell", "arguments": {"cmd": "ls"}}
    assert json.loads(proposal(tmp_path, raw).stdout)["decision"] == "allow"
    response = proposal(tmp_path, {"command": "ls"}, adapter="cursor", event="beforeShellExecution")
    assert json.loads(response.stdout)["decision"] == "allow"


def test_decision_respects_project_boundary_before_reading_file(tmp_path):
    project = tmp_path / "repo"
    project.mkdir()
    private = tmp_path / "other.py"
    private.write_text("value = 1\n")
    (project / "link.py").symlink_to(private)
    for path in (str(private), "../other.py", "link.py"):
        response = proposal(
            project, {"tool_name": "Write", "tool_input": {"path": path, "content": ""}}, code=2
        )
        assert not response.stdout and "outside" in response.stderr
    assert private.read_text() == "value = 1\n"


def test_unreadable_original_does_not_certify_a_full_replacement(tmp_path):
    (tmp_path / "folder").mkdir()
    report = portable(tmp_path, "file_write", {"path": "folder", "content": "ok"}, code=2)
    assert report["decision"] == "incomplete"
    assert any(v["rule_id"] == "file-snapshot" for v in report["violations"])


def test_patch_preview_rejects_missing_policy_instead_of_silently_using_defaults(tmp_path):
    patch = "*** Begin Patch\n*** Add File: new.py\n+value = 1\n*** End Patch"
    for policy in ("packs: [missing]", "packs: [\n"):
        (tmp_path / "agentlint.yml").write_text(policy)
        result = CliRunner().invoke(
            main, ["check-patch", "--project-dir", str(tmp_path), "--json"], input=patch
        )
        assert result.exit_code == 2 and not result.stdout


def test_invalid_cached_policy_stays_incomplete_without_rewriting_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(tmp_path))
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    for data in ("{", '{"rules":"private-rule-payload"}'):
        (tmp_path / "policy.json").write_text(data)
        result = proposal(tmp_path, raw, code=2)
        assert not result.stdout and "private-rule-payload" not in result.stderr
        assert not (tmp_path / "policy-meta.json").exists()
        scan = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), "--format", "json"])
        assert scan.exit_code != 0 and json.loads(scan.stdout)["status"] == "incomplete"


def test_unavailable_local_requirement_is_checked_by_both_preview_commands(tmp_path, monkeypatch):
    monkeypatch.setattr("agentlint.agentchute.policy.missing_required_packs", lambda *_: ["local"])
    raw = {"tool_name": "Bash", "tool_input": {"command": "ls"}}
    assert not proposal(tmp_path, raw, code=2).stdout
    patch = "*** Begin Patch\n*** Add File: ok.py\n+value = 1\n*** End Patch"
    response = CliRunner().invoke(
        main, ["check-patch", "--project-dir", str(tmp_path), "--json"], input=patch
    )
    assert response.exit_code == 2 and not response.stdout


def test_source_pipes_never_stall_native_and_portable_checks(tmp_path):
    import os
    import subprocess

    if not hasattr(os, "mkfifo"):
        pytest.skip("Named pipes require POSIX")
    os.mkfifo(tmp_path / "original.py")
    inputs = {"file_path": "original.py", "content": "value = 1\n"}
    raw = {"tool_name": "Write", "tool_input": inputs}
    for event in ("pre_tool_use", "post_tool_use"):
        args = [
            sys.executable,
            "-I",
            "-m",
            "agentlint",
            "check",
            "--adapter",
            "generic",
            "--event",
            event,
            "--project-dir",
            str(tmp_path),
        ]
        if event == "pre_tool_use":
            args.extend(["--format", "decision"])
        result = subprocess.run(
            args, input=json.dumps(raw), text=True, capture_output=True, cwd=tmp_path, timeout=10
        )
        if event == "pre_tool_use":
            assert result.returncode == 2 and json.loads(result.stdout)["decision"] == "incomplete"
        else:
            assert result.returncode == 0, result.stderr
    patch = "*** Begin Patch\n*** Delete File: original.py\n*** End Patch"
    response = subprocess.run(
        [sys.executable, "-I", "-m", "agentlint", "check-patch", "--json"],
        input=patch,
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=10,
    )
    assert response.returncode == 1 and json.loads(response.stdout)["decision"] == "deny"


def test_checked_rule_names_follow_tool_selection_and_keep_shared_protections(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, security, python, react]\n")
    shell = portable(tmp_path, "shell", {"command": "ls"})
    file = portable(tmp_path, "file_write", {"path": "main.py", "content": "x = 1"})
    shell_rules = set(shell["rule_ids_evaluated"])
    file_rules = set(file["rule_ids_evaluated"])
    assert "no-bash-file-write" in shell_rules - file_rules
    assert "no-force-push" in shell_rules - file_rules
    assert "no-wildcard-import" in file_rules - shell_rules
    assert {"no-secrets", "no-env-commit"} <= shell_rules & file_rules
