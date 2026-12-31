"""Cross-process session accounting, policy controls and privacy regressions."""

import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import pytest
from click.testing import CliRunner

from agentlint import review_store
from agentlint.cli import main
from agentlint.session import _cache_dir, load_session, native_key
from agentlint.session_scope import checkout


def git(root, *args):
    return subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
        text=True,
        capture_output=True,
        check=True,
        cwd=root,
    ).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "checkout"
    root.mkdir()
    git(root, "init", "-q")
    (root / "agentlint.yml").write_text("packs: [universal, python, quality, security]\n")
    (root / "start.py").write_text("data=1\n")
    (root / "remove.py").write_text("old=1\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    return root


def cli(repo, *args, raw=None, code=0):
    reply = CliRunner().invoke(
        main, [*args, "--project-dir", str(repo)], input=json.dumps(raw or {})
    )
    assert reply.exit_code == code, (reply.output, reply.exception)
    return reply.output


def hook(
    repo,
    event,
    tool="",
    inputs=None,
    *,
    platform="codex",
    session="host-session",
    call=None,
    response=None,
    actor=None,
):
    raw = dict(
        session_id=session,
        cwd=str(repo),
        tool_name=tool,
        tool_input=inputs or {},
        tool_use_id=call,
        agent_id=actor,
        tool_response=response,
    )
    return cli(repo, "check", "--adapter", platform, "--event", event, raw=raw)


def summary(repo, *args):
    return json.loads(cli(repo, "report", "--summary", "--format", "json", *(args or ["--last"])))[
        "session_review"
    ]


def write(
    repo, content, *, call="write", actor=None, filename="module.py", response=None, actual=None
):
    path = repo / filename
    inputs = dict(file_path=str(path), content=content)
    hook(repo, "PreToolUse", "Write", inputs, call=call, actor=actor)
    path.write_text(content if actual is None else actual)
    hook(repo, "PostToolUse", "Write", inputs, call=call, actor=actor, response=response)


def test_dirty_start_scope_and_ci_priorities(repo):
    path = repo / "start.py"
    path.write_text("from start import *\n")
    git(repo, "add", "start.py")
    (repo / "remove.py").unlink()
    for i in range(14):
        (repo / f"old_{i}.py").write_text("from old import *\n")
    hook(repo, "SessionStart")
    hook(repo, "PreToolUse", "Read", dict(file_path=str(path)))
    hook(repo, "PreToolUse", "Write", dict(file_path=str(repo / "never.py"), content="foo=1"))
    hook(repo, "SessionStart")
    assert summary(repo)["files"]["preexisting"] == 16
    write(repo, "from changed import *\n")
    (repo / "unrelated.py").write_text("from new import *\n")
    files = summary(repo)["files"]
    assert files == dict(
        session=1,
        preexisting=16,
        unattributed=1,
        observed_writes=1,
        baseline="complete",
        writes_truncated=False,
    )
    scoped = cli(repo, "ci", "--session-id", "host-session")
    assert "15 unchanged finding(s) collapsed" in scoped
    assert "module.py" in scoped and "unrelated.py" in scoped and "start.py" not in scoped
    expanded = cli(repo, "ci", "--last", "--show-existing")
    assert "start.py" in expanded
    all_rows = json.loads(cli(repo, "ci", "--format", "json", "--last"))
    assert len(all_rows["violations"]) == 17
    assert all_rows["new_findings"] == 17
    assert all_rows["session_scope"]["preexisting"] == 16
    assert {v["session_origin"] for v in all_rows["violations"]} == {
        "preexisting",
        "session",
        "unattributed",
    }
    normal = json.loads(cli(repo, "ci", "--format", "json"))
    assert all_rows["status"] == normal["status"]
    assert all_rows["violations"] == [
        dict(v, session_origin=a["session_origin"])
        for v, a in zip(normal["violations"], all_rows["violations"], strict=True)
    ]
    path.write_text("from updated import *\n")
    (repo / "module.py").write_text("from someone_else import *\n")
    assert summary(repo)["files"]["unattributed"] == 3
    assert summary(repo)["files"]["session"] == 0
    # Stop may omit pre-existing advice. The ordinary CI scan still evaluates it.
    assert "start.py" in cli(repo, "ci", "--last")


def test_stop_uses_completed_writes_and_summary_survives_cleanup(repo):
    for i in range(16):
        (repo / f"dirty-{i}.py").write_text("print('existing')\n")
    hook(repo, "SessionStart")
    denied = hook(repo, "PreToolUse", "Bash", dict(command="cp source.py output.py"), call="d")
    assert "deny" in denied
    hook(repo, "PreToolUse", "Read", dict(file_path=str(repo / "start.py")), call="r")
    patch = "*** Begin Patch\n*** Add File: local.py\n+value=1\n*** Delete File: remove.py\n*** End Patch"
    hook(repo, "PreToolUse", "apply_patch", {"command": patch}, call="p")
    (repo / "local.py").write_text("value=1\n")
    (repo / "remove.py").unlink()
    hook(repo, "PostToolUse", "apply_patch", {"command": patch}, call="p")
    (repo / "other.py").write_text("print('other agent')\n")
    session = summary(repo)
    assert session["files"]["observed_writes"] == 2
    assert session["files"]["session"] == 2
    assert session["files"]["unattributed"] == 1
    assert session["blocked"] == 1 and session["outcomes"]["prevented"] == 0
    assert load_session(native_key("codex", "host-session"))
    stop = json.loads(
        cli(repo, "report", "--adapter", "codex", raw={"session_id": "host-session"})
    )["systemMessage"]
    assert "Files changed: 2" in stop and "16 pre-existing" in stop
    assert "2 source file(s)" in stop
    assert "dirty-" not in stop and "other.py" not in stop
    assert not load_session(native_key("codex", "host-session"))
    assert summary(repo, "--session-id", "host-session") == session
    text = cli(repo, "report", "--summary", "--last")
    assert "Confirmed feedback" in text and "no reported handling time" in text


@pytest.mark.parametrize(
    "response",
    [
        {"isError": True},
        {"is_error": True},
        {"success": False},
        {"interrupted": True},
        {"timed_out": True},
        {"exit_code": 1},
        {"status": "cancelled"},
        {"session_id": 123},
        {"status": "running"},
    ],
)
def test_failed_or_pending_write_never_counts(repo, response):
    write(repo, "new=1", response=response)
    assert summary(repo)["files"]["observed_writes"] == 0
    state = load_session(native_key("codex", "host-session"))
    assert not state.get("edited_files")


def test_first_post_cannot_retroactively_establish_baseline(repo):
    hook(repo, "PostToolUse", "Edit", {"file_path": str(repo / "start.py")})
    assert summary(repo)["files"]["baseline"] == "unavailable"


def test_running_command_does_not_swallow_its_completion(repo):
    args = (repo, "PostToolUse", "Bash", {"command": "pytest"})
    hook(*args, call="run", response={"session_id": 1234})
    hook(*args, call="run", response={"exit_code": 0})
    assert summary(repo)["tests"] == dict(passed=1, unknown=0, failed=0, skipped=0)


def test_other_checkouts_and_sessions_do_not_contribute(repo):
    nested = repo / "sibling"
    git(repo, "worktree", "add", "--detach", str(nested))
    hook(repo, "SessionStart")
    hook(nested, "SessionStart")
    write(nested, "from something import *")
    assert summary(repo)["interventions"] == 0 and summary(nested)["interventions"] == 1
    hook(repo, "PostToolUse", "Edit", {"file_path": str(nested / "module.py")})
    assert summary(repo)["files"]["observed_writes"] == 0
    assert summary(nested)["files"]["observed_writes"] == 1
    hook(repo, "SessionStart", session="second")
    assert summary(repo)["hooks"] == 1
    assert summary(repo, "--session-id", "host-session")["hooks"] == 2
    assert "No matching" in cli(repo, "report", "--summary", "--session-id", "../missing", code=1)


@pytest.mark.parametrize("platform", ["claude", "codex"])
def test_denial_id_feedback_is_local_idempotent_and_never_changes_policy(repo, platform):
    settings = dict(
        platform=platform,
        call="secret-call-id",
        actor="secret-actor-name",
        session="private-session",
    )
    inputs = dict(command="cp private-name.py hidden-file-name.py")
    output = hook(repo, "PreToolUse", "Bash", inputs, **settings)
    (event,) = summary(repo)["events"]
    identifier = event["id"]
    assert identifier in output and event["security"] and event["blocked"]
    assert identifier in hook(repo, "PreToolUse", "Bash", inputs, **settings)
    assert summary(repo)["security_flags"] == 1
    assert event["outcome"] == "unreviewed" and summary(repo)["reported_seconds"] is None
    for _ in range(2):
        cli(repo, "feedback", identifier, "--last", "--outcome", "false-positive", "--seconds", "9")
    review = summary(repo)
    assert review["outcomes"]["false-positive"] == 1 and review["reported_seconds"] == 9
    assert review["estimated_seconds"] == pytest.approx(
        9 + review["intervention_hook_ms"] / 1000, abs=0.001
    )
    assert review["hook_ms"] >= review["intervention_hook_ms"] > 0
    cli(
        repo,
        "feedback",
        identifier,
        "--session-id",
        "private-session",
        "--adapter",
        platform,
        "--outcome",
        "prevented",
    )
    assert summary(repo)["outcomes"]["false-positive"] == 0
    assert summary(repo)["outcomes"]["prevented"] == 1
    assert "deny" in hook(repo, "PreToolUse", "Bash", inputs, **dict(settings, call="next"))
    path = _cache_dir() / "reviews.sqlite3"
    assert path.stat().st_mode & 0o777 == 0o600
    for string in (
        str(repo),
        "secret-call-id",
        "secret-actor-name",
        "private-session",
        "hidden-file-name",
        "private-name",
    ):
        assert string.encode() not in path.read_bytes()
        assert string not in json.dumps(review)
    hook(repo, "SessionStart", session="other")
    assert "Unknown intervention" in cli(
        repo, "feedback", identifier, "--outcome", "applied", "--last", code=1
    )
    cli(
        repo,
        "feedback",
        identifier,
        "--outcome",
        "unreviewed",
        "--session-id",
        "private-session",
        "--seconds",
        "0",
    )
    assert summary(repo)["interventions"] == 0


def test_rechecks_need_the_same_rule_actor_file_and_completed_preview(repo):
    write(repo, "from example import *\n", call="a", actor="one")
    (finding,) = summary(repo)["events"]
    assert finding["rules"] == ["no-wildcard-import"]
    write(repo, "from example import name\n", call="b", actor="other")
    write(
        repo,
        "from example import *  # agentlint:ignore no-wildcard-import\n",
        call="c",
        actor="one",
    )
    write(repo, "from example import name\n", call="d", actor="one", filename="elsewhere.py")
    write(repo, "from example import name\n", call="e", actor="one", response={"isError": True})
    write(
        repo, "from example import name\n", call="f", actor="one", actual="from example import *\n"
    )
    assert summary(repo)["no_longer_reported"] == 0
    write(repo, "from example import name\n", call="g", actor="one")
    current = summary(repo)
    assert current["no_longer_reported"] >= 1
    assert current["events"][0]["rechecked"] == ["no-wildcard-import"]
    assert current["outcomes"]["applied"] == 0
    cli(repo, "feedback", finding["id"], "--last", "--outcome", "applied")
    assert summary(repo)["outcomes"]["applied"] == 1


def test_replay_and_test_counts_do_not_assume_verified_success(repo):
    raw = dict(command="uv run --frozen python -m pytest -q")
    for _ in range(2):
        hook(repo, "PostToolUse", "Bash", raw, call="a", response="secret-output\n3 passed in 1s")
    hook(repo, "PostToolUse", "Bash", raw, call="b", response={"exit_code": 0})
    hook(repo, "PostToolUseFailure", "Bash", raw, call="c")
    hook(
        repo,
        "PostToolUse",
        "Bash",
        raw,
        call="d",
        response={"exit_code": 0, "output": "2 skipped in 0.5s"},
    )
    review = summary(repo)
    assert review["tests"] == dict(passed=1, failed=1, unknown=1, skipped=1)
    assert review["summary_only"] == 1 and review["hooks"] == 4
    assert "without an exit code" in cli(repo, "report", "--summary", "--last")
    blob = (_cache_dir() / "reviews.sqlite3").read_bytes()
    assert b"secret-output" not in blob and b"uv run" not in blob


def test_report_does_not_create_a_database_and_errors_are_explicit(repo, monkeypatch):
    assert "No matching" in cli(repo, "report", "--summary", "--last", code=1)
    assert "No session" in cli(repo, "feedback", "no-id", "--outcome", "applied", "--last", code=1)
    assert not review_store._path().exists()
    assert "requires --summary" in cli(repo, "report", "--last", code=2)
    assert "checkout scan" in cli(repo, "ci", "--staged", "--last", code=2)
    assert "checkout scan" in cli(repo, "ci", "--diff", "HEAD...HEAD", "--last", code=2)
    assert "either" in cli(repo, "report", "--summary", "--last", "--session-id", "a", code=2)
    assert "either" in cli(
        repo, "feedback", "no-id", "--outcome", "applied", "--last", "--session-id", "a", code=2
    )
    hook(repo, "SessionStart")
    monkeypatch.setenv("AGENTLINT_SESSION_ID", native_key("codex", "host-session"))
    data = json.loads(cli(repo, "report", "--summary", "--format", "json"))
    assert data["session_review"]["hooks"] == 1 and data["evaluations"] == 1
    assert "Checkout" in cli(repo, "report", "--summary")
    review_store._path().write_text("corrupt")
    assert "unavailable" in cli(repo, "report", "--summary", "--last", code=1)
    assert "AgentLint" in cli(repo, "report", "--summary")
    assert "deny" in hook(repo, "PreToolUse", "Bash", dict(command="cp source.py output.py"))


def test_first_baseline_and_review_are_committed_once(repo, monkeypatch):
    statements = []
    connect = review_store.sqlite3.connect

    def trace(*args, **kwargs):
        db = connect(*args, **kwargs)
        db.set_trace_callback(statements.append)
        return db

    monkeypatch.setattr(review_store.sqlite3, "connect", trace)
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "first")
    with review_store.update(str(repo), before=True) as data:
        data["hooks"] = 1
    assert statements.count("COMMIT") == 1
    scope, saved = review_store.read(str(repo), session_id="first")
    assert scope.status == "complete" and saved == {"hooks": 1}


def test_overlapping_writers_serialize_and_baseline_once(repo, monkeypatch):
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "shared")

    def increment(_):
        with review_store.update(str(repo), before=True) as data:
            data["hooks"] = data.get("hooks", 0) + 1

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(increment, range(30)))
    assert summary(repo, "--session-id", "shared")["hooks"] == 30
    (repo / "new").write_text("new")
    increment(1)
    assert summary(repo)["files"]["unattributed"] == 1


def test_sibling_can_finish_session_setup_while_git_is_running(repo, monkeypatch):
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "shared")
    capture = review_store.baseline

    def interleave(root, *, before):
        initial = capture(root, before=before)
        (repo / "sibling.py").write_text("value = 1\n")
        monkeypatch.setattr(review_store, "baseline", capture)
        with review_store.update(root, before=True) as other:
            other["hooks"] = 1
        return initial

    monkeypatch.setattr(review_store, "baseline", interleave)
    with review_store.update(str(repo), before=True) as data:
        data["hooks"] += 1
    scope, saved = review_store.read(str(repo), session_id="shared")
    assert saved["hooks"] == 2
    assert scope.label("sibling.py") == "preexisting"


def test_advice_can_collapse_but_strict_errors_are_never_hidden(repo):
    (repo / "agentlint.yml").write_text("packs: [universal, python, quality]\nseverity: strict\n")
    for i in range(7):
        (repo / f"large{i}.py").write_text("value=1\n" * 501)
    hook(repo, "SessionStart")
    text = cli(repo, "ci", "--last", code=1)
    assert "large6.py" in text and "max-file-size" in text and "no-large-diff" in text
    assert "--show-all" not in text
    stop = cli(repo, "report", "--adapter", "codex", raw={"session_id": "host-session"})
    assert "7 source file(s)" in stop
    (repo / "agentlint.yml").write_text("packs: [quality]\n")
    compact = cli(repo, "ci")
    assert "WARNING × 7" in compact and "--show-all" in compact and "large6.py" not in compact
    expanded = cli(repo, "ci", "--show-all")
    assert "large6.py" in expanded and expanded.count("[max-file-size]") == 7
    assert len(json.loads(cli(repo, "ci", "--format", "json"))["violations"]) == 14


def test_non_repo_and_arbitrary_git_paths(repo, tmp_path, monkeypatch):
    assert checkout(str(tmp_path)) is None
    path = repo / "strange\nname 🪐.py"
    path.write_text("example=1")
    assert str(path) in checkout(str(repo))

    def unavailable(*args, **kwargs):
        raise OSError

    monkeypatch.setattr("agentlint.session_scope.local_git", unavailable)
    assert checkout(os.fspath(repo)) is None


def test_same_native_id_is_disambiguated_by_adapter(repo):
    hook(repo, "SessionStart", platform="claude")
    hook(repo, "SessionStart", platform="codex")
    assert "Ambiguous" in cli(repo, "report", "--summary", "--session-id", "host-session", code=1)
    for host in ("codex", "claude"):
        assert summary(repo, "--session-id", "host-session", "--adapter", host)["adapter"] == host
    assert "No matching" in cli(
        repo, "feedback", "abc", "--outcome", "applied", "--session-id", "absent", code=1
    )


def test_limits_are_visible_and_expiry_does_not_reuse_feedback(repo, monkeypatch):
    import sqlite3

    from agentlint import session_review, session_scope

    monkeypatch.setattr(session_review, "_MAX_EVENTS", 2)
    monkeypatch.setattr(session_scope, "MAX_PATHS", 1)
    monkeypatch.setattr(session_review, "MAX_PATHS", 1)
    (repo / "stale.py").write_text("x=1\n")
    (repo / "started.py").write_text("y=1\n")
    for i in range(3):
        write(repo, "from lib import *\n", call=f"c{i}", filename=f"item{i}.py")
    review = summary(repo)
    assert review["interventions"] == 3 and review["omitted"] == 1
    assert review["files"]["baseline"] == "partial" and review["files"]["writes_truncated"]
    assert len(review["events"]) == 2
    text = cli(repo, "report", "--summary", "--last")
    assert "omitted" in text and "tracking reached" in text
    with sqlite3.connect(review_store._path()) as db:
        db.execute("UPDATE reviews SET updated=0")
    db.close()
    assert "No matching" in cli(repo, "report", "--summary", "--last", code=1)
    hook(repo, "SessionStart")
    assert not summary(repo)["interventions"]


def test_active_write_after_commit_and_exact_paths_without_git(repo):
    hook(repo, "SessionStart")
    write(repo, "answer=2\n")
    git(repo, "add", "module.py")
    git(repo, "commit", "-qm", "record")
    assert summary(repo)["files"]["observed_writes"] == 1
    assert "Files changed: 1" in cli(
        repo, "report", "--adapter", "codex", raw={"session_id": "host-session"}
    )
    hook(repo, "SessionStart", session="no-edits")
    assert summary(repo)["files"]["observed_writes"] == 0


def test_impact_separates_prior_edits_completion_and_agent_without_naming_actors(repo):
    (repo / "start.py").write_text("private = 1\n")
    hook(repo, "SessionStart")
    write(repo, "value = 1\n", actor="first-worker", call="A")
    write(repo, "value = 2\n", actor="peer-worker", call="B", filename="peer.py")
    write(repo, "value = 3\n", call="C", filename="unknown.py")
    write(
        repo,
        "value = 4\n",
        actor="first-worker",
        call="D",
        filename="rejected.py",
        response={"exit_code": 1},
    )
    args = ["impact", "--session-id", "host-session", "--agent-id", "first-worker"]
    report = json.loads(cli(repo, *args, "--json"))
    assert report["session"]["paths"] == dict(
        observed=["module.py"],
        other_agent=["peer.py"],
        preexisting=["start.py"],
        unknown_agent=["unknown.py"],
        unattributed=["rejected.py"],
    )
    assert "first-worker" not in json.dumps(report)
    assert "peer-worker" not in json.dumps(report) and "host-session" not in json.dumps(report)
    assert "selected agent" in cli(repo, *args)
    # A write from outside the hook after the completion removes attribution.
    (repo / "module.py").write_text("someone_else = True")
    after = json.loads(cli(repo, *args, "--json"))
    assert after["session"]["paths"]["unattributed"] == ["module.py", "rejected.py"]
    git(repo, "add", "peer.py")
    (repo / "peer.py").write_text("later = 42")
    staged = json.loads(cli(repo, *args, "--staged", "--json"))
    assert staged["session"]["status"] == "snapshot_mismatch"
    assert staged["session"]["paths"]["unattributed"] == ["peer.py"]
    assert not staged["session"]["paths"]["other_agent"]


def test_impact_committed_write_and_adapter_isolation(repo):
    hook(repo, "SessionStart")
    write(repo, "value = 1\n", actor="first-worker")
    git(repo, "add", "module.py")
    git(repo, "commit", "-qm", "observed")
    hook(repo, "SessionStart", platform="claude")
    args = ["impact", "--diff", "HEAD~...HEAD", "--session-id", "host-session", "--json"]
    assert "Ambiguous" in cli(repo, *args, code=1)
    current = json.loads(cli(repo, *args, "--adapter", "codex"))
    assert current["session"]["paths"]["observed"] == ["module.py"]
    other = json.loads(cli(repo, *args, "--adapter", "claude"))
    assert other["session"]["paths"]["unattributed"] == ["module.py"]
    assert other["paths"] == current["paths"]
    assert "session" not in json.loads(cli(repo, "impact", "--json"))
    for flags in (
        ["--agent-id", "name"],
        ["--adapter", "codex"],
        ["--session-id", " "],
        ["--session-id", "current", "--agent-id", ""],
    ):
        assert "session" in cli(repo, "impact", *flags, code=1)


def test_fresh_checkout_overlaps_activity_only_after_rules(repo, monkeypatch):
    from threading import Event

    from agentlint import activity
    from agentlint import cli as commands

    capture = review_store.baseline
    evaluate = commands._evaluate_tool_call
    observed = Event()
    started = Event()
    done = []
    order = []

    def rules(*args, **kwargs):
        result = evaluate(*args, **kwargs)
        order.append("rules")
        return result

    def read(*args, **kwargs):
        order.append("checkout")
        started.set()
        done.append(observed.wait(timeout=3))
        return capture(*args, **kwargs)

    def observe(*args, **kwargs):
        if not observed.is_set():
            assert started.wait(timeout=3)
            observed.set()
        order.append("activity")

    monkeypatch.setattr(commands, "_evaluate_tool_call", rules)
    monkeypatch.setattr(review_store, "baseline", read)
    monkeypatch.setattr(activity, "observe", observe)
    (repo / "untouched.py").write_text("old = 1\n")
    for _ in range(2):
        assert "deny" in hook(repo, "PreToolUse", "Bash", dict(command="cp a b"))
    assert order == ["rules", "checkout", "activity", "rules", "activity"]
    assert done == [True]
    assert summary(repo)["files"]["preexisting"] == 1


def test_worker_unavailable_keeps_serial_baseline_and_block(repo, monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("cannot start worker")

    monkeypatch.setattr(ThreadPoolExecutor, "submit", unavailable)
    (repo / "start.py").write_text("edited = 2\n")
    assert "deny" in hook(repo, "PreToolUse", "Bash", dict(command="cp a b"))
    assert summary(repo)["files"]["preexisting"] == 1


def test_prepared_baseline_cannot_cross_worktrees_or_replace_sibling(repo, monkeypatch):
    from concurrent.futures import Future

    prepared = Future()
    prepared.set_result({"status": "unavailable", "files": {}})
    monkeypatch.setenv("AGENTLINT_SESSION_ID", "shared")
    root = str(repo)
    with review_store.update(root, before=True, prepared=(root + "-elsewhere", prepared)) as data:
        data["sibling"] = True
    with review_store.update(root, before=True, prepared=(root, prepared)) as data:
        data["caller"] = True
    scope, row = review_store.read(root, session_id="shared")
    assert scope.status == "complete" and row == {"sibling": True, "caller": True}


def test_failed_checkout_worker_finishes_without_changing_denial(repo, monkeypatch):
    from threading import current_thread

    workers = []

    def fail_capture(*args, **kwargs):
        workers.append(current_thread())
        raise OSError("private-checkout-marker")

    monkeypatch.setattr(review_store, "baseline", fail_capture)
    reply = hook(repo, "PreToolUse", "Bash", dict(command="cp a b"))
    assert "deny" in reply and "no-bash-file-write" in reply
    assert "private-checkout-marker" not in reply
    assert len(workers) == 1 and not workers[0].is_alive()
