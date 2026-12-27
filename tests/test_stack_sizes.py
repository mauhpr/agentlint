"""Only explicit stack boundaries may explain a cumulative Git finding."""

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
    assert fallback["review_scope"]["stack"]["files"]["Receipt.swift"] == {"status": "unavailable"}
    [error] = fallback["violations"]
    assert error["severity"] == "error" and "210 lines added" in error["message"]
    assert "unavailable" in error["suggestion"]
