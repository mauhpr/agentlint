"""Exercise AgentLint's Git reads with synthetic repositories and local probes."""

import os
import subprocess

import pytest
from click.testing import CliRunner

from agentlint.ci_changes import CIScan, _git, changes
from agentlint.cli import main
from agentlint.offline import OfflineUnavailable
from agentlint.session_scope import baseline, checkout
from agentlint.utils import git as helpers


def git(repo, *args, check=True):
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=check,
        timeout=5,
    )


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    for key in (
        "GIT_DIR",
        "GIT_COMMON_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_OBJECT_DIRECTORY",
        "GIT_ALTERNATE_OBJECT_DIRECTORIES",
        "GIT_NAMESPACE",
        "GIT_CONFIG_COUNT",
        "GIT_CONFIG_PARAMETERS",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "project"
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "file").write_text("old\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    return root


def test_local_status_and_checkout_keep_names_without_extra_processes(repo, monkeypatch):
    name = " spaces\nand\ttabs "
    (repo / name).write_text("untracked\n")
    (repo / "file").write_text("new\n")
    calls = []
    run = subprocess.run

    def record(command, **kwargs):
        calls.append(command)
        env = kwargs["env"]
        assert kwargs["stdin"] == subprocess.DEVNULL
        assert env["GIT_NO_LAZY_FETCH"] == "1" and env["GIT_ALLOW_PROTOCOL"] == ""
        assert env["GIT_OPTIONAL_LOCKS"] == env["GIT_TERMINAL_PROMPT"] == "0"
        assert env["GIT_ASKPASS"] == env["SSH_ASKPASS"] == ""
        assert "core.fsmonitor=false" in command and "--no-pager" in command
        return run(command, **kwargs)

    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "1")
    monkeypatch.setattr(subprocess, "run", record)
    monkeypatch.setattr(
        helpers, "run_offline", lambda *a, **kw: pytest.fail("unexpected isolation")
    )
    root = str(repo)
    expected = {str(repo / name), str(repo / "file")}
    assert set(checkout(root)) == expected
    assert len(calls) == 1
    assert set(helpers.get_changed_files(root)) == expected
    assert len(calls) == 3
    assert {item.path for item in changes(root, None, False)} == expected
    assert len(calls) == 7  # ls-files, HEAD check, diff, old blob
    assert os.environ["GIT_ALLOW_PROTOCOL"] == "file"


def test_external_diff_textconv_and_monitor_are_never_invoked(repo, monkeypatch):
    root = str(repo)
    (repo / ".gitattributes").write_text("file diff=probe\n")
    (repo / ".gitignore").write_text("out/\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "attributes")
    path = repo / "file"
    path.write_text("staged\n")
    git(repo, "add", "file")
    path.write_text("checkout\n")
    marker = repo.parent / "called"
    probe = repo.parent / "probe"
    probe.write_text('#!/bin/sh\necho invoked >> "$PROBE_LOG"\nexit 1\n')
    probe.chmod(0o755)
    monkeypatch.setenv("PROBE_LOG", str(marker))
    monkeypatch.setenv("GIT_EXTERNAL_DIFF", str(probe))
    for key in ("diff.external", "diff.probe.command", "diff.probe.textconv", "core.fsmonitor"):
        git(repo, "config", key, str(probe))
    original = (repo / ".git/config").read_bytes()
    [indexed] = changes(root, None, True)
    [current] = changes(root, "HEAD", False)
    assert indexed.before == current.before == "old\n"
    assert indexed.snapshot_bytes == b"staged\n"
    assert current.snapshot_bytes == b"checkout\n"
    assert helpers.get_diff_files(root, "HEAD") == [str(path)]
    assert helpers.ignored_output(root, "out/report", {"out"})
    assert helpers.git_has_changes(root) and str(path) in checkout(root)
    scan = CIScan(root, None, True)
    assert scan.unstaged_count == 1
    assert scan.checkout_matches(None, None) is False
    assert not marker.exists()
    assert (repo / ".git/config").read_bytes() == original


def test_missing_promised_blob_fails_locally_even_when_protocol_is_enabled(repo, monkeypatch):
    # A synthetic remote helper records attempts without opening any connection.
    marker = repo.parent / "fetch"
    helper = repo.parent / "git-remote-localprobe"
    helper.write_text('#!/bin/sh\necho invoked > "$PROBE_LOG"\nexit 1\n')
    helper.chmod(0o755)
    monkeypatch.setenv("PROBE_LOG", str(marker))
    monkeypatch.setenv("PATH", str(repo.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "localprobe")
    monkeypatch.setenv("GIT_NO_LAZY_FETCH", "0")
    oid = git(repo, "rev-parse", "HEAD:file").stdout.decode().strip()
    git(repo, "config", "remote.origin.url", "localprobe::local")
    git(repo, "config", "remote.origin.promisor", "true")
    (repo / ".git/objects" / oid[:2] / oid[2:]).unlink()
    (repo / "file").write_text("longer\n")
    assert git(repo, "cat-file", "blob", oid, check=False).returncode
    assert marker.exists()  # Ordinary Git did attempt the synthetic helper.
    marker.unlink()
    with pytest.raises(subprocess.CalledProcessError):
        _git(str(repo), "cat-file", "blob", oid)
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(repo)])
    assert result.exit_code and "Cannot read Git comparison" in result.output
    assert not marker.exists()


def unavailable(*args, **kwargs):
    raise OfflineUnavailable("no boundary")


def test_worktree_filter_preserves_conversions_under_isolation(repo, monkeypatch):
    linked = repo.parent / "linked"
    git(repo, "worktree", "add", "--detach", str(linked))
    (repo / ".git/info/attributes").write_text("file filter=probe\n")
    git(repo, "config", "filter.probe.clean", "sed s/new/old/")
    git(repo, "config", "filter.probe.required", "true")
    (linked / "file").write_text("new\n")
    root = str(linked)
    with monkeypatch.context() as mp:
        mp.setattr(helpers, "run_offline", unavailable)
        assert baseline(root, before=True)["status"] == "unavailable"
        with pytest.raises(OfflineUnavailable):
            list(changes(root, None, False))
        assert CIScan(root, None, True).checkout_matches(None, None) is None
        with pytest.raises(OfflineUnavailable):
            helpers.git_stash_push(root, "unavailable")
        with pytest.raises(OfflineUnavailable):
            helpers.git_clean_stashes(root, "unavailable", 1)

    # A successful clean conversion makes the checkout identical to Git's blob.
    assert list(changes(root, None, False)) == []
    assert checkout(root) == {}
    git(repo, "config", "filter.probe.clean", "false")
    with pytest.raises(subprocess.CalledProcessError):
        list(changes(root, None, False))


@pytest.mark.parametrize(
    "source", ["worktree", "global", "system", "xdg", "include", "environment", "oversize"]
)
def test_complex_config_requires_isolation_only_for_checkout_reads(repo, monkeypatch, source):
    root = str(repo)
    (repo / "file").write_text("second\n")
    git(repo, "commit", "-qam", "second")
    (repo / "file").write_text("indexed\n")
    git(repo, "add", "file")
    (repo / "file").write_text("checkout\n")
    config = repo.parent / "extra"
    if source == "worktree":
        git(repo, "config", "extensions.worktreeConfig", "true")
        config = repo / ".git/config.worktree"
    elif source in {"global", "system"}:
        monkeypatch.delenv("GIT_CONFIG_NOSYSTEM")
        monkeypatch.setenv("GIT_CONFIG_" + source.upper(), str(config))
    elif source == "xdg":
        monkeypatch.delenv("GIT_CONFIG_GLOBAL")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(repo.parent))
        config = repo.parent / "git/config"
        config.parent.mkdir()
    elif source == "include":
        git(repo, "config", "include.path", str(config))
    elif source == "environment":
        monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        monkeypatch.setenv("GIT_CONFIG_KEY_0", "filter.probe.process")
        monkeypatch.setenv("GIT_CONFIG_VALUE_0", "false")
    elif source == "oversize":
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    config.write_text(
        "#" * 70000 if source == "oversize" else '[FiLtEr "probe"]\nprocess = false\n'
    )
    monkeypatch.setattr(helpers, "run_offline", unavailable)
    assert checkout(root) is None
    with pytest.raises(OfflineUnavailable):
        _git(root, "diff", "--name-only", "HEAD", "--", "--cached", "A..B")
    [staged] = changes(root, None, True)
    [commit] = changes(root, "HEAD~1...HEAD", False)
    assert staged.snapshot_bytes == b"indexed\n" and commit.snapshot_bytes == b"second\n"


def test_invalid_revision_never_becomes_a_git_option(repo):
    with pytest.raises(ValueError):
        helpers.get_diff_files(str(repo), "--ext-diff")
    with pytest.raises(ValueError):
        list(changes(str(repo), "--textconv", False))


def test_unborn_branch_compares_to_empty_tree_but_unavailable_head_is_an_error(repo, monkeypatch):
    git(repo, "checkout", "--orphan", "unborn")
    [initial] = changes(str(repo), None, False)
    assert initial.before is None and initial.after == "old\n"
    original = helpers.subprocess.run

    def failed_head(command, **kwargs):
        if "rev-parse" in command:
            return subprocess.CompletedProcess(command, 128)
        return original(command, **kwargs)

    monkeypatch.setattr(helpers.subprocess, "run", failed_head)
    with pytest.raises(subprocess.CalledProcessError):
        list(changes(str(repo), None, False))


def test_status_and_diff_skip_dirty_nested_worktree_but_keep_gitlinks(repo):
    nested = repo / "sub"
    nested.mkdir()
    git(nested, "init", "-q")
    child = nested / "file"
    child.write_text("old\n")
    git(nested, "add", ".")

    def commit_child():
        git(
            nested,
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qam",
            "nested",
        )
        git(repo, "add", "sub")

    commit_child()
    git(repo, "commit", "-qm", "gitlink")
    git(repo, "config", "submodule.recurse", "true")
    git(repo, "config", "diff.submodule", "diff")
    git(repo, "config", "status.submoduleSummary", "true")
    child.write_text("new\n")
    root = str(repo)
    assert checkout(root) == {}
    assert list(changes(root, None, False)) == []
    commit_child()
    [link] = changes(root, None, True)
    assert link.path == str(nested) and link.mode == "160000" and link.skipped == "unreadable"


@pytest.mark.parametrize("layout", ["unknown-pointer", "bare", "racing-size"])
def test_unrecognized_git_metadata_requires_isolation(tmp_path, monkeypatch, layout):
    root = tmp_path / "repo"
    root.mkdir()
    config = tmp_path / "global"
    config.write_text("# local configuration")
    if layout == "unknown-pointer":
        (root / ".git").write_text("not a worktree pointer")
    elif layout == "bare":
        (root / "HEAD").touch()
        (root / "objects").mkdir()
    else:
        from io import BytesIO

        original = type(config).open

        def opened(path, *a, **kw):
            if path == config:
                return BytesIO(b"changed")
            return original(path, *a, **kw)

        monkeypatch.setattr(type(config), "open", opened)
    assert helpers._may_run_filters(str(root), {"GIT_CONFIG_GLOBAL": str(config)})


@pytest.mark.parametrize("stage", ["status", "stash"])
def test_required_checkpoint_blocks_when_its_offline_launcher_is_unavailable(
    repo, monkeypatch, stage
):
    from agentlint.config import AgentLintConfig
    from agentlint.core.analysis import Certainty
    from agentlint.engine import Engine
    from agentlint.models import HookEvent, RuleContext
    from agentlint.packs.universal.git_checkpoint import GitCheckpoint

    (repo / "file").write_text("uncommitted\n")
    if stage == "status":
        git(repo, "config", "filter.local.clean", "cat")
    calls = []

    def refuse(command, **kwargs):
        calls.append(command)
        raise OfflineUnavailable("Offline execution unavailable")

    monkeypatch.setattr(helpers, "run_offline", refuse)
    engine = Engine(
        AgentLintConfig(packs=["universal"], required_rules=["git-checkpoint"]), [GitCheckpoint()]
    )
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "git clean -fd"}, str(repo))
    result = engine.evaluate(ctx)
    assert len(calls) == 1 and stage in calls[0]
    assert result.is_blocking and result.violations[0].certainty == Certainty.UNKNOWN
    assert "Offline execution unavailable" in result.violations[0].message
    assert (repo / "file").read_text() == "uncommitted\n"
    assert not git(repo, "stash", "list").stdout


@pytest.mark.parametrize("stage", ["rev-parse", "status", "stash"])
@pytest.mark.parametrize("failure", ["exit", "timeout", "io"])
def test_required_checkpoint_never_confuses_git_errors_with_clean_state(
    repo, monkeypatch, stage, failure
):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine
    from agentlint.models import HookEvent, RuleContext
    from agentlint.packs.universal.git_checkpoint import GitCheckpoint

    def local(root, operation, *args, **kwargs):
        if operation == stage:
            if failure == "timeout":
                raise subprocess.TimeoutExpired("git", 5)
            if failure == "io":
                raise OSError("private-path")
            return subprocess.CompletedProcess(["git"], 128, b"", "private detail")
        return subprocess.CompletedProcess(["git"], 0, b"M file", "")

    monkeypatch.setattr(helpers, "local_git", local)
    engine = Engine(
        AgentLintConfig(packs=["universal"], required_rules=["git-checkpoint"]), [GitCheckpoint()]
    )
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": "git clean -fd"}, str(repo))
    data = engine.evaluate(ctx)
    assert data.decision == "deny" and data.failed_rule_ids == ["git-checkpoint"]
    assert "private" not in data.violations[0].message


def test_required_checkpoint_allows_a_genuine_nonrepository(tmp_path):
    assert not helpers.is_git_repo(str(tmp_path), strict=True)


def test_strict_checkpoint_needs_a_saved_snapshot(repo, monkeypatch):
    monkeypatch.setattr(
        helpers,
        "local_git",
        lambda *a, **k: subprocess.CompletedProcess(["git"], 0, "No local changes to save", ""),
    )
    with pytest.raises(ValueError, match="did not create"):
        helpers.git_stash_push(str(repo), "before", strict=True)
