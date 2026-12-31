"""External checker inputs at the Git and subprocess boundaries."""

import json
import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint import __version__
from agentlint.ci_changes import CIScan
from agentlint.cli import main
from agentlint.models import HookEvent, RuleContext
from agentlint.packs.universal.cli_integration import CliIntegration
from agentlint.template import checker_command
from tests.test_ci import GitRepo
from tests.test_reliable_evaluation import scan


class TestExternalInputs(GitRepo):
    @pytest.mark.parametrize("required", [True, False])
    def test_no_unrestricted_fallback_when_offline_launcher_fails(
        self, tmp_path, required, monkeypatch
    ):
        from agentlint.offline import OfflineUnavailable

        spec = {
            "name": "local-policy",
            "command": "python3 checker.py",
            "glob": "input.txt",
            "required": required,
        }
        self._run_ci(
            tmp_path,
            files={"checker.py": "from pathlib import Path\nPath('ran').touch()\n"},
            config=json.dumps(
                {"packs": ["universal"], "rules": {"cli-integration": {"commands": [spec]}}}
            ),
        )
        (tmp_path / "input.txt").write_text("offline")
        self.git(tmp_path, "add", "input.txt")

        def unavailable(*args, **kwargs):
            raise OfflineUnavailable("Offline execution unavailable on this host")

        monkeypatch.setattr("agentlint.offline.run_offline", unavailable)
        data = scan(tmp_path, "--staged", exit_code=int(required))
        assert data["status"] == "incomplete"
        [check] = data["external_checks"]
        assert check["status"] == "error" and check["network"] == "unavailable"
        assert "Offline execution unavailable" in check["reason"]
        assert not (tmp_path / "ran").exists()

    def test_policy_sources_list_layers_without_their_contents(self, tmp_path, monkeypatch):
        repo = tmp_path / "repo"
        repo.mkdir()
        self._run_ci(repo)
        workspace = tmp_path / "agentlint.yml"
        workspace.write_text("workspace: {required_rules: [no-env-commit]}\n")
        monkeypatch.setenv("AGENTLINT_WORKSPACE_CONFIG", str(workspace))
        cache = tmp_path / "policy"
        cache.mkdir()
        monkeypatch.setenv("AGENTLINT_AGENTCHUTE_POLICY_DIR", str(cache))
        (cache / "policy.json").write_text(json.dumps({"version": 7, "rules": []}))
        (cache / "policy-meta.json").write_text(
            json.dumps({"version": 8, "error": "internal detail"})
        )
        data = self.scan(repo, "--staged")
        assert data["policy_sources"] == [
            {"kind": "workspace", "path": str(workspace.resolve())},
            {"kind": "repository", "path": str((repo / "agentlint.yml").resolve())},
            {"kind": "AgentChute cache", "version": 7},
        ]
        assert "internal detail" not in str(data)

    @pytest.mark.parametrize("comparison", ["--staged", "HEAD~1..HEAD", "HEAD~1...HEAD"])
    def test_exact_external_input_and_checkout_diagnostics(self, tmp_path, comparison):
        name = "file's $(touch injected).txt"
        self._run_ci(
            tmp_path,
            files={name: "first\n"},
            config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: legacy
        command: cat {file.path} > seen.checkout
      - name: exact
        command: echo "{file.snapshot}" > seen.path && cat '{file.snapshot}' > seen.blob
      - name: both
        command: cmp {file.snapshot} {file.path}
      - name: label-and-blob
        command: test -n {file.relative} && cat {file.snapshot} > /dev/null
""",
        )
        path = tmp_path / name
        blob = b"first\r\nnon-utf8\xfe"
        path.write_bytes(blob)
        self.git(tmp_path, "add", "--", name)
        if comparison == "--staged":
            args, source = ["--staged"], "staged"
        else:
            self.git(tmp_path, "commit", "-m", "snapshot")
            args, source = ["--diff", comparison], "commit"
        matched = self.scan(tmp_path, *args)
        assert all("diagnostic" not in row for row in matched["external_checks"])
        assert matched["violations"] == []
        path.write_bytes(b"different checkout\n")
        data = self.scan(tmp_path, *args)
        assert data["snapshot"] == source
        assert data["engine_version"] == __version__
        assert {"kind": "repository", "path": str(tmp_path / "agentlint.yml")} in data[
            "policy_sources"
        ]
        legacy, exact, both, mixed = data["external_checks"]
        assert legacy["input"] == "checkout"
        assert "differs" in legacy["diagnostic"] and "{file.snapshot}" in legacy["diagnostic"]
        assert exact == {
            "name": "exact",
            "file_path": name,
            "input": source,
            "status": "passed",
            "network": "denied",
            "required": False,
        }
        assert both["input"] == f"{source}+checkout"
        assert both["status"] == "failed"
        assert "{file.path}" in both["diagnostic"]
        assert mixed["input_status"] == "mismatch"
        assert mixed["checkout_placeholders"] == ["file.relative"]
        assert "{file.relative}" in mixed["diagnostic"] and "label-and-blob" in mixed["diagnostic"]
        assert "Use {file.snapshot}" not in mixed["diagnostic"]
        assert "git diff --name-only" in mixed["diagnostic"]
        assert mixed["unstaged_count"] == 1
        if source == "commit":
            assert "git diff --name-only HEAD" in mixed["diagnostic"]
        assert (tmp_path / "seen.checkout").read_bytes() == path.read_bytes()
        assert (tmp_path / "seen.blob").read_bytes() == blob
        assert not Path((tmp_path / "seen.path").read_text().strip()).exists()
        assert not (tmp_path / "injected").exists()
        assert path.read_bytes() == b"different checkout\n"
        assert subprocess.check_output(["git", "show", f":{name}"], cwd=tmp_path) == blob
        text = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), *args])
        assert f"AgentLint {__version__}" in text.output and "agentlint.yml" in text.output
        assert f"input={source}" in text.output and "input=checkout" in text.output
        assert "Checkout differs" in text.output
        path.unlink()
        assert self.scan(tmp_path, *args)["external_checks"][1] == exact
        assert (tmp_path / "seen.blob").read_bytes() == blob

    def test_project_check_detects_a_later_differing_file(self, tmp_path):
        self._run_ci(
            tmp_path,
            config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: checksum
        scope: project
        command: cat z.yml > observed
      - name: file
        command: cat {file.path} > /dev/null
""",
        )
        for name in ("a.yml", "z.yml"):
            (tmp_path / name).write_text("same")
        self.git(tmp_path, "add", "-A")
        (tmp_path / "z.yml").write_text("unstaged")
        project, first, second = self.scan(tmp_path, "--staged")["external_checks"]
        assert project["file_path"] is None and project["input"] == "checkout"
        assert "differs" in project["diagnostic"]
        assert (tmp_path / "observed").read_text() == "unstaged"
        assert "diagnostic" not in first and "diagnostic" in second
        self.git(tmp_path, "commit", "-m", "record")
        project = self.scan(tmp_path, "--diff", "HEAD~1...HEAD")["external_checks"][0]
        assert "differs" in project["diagnostic"]
        text = CliRunner().invoke(
            main, ["ci", "--project-dir", str(tmp_path), "--diff", "HEAD~1..HEAD"]
        )
        assert "No rule findings" in text.output and "Clean" not in text.output

    def test_only_filter_when_checker_and_diff_have_matching_lines(self, tmp_path):
        self._run_ci(
            tmp_path,
            files={"input.txt": "first\n"},
            config="""packs: [universal]
rules:
  cli-integration:
    diff_only: true
    commands:
      - name: legacy
        command: echo {file.path}:1:failure && exit 1
      - name: exact
        command: echo {file.snapshot}:1:failure && exit 1
      - name: new
        command: echo {file.snapshot}:2:failure && exit 1
""",
        )
        path = tmp_path / "input.txt"
        path.write_text("first\nsecond\n")
        self.git(tmp_path, "add", "input.txt")
        path.write_text("unrelated\n")
        data = self.scan(tmp_path, "--staged")
        assert [v["rule_id"] for v in data["violations"]] == [
            "cli-integration/legacy",
            "cli-integration/new",
        ]
        assert data["violations"][1]["message"] == f"{path}:2:failure"
        assert [r["status"] for r in data["external_checks"]] == ["failed", "filtered", "failed"]

    def test_snapshot_requires_check_mode_and_defaults_to_live_file(self, tmp_path):
        self._run_ci(
            tmp_path,
            config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: writer
        mode: auto-fix
        command: echo changed > {file.snapshot}
      - name: read
        command: echo {file.snapshot} > observed
      - name: invalid
        command: echo {missing}
""",
        )
        path = tmp_path / "file.txt"
        path.write_text("live")
        self.git(tmp_path, "add", "file.txt")
        data = self.scan(tmp_path, "--diff", "HEAD")
        writer, read, invalid = data["external_checks"]
        assert (
            writer["status"] == "error"
            and "requires check mode" in data["violations"][0]["message"]
        )
        assert read["input"] == data["snapshot"] == "checkout"
        assert (tmp_path / "observed").read_text().strip() == str(path)
        assert invalid["status"] == "skipped" and "placeholder" in invalid["reason"]
        assert path.read_text() == "live"


def test_command_parameters_never_become_shell_source(tmp_path, monkeypatch):
    value = "a b'\"; $(touch injected) *\nend"
    monkeypatch.setenv("ARG_DATA", value)
    argv, env = checker_command(
        """printf '%s' {env.ARG_DATA} "{file.path}" '{file.path}' > result""",
        {"file.path": value},
    )
    assert value not in argv[2]
    subprocess.run(argv, env=env, cwd=tmp_path, check=True)
    assert (tmp_path / "result").read_text() == value * 3
    assert not (tmp_path / "injected").exists()


def test_windows_binding_separates_input_from_command(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("agentlint.template.os", SimpleNamespace(name="nt", environ={}))
    cmd, env = checker_command("lint {file.path}", {"file.path": "file & other"})
    assert "file & other" not in cmd and "!_AGENTLINT_ARG_1!" in cmd
    assert env["_AGENTLINT_ARG_1"] == "file & other"


@pytest.mark.parametrize("failure", ["missing", "timeout", "outside"])
def test_unavailable_snapshot_never_falls_back_to_checkout(tmp_path, monkeypatch, failure):
    path = tmp_path / ("../outside.txt" if failure == "outside" else "file.txt")
    scan = CIScan(str(tmp_path), None, True)
    context = RuleContext(
        event=HookEvent.POST_TOOL_USE,
        tool_name="Edit",
        tool_input={"file_path": str(path)},
        project_dir=str(tmp_path),
        config={
            "cli-integration": {
                "commands": [
                    {"name": "check", "command": "cat {file.snapshot}", "severity": "error"}
                ]
            }
        },
        ci_scan=scan,
        ci_snapshot_bytes=None if failure == "missing" else b"staged",
    )
    inputs = []

    def timeout(argv, **kwargs):
        assert failure == "timeout"
        inputs.append(Path(argv[-1]))
        assert inputs[0].read_bytes() == b"staged" and inputs[0].stat().st_mode & 0o222 == 0
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr("agentlint.offline.run_offline", timeout)
    [issue] = CliIntegration().evaluate(context)
    assert issue.severity.is_blocking
    [report] = scan.external_checks
    assert report["status"] == ("timeout" if failure == "timeout" else "error")
    assert not inputs or not inputs[0].exists()


def test_project_comparison_failure_is_explained(tmp_path, monkeypatch):
    def unavailable(*args):
        raise OSError("git unavailable")

    monkeypatch.setattr("agentlint.ci_changes._git", unavailable)
    for diff in ("old...new", "old..--stat"):
        scan = CIScan(str(tmp_path), diff, False)
        assert scan.checkout_matches(None, None) is None


@pytest.mark.parametrize("comparison", ["--staged", "HEAD~1..HEAD", "HEAD~1...HEAD"])
@pytest.mark.parametrize("checkout", ["ok", "bad"])
def test_strict_input_mismatch_keeps_checkout_outcome(tmp_path, comparison, checkout):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={"src/value": "original\n"},
        config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: catalog
        scope: project
        glob: "src/*"
        command: grep -qx ok src/value
        severity: error
      - name: exact
        command: cat {file.snapshot}
        severity: error
      - name: local
        command: cat {file.path}
""",
    )
    path = tmp_path / "src/value"
    path.write_text("bad\n" if checkout == "ok" else "ok\n")
    repo.git(tmp_path, "add", ".")
    args = ["--staged"]
    if comparison != "--staged":
        repo.git(tmp_path, "commit", "-qm", "checked input")
        args = ["--diff", comparison]
    (tmp_path / "empty").mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache/.gitignore").write_text("*\n")
    (tmp_path / "cache/built").write_text("derived")
    clean = scan(tmp_path, *args, "--require-complete", exit_code=int(checkout == "ok"))
    assert clean["status"] == ("failed" if checkout == "ok" else "passed")
    path.write_text(checkout + "\n")
    ordinary = scan(tmp_path, *args, exit_code=int(checkout == "bad"))
    strict = scan(tmp_path, *args, "--require-complete", exit_code=1)
    assert strict["status"] == "incomplete" and strict["files_incomplete"] == 1
    assert strict["violations"] == ordinary["violations"]
    project, exact, local = strict["external_checks"]
    assert project["required"] and project["file_path"] is None
    assert project["status"] == local["status"] == "incomplete"
    assert project["input_status"] == local["input_status"] == "mismatch"
    assert project["checkout_status"] == ordinary["external_checks"][0]["status"]
    assert project["checkout_status"] == ("failed" if checkout == "bad" else "passed")
    assert "{file.snapshot}" not in project["diagnostic"]
    assert exact["input"] == strict["snapshot"] and exact["status"] == "passed"
    assert ordinary["external_checks"][0]["input_status"] == "mismatch"


@pytest.mark.parametrize("side_input", ["tracked", "untracked", "unknown"])
def test_glob_selects_triggers_not_project_dependencies(tmp_path, monkeypatch, side_input):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={"shared": "old"},
        config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: catalog
        scope: project
        glob: "src/*"
        required: true
        command: echo checked
      - name: exact-path
        command: cat {file.path}
""",
    )
    (tmp_path / "src").mkdir()
    (tmp_path / "src/new").write_text("same")
    repo.git(tmp_path, "add", ".")
    if side_input == "unknown":
        from agentlint import ci_changes

        real = ci_changes._git

        def unavailable(root, *args):
            if "--quiet" in args:
                raise OSError("comparison unavailable")
            return real(root, *args)

        monkeypatch.setattr(ci_changes, "_git", unavailable)
    else:
        (tmp_path / ("shared" if side_input == "tracked" else "new-file")).write_text("other")
    data = scan(tmp_path, "--staged", "--require-complete", exit_code=1)
    project, local = data["external_checks"]
    assert data["status"] == project["status"] == "incomplete"
    assert data["files_incomplete"] == 0
    assert project["input_status"] == ("unknown" if side_input == "unknown" else "mismatch")
    assert local["status"] == "passed" and "diagnostic" not in local
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--staged", "--require-complete"]
    )
    assert text.exit_code == 1 and "Verification incomplete" in text.output
    assert "matching checkout" in text.output and "Clean" not in text.output


@pytest.mark.parametrize("committed", [False, True])
@pytest.mark.parametrize("action", ["out", "in", "within", "delete", "no-renames", "multi"])
def test_project_commands_follow_both_git_paths_once(tmp_path, committed, action):
    repo = GitRepo()
    old = "outside name" if action == "in" else "catalog/old name"
    new = "catalog/new name" if action in {"in", "within"} else "outside name"
    common = {"scope": "project", "glob": "catalog/*", "severity": "error"}
    commands = [
        dict(
            common,
            name="inventory",
            on=["Write", "Edit", "MultiEdit"],
            command="echo seen >> .git/checks && test -e 'catalog/new name'",
        ),
        dict(common, name="deleted", on=["Delete"], command="echo removed"),
        dict(common, name="renamed", on=["Rename"], command="echo moved"),
        dict(common, name="file", on=["Write", "Rename", "Delete"], command="cat {file.snapshot}"),
        dict(common, scope="file", name="file-default", on=["Delete", "Rename"], command="exit 1"),
    ]
    policy = {"packs": ["universal"], "rules": {"cli-integration": {"commands": commands}}}
    repo._run_ci(
        tmp_path, files={old: "first\n", "catalog/unrelated": "other\n"}, config=json.dumps(policy)
    )
    if action == "no-renames":
        repo.git(tmp_path, "config", "diff.renames", "false")
    if action == "delete":
        repo.git(tmp_path, "rm", old)
    else:
        repo.git(tmp_path, "mv", old, new)
    if action == "multi":
        (tmp_path / "catalog/another").write_text("changed\n")
        repo.git(tmp_path, "rm", "catalog/unrelated")
        repo.git(tmp_path, "add", ".")
    args = ["--staged"]
    if committed:
        repo.git(tmp_path, "commit", "-qm", "path change")
        args = ["--diff", "HEAD~1...HEAD"]
    valid = action in {"in", "within"}
    data = scan(tmp_path, *args, "--require-complete", exit_code=0 if valid else 1)
    assert data["status"] == ("passed" if valid else "failed")
    assert (tmp_path / ".git/checks").read_text().splitlines() == ["seen"]
    by_name = {r["name"]: r for r in data["external_checks"]}
    assert len(by_name) == len(data["external_checks"])
    assert by_name["inventory"]["file_path"] is None
    assert by_name["inventory"]["status"] == data["status"]
    assert ("deleted" in by_name) == (action in {"delete", "no-renames", "multi"})
    assert ("renamed" in by_name) == (action not in {"delete", "no-renames"})
    if "renamed" in by_name:
        assert by_name["renamed"]["trigger"] == "Rename"
        assert by_name["renamed"]["trigger_path"] == (new if action == "in" else old)
    if "deleted" in by_name:
        assert by_name["deleted"]["trigger"] == "Delete"
    assert ("file" in by_name) == (valid or action == "multi")
    assert "file-default" not in by_name
    if action == "delete":
        assert data["files_deleted"] == data["files_changed"] == 1
        assert data["files_evaluated"] == 0
    if not valid:
        assert [v["rule_id"] for v in data["violations"]] == ["cli-integration/inventory"]


def test_deleted_path_with_checkout_copy_cannot_verify_removal(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={"catalog/item": "old"},
        config="""packs: [universal]
projects:
  catalog/: {}
rules:
  cli-integration:
    commands:
      - name: deletion
        scope: project
        glob: "catalog/*"
        on: [Delete]
        command: test -f catalog/item
        severity: error
      - name: fixer
        scope: project
        mode: auto-fix
        command: exit 1
        severity: error
""",
    )
    repo.git(tmp_path, "rm", "--cached", "catalog/item")
    data = scan(tmp_path, "--staged", "--require-complete", exit_code=1)
    [check] = data["external_checks"]
    assert check["name"] == "deletion"
    assert data["status"] == check["status"] == "incomplete"
    assert check["input_status"] == "mismatch"
    assert check["checkout_status"] == "passed"
    [project] = data["project_verification"]
    assert project["files"] == ["catalog/item"]
    assert project["rules_evaluated"] == ["cli-integration"]


def test_deleted_path_still_respects_rule_exclusions(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={"cache/item": "bytes"},
        config="""packs: [universal]
rules:
  cli-integration:
    ignore_paths: ["cache/*"]
    commands:
      - name: skipped
        scope: project
        command: exit 1
        severity: error
""",
    )
    repo.git(tmp_path, "rm", "cache/item")
    data = scan(tmp_path, "--staged", "--require-complete")
    assert data["files_deleted"] == 1 and not data["external_checks"]


def test_optional_live_command_reports_missing_isolation(tmp_path, monkeypatch):
    from agentlint.offline import OfflineUnavailable

    def unavailable(*args, **kwargs):
        raise OfflineUnavailable("Offline execution unavailable on this host")

    monkeypatch.setattr("agentlint.offline.run_offline", unavailable)
    checker = {"name": "local", "command": "python checker.py {file.path}"}
    context = RuleContext(
        HookEvent.POST_TOOL_USE,
        "Write",
        {"file_path": str(tmp_path / "item.py"), "content": "pass"},
        str(tmp_path),
        config={"cli-integration": {"commands": [checker]}},
    )
    [notice] = CliIntegration().evaluate(context)
    assert notice.rule_id == "cli-integration/local"
    assert "Offline execution unavailable" in notice.message


def test_signal_exit_can_never_pass_a_diff_only_check(tmp_path, monkeypatch):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        files={"demo.py": "x=1\n"},
        config="""packs: [universal]
rules:
  cli-integration:
    commands:
      - name: lint
        severity: error
        command: localcheck {file.path}
        diff_only: true
""",
    )
    (tmp_path / "demo.py").write_text("x=1\ny=2\n")
    repo.git(tmp_path, "add", "demo.py")
    monkeypatch.setattr(
        "agentlint.offline.run_offline",
        lambda argv, **kw: subprocess.CompletedProcess(argv, -9, "demo.py:1: warning", ""),
    )
    data = scan(tmp_path, "--staged", "--require-complete", exit_code=1)
    assert data["status"] == "incomplete"
    [check] = data["external_checks"]
    assert check["status"] == "error" and "signal 9" in check["reason"]
    assert any(
        v["severity"] == "error" and v["rule_id"] == "cli-integration/lint"
        for v in data["violations"]
    )
