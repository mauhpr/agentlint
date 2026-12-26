"""Session limits, linked worktrees and package-level creation diagnostics."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from tests.test_ci import GitRepo

POLICY = """packs: [quality]
projects:
  app/: {}
  app/widget/: {}
rules:
  no-file-creation-sprawl:
    max_new_files: 2
"""


@pytest.fixture
def trees(tmp_path):
    repo = GitRepo()
    original = tmp_path / "first"
    linked = tmp_path / "parallel"
    original.mkdir()
    repo._run_ci(original, files={"main.py": "pass\n"}, config=POLICY)
    repo.git(original, "worktree", "add", "--quiet", "--detach", str(linked), "HEAD")
    assert (linked / ".git").is_file()
    return original, linked


def create(root, filename, session="work"):
    path = root / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("pass\n")
    data = dict(
        tool_name="Write",
        tool_input={"file_path": str(path), "content": "pass\n"},
        cwd=str(root),
        session_id=session,
    )
    result = CliRunner().invoke(
        main,
        ["check", "--adapter", "claude", "--project-dir", str(root), "--event", "PostToolUse"],
        input=json.dumps(data),
    )
    assert result.exit_code == 0, result.output
    return (
        json.loads(result.output or "{}").get("hookSpecificOutput", {}).get("additionalContext", "")
    )


def status(root, session="work", *extra):
    result = CliRunner().invoke(
        main, ["status", "--project-dir", str(root), "--session-id", session, *extra]
    )
    assert result.exit_code == 0, result.output
    return result.output


def test_global_and_local_threshold_crossings_are_separate(trees):
    first, other = trees
    for path in ("app/secret_name.py", "app/second.py", "app/second.py", "tests/helper.py"):
        assert "no-file-creation-sprawl" not in create(first, path)
    overall = create(other, "app/one.py")
    assert "3 new files" in overall and "max 2" in overall
    assert "app/one.py" in overall and "secret_name" not in overall
    assert str(other.resolve()) in overall and "worktree" in overall
    assert "no-file-creation-sprawl" not in create(other, "app/widget/two.py")
    local = create(other, "app/widget/three.py")
    assert "5 new files" in local and "3 in this worktree" in local
    assert "app/widget" in local and "app/one.py" in local
    package = create(other, "app/widget/four.py")
    assert "3 in project app/widget" in package
    assert "app/one.py" not in package
    assert all(f"app/widget/{name}.py" in package for name in ("two", "three", "four"))
    assert "no-file-creation-sprawl" not in create(other, "app/widget/five.py")
    assert "no-file-creation-sprawl" not in create(first, "app/later.py", "another")


def test_diagnostics_show_one_session_and_tree_without_cross_stack_paths(trees):
    first, other = trees
    create(first, "app/first.py")
    create(other, "app/foreign.py")
    create(first, "app/other_session.py", "different")
    create(first, "app/widget/mine.py")
    assert "file_creation" not in json.loads(status(first, "work", "--json"))
    raw = status(first, "work", "--diagnostics", "--json")
    [stats] = json.loads(raw)["file_creation"]
    assert stats["session_count"] == 3 and stats["worktree_count"] == stats["limit"] == 2
    assert stats["projects"] == {"app": 1, "app/widget": 1}
    assert stats["recent_paths"] == ["app/first.py", "app/widget/mine.py"]
    assert Path(stats["worktree"]) == first.resolve()
    start, end = map(datetime.fromisoformat, (stats["started_at"], stats["last_at"]))
    assert start.tzinfo and start <= end
    assert "foreign.py" not in raw and "other_session.py" not in raw
    text = status(first, "work", "--diagnostics")
    assert "3 new files" in text and stats["started_at"] in text and "app/widget/mine.py" in text
    assert not json.loads(status(first, "unknown", "--diagnostics", "--json"))["file_creation"]


def test_codex_move_is_not_a_file_creation(tmp_path):
    from tests.test_codex_patch import check, envelope

    (tmp_path / "agentlint.yml").write_text(POLICY.replace("max_new_files: 2", "max_new_files: 0"))
    before = tmp_path / "old.py"
    before.write_text("pass\n")
    move = envelope("*** Update File: old.py\n*** Move to: new.py")
    check(tmp_path, move)
    before.rename(tmp_path / "new.py")
    assert "no-file-creation-sprawl" not in str(check(tmp_path, move, "PostToolUse"))
    addition = envelope("*** Add File: added.py\n+pass")
    check(tmp_path, addition)
    (tmp_path / "added.py").write_text("pass\n")
    assert "no-file-creation-sprawl" in str(check(tmp_path, addition, "PostToolUse"))
