"""Git parent deltas provide context. Only explicit boundaries define a PR stack."""

import subprocess

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from tests.test_ci import GitRepo
from tests.test_reliable_evaluation import scan
from tests.test_review_scope import commit, git


def revision(root, ref):
    return subprocess.check_output(["git", "rev-parse", ref], cwd=root, text=True).strip()


def init(root, severity="standard", files=None):
    GitRepo()._run_ci(root, config=f"packs: [quality]\nseverity: {severity}\n", files=files)
    git(root, "branch", "target")


def lines(n):
    return "".join(f"let line{i} = {i}\n" for i in range(n))


def compare(root, *parents, exit_code=0):
    options = [arg for parent in parents for arg in ("--stack-parent", parent)]
    return scan(
        root,
        "--diff",
        "target...HEAD",
        "--review-scope",
        "--require-complete",
        *options,
        exit_code=exit_code,
    )


@pytest.mark.parametrize(
    ("mode", "severity", "code"),
    [("standard", "warning", 0), ("strict", "error", 1), ("relaxed", "info", 0)],
)
def test_parent_size_is_context_and_never_overrides_the_total(tmp_path, mode, severity, code):
    init(tmp_path, mode)
    path = "app/Receipt.swift"
    commit(tmp_path, {path: lines(90)})
    commit(tmp_path, {path: lines(150)})
    git(tmp_path, "branch", "first")
    assert not compare(tmp_path)["violations"]
    commit(tmp_path, {path: lines(220)})
    assert not scan(tmp_path, "--diff", "first...HEAD")["violations"]
    ordinary = compare(tmp_path, exit_code=code)
    assert "stack" not in ordinary["review_scope"]
    [finding] = ordinary["violations"]
    assert "220 lines added" in finding["message"]
    assert "immediate parent" in finding["suggestion"] and "150" not in finding["suggestion"]
    assert finding["severity"] == severity
    data = compare(tmp_path, "first", exit_code=code)
    assert all(
        data[key] == ordinary[key] for key in data if key not in {"violations", "review_scope"}
    )
    [annotated] = data["violations"]
    assert annotated == dict(finding, suggestion=annotated["suggestion"])
    assert "150 additions" in annotated["suggestion"]
    assert data["review_scope"]["stack"]["files"][path]["added"] == {
        "lines": 150,
        "base_sha": revision(tmp_path, "target"),
        "tip_sha": revision(tmp_path, "first"),
    }
    assert data["review_scope"]["stack"]["parents"] == [revision(tmp_path, "first")]
    text = CliRunner().invoke(
        main,
        [
            "ci",
            "--project-dir",
            str(tmp_path),
            "--diff",
            "target...HEAD",
            "--stack-parent",
            "first",
        ],
    )
    assert text.exit_code == code and "150 additions" in text.output


def test_multiple_boundaries_track_both_directions_through_renames(tmp_path):
    before = "old folder/Old.swift"
    after = "new folder/New.swift"
    init(tmp_path, files={before: lines(450)})
    commit(tmp_path, {before: lines(300)})
    git(tmp_path, "branch", "first")
    (tmp_path / "new folder").mkdir()
    git(tmp_path, "mv", before, after)
    git(tmp_path, "commit", "-qm", "Move")
    git(tmp_path, "branch", "second")
    commit(tmp_path, {after: lines(290)})
    data = compare(tmp_path, "first", "second")
    [finding] = data["violations"]
    assert "160 lines removed" in finding["message"]
    assert "150 removals" in finding["suggestion"]
    assert data["review_scope"]["stack"]["files"][after]["removed"]["lines"] == 150
    assert data["review_scope"]["stack"]["parents"] == [
        revision(tmp_path, ref) for ref in ("first", "second")
    ]
    ranges = data["review_scope"]["stack"]["ranges"]
    assert [item["files"] for item in ranges] == [[before], [after], [after]]
    assert ranges[1]["renames"] == {after: before}
    assert data["review_scope"]["stack"]["shared_files"] == {after: [2, 3]}


def test_review_compares_range_to_tip_commit_without_guessing_stack_boundaries(tmp_path):
    init(tmp_path)
    path = "feature.swift"
    commit(tmp_path, {path: lines(215), "older.kt": lines(221)})
    git(tmp_path, "branch", "parent")
    commit(tmp_path, {path: lines(218)})
    tip = revision(tmp_path, "HEAD")
    git(tmp_path, "branch", "tip")
    commit(tmp_path, {path: lines(295)})
    result = scan(tmp_path, "--review-scope", "--diff", "target...tip")
    scope = result["review_scope"]
    assert "stack" not in scope
    assert len(result["violations"]) == 2
    assert scope["immediate_parent"] == {
        "status": "complete",
        "base_sha": revision(tmp_path, "parent"),
        "tip_sha": tip,
        "paths": [path],
        "file_count": 1,
        "added": 3,
        "removed": 0,
        "binary": 0,
        "deleted": 0,
        "unreadable": 0,
        "renames": {},
        "components": {".": [path]},
        "files": {
            path: {"range": {"added": 218, "removed": 0}, "commit": {"added": 3, "removed": 0}},
            "older.kt": {
                "range": {"added": 221, "removed": 0},
                "commit": {"added": 0, "removed": 0},
            },
        },
    }
    text = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--review-scope", "--diff", "target...tip"]
    )
    assert text.exit_code == 0
    assert "target...tip" in text.output and "first parent" in text.output
    assert "range +218 -0" in text.output and "commit +3 -0" in text.output
    assert "commit +0 -0" in text.output
    assert (
        compare(tmp_path, "parent")["review_scope"]["immediate_parent"]["files"][path]["commit"][
            "added"
        ]
        == 77
    )


def test_diverged_target_uses_merge_base_and_does_not_run_project_commands_per_slice(tmp_path):
    init(tmp_path)
    base = revision(tmp_path, "HEAD")
    git(tmp_path, "checkout", "-q", "target")
    commit(tmp_path, {"Receipt.swift": lines(400)})
    git(tmp_path, "checkout", "-q", "--detach", base)
    commit(tmp_path, {"Receipt.swift": lines(160)})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"Receipt.swift": lines(225)})
    (tmp_path / "agentlint.yml").write_text("""packs: [quality]
rules:
  cli-integration:
    commands:
      - name: check-once
        scope: project
        glob: "*.swift"
        command: "true"
""")
    data = scan(tmp_path, "--diff", "target...HEAD", "--stack-parent", "first")
    assert len(data["external_checks"]) == 1
    assert data["review_scope"]["stack"]["files"]["Receipt.swift"]["added"] == {
        "lines": 160,
        "base_sha": base,
        "tip_sha": revision(tmp_path, "first"),
    }


def test_unavailable_size_for_intermediate_binary_does_not_erase_the_warning(tmp_path):
    init(tmp_path)
    (tmp_path / "Item.swift").write_bytes(b"some\0bytes")
    commit(tmp_path, {})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"Item.swift": lines(220)})
    data = compare(tmp_path, "first")
    assert "220 lines added" in data["violations"][0]["message"]
    assert "unavailable" in data["violations"][0]["suggestion"]
    assert data["review_scope"]["stack"]["files"]["Item.swift"] == {"status": "unavailable"}
    assert data["review_scope"]["immediate_parent"]["files"]["Item.swift"]["commit"] is None


@pytest.mark.parametrize(
    "parents",
    [
        ("first", "first"),
        ("second", "first"),
        ("HEAD",),
        ("target",),
        ("missing",),
        ("--help",),
        ("side",),
    ],
)
def test_reject_duplicate_missing_and_unordered_refs(tmp_path, parents):
    init(tmp_path)
    git(tmp_path, "checkout", "-qb", "side")
    commit(tmp_path, {"alone.swift": lines(1)})
    git(tmp_path, "checkout", "-q", "--detach", "target")
    for name in ("first", "second", "third"):
        commit(tmp_path, {name + ".swift": lines(1)})
        git(tmp_path, "branch", name)
    args = [arg for parent in parents for arg in ("--stack-parent", parent)]
    result = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--diff", "target...HEAD", *args]
    )
    assert (
        result.exit_code != 0
        and "--stack-parent" in result.output
        and "No such option" not in result.output
    )


def test_valid_stack_without_a_size_warning(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"a.swift": lines(90)})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"a.swift": lines(180)})
    data = compare(tmp_path, "first")
    assert data["violations"] == []
    assert data["review_scope"]["stack"]["files"] == {}
    assert data["review_scope"]["stack"]["shared_files"] == {"a.swift": [1, 2]}


def test_explicit_ranges_list_transient_paths_and_overlap_without_inventing_groups(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"History.kt": "fun read() {}\n", "note with spaces.md": "first\n"})
    git(tmp_path, "branch", "first")
    (tmp_path / "note with spaces.md").unlink()
    commit(tmp_path, {"History.kt": "fun load() {}\n", "Work.swift": "func run() {}\n"})
    scope = compare(tmp_path, "first")["review_scope"]
    assert scope["grouped_count"] == 0 and scope["groups"] == {}
    assert scope["ungrouped_files"] == ["History.kt", "Work.swift"]
    stack = scope["stack"]
    assert stack["status"] == "complete"
    assert stack["distinct_count"] == 3
    assert stack["shared_files"] == {"History.kt": [1, 2], "note with spaces.md": [1, 2]}
    first, second = stack["ranges"]
    assert first["files"] == ["History.kt", "note with spaces.md"]
    assert second["files"] == ["History.kt", "Work.swift", "note with spaces.md"]
    assert first["base_sha"] == revision(tmp_path, "target")
    assert first["tip_sha"] == second["base_sha"] == revision(tmp_path, "first")
    assert second["tip_sha"] == revision(tmp_path, "HEAD")
    assert (first["file_count"], first["added"], first["removed"]) == (2, 2, 0)
    assert (second["file_count"], second["added"], second["removed"]) == (3, 2, 2)
    args = [
        "ci",
        "--project-dir",
        str(tmp_path),
        "--diff",
        "target...HEAD",
        "--stack-parent",
        "first",
    ]
    result = CliRunner().invoke(main, args)
    assert result.exit_code == 0
    assert "2 supplied ranges" in result.output and "2 paths in multiple ranges" in result.output
    assert "History.kt" in result.output and "note with spaces.md" in result.output


def test_reverted_stack_still_has_review_context_for_both_ranges(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"temporary.md": "temporary\n"})
    git(tmp_path, "branch", "first")
    (tmp_path / "temporary.md").unlink()
    commit(tmp_path, {})
    data = compare(tmp_path, "first")
    assert data["files_changed"] == 0
    assert data["review_scope"]["stack"]["shared_files"] == {"temporary.md": [1, 2]}
    text = CliRunner().invoke(
        main,
        [
            "ci",
            "--project-dir",
            str(tmp_path),
            "--diff",
            "target...HEAD",
            "--stack-parent",
            "first",
        ],
    )
    assert "temporary.md" in text.output and "0 changed" in text.output


@pytest.mark.parametrize("args", [[], ["--staged"], ["--diff", "HEAD"], ["--diff", "base..tip"]])
def test_stack_explains_which_option_needs_an_explicit_target(tmp_path, args):
    result = CliRunner().invoke(
        main, ["ci", "--project-dir", str(tmp_path), "--stack-parent", "first", *args]
    )
    assert result.exit_code == 2
    assert "--stack-parent needs --diff TARGET...HEAD" in result.output


def test_missing_slice_stats_preserve_the_aggregate_error(tmp_path, monkeypatch):
    init(tmp_path, "strict")
    commit(tmp_path, {"Receipt.swift": lines(210)})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"Other.swift": lines(10)})
    data = compare(tmp_path, "first", exit_code=1)
    assert data["review_scope"]["stack"]["files"]["Receipt.swift"]["added"]["lines"] == 210

    def unavailable(*args, **kwargs):
        raise OSError("Intermediate object unavailable")

    monkeypatch.setattr("agentlint.review_scope.changes", unavailable)
    fallback = compare(tmp_path, "first", exit_code=1)
    assert fallback["review_scope"]["immediate_parent"]["status"] == "unavailable"
    stack = fallback["review_scope"]["stack"]
    assert stack["status"] == "incomplete"
    assert "shared_files" not in stack and "distinct_count" not in stack
    assert all(r["status"] == "unavailable" and "file_count" not in r for r in stack["ranges"])
    text = CliRunner().invoke(
        main,
        [
            "ci",
            "--project-dir",
            str(tmp_path),
            "--diff",
            "target...HEAD",
            "--stack-parent",
            "first",
        ],
    )
    assert "range data unavailable" in text.output
    assert fallback["review_scope"]["stack"]["files"]["Receipt.swift"] == {"status": "unavailable"}
    [error] = fallback["violations"]
    assert error["severity"] == "error" and "210 lines added" in error["message"]
    assert "unavailable" in error["suggestion"]
