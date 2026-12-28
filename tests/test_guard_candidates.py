"""Replacement sites help review uncertain changes without suppressing warnings."""

from pathlib import Path

import pytest

from tests.test_ci import GitRepo
from tests.test_empty_guards import CLEANUP, GUARD, changes
from tests.test_module_rules import stage

RENAME = GUARD.replace("read(", "history(").replace("return []", "return None, []")
HELPER = CLEANUP.replace("read()", "cases(target)").replace("fetch()", "fetch(target)")
CALLER = "\ndef read():\n    return cases(selected)\n"


def test_same_file_candidates_come_from_snapshots_and_never_suppress_warnings(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path, config="packs: [quality]\n", files={"guard.py": GUARD, "work.py": CLEANUP}
    )
    stage(tmp_path, {"guard.py": RENAME, "work.py": HELPER + CALLER})
    staged = repo.scan(tmp_path, "--staged")
    repo.git(tmp_path, "commit", "-qm", "Factor out checks")
    (tmp_path / "work.py").write_text(CLEANUP)
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD")
    assert staged["violations"] == committed["violations"]
    assert staged["new_findings"] == 2
    seen = {}
    for v in committed["violations"]:
        assert v["severity"] == "warning" and "unverified" in v["suggestion"]
        assert v["review_sites"][0]["snapshot"] == "before"
        assert all(s["snapshot"] == "after" for s in v["review_sites"][1:])
        seen[Path(v["file_path"]).name] = [
            (s["kind"], s["symbol"], s["line"]) for s in v["review_sites"]
        ]
    assert seen == {
        "guard.py": [("guard", "read", 2), ("validation", "history", 2)],
        "work.py": [
            ("handler", "read", 2),
            ("call", "cases", 8),
            ("validation", "cases", 2),
            ("action", "cases", 5),
        ],
    }


@pytest.mark.parametrize(
    "before,after",
    [
        (CLEANUP, HELPER + "\ndef read():\n    return fetch()\n"),
        (CLEANUP, HELPER + "\ndef read():\n    def nested(): return cases(selected)\n"),
        (CLEANUP, HELPER.replace("close()", "pass") + CALLER),
        (CLEANUP, HELPER + HELPER + CALLER),
        (GUARD, RENAME + RENAME.replace("history", "summary")),
        (GUARD + RENAME, RENAME),
        (GUARD, RENAME.replace("is None", "is not None")),
        (GUARD, RENAME.replace("history(item)", "history(item, extra)")),
    ],
)
def test_unrelated_or_ambiguous_helpers_do_not_get_a_validation_site(before, after):
    [warning] = changes("app.py", before, after)
    assert not any(s["kind"] == "validation" for s in warning.review_sites)


def test_async_call_to_a_unique_helper_keeps_the_warning_with_changed_arguments():
    [warning] = changes(
        "app.py",
        "async " + CLEANUP,
        "async "
        + HELPER
        + CALLER.replace("def read", "async def read").replace(
            "return cases", "return await cases"
        ),
    )
    assert [(s["kind"], s["line"]) for s in warning.review_sites] == [
        ("handler", 2),
        ("call", 8),
        ("validation", 2),
        ("action", 5),
    ]


def test_intact_function_move_links_the_exact_guard_in_both_snapshots(tmp_path):
    repo = GitRepo()
    old = "def choose(key):\n    if key is None: return 0\n    if value is None: return 1\n"
    moved = "# New module\n" + old.replace("    if value", "    # next\n    if value")
    repo._run_ci(tmp_path, files={"old.py": old}, config="packs: [quality]\n")
    stage(tmp_path, {"old.py": "from common import choose as choose\n", "common.py": moved})
    (tmp_path / "common.py").write_text("def misleading(): pass\n")
    staged = repo.scan(tmp_path, "--staged")
    repo.git(tmp_path, "commit", "-qm", "Extract helper")
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD")
    assert staged["violations"] == committed["violations"]
    assert len(staged["violations"]) == 2
    for issue, lines in zip(staged["violations"], [(2, 3), (3, 5)], strict=True):
        assert issue["severity"] == "warning" and "unverified" in issue["suggestion"]
        assert "Possible relocation" in issue["suggestion"]
        assert [(Path(s["file_path"]).name, s["line"]) for s in issue["review_sites"]] == [
            ("old.py", lines[0]),
            ("common.py", lines[1]),
        ]


@pytest.mark.parametrize("case", ["changed", "duplicate", "preexisting", "retained"])
def test_cross_module_move_needs_a_unique_intact_new_definition(tmp_path, case):
    repo = GitRepo()
    before = {"old.py": GUARD}
    after = {"old.py": "from common import read as read\n", "common.py": GUARD}
    if case == "changed":
        after["common.py"] = GUARD.replace("return []", "pass")
    if case == "duplicate":
        after["other.py"] = GUARD
    if case == "preexisting":
        before["common.py"] = GUARD + "\n"
    if case == "retained":
        after["old.py"] = "def read(item): return item\n"
    repo._run_ci(tmp_path, files=before, config="packs: [quality]\n")
    stage(tmp_path, after)
    [finding] = repo.scan(tmp_path, "--staged")["violations"]
    assert "No replacement identified" in finding["suggestion"]


def test_repeated_direct_calls_still_identify_one_intact_handler():
    [warning] = changes(
        "worker.py", CLEANUP, HELPER + "\ndef read():\n    cases(a)\n    cases(b)\n"
    )
    assert "Possible relocation" in warning.suggestion
    assert {s["symbol"] for s in warning.review_sites if s["kind"] == "validation"} == {"cases"}
    assert "unverified" in warning.suggestion
