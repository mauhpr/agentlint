"""Git comparisons identify threshold crossings without crediting unseen work."""

import subprocess

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from tests.test_ci import GitRepo
from tests.test_review_scope import commit, git
from tests.test_stack_sizes import compare, init, lines


def test_first_prefix_over_limit_is_distinct_from_largest_change(tmp_path):
    init(tmp_path)
    name = "logic.kt"
    for index, count in enumerate([100, 165, 208, 226], 1):
        commit(tmp_path, {name: lines(count)})
        git(tmp_path, "branch", f"p{index}")
    data = compare(tmp_path, "p1", "p2", "p3")
    [origin] = data["review_scope"]["stack"]["finding_origins"]
    assert origin == dict(
        number=1,
        range=3,
        certainty="confirmed",
        basis="first_crossing",
        size=dict(metric="added", total=226, limit=200),
        cumulative=208,
        individual=43,
        largest=100,
    )
    command = ["ci", "--project-dir", str(tmp_path), "--diff", "target...HEAD"]
    text = CliRunner().invoke(
        main, command + ["--stack-parent", "p1", "--stack-parent", "p2", "--stack-parent", "p3"]
    )
    assert "Review 3" in text.output and "combined 226" in text.output
    assert "43 added vs parent" in text.output and "largest single range 100" in text.output


def test_replacement_and_reversion_are_not_cumulative_additions(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"file.kt": lines(130)})
    git(tmp_path, "branch", "begin")
    commit(tmp_path, {"file.kt": lines(180).replace("let", "var")})
    git(tmp_path, "branch", "replaced")
    commit(tmp_path, {"file.kt": lines(210)})
    report = compare(tmp_path, "begin", "replaced")
    [origin] = report["review_scope"]["stack"]["finding_origins"]
    assert origin["range"] == 3 and origin["cumulative"] == 210
    assert origin["largest"] == 210


@pytest.mark.parametrize("final", [81, 140])
def test_thresholds_follow_renames_and_independent_file_lengths(tmp_path, final):
    config = """packs: [quality, universal]
rules:
  max-file-size: {limit: 50}
  no-large-diff: {max_lines_added: 35, max_lines_removed: 18}
"""
    GitRepo()._run_ci(tmp_path, config=config, files={"old.kt": lines(45)})
    git(tmp_path, "branch", "target")
    commit(tmp_path, {"old.kt": lines(60)})
    git(tmp_path, "branch", "crossed")
    git(tmp_path, "mv", "old.kt", "current.kt")
    git(tmp_path, "commit", "-qm", "rename")
    git(tmp_path, "branch", "renamed")
    commit(tmp_path, {"current.kt": lines(final)})
    data = compare(tmp_path, "crossed", "renamed")
    origins = data["review_scope"]["stack"]["finding_origins"]
    assert len(origins) == len(data["violations"]) == 2
    by_metric = {r["size"]["metric"]: r for r in origins}
    if final == 140:
        # Git sees a new file in the full diff but a rename inside the stack.
        # These comparisons do not agree on the starting path.
        assert all(item["basis"] == "unknown" for item in origins)
        return
    assert by_metric["lines"]["range"] == 1 and by_metric["lines"]["cumulative"] == 60
    assert by_metric["added"]["range"] == 3 and by_metric["added"]["cumulative"] == 36
    for item in origins:
        finding = data["violations"][item["number"] - 1]
        assert finding["rule_id"] == (
            "max-file-size" if item["size"]["metric"] == "lines" else "no-large-diff"
        )


def test_opposite_directions_share_a_file_but_cross_on_different_parents(tmp_path):
    init(tmp_path, files={"app.kt": lines(250)})
    commit(tmp_path, {"app.kt": lines(140)})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"app.kt": lines(140) + lines(220).replace("let", "other")})
    data = compare(tmp_path, "first")
    origins = data["review_scope"]["stack"]["finding_origins"]
    assert {row["size"]["metric"]: row["range"] for row in origins} == {"added": 2, "removed": 1}


@pytest.mark.parametrize("fault", ["prefix", "base", "binary", "deleted"])
def test_ambiguous_history_never_erases_the_combined_warning(tmp_path, monkeypatch, fault):
    init(tmp_path)
    commit(tmp_path, {"item.kt": lines(100)})
    git(tmp_path, "branch", "first")
    if fault == "binary":
        (tmp_path / "item.kt").write_bytes(b"a\x00b")
        git(tmp_path, "commit", "-qam", "binary")
    elif fault == "deleted":
        (tmp_path / "item.kt").unlink()
        git(tmp_path, "commit", "-qam", "deleted")
    else:
        commit(tmp_path, {"item.kt": lines(120)})
    git(tmp_path, "branch", "second")
    commit(tmp_path, {"item.kt": lines(230)})

    def unavailable(*_, **kwargs):
        raise subprocess.CalledProcessError(1, "git")

    if fault in {"prefix", "base"}:
        monkeypatch.setattr(
            "agentlint.review_origins." + ("changes" if fault == "prefix" else "_git"), unavailable
        )
    result = compare(tmp_path, "first", "second")
    [issue] = result["violations"]
    [attribution] = result["review_scope"]["stack"]["finding_origins"]
    assert "230 lines added" in issue["message"]
    assert attribution["range"] is None and attribution["certainty"] == "unknown"
    assert attribution["size"]["total"] == 230


def test_new_file_at_prior_name_does_not_inherit_earlier_work(tmp_path):
    init(tmp_path)
    commit(tmp_path, {"current.kt": lines(250)})
    git(tmp_path, "branch", "original")
    git(tmp_path, "mv", "current.kt", "moved.kt")
    git(tmp_path, "commit", "-qm", "rename")
    git(tmp_path, "branch", "renamed")
    commit(tmp_path, {"current.kt": lines(215).replace("let", "var")})
    data = compare(tmp_path, "original", "renamed")
    stack = data["review_scope"]["stack"]
    assert len(stack["finding_origins"]) == 2
    by_total = {row["size"]["total"]: row for row in stack["finding_origins"]}
    assert by_total[215]["range"] == 3 and by_total[215]["largest"] == 215
    assert by_total[250]["range"] == 1 and by_total[250]["largest"] == 250
    assert stack["files"]["current.kt"]["added"]["lines"] == 215


def test_existing_and_possible_origins_remain_visible(tmp_path):
    old = "async def old(): return 1\n"
    GitRepo()._run_ci(tmp_path, files={"tasks.py": old}, config="packs: [python]\n")
    git(tmp_path, "branch", "target")
    commit(tmp_path, {"tasks.py": old + "async def added(): return 2\n"})
    git(tmp_path, "branch", "first")
    commit(tmp_path, {"readme.md": "second\n"})
    result = compare(tmp_path, "first")
    origins = result["review_scope"]["stack"]["finding_origins"]
    assert [(row["basis"], row["certainty"], row["range"]) for row in origins] == [
        ("only_touch", "possible", 1),
        ("existing", "confirmed", None),
    ]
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
    assert "possible origin" in text.output and "Existing findings · #2" in text.output


def test_returning_to_base_does_not_move_the_crossing(tmp_path):
    init(tmp_path, files={"file.kt": lines(4)})
    commit(tmp_path, {"file.kt": lines(99)})
    git(tmp_path, "branch", "added")
    commit(tmp_path, {"file.kt": lines(4)})
    git(tmp_path, "branch", "undone")
    commit(tmp_path, {"file.kt": lines(211)})
    data = compare(tmp_path, "added", "undone")
    [origin] = data["review_scope"]["stack"]["finding_origins"]
    assert origin["range"] == 3 and origin["cumulative"] == 207
