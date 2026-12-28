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
