"""A candidate call and a matching handler help review. Neither removes the warning."""

from pathlib import Path

import pytest

from agentlint.models import Severity
from tests.test_ci import GitRepo
from tests.test_empty_guards import changes
from tests.test_module_rules import MODULES, stage

BLOCK = """try {
    return openFile(path)
  } catch (err) {
    if (!recoverable(err)) throw err
    return null
  }"""
BEFORE = "export function load(path) {\n  " + BLOCK + "\n}\n"
HELPER = "function attempt(path) {\n  " + BLOCK + "\n}\n"
AFTER = HELPER + "export function load(path) {\n  return attempt(path)\n}\n"
REMOVED = "export function load(path) {\n  return openFile(path)\n}\n"


@pytest.mark.parametrize("suffix", MODULES)
def test_direct_script_extraction_is_a_review_candidate(suffix):
    filename = "load." + suffix
    [issue] = changes(filename, BEFORE, AFTER)
    assert issue.line == 2 and issue.severity == Severity.WARNING
    assert "attempt" in issue.message and "Possible relocation" in issue.suggestion
    assert "unverified" in issue.suggestion
    assert [(s["snapshot"], s["symbol"], s["kind"], s["line"]) for s in issue.review_sites] == [
        ("before", "load", "handler", 2),
        ("after", "attempt", "call", 10),
        ("after", "attempt", "handler", 2),
    ]
    assert all(Path(s["file_path"]).name == filename for s in issue.review_sites)


@pytest.mark.parametrize(
    "after",
    [
        REMOVED,
        HELPER + REMOVED,
        AFTER.replace("return attempt(path)", "const later = () => attempt(path)"),
        AFTER.replace("return attempt(path)", "return other.attempt(path)"),
        AFTER.replace("return attempt(path)", "return attempt?.(path)"),
        AFTER.replace("return attempt(path)", "return null; attempt(path)"),
        AFTER.replace("load(path)", "load(path, attempt)"),
        AFTER.replace("return attempt(path)", "const attempt = other; return attempt(path)"),
        AFTER.replace("return attempt(path)", "const {attempt} = other; return attempt(path)"),
        AFTER.replace("return attempt(path)", "let a = 0; attempt = other; return attempt(path)"),
        AFTER.replace("return attempt(path)", "return otherCall(attempt(path))"),
        AFTER.replace("return attempt(path)", "return null; /* comment */ attempt(path)"),
        AFTER.replace("return attempt(path)", "if (false) attempt(path)"),
        AFTER.replace("return attempt(path)", "if (false) { return attempt(path) }"),
        AFTER.replace("return attempt(path)", "if (true) { return null } else attempt(path)"),
        AFTER.replace("return attempt(path)", "return null; log(); attempt(path)"),
        AFTER.replace("return attempt(path)", "try { work() } catch (attempt) { attempt(path) }"),
        AFTER.replace("return attempt(path)", "return 'attempt(path)'"),
        AFTER.replace("return null", "return false"),
        AFTER.replace("openFile(path)", "other(path)"),
        AFTER.replace("if (!recoverable(err)) throw err", "report(err)"),
        AFTER + HELPER.replace("attempt", "second"),
        AFTER + "function attempt() { return null }",
        REMOVED + "function elsewhere() { return attempt('x') }\n" + HELPER,
    ],
)
def test_unmatched_uncalled_ambiguous_or_altered_handler_stays_a_warning(after):
    [issue] = changes("load.mjs", BEFORE, after)
    assert issue.severity == Severity.WARNING and issue.line == 2
    assert all(site["snapshot"] == "before" for site in issue.review_sites)
    assert "Possible relocation" not in issue.suggestion
    assert "attempt" not in issue.message


@pytest.mark.parametrize(
    "helper",
    [
        HELPER,
        HELPER.replace("function attempt(path)", "const attempt = (path) =>").rstrip() + ";\n",
        "export " + HELPER,
    ],
)
def test_relocation_from_module_scope_has_a_call_and_a_new_handler(helper):
    before = "if (enabled) {\n  " + BLOCK.replace("return ", "") + "\n}\n"
    after = helper.replace("return ", "") + "if (enabled) attempt(path)\n"
    [issue] = changes("read.mjs", before, after)
    assert [s["symbol"] for s in issue.review_sites] == ["", "attempt", "attempt"]
    assert issue.line == 2 and "unverified" in issue.suggestion


def test_staged_and_committed_relocations_do_not_read_the_checkout(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path, files={"read.mjs": BEFORE, "gone.mjs": BEFORE}, config="packs: [quality]\n"
    )
    stage(tmp_path, {"read.mjs": AFTER, "gone.mjs": REMOVED})
    (tmp_path / "read.mjs").write_text(REMOVED)
    staged = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Review moved and removed handlers")
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--require-complete")
    assert staged["violations"] == committed["violations"]
    entries = {Path(v["file_path"]).name: v for v in staged["violations"]}
    assert set(entries) == {"read.mjs", "gone.mjs"}
    assert "read.mjs:2" in entries["read.mjs"]["message"]
    assert "attempt" in entries["read.mjs"]["message"]
    assert "No replacement identified" in entries["gone.mjs"]["suggestion"]


def test_awaited_local_helper_is_still_only_a_candidate():
    after = AFTER.replace("function load", "async function load").replace(
        "return attempt(path)", "return await (attempt(path))"
    )
    [issue] = changes("read.mjs", BEFORE, after)
    assert issue.severity == Severity.WARNING and "unverified" in issue.suggestion
    assert issue.review_sites[-1]["symbol"] == "attempt"


def test_unrelated_try_in_the_original_owner_does_not_cover_an_extraction():
    after = AFTER.replace(
        "return attempt(path)", "try { log() } catch { report() } return attempt(path)"
    )
    [issue] = changes("read.mjs", BEFORE, after)
    assert "Possible relocation" in issue.message
    assert issue.review_sites[-1]["symbol"] == "attempt"


def test_different_handlers_on_one_line_keep_their_own_review_sites():
    before = BEFORE.replace("try {", "work().catch(report); try {")
    issues = changes("read.mjs", before, AFTER)
    assert len(issues) == 2
    promise, block = sorted(issues, key=lambda v: len(v.review_sites))
    assert promise.line == block.line == 2
    assert ".catch" in promise.message and "attempt" not in promise.message
    assert "attempt" in block.message and len(block.review_sites) == 3
