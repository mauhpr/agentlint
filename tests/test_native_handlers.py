"""Native catches and cleanup use parsed syntax and stay independent of build evidence."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from agentlint.cli import main
from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from tests.test_ci import GitRepo
from tests.test_empty_guards import changes
from tests.test_module_rules import stage, write
from tests.test_reliable_evaluation import hook, scan

KOTLIN = "fun refresh() = try { read() } finally { release() }\n"
SWIFT = "func refresh() { defer { release() }; read() }\n"
KOTLIN_CATCH = "fun refresh() = try { read() } catch (e: Timeout) { retry(e) }\n"
SWIFT_CATCH = "func refresh() { do { try read() } catch { retry(error) } }\n"
CASES = [
    ("kt", KOTLIN, "release()", "finally", "fun refresh() = read()\n"),
    ("swift", SWIFT, "release()", "defer", "func refresh() { read() }\n"),
    ("kt", KOTLIN_CATCH, "retry(e)", "catch", "fun refresh() = read()\n"),
    ("swift", SWIFT_CATCH, "retry(error)", "catch", "func refresh() { try? read() }\n"),
]


@pytest.mark.parametrize("suffix,before,action,keyword,removed", CASES)
def test_native_retained_replaced_empty_deleted_and_unrelated(
    suffix, before, action, keyword, removed
):
    name = "Client." + suffix
    other = before.replace("refresh", "other")
    [deleted] = changes(name, before, removed + other)
    assert keyword in deleted.message and "refresh" in deleted.message
    assert deleted.severity.value == "warning"
    empty = before.replace(action, "/* lost */")
    [issue] = changes(name, before, "\n" + empty)
    assert "empty" in issue.message and keyword in issue.message
    assert [s["line"] for s in issue.review_sites] == [1, 2]
    assert not changes(name, empty, "\n" + empty.replace("lost", "missing"))
    assert not changes(name, before, before.replace(action, "fallback()"))
    assert not changes(name, before + other, other + before)
    assert not changes(name, "// " + before, removed)
    assert not changes(name, before, before.replace("read()", "read(options)"))
    assert not changes(name, removed, before)


def test_independent_native_siblings_avoid_cross_matching():
    kotlin = KOTLIN_CATCH.strip() + " catch (e: Other) { fail() } finally { done() }\n"
    swift = "func refresh() { do { try read() } catch Trouble.oops { retry() } catch { fail() } }\n"
    for name, source, action in [
        ("Client.kt", kotlin, "retry(e)"),
        ("Client.swift", swift, "retry()"),
    ]:
        [lost] = changes(name, source, source.replace(action, ""))
        assert "empty" in lost.message and "catch" in lost.message
    assert len(changes("Client.kt", kotlin, KOTLIN_CATCH)) == 2


def test_swift_identifiers_and_calls_are_not_defer_statements():
    for text in [
        'let msg = "defer { close() }"',
        "item.defer { run() }",
        "let deferName = { run() }",
        "defer()",
    ]:
        assert not changes("Run.swift", "func read() { " + text + " }\n", "")


def test_method_scopes_and_nested_functions_cannot_mask_removals():
    for suffix, container, code in [
        ("kt", "object Store", KOTLIN),
        ("swift", "struct Store", SWIFT),
    ]:
        original = container + " {\n" + code + "}\n"
        [issue] = changes("Client." + suffix, original, original.replace("Store", "Other"))
        assert "Store.refresh" in issue.message
        assert [s["symbol"] for s in issue.review_sites] == ["Store.refresh", "Other.refresh"]
        assert "unverified" in issue.suggestion


@pytest.mark.parametrize("src", [KOTLIN, SWIFT])
def test_duplicate_native_candidates_have_no_claimed_location(src):
    suffix = "kt" if src == KOTLIN else "swift"
    [issue] = changes(
        "Review." + suffix, src, src.replace("refresh", "one") + src.replace("refresh", "two")
    )
    assert not issue.review_sites


def test_kotlin_open_soft_keyword_is_a_call_in_a_block():
    code = 'fun load() {\n open(input = "open()")\n try { read() } finally { close() }\n}\n'
    context = write("Reader.kt", before=code, after=code.replace("close()", ""))
    [lost] = NoErrorHandlingRemoval().evaluate(context)
    assert "empty" in lost.message and lost.line == 3
    assert not context.analysis.diagnostics
    broken = write("Reader.kt", before=code, after=code + "fun invalid( {")
    NoErrorHandlingRemoval().evaluate(broken)
    assert broken.analysis.diagnostics[0].snapshot == "after"


def test_native_removals_match_staged_and_commit(tmp_path):
    repo = GitRepo()
    names = {f"Store{i}.{s}": (old, new) for i, (s, old, _, _, new) in enumerate(CASES)}
    repo._run_ci(tmp_path, config="packs: [quality]\n", files={k: v[0] for k, v in names.items()})
    stage(tmp_path, {k: v[1] for k, v in names.items()})
    first = repo.scan(tmp_path, "--staged", "--rule-coverage", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Remove protections")
    second = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--rule-coverage", "--require-complete")
    assert first["violations"] == second["violations"]
    assert {Path(v["file_path"]).name for v in first["violations"]} == set(names)
    for suffix in (".kt", ".swift"):
        assert first["rule_coverage"][suffix]["checks"]["no-error-handling-removal"] == 2


@pytest.mark.parametrize(
    "suffix,source,language", [("kt", KOTLIN, "Kotlin"), ("swift", SWIFT, "Swift")]
)
def test_native_syntax_failures_are_explicit_and_source_free(tmp_path, suffix, source, language):
    name = "Store." + suffix
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [quality]\n", files={name: source})
    broken = source.split("read()")[0] + "sensitivePlaceholder( {"
    result = hook(tmp_path, "Write", {"file_path": str(tmp_path / name), "content": broken})
    assert "analysis-incomplete" in result.output and language in result.output
    assert "Python" not in result.output and "sensitivePlaceholder" not in result.output
    stage(tmp_path, {name: broken})
    data = scan(tmp_path, "--staged", "--rule-coverage", "--require-complete", exit_code=1)
    assert data["status"] == "incomplete" and data["files_incomplete"] == 1
    assert data["rule_coverage"]["." + suffix]["checks"]["no-error-handling-removal"] == 0
    assert language in json.dumps(data["analysis_diagnostics"])
    assert "sensitivePlaceholder" not in json.dumps(data["analysis_diagnostics"])
    text = CliRunner().invoke(main, ["ci", "--project-dir", str(tmp_path), "--staged"])
    assert "project's Python version" not in text.output
