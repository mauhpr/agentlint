"""A retained except clause can stop protecting a specific call."""

import textwrap
from pathlib import Path

import pytest

from agentlint.models import HookEvent, RuleContext
from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from tests.test_ci import GitRepo

ORIGINAL = """def load(reader):
    try:
        amount = reader.amount()
    except OSError:
        amount = 0
    entry = reader.entry()
    return amount, entry
"""
SHIFTED = """def load(reader):
    amount = reader.amount()
    try:
        entry = reader.entry()
    except OSError:
        entry = None
    return amount, entry
"""
BOTH = """def load(reader):
    try:
        amount = reader.amount()
        entry = reader.entry()
    except OSError:
        return 0, None
    return amount, entry
"""
PLAIN = """def load(reader):
    return reader.amount(), reader.entry()
"""


def edits(old, new):
    return NoErrorHandlingRemoval().evaluate(
        RuleContext(
            event=HookEvent.PRE_TOOL_USE,
            tool_name="Write",
            project_dir="/repo",
            tool_input={"file_path": "service.py", "content": new},
            file_content_before=old,
            file_content=new,
        )
    )


def test_staged_and_committed_changes_show_the_exact_call(tmp_path):
    cases = {
        "removed.py": (ORIGINAL, PLAIN),
        "shifted.py": (ORIGINAL, SHIFTED),
        "narrowed.py": (BOTH, SHIFTED),
        "expanded.py": (ORIGINAL, BOTH),
        "fallback.py": (ORIGINAL, ORIGINAL.replace("amount = 0", "amount = -1")),
        "wrapped.py": (ORIGINAL, ORIGINAL.replace("reader.amount()", "int(reader.amount())")),
    }
    repo = GitRepo()
    repo._run_ci(
        tmp_path, config="packs: [quality]\n", files={path: pair[0] for path, pair in cases.items()}
    )
    for path, (_, new) in cases.items():
        (tmp_path / path).write_text(new)
    repo.git(tmp_path, "add", ".")
    first = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Update handlers")
    second = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--require-complete")
    assert first["violations"] == second["violations"]
    assert first["files_evaluated"] == second["files_evaluated"] == 6
    assert first["new_findings"] == 3
    assert len(first["violations"]) == 3
    issues = {Path(v["file_path"]).name: v for v in first["violations"]}
    assert set(issues) == {"shifted.py", "narrowed.py", "removed.py"}
    assert "handler removed" in issues["removed.py"]["message"]
    for name in ("shifted.py", "narrowed.py"):
        finding = issues[name]
        assert finding["rule_id"] == "no-error-handling-removal"
        assert finding["severity"] == "warning" and finding["line"] == 3
        assert "reader.amount" in finding["message"] and "outside" in finding["message"]
        assert [(s["snapshot"], s["line"]) for s in finding["review_sites"]] == [
            ("before", 3),
            ("after", 2),
        ]
        assert f"{name}:3" in finding["suggestion"] and f"{name}:2" in finding["suggestion"]


@pytest.mark.parametrize("wrapper", ["def worker():", "async def worker():", "class Store:"])
def test_nested_scopes_are_independent(wrapper):
    old = wrapper + "\n" + textwrap.indent(ORIGINAL, "    ") + "\n" + ORIGINAL
    new = wrapper + "\n" + textwrap.indent(SHIFTED, "    ") + "\n" + ORIGINAL
    [item] = edits(old, new)
    assert item.line == 4 and "reader.amount" in item.message


def test_try_star_and_explicitly_unprotected_clauses():
    [item] = edits(ORIGINAL.replace("except ", "except* "), SHIFTED.replace("except ", "except* "))
    assert item.line == 3
    for clause in [
        "except OSError:",
        "except OSError:\n    pass\nelse:",
        "except OSError:\n    pass\nfinally:",
    ]:
        before = "try:\n    refresh()\nexcept OSError:\n    pass\n"
        after = "try:\n    other()\n" + clause + "\n    refresh()\n"
        assert len(edits(before, after)) == 1


def test_leave_uncertain_or_still_guarded_changes_alone():
    [issue] = edits(
        ORIGINAL.replace("reader.", "self.api.reader."),
        SHIFTED.replace("reader.", "self.api.reader."),
    )
    assert "self.api.reader.amount" in issue.message
    assert not edits(ORIGINAL, SHIFTED.replace("reader.amount()", "reader.amount(1)"))
    assert not edits(
        ORIGINAL.replace("reader.amount()", "lookups['amount']()"),
        SHIFTED.replace("reader.amount()", "lookups['amount']()"),
    )
    assert not edits(ORIGINAL + "\nreader.amount()\n", ORIGINAL)
    assert not edits(ORIGINAL.replace("entry = reader.entry()", "reader.amount()"), SHIFTED)
    assert not edits(ORIGINAL, SHIFTED.replace("entry = None", "entry = reader.amount()"))
    assert not edits(
        ORIGINAL, SHIFTED.replace("reader.amount()", "reader.entry()") + "\nreader.amount()\n"
    )
    assert not edits(ORIGINAL, ORIGINAL.replace("except OSError:", "except BaseException:"))
    assert not edits(
        "try:\n    f = lambda: run()\nexcept Error:\n    pass\n",
        "try:\n    pass\nexcept Error:\n    pass\nrun()\n",
    )
    assert not edits(
        "try:\n    def f(): run()\nexcept Error:\n    pass\n",
        "try:\n    pass\nexcept Error:\n    pass\ndef f(): run()\n",
    )
    assert not edits(
        "try:\n    run()\nexcept Error:\n    pass\n",
        "try:\n    try:\n        other()\n    finally:\n        run()\nexcept Error:\n    pass\n",
    )


def test_repeat_handlers_and_nested_calls_do_not_duplicate_the_warning():
    before = ORIGINAL.replace("reader.amount()", "int(reader.amount())").replace(
        "except OSError:", "except ValueError:\n        raise\n    except OSError:"
    )
    after = SHIFTED.replace("reader.amount()", "int(reader.amount())").replace(
        "except OSError:", "except ValueError:\n        raise\n    except OSError:"
    )
    assert len(edits(before, after)) == 1
    assert len(edits(ORIGINAL, PLAIN)) == 1
