"""Drive real Git comparisons and native events with simulated test outcomes."""

from __future__ import annotations

import json

import pytest
import yaml
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.config import load_config
from agentlint.evidence import find_receipts, receipts_dir, write_receipt
from agentlint.session import drift_diagnostics
from tests.test_ci import GitRepo

API = "uv run --directory api --locked pytest -q"
DOCS = "npm --prefix docs/design test"
MULTI = "python3 -I tools/check.py"
POLICY = """packs: [universal]
projects:
  api/:
    packs: [python]
  api/client/: {}
  docs/design/:
    packs: [frontend]
  shared/: {}
rules:
  drift-detector:
    threshold: 0
"""
SUITES = f"""evidence:
  suites:
    - command: {API}
      projects: [api/]
    - command: {MULTI}
      projects: [api, shared]
"""


@pytest.fixture
def root(tmp_path):
    folder = tmp_path / "repo"
    folder.mkdir()
    initial = GitRepo()._run_ci(
        folder,
        files={
            "api/app.py": "n = 1\n",
            "docs/design/view.ts": "const n = 1\n",
            "api/client/lib.ts": "const x = 1\n",
            "shared/types.py": "x = 0\n",
            "common.py": "x = 0\n",
        },
        config=POLICY + SUITES,
    )
    assert initial.exit_code == 0, initial.output
    return folder


def invoke(root, *args, payload=None, exit_code=0):
    result = CliRunner().invoke(
        main,
        [*args, "--project-dir", str(root)],
        input=json.dumps(payload) if payload is not None else None,
    )
    assert result.exit_code == exit_code, (result.output, result.exception)
    return result.output if exit_code else result.stdout


def hook(
    root,
    command=None,
    *,
    event="PostToolUse",
    path=None,
    cwd=None,
    result=0,
    agent="worker",
    session="active",
    report=None,
    call=None,
):
    payload = {
        "tool_name": "Edit" if path else "Bash",
        "tool_input": {"file_path": str(root / path)} if path else {"command": command},
        "cwd": str(cwd or root),
        "session_id": session,
        "agent_id": agent,
        "tool_use_id": call,
    }
    if event != "PreToolUse":
        payload["tool_response"] = report if report is not None else {"exit_code": result}
    return invoke(root, "check", "--adapter", "claude", "--event", event, payload=payload)


def edit(root, path="api/app.py", value="n = 2\n", **kwargs):
    (root / path).write_text(value)
    hook(root, path=path, **kwargs)


def commit_hint(root, **kwargs):
    return hook(root, "git commit -m review", event="PreToolUse", **kwargs)


def evidence(root, session="active"):
    return json.loads(invoke(root, "evidence", "--json", "--session-id", session))


def rows(data):
    return {row["project"]: row for row in data["project_verification"]}


def statuses(data):
    return {key: row["status"] for key, row in rows(data).items()}


def test_docs_pass_cannot_clear_api_reminder_without_explicit_suites(root):
    (root / "agentlint.yml").write_text(POLICY)
    edit(root)
    edit(root, "docs/design/view.ts", "const n = 2\n")
    hook(root, DOCS)
    output = commit_hint(root)
    assert "[drift-detector]" in output and "Unverified projects: api" in output
    [group] = drift_diagnostics(str(root), "active", None)
    assert group["edited_files"] == [str(root / "api/app.py")]
    data = evidence(root)
    assert data["session_test_runs"]["passed"] == 1
    assert rows(data)["api"]["status"] == "unverified"
    assert rows(data)["docs/design"]["status"] == "verified"
    hook(root, API)
    [group] = drift_diagnostics(str(root), "active", None)
    assert not group["edited_files"] and "drift-detector" not in commit_hint(root)


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("event", ["PostToolUse", "PostToolUseFailure"])
def test_failed_rerun_restores_commit_warning_until_success(root, scoped, event):
    command = "python -m unittest discover"
    policy = "packs: [universal]\nrules:\n  drift-detector:\n    threshold: 0\n"
    if scoped:
        policy += f"evidence:\n  suites:\n    - command: {command}\n      projects: ['.']\n"
    (root / "agentlint.yml").write_text(policy)
    edit(root)
    hook(root, command)
    assert "drift-detector" not in commit_hint(root)
    hook(root, command, event=event, result=1)
    data = evidence(root)
    assert data["receipts"] == []
    if scoped:
        assert statuses(data) == {".": "unverified"}
    [group] = drift_diagnostics(str(root), "active", None)
    assert group["edited_files"] == [str(root / "api/app.py")]
    message = commit_hint(root)
    assert "drift-detector" in message and "app.py" in message and "failed" in message
    assert "drift-detector" not in commit_hint(root)
    hook(root, command)
    assert "drift-detector" not in commit_hint(root)
    assert len(evidence(root)["receipts"]) == 1


@pytest.mark.parametrize("order", [(API, MULTI), (MULTI, API)])
def test_failed_shared_suite_keeps_independent_project_coverage(root, order):
    edit(root)
    edit(root, "shared/types.py")
    for command in order:
        hook(root, command)
    hook(root, MULTI, result=1)
    assert statuses(evidence(root)) == {"api": "verified", "shared": "unverified"}
    warning = commit_hint(root)
    assert "Unverified projects: shared." in warning and "app.py" not in warning
    hook(root, API, result=1)
    assert "Unverified projects: api, shared." in commit_hint(root)
    hook(root, MULTI)
    assert "drift-detector" not in commit_hint(root)


def test_an_alternative_suite_can_cover_all_affected_edits(root):
    edit(root)
    hook(root, MULTI)
    hook(root, API)
    hook(root, API, result=1)
    assert statuses(evidence(root)) == {"api": "verified"}
    assert "drift-detector" not in commit_hint(root)
    [group] = drift_diagnostics(str(root), "active", None)
    assert not group["edited_files"]
    hook(root, MULTI, result=1)
    assert "Unverified projects: api." in commit_hint(root)


def test_pending_process_and_other_actors_cannot_revoke_this_agents_pass(root):
    edit(root)
    hook(root, API)
    for report in ({"status": "running"}, {"status": "awaiting_approval"}, {"session_id": 3}):
        hook(root, API, report=report)
        assert statuses(evidence(root)) == {"api": "verified"}
    hook(root, API, result=1, agent="another")
    hook(root, API, result=1, session="another")
    assert "drift-detector" not in commit_hint(root)
    hook(root, API, result=1)
    assert "Unverified projects: api" in commit_hint(root)


def test_new_commit_does_not_reopen_covered_edits_from_previous_revision(root):
    edit(root)
    hook(root, API)
    GitRepo().git(root, "commit", "-qam", "tested change")
    hook(root, API, result=1)
    assert "drift-detector" not in commit_hint(root)
    edit(root, "api/new.py")
    hook(root, API)
    hook(root, API, result=1)
    warning = commit_hint(root)
    assert "new.py" in warning and "app.py" not in warning


def test_a_skipped_rerun_restores_edits_and_preserves_untested_files(root):
    edit(root)
    hook(root, API)
    edit(root, "shared/types.py")
    hook(root, API, report={"exit_code": 0, "stdout": "1 skipped in 0.1s"})
    assert "Unverified projects: api, shared." in commit_hint(root)
    hook(root, API)
    assert "Unverified projects: shared." in commit_hint(root)


def test_identical_runner_in_different_inferred_projects(root):
    (root / "agentlint.yml").write_text(POLICY)
    edit(root)
    edit(root, "shared/types.py")
    hook(root, "cd api && pytest")
    hook(root, "cd shared && pytest")
    hook(root, "cd api && pytest", result=1)
    assert statuses(evidence(root)) == {
        ".": "unverified",
        "api": "unverified",
        "shared": "verified",
    }
    assert "Unverified projects: api." in commit_hint(root)
    hook(root, "cd shared && pytest", result=1)
    assert "Unverified projects: api, shared." in commit_hint(root)


@pytest.mark.parametrize("command", ["env MODE=private pytest", "pytest " + "suite/" * 100])
def test_unscoped_invalidation_preserves_other_commands_and_redaction(root, command):
    (root / "agentlint.yml").write_text(
        "packs: [universal]\nrules:\n  drift-detector:\n    threshold: 0\n"
    )
    edit(root)
    hook(root, command)
    hook(root, "npm test")
    hook(root, command, result=1)
    assert "drift-detector" not in commit_hint(root)
    [receipt] = evidence(root)["receipts"]
    assert receipt["command"] == "npm test"
    hook(root, "npm test", result=1)
    assert "drift-detector" in commit_hint(root)
    assert not evidence(root)["receipts"]
    for path in receipts_dir().rglob("*.json"):
        assert "private pytest" not in path.read_text() and "suite/" not in path.read_text()


def test_an_unrelated_failure_cannot_restore_a_different_project(root):
    edit(root)
    hook(root, API)
    hook(root, DOCS, result=1)
    hook(root, "pytest && npm test")
    assert "drift-detector" not in commit_hint(root)
    assert statuses(evidence(root))["api"] == "verified"


@pytest.mark.parametrize("runner", [DOCS, "cd docs/design && npm test"])
def test_saved_status_keeps_the_real_runner_project(root, runner):
    from tests.test_saved_status import SAVED

    edit(root)
    edit(root, "docs/design/view.ts", "const n = 2\n")
    hook(root, runner + SAVED, result=2)
    assert statuses(evidence(root)) == {"api": "unverified", "docs/design": "unverified"}
    hook(root, runner + SAVED)
    data = evidence(root)
    assert data["session_test_runs"]["failed"] == data["session_test_runs"]["passed"] == 1
    assert statuses(data) == {"api": "unverified", "docs/design": "verified"}


@pytest.mark.parametrize("runner", [MULTI, API])
def test_logged_exact_suite_binds_just_the_declared_command(root, runner):
    from tests.test_saved_status import SAVED

    edit(root)
    hook(root, runner + " --filter one" + SAVED)
    assert statuses(evidence(root)) == {"api": "unverified"}
    hook(root, runner + SAVED, event="PreToolUse")
    hook(root, runner + SAVED)
    data = evidence(root)
    assert statuses(data) == {"api": "verified"}
    assert rows(data)["api"]["verified_run"]["command"] == runner
    assert rows(data)["api"]["verified_run"]["capture"] == "start-and-completion"


def test_grouped_tests_need_separate_results_before_clearing_drift(root):
    edit(root)
    both = "{ " + API + " && npx playwright test; } > /tmp/test.log 2>&1"
    hook(root, both, event="PreToolUse")
    hook(root, both)
    data = evidence(root)
    assert data["session_test_runs"]["unknown"] == 1
    assert data["session_test_runs"]["passed"] == 0
    assert statuses(data) == {"api": "unverified"}
    assert "Run each suite separately" in commit_hint(root)
    one = "(" + API + ") > /tmp/test.log 2>&1"
    hook(root, one, event="PreToolUse")
    hook(root, one)
    data = evidence(root)
    assert data["session_test_runs"]["passed"] == 1
    assert statuses(data) == {"api": "verified"}
    assert rows(data)["api"]["verified_run"]["command"] == API
    assert "drift-detector" not in commit_hint(root)


@pytest.mark.parametrize("suffix", [" < settings", " 2>&3", " --dry-run", " > output || true"])
def test_only_output_logging_can_preserve_the_configured_suite(root, suffix):
    edit(root)
    hook(root, MULTI + suffix)
    assert statuses(evidence(root)) == {"api": "unverified"}


@pytest.mark.parametrize(
    "command",
    [
        "pytest",
        API + " -k subset",
        "cd api && pytest",
        "pytest api",
        "npm test",
        "echo ok && " + API,
        "cd docs/design && cd ../.. && pytest",
    ],
)
def test_unknown_or_filtered_runs_keep_reminder_with_next_command(root, command):
    edit(root)
    hook(root, command)
    output = commit_hint(root)
    assert "[drift-detector]" in output and API in output
    data = evidence(root)
    assert statuses(data) == {"api": "unverified"}
    assert rows(data)["api"]["next_commands"] == [API, MULTI]
    [result] = data["session_project_tests"]
    assert result["projects"] == [] and result["scope_reason"] == "Unknown project scope"
    [receipt] = data["receipts"]
    assert receipt["projects"] == [] and receipt["project_snapshots"] == {}
    text = invoke(root, "evidence", "--session-id", "active")
    assert "unknown project" in text and API in text


def test_multi_project_pass_and_independent_content_expiry(root):
    edit(root)
    edit(root, "shared/types.py")
    edit(root, "api/client/lib.ts", "const x = 3\n")
    hook(root, MULTI, event="PreToolUse")
    hook(root, MULTI)
    data = evidence(root)
    assert statuses(data) == {"api": "verified", "api/client": "unverified", "shared": "verified"}
    [receipt] = data["receipts"]
    assert receipt["capture"] == "start-and-completion"
    assert receipt["agent_id"] == "worker"
    assert set(receipt["project_snapshots"]) == {"api", "shared"}
    assert "n = 2" not in json.dumps(receipt)
    assert "Unverified projects: api/client" in commit_hint(root)
    edit(root, value="n = 3\n")
    data = evidence(root)
    assert statuses(data) == {"api": "unverified", "api/client": "unverified", "shared": "verified"}
    assert "differ" in rows(data)["api"]["reason"]
    hook(root, API)
    assert rows(evidence(root))["api"]["verified_run"]["capture"] == "completion"


def test_contents_change_between_start_and_completion(root):
    edit(root)
    edit(root, "shared/types.py")
    hook(root, MULTI, event="PreToolUse")
    edit(root, value="n = 300\n")
    hook(root, MULTI)
    data = evidence(root)
    assert statuses(data) == {"api": "unverified", "shared": "verified"}
    assert "changed during" in data["receipts"][0]["scope_reason"]
    assert "Unverified projects: api" in commit_hint(root)


@pytest.mark.parametrize("call_ids", [(None, None), ("earlier", "later")])
def test_overlapping_commands_cannot_lend_their_initial_contents(root, call_ids):
    edit(root)
    first, second = call_ids
    hook(root, API, event="PreToolUse", call=first)
    edit(root, value="n = 300\n")
    hook(root, API, event="PreToolUse", call=second)
    hook(root, API, call=first)
    assert statuses(evidence(root)) == {"api": "unverified"}
    hook(root, API, call=second)
    expected = "verified" if second else "unverified"
    assert statuses(evidence(root)) == {"api": expected}


@pytest.mark.parametrize(
    "command",
    [
        "npm test -- --prefix docs/design",
        "uv run pytest --directory docs/design",
        "npm --prefix docs/design --prefix api test",
    ],
)
def test_forwarded_or_ambiguous_flags_never_select_a_project(root, command):
    edit(root, "docs/design/view.ts", "const n = 2\n")
    hook(root, command)
    assert statuses(evidence(root)) == {"docs/design": "unverified"}
    assert "Unverified projects: docs/design" in commit_hint(root)


def test_scoped_receipt_must_name_the_project_and_its_configured_command(root):
    edit(root)
    hook(root, API)
    [path] = receipts_dir().glob("*.json")
    receipt = json.loads(path.read_text())
    assert rows(evidence(root))["api"]["verified_run"]["command"] == API
    assert API in invoke(root, "evidence", "--session-id", "active")
    for replacement in ({"projects": []}, {"command": DOCS}, {"projects": "api"}):
        path.write_text(json.dumps({**receipt, **replacement}))
        assert statuses(evidence(root)) == {"api": "unverified"}


def test_capture_skips_unrelated_projects(root, monkeypatch):
    import agentlint.ci_changes as git_changes

    edit(root)
    edit(root, "api/helpers.py")
    edit(root, "docs/design/view.ts")
    edit(root, "docs/design/untracked.ts")
    original = git_changes._checkout_bytes
    seen = set()

    def record(folder, filename):
        seen.add(filename)
        return original(folder, filename)

    monkeypatch.setattr(git_changes, "_checkout_bytes", record)
    hook(root, API, event="PreToolUse")
    hook(root, API)
    assert seen == {str(root / "api/app.py"), str(root / "api/helpers.py")}
    assert statuses(evidence(root)) == {"api": "verified", "docs/design": "unverified"}


def test_unknown_revision_ambiguous_checkout_and_ref_changes_stay_unverified(root, monkeypatch):
    from unittest.mock import Mock

    from agentlint.verification import _capture

    edit(root)
    monkeypatch.setattr("agentlint.verification.git_head", lambda _: None)
    assert _capture(str(root), {}, ("api",)) == (None, {})
    monkeypatch.setattr("agentlint.verification.git_head", Mock(side_effect=["old", "new"]))
    assert _capture(str(root), {}, ("api",)) == ("old", {})
    monkeypatch.setattr("agentlint.verification.git_head", lambda _: "old")
    monkeypatch.setattr("agentlint.verification.changes", Mock(side_effect=OSError))
    assert _capture(str(root), {}, ("api",)) == ("old", {})
    assert "project_verification_error" in evidence(root)


def test_captured_inputs_older_than_policy_do_not_become_completion_only(root, monkeypatch):
    from types import SimpleNamespace

    import agentlint.verification as verification

    edit(root)
    monkeypatch.setattr(verification, "time", SimpleNamespace(time=lambda: 1))
    hook(root, API, event="PreToolUse")
    monkeypatch.setattr(verification, "time", SimpleNamespace(time=lambda: 100000))
    hook(root, API)
    assert statuses(evidence(root)) == {"api": "unverified"}
    assert "[drift-detector]" in commit_hint(root)


def test_root_suite_owns_only_the_remainder_and_requires_root_workdir(root):
    (root / "agentlint.yml").write_text(
        POLICY + SUITES + "    - command: pytest\n      projects: ['.']\n"
    )
    edit(root)
    edit(root, "common.py")
    hook(root, "pytest", cwd=root / "api")
    assert statuses(evidence(root)) == {".": "unverified", "api": "unverified"}
    hook(root, "pytest")
    assert statuses(evidence(root)) == {".": "verified", "api": "unverified"}


def test_renamed_across_projects_can_be_checked_separately(root):
    git = GitRepo().git
    git(root, "mv", "api/app.py", "docs/design/example.py")
    hook(root, API)
    assert statuses(evidence(root)) == {"api": "verified", "docs/design": "unverified"}
    hook(root, DOCS)
    assert statuses(evidence(root)) == {"api": "verified", "docs/design": "verified"}


def test_selected_snapshot_is_not_a_claim_about_the_checkout(root):
    edit(root)
    git = GitRepo().git
    git(root, "add", "api/app.py")
    edit(root, value="n = 3\n")
    hook(root, API)
    assert statuses(GitRepo().scan(root)) == {"api": "verified"}
    assert statuses(GitRepo().scan(root, "--diff", "HEAD")) == {"api": "verified"}
    staged = GitRepo().scan(root, "--staged", "--require-complete")
    assert staged["status"] == "passed"
    assert statuses(staged) == {"api": "unverified"}
    project = rows(staged)["api"]
    assert "python" in project["packs"] and "no-bare-except" in project["rules_evaluated"]
    assert project["files"] == ["api/app.py"] and project["snapshot"] == "staged"
    assert "api · unverified" in invoke(root, "ci", "--staged")
    git(root, "add", "api/app.py")
    assert statuses(GitRepo().scan(root, "--staged")) == {"api": "verified"}
    git(root, "commit", "-qm", "tested content at new revision")
    args = ["--diff", "HEAD~1...HEAD"]
    assert statuses(GitRepo().scan(root, *args)) == {"api": "unverified"}
    hook(root, API)
    assert statuses(GitRepo().scan(root, *args)) == {"api": "verified"}
    edit(root, value="n = 4\n")
    assert statuses(GitRepo().scan(root, *args)) == {"api": "verified"}
    assert statuses(evidence(root)) == {"api": "unverified"}
    git(root, "commit", "-qam", "new tip")
    assert statuses(GitRepo().scan(root, "--diff", "HEAD~2...HEAD~1")) == {"api": "unverified"}


def test_worktree_alias_selects_the_same_project_and_next_command(root, tmp_path):
    alias = tmp_path / "alias"
    alias.symlink_to(root, target_is_directory=True)
    edit(alias)
    hook(alias, DOCS)
    warning = commit_hint(alias)
    assert "Unverified projects: api" in warning and API in warning
    hook(alias, API)
    assert "drift-detector" not in commit_hint(root)
    assert statuses(evidence(alias)) == {"api": "verified"}


def test_session_agent_and_worktree_are_not_interchangeable(root, tmp_path):
    edit(root)
    hook(root, API, session="other")
    assert statuses(evidence(root)) == {"api": "unverified"}
    hook(root, API, agent="sibling")
    assert "[drift-detector]" in commit_hint(root)
    assert "drift-detector" not in commit_hint(root, agent="sibling")
    linked = tmp_path / "other"
    GitRepo().git(root, "worktree", "add", "-q", "--detach", str(linked), "HEAD")
    edit(linked)
    assert not find_receipts(str(linked))
    assert statuses(evidence(linked)) == {"api": "unverified"}
    hook(root, API, cwd=linked)
    assert "[drift-detector]" in commit_hint(linked)
    hook(linked, API)
    assert statuses(evidence(linked)) == {"api": "verified"}


@pytest.mark.parametrize(
    "command,response",
    [
        (API, {"exit_code": 1}),
        (API, {"exit_code": 0, "test_report": {}}),
        (API + " --collect-only", {"exit_code": 0}),
        (API + " || true", {"exit_code": 0}),
        ("echo pytest", {"exit_code": 0}),
        (
            "./gradlew testDebugUnitTest",
            {"exit_code": 0, "stdout": ":app:testDebugUnitTest UP-TO-DATE"},
        ),
    ],
)
def test_unconfirmed_runs_do_not_produce_receipts(root, command, response):
    edit(root)
    hook(root, command, report=response)
    assert "[drift-detector]" in commit_hint(root)
    assert not list(receipts_dir().glob("*.json"))


def test_untracked_rename_deleted_binary_and_nested_projects(root):
    edit(root, "api/extra.py")
    hook(root, API)
    assert statuses(evidence(root)) == {"api": "verified"}
    git = GitRepo().git
    git(root, "add", "api/extra.py")
    git(root, "mv", "api/app.py", "shared/other.py")
    data = GitRepo().scan(root, "--staged")
    assert statuses(data) == {"api": "unverified", "shared": "unverified"}
    assert "api/app.py" in rows(data)["api"]["files"]
    hook(root, MULTI)
    assert statuses(GitRepo().scan(root, "--staged")) == {"api": "verified", "shared": "verified"}
    (root / "api/logo.bin").write_bytes(b"a\x00b")
    hook(root, API)
    assert statuses(evidence(root))["api"] == "unverified"
    (root / "shared/types.py").unlink()
    assert statuses(evidence(root))["shared"] == "unverified"


def test_policy_change_and_old_receipts_never_lend_coverage(root):
    edit(root)
    write_receipt("test-run", command=API, exit_code=0, repo=str(root))
    assert rows(evidence(root))["api"]["status"] == "unverified"
    hook(root, API)
    (root / "agentlint.yml").write_text(POLICY + SUITES.replace(API, "make test"))
    row = rows(evidence(root))["api"]
    assert row["status"] == "unverified" and row["next_commands"] == ["make test", MULTI]


@pytest.mark.parametrize(
    "suites",
    [
        "wrong",
        [{}],
        [{"command": "\n", "projects": ["api"]}],
        [{"command": "echo pytest", "projects": ["api"]}],
        [{"command": "pytest --collect-only", "projects": ["api"]}],
        [{"command": "make -n test", "projects": ["api"]}],
        [{"command": "make --just-print test", "projects": ["api"]}],
        [{"command": "pytest || true", "projects": ["api"]}],
        [{"command": "pytest", "projects": ["typo"]}],
        [{"command": "pytest", "projects": []}],
        [{"command": "pytest", "projects": ["api"]}] * 2,
    ],
)
def test_invalid_suites_are_configuration_errors(root, suites):
    policy = yaml.safe_load(POLICY)
    policy["evidence"] = {"suites": suites}
    (root / "agentlint.yml").write_text(yaml.safe_dump(policy))
    with pytest.raises(ValueError, match="evidence"):
        load_config(str(root))
    result = json.loads(invoke(root, "ci", "--format", "json", exit_code=2))
    assert result["status"] == "incomplete" and "evidence" in result["configuration_error"]
    assert "Cannot load evidence policy" in invoke(root, "evidence", exit_code=1)


@pytest.mark.parametrize("key,value", [("test_commands", "pytest"), ("receipts_dirs", [42])])
def test_invalid_evidence_lists_are_reported(root, key, value):
    policy = yaml.safe_load(POLICY)
    policy["evidence"] = {key: value}
    (root / "agentlint.yml").write_text(yaml.safe_dump(policy))
    data = json.loads(invoke(root, "ci", "--format", "json", exit_code=2))
    assert key in data["configuration_error"]
