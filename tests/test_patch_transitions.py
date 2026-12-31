"""Exercise paired moves and whole-file removals using Codex hook payloads."""

import json

import pytest

from tests.test_ci import GitRepo
from tests.test_codex_patch import check, envelope

HANDLER = "try:\n    work()\nexcept ValueError:\n    recover()\n"


def test_move_preserves_guards_and_counts_only_changed_lines(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal, quality]\nrules:\n  max-file-size: {limit: 100}\n"
    )
    source, dest = tmp_path / "source.py", tmp_path / "result.py"
    content = '"""old\nsummary"""\n' + HANDLER + "# filler\n" * 124
    source.write_text(content)
    patch = envelope(
        '*** Update File: source.py\n*** Move to: result.py\n@@\n-"""old\n-summary"""\n+"""new\n+description"""'
    )
    pre = json.dumps(check(tmp_path, patch))
    assert "no-error-handling-removal" not in pre
    assert "max-file-size" not in pre
    source.rename(dest)
    dest.write_text(content.replace("old\nsummary", "new\ndescription"))
    post = json.dumps(check(tmp_path, patch, "PostToolUse"))
    assert "no-large-diff" not in post and "max-file-size" not in post


def test_move_counts_replacements_and_preserves_real_removal(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "packs: [universal, quality]\nrules:\n  no-large-diff: {max_lines_added: 1, max_lines_removed: 1}\n"
    )
    source, dest = tmp_path / "old.py", tmp_path / "new.py"
    source.write_text(HANDLER + "keep()\n")
    patch = envelope(
        "*** Update File: old.py\n*** Move to: new.py\n@@\n"
        "-try:\n-    work()\n-except ValueError:\n-    recover()\n+work()\n+done()\n keep()"
    )
    pre = json.dumps(check(tmp_path, patch))
    assert pre.count("no-error-handling-removal") == 1
    dest.write_text("work()\ndone()\nkeep()\n")
    source.unlink()
    post = json.dumps(check(tmp_path, patch, "PostToolUse"))
    assert post.count("no-large-diff") == 2 and "Deleting file" not in post
    assert "4 lines removed" in post and "2 lines added" in post
    assert "Git comparison" not in post


def test_move_with_different_actual_contents_still_reports_loss(tmp_path):
    source = tmp_path / "old.py"
    source.write_text("old\n" + "# keep\n" * 120)
    patch = envelope("*** Update File: old.py\n*** Move to: new.py\n@@\n-old\n+new")
    check(tmp_path, patch)
    (tmp_path / "new.py").write_text("new\n")
    source.unlink()
    post = json.dumps(check(tmp_path, patch, "PostToolUse"))
    assert "121 lines removed" in post and "Deleting file" not in post


def test_move_with_unmatched_cached_edit_uses_actual_diff():
    from agentlint.adapters.codex_patch import _update_counts
    from agentlint.utils.git import snapshot_counts

    assert snapshot_counts("a\nb\n", "a\nx\ny\n") == (2, 1)
    assert _update_counts(["@@", "-absent", "+proposed"], "a\n", False) == "unknown"


def test_ignored_file_detection_fails_closed_for_missing_git(tmp_path, monkeypatch):
    path = tmp_path / "test-output/example.js"
    path.parent.mkdir()
    path.write_text("job().catch(recover);\n")
    monkeypatch.setenv("PATH", str(tmp_path))
    response = check(tmp_path, envelope("*** Delete File: test-output/example.js"))
    assert "Deleting this file removes error handling" in json.dumps(response)


def test_move_rechecks_content_at_new_path(tmp_path):
    (tmp_path / "agentlint.yml").write_text(
        "rules:\n  no-secrets:\n    extra_prefixes: [example_marker_]\n"
    )
    (tmp_path / "source.py").write_text('value = "example_marker_12345678901234567890"\n')
    patch = envelope("*** Update File: source.py\n*** Move to: new.py")
    assert "no-secrets" in check(tmp_path, patch)["hookSpecificOutput"]["permissionDecisionReason"]


@pytest.mark.parametrize("kind", ["scratch", "tracked", "source", "not-ignored", "index-removed"])
def test_delete_distinguishes_ignored_test_output_from_source(tmp_path, kind):
    repo = GitRepo()
    repo.git(tmp_path, "init", "-q")
    name = "src/helper.py" if kind == "source" else "test-results/helper.py"
    path = tmp_path / name
    path.parent.mkdir()
    path.write_text(HANDLER * 2 + "# line\n" * 122)
    if kind != "not-ignored":
        (tmp_path / ".gitignore").write_text("test-results/\nsrc/helper.py\n")
    if kind in ("tracked", "index-removed"):
        repo.git(tmp_path, "add", "-f", name)
        if kind == "index-removed":
            repo.git(
                tmp_path,
                "-c",
                "user.email=test@example.invalid",
                "-c",
                "user.name=Test",
                "commit",
                "-qm",
                "file",
            )
            repo.git(tmp_path, "rm", "--cached", name)
    update = envelope(
        f"*** Update File: {name}\n@@\n-try:\n-    work()\n-except ValueError:\n-    recover()\n try:\n+    changed()"
    )
    assert "no-error-handling-removal" in json.dumps(check(tmp_path, update))
    patch = envelope(f"*** Delete File: {name}")
    pre = json.dumps(check(tmp_path, patch))
    if kind == "scratch":
        assert "no-error-handling-removal" not in pre
    else:
        assert pre.count("no-error-handling-removal") == 1
        assert "Deleting" in pre and "2" in pre
    path.unlink()
    assert "Deleting file removes 130 lines" in json.dumps(check(tmp_path, patch, "PostToolUse"))


@pytest.mark.parametrize("related", ["guide.md", "guide.ts", "guide.py"])
def test_guard_search_only_parses_related_python_sources(tmp_path, related):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, quality]\n")
    (tmp_path / "service.py").write_text(HANDLER + "keep()\n")
    patch = envelope(
        "*** Update File: service.py\n@@\n"
        "-try:\n-    work()\n-except ValueError:\n-    recover()\n+work()\n keep()\n"
        f"*** Add File: {related}\n+// Use def example() if available."
    )
    response = json.dumps(check(tmp_path, patch))
    assert "no-error-handling-removal" in response
    assert ("SyntaxError" in response) == related.endswith(".py")
