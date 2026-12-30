"""Optional coverage counts completed checks, independently of findings and rule dispatch."""

import json

from click.testing import CliRunner

from agentlint.cli import main
from tests.test_ci import GitRepo


def test_suffix_counts_match_the_actual_checks_without_affecting_results(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        config="packs: [quality]\nrules:\n  no-large-diff:\n    extensions: ['.mjs']\n",
        files={"old.mjs": "try { run() } catch (e) {}\n", "old.ts": "let a = 1\n"},
    )
    for path in ("old.mjs", "index.mjs", "unit.test.mjs", "new.ts", "README", "note.md"):
        (tmp_path / path).write_text("run()\n")
    (tmp_path / "image.mjs").write_bytes(b"abc\0")
    (tmp_path / "old.ts").unlink()
    repo.git(tmp_path, "add", ".")
    options = ["--staged", "--require-complete"]
    data = repo.scan(tmp_path, *options, "--rule-coverage")
    summary = data.pop("rule_coverage")
    facts = data.pop("verified_facts")
    assert [fact["file_path"] for fact in facts] == [
        str(tmp_path / "index.mjs"),
        str(tmp_path / "old.mjs"),
    ]
    assert data == repo.scan(tmp_path, *options)
    assert data["files_evaluated"] == sum(row["files_evaluated"] for row in summary.values()) == 6
    assert data["files_binary"] == data["files_deleted"] == 1
    assert summary[".mjs"] == {
        "files_evaluated": 3,
        "checks": {
            "no-large-diff": 2,
            "no-error-handling-removal": 1,
            "no-dead-imports": 2,
            "naming-conventions": 1,
        },
        "skipped": {
            "no-large-diff": {"exempt": 1},
            "no-error-handling-removal": {"no_baseline": 2},
            "no-dead-imports": {"exempt": 1},
            "naming-conventions": {"exempt": 2},
        },
    }
    assert summary[".ts"]["checks"]["no-large-diff"] == 0
    assert summary[".ts"]["checks"]["no-dead-imports"] == 1
    assert not any(summary[".md"]["checks"].values())
    assert not any(summary["(none)"]["checks"].values())
    assert "old.mjs" not in json.dumps(summary) and "run()" not in json.dumps(summary)
    repo.git(tmp_path, "commit", "-qm", "changes")
    args = ["--rule-coverage", "--diff", "HEAD^...HEAD", "--review-scope"]
    assert repo.scan(tmp_path, *args)["rule_coverage"] == summary
    result = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), *args])
    assert result.exit_code == 0
    assert ".mjs" in result.output and "no-error-handling-removal 1/3" in result.output
    assert "no-dead-imports 0/1" in result.output


def test_disabled_ignored_or_incomplete_checks_cannot_claim_coverage(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        config="""packs: [quality]
rules:
  naming-conventions:
    enabled: false
  no-large-diff:
    ignore_paths: ['lib.mts']
""",
        files={"broken.py": "try:\n    f()\nexcept ValueError:\n    pass\n"},
    )
    (tmp_path / "lib.mts").write_text("export const n = 1\n")
    (tmp_path / "broken.py").write_text("invalid source(\n")
    data = repo.scan(tmp_path, "--rule-coverage")
    assert data["status"] == "incomplete"
    assert data["rule_coverage"][".mts"]["checks"] == {
        "no-large-diff": 0,
        "no-dead-imports": 1,
        "no-error-handling-removal": 0,
        "naming-conventions": 0,
    }
    assert data["rule_coverage"][".py"]["checks"] == {
        "no-large-diff": 1,
        "no-dead-imports": 0,
        "no-error-handling-removal": 0,
        "naming-conventions": 0,
    }
    assert data["rule_coverage"][".py"]["skipped"] == {
        "naming-conventions": {"not_selected": 1},
        "no-dead-imports": {"incomplete": 1},
        "no-error-handling-removal": {"incomplete": 1},
    }
    assert data["rule_coverage"][".mts"]["skipped"]["no-large-diff"] == {"not_selected": 1}


def test_every_evaluated_file_has_one_outcome_per_reported_rule(tmp_path):
    repo = GitRepo()
    base = {"src/Main.kt": "fun start() = run()\n", "src/test/ClientTest.kt": "fun test() {}\n"}
    repo._run_ci(tmp_path, config="packs: [quality]\n", files=base)
    for name, content in {
        **base,
        "src/First.kt": "fun added() {}",
        "README.md": "# Home",
        "empty.py": "",
    }.items():
        (tmp_path / name).write_text(content + ("\n" if content else ""))
    repo.git(tmp_path, "add", ".")
    args = ["--staged", "--rule-coverage", "--require-complete"]
    data = repo.scan(tmp_path, *args)
    rows = data["rule_coverage"]
    row = rows[".kt"]
    assert row["files_evaluated"] == 3
    assert row["checks"]["no-error-handling-removal"] == 1
    assert row["skipped"] == {
        "naming-conventions": {"unsupported": 3},
        "no-dead-imports": {"unsupported": 3},
        "no-error-handling-removal": {"exempt": 1, "no_baseline": 1},
        "no-large-diff": {"exempt": 1},
    }
    assert rows[".py"]["skipped"]["no-dead-imports"] == {"empty_input": 1}
    assert rows[".md"]["skipped"]["no-error-handling-removal"] == {"unsupported": 1}
    for row in rows.values():
        for name, count in row["checks"].items():
            assert count + sum(row["skipped"].get(name, {}).values()) == row["files_evaluated"]
    text = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), *args])
    assert text.exit_code == 0
    assert "no-error-handling-removal 1/3 (1 exempt, 1 no baseline)" in text.output
    assert "no-dead-imports 0/3 (3 unsupported)" in text.output
