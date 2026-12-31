"""Retaining the surrounding syntax must not hide loss of the protected action."""

from pathlib import Path

import pytest

from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from tests.test_ci import GitRepo
from tests.test_module_rules import MODULES, stage, write

GUARD = "def read(item):\n    if item is None:\n        return []\n    return item.id\n"
HANDLER = "def read():\n    try:\n        fetch()\n    except TimeoutError:\n        retry()\n"
CLEANUP = "def read():\n    try:\n        fetch()\n    finally:\n        close()\n"
BOTH = """function read() {
  try { fetchItem() }
  catch (error) {
    report(error)
  } finally {
    close()
  }
}
"""


def changes(name, before, after):
    return NoErrorHandlingRemoval().evaluate(write(name, before=before, after=after))


def test_emptied_bodies_have_the_same_action_and_clause_in_index_and_history(tmp_path):
    cases = {
        "guard.py": (GUARD, "return []", 3, 2),
        "handler.py": (HANDLER, "retry()", 5, 4),
        "cleanup.py": (CLEANUP, "close()", 5, 4),
        "recover.ts": (BOTH, "report(error)", 4, 3),
        "release.mjs": (BOTH, "close()", 6, 5),
    }
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [quality]\n", files={k: v[0] for k, v in cases.items()})
    stage(
        tmp_path,
        {
            name: old.replace(action, "pass" if name.endswith(".py") else "/* gone */")
            for name, (old, action, _, _) in cases.items()
        },
    )
    staged = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Replace actions with placeholders")
    stage(tmp_path, {k: v[0] for k, v in cases.items()})
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--require-complete")
    assert staged["violations"] == committed["violations"]
    assert staged["new_findings"] == len(staged["violations"]) == len(cases)
    for finding in staged["violations"]:
        name = Path(finding["file_path"]).name
        _, _, before, after = cases[name]
        assert finding["severity"] == "warning"
        assert finding["rule_id"] == "no-error-handling-removal"
        assert "empty" in finding["message"] and "read" in finding["message"]
        assert [(s["snapshot"], s["line"]) for s in finding["review_sites"]] == [
            ("before", before),
            ("after", after),
        ]
        assert f"{name}:{before}" in finding["suggestion"]
        assert f"{name}:{after}" in finding["suggestion"]


@pytest.mark.parametrize(
    "source,action",
    [
        (GUARD, "return []"),
        (GUARD.replace("is None", "is not None"), "return []"),
        (HANDLER, "retry()"),
        (HANDLER.replace("except ", "except* "), "retry()"),
        (CLEANUP, "close()"),
    ],
)
def test_python_placeholders_and_real_replacements(source, action):
    empty = source.replace(action, "pass; pass  # retry()")
    assert len(changes("work.py", source, empty)) == 1
    assert not changes("work.py", empty, "\n" + empty)
    assert not changes("work.py", empty, source)
    assert not changes("work.py", source, source.replace(action, "return None, []"))
    assert not changes("work.py", source, source.replace(action, "pass; fallback()"))


def test_multiple_clauses_and_repeated_protected_calls_match_once():
    old = HANDLER + "    except ValueError:\n        abort()\n    finally: close()\n"
    new = "\n" + old.replace("retry()", "pass").replace("close()", "pass")
    found = changes("run.py", old, new)
    assert sorted([s["line"] for s in v.review_sites] for v in found) == [[5, 5], [8, 9]]
    second = HANDLER.split("\n", 1)[1].replace("fetch()", "other()")
    [issue] = changes("run.py", HANDLER + second, HANDLER + second.replace("retry()", "pass"))
    assert issue.line == 9


def test_split_finally_header_identifies_the_clause_and_not_the_try():
    new = CLEANUP.replace("finally:", "finally " + chr(92) + "\n    :").replace("close()", "pass")
    [issue] = changes("work.py", CLEANUP, new)
    assert [s["line"] for s in issue.review_sites] == [5, 4]


@pytest.mark.parametrize("ext", MODULES)
def test_script_handlers_are_checked_independently(ext):
    path = "code." + ext
    empty = BOTH.replace("report(error)", "/*noop*/;").replace("close()", "// stopped")
    assert len(changes(path, BOTH, empty)) == 2
    assert not changes(path, empty, "\n" + empty)
    assert not changes(
        path, BOTH, BOTH.replace("report(error)", "retry(error)").replace("close()", "release()")
    )
    assert len(changes(path, BOTH, empty + BOTH.replace("read()", "other()"))) == 2
    assert len(changes(path, BOTH, BOTH.replace("finally {\n    close()\n  }", ""))) == 1


def test_try_identity_survives_adjacent_empty_clauses_and_swapped_order():
    left = "try { one() } catch { log() }\n"
    right = "try { two() } catch { }\n"
    [issue] = changes("app.js", left + right, right + left.replace("log()", ""))
    assert [s["line"] for s in issue.review_sites] == [1, 2]
    assert not changes("app.js", left + right, right + left)


@pytest.mark.parametrize("callback", ["err => report(err)", "function(err) { report(err) }"])
@pytest.mark.parametrize("ext", MODULES)
def test_inline_promise_callback_changed_to_an_empty_body(ext, callback):
    name = "work." + ext
    original = "request().catch(" + callback + ")"
    empty = "request().catch(/* error */ err => { /* retry */ })"
    [lost] = changes(name, original, empty)
    assert "empty" in lost.message and ".catch" in lost.message
    assert not changes(name, empty, empty.replace("err =>", "err => "))
    assert not changes(name, original, "request().catch(retry)")
    assert not changes(name, original, "request().catch(err => { retry(err) })")
    assert not changes(name, "request().catch(retry)", empty)


@pytest.mark.parametrize("condition", ["not item", "item.size < 1", "invalid(item)"])
def test_removing_an_explicit_conditional_raise_is_visible(condition):
    head = "def read(item):\n"
    end = "    return item.id\n"
    body = f"    if {condition}:\n        raise ValueError()\n"
    before = head + body + end
    [removed] = changes("work.py", before, head + end)
    assert removed.line == 2 and "guard" in removed.message
    [empty] = changes("work.py", before, before.replace("raise ValueError()", "pass"))
    assert "empty" in empty.message
    assert [(s["snapshot"], s["line"]) for s in empty.review_sites] == [
        ("before", 3),
        ("after", 2),
    ]
    assert not changes("work.py", before, before.replace("ValueError()", "TypeError()"))


@pytest.mark.parametrize(
    "body",
    [
        "return []",
        "log('raise ValueError()')",
        "pass  # raise ValueError()",
        "def helper():\n            raise ValueError()",
    ],
)
def test_unrelated_branches_are_not_implicit_exception_guards(body):
    source = f"def read(item):\n    if enabled:\n        {body}\n    return item.id\n"
    assert not changes("work.py", source, "def read(item):\n    return item.id\n")


def test_else_raise_is_independent_from_the_main_condition():
    start = "def read(item):\n    if item:\n        return item\n"
    before = start + "    else:\n        raise ValueError()\n"
    [missing] = changes("work.py", before, start)
    assert missing.line == 5 and "guard" in missing.message
    [empty] = changes("work.py", before, before.replace("raise ValueError()", "pass"))
    assert "empty" in empty.message
    assert [(s["snapshot"], s["line"]) for s in empty.review_sites] == [("before", 5), ("after", 4)]
    assert not changes("work.py", before, before.replace("ValueError()", "TypeError()"))
    nested = start + "    elif item is None:\n        raise TypeError()\n"
    assert len(changes("work.py", nested, start)) == 1
    both = before.replace("return item", "raise RuntimeError()")
    [lost] = changes("work.py", both, both.replace("raise ValueError()", "pass"))
    assert lost.review_sites[0]["line"] == 5
