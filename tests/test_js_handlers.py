"""Handler identity comes from the parsed function and the kind of protection."""

from pathlib import Path

import pytest

from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from tests.test_ci import GitRepo
from tests.test_module_rules import MODULES, stage, write
from tests.test_reliable_evaluation import hook, scan

PROTECTED = "function amount() {\n  try { return read() } catch { return 0 }\n}\n"
PLAIN = "function amount() {\n  return read()\n}\n"
OTHER = "function entry() {\n  try { return fetchEntry() } catch { return null }\n}\n"
NOTE = "// Example: try { ... } catch { ... }\n"


def test_multiple_handlers_and_comments_match_between_index_and_tip(tmp_path):
    cases = {
        "single": (PROTECTED, PLAIN),
        "partial": (PROTECTED + OTHER, PLAIN + OTHER),
        "documented": (NOTE + PROTECTED, NOTE + PLAIN),
        "comment": (NOTE + PLAIN, PLAIN),
        "kept": (PROTECTED + OTHER, PROTECTED.replace("return 0", "return -1") + OTHER),
    }

    def files(index):
        return {f"{name}.{ext}": pair[index] for name, pair in cases.items() for ext in MODULES}

    repo = GitRepo()
    repo._run_ci(tmp_path, files=files(0), config="packs: [quality]\n")
    stage(tmp_path, files(1))
    staged = repo.scan(tmp_path, "--staged", "--require-complete")
    repo.git(tmp_path, "commit", "-qm", "Edit protected reads")
    stage(tmp_path, files(0))
    committed = repo.scan(tmp_path, "--diff", "HEAD^...HEAD", "--require-complete")
    assert staged["files_evaluated"] == committed["files_evaluated"] == 40
    assert staged["violations"] == committed["violations"]
    assert len(staged["violations"]) == 24
    assert all(
        v["rule_id"] == "no-error-handling-removal" and "amount" in v["message"]
        for v in staged["violations"]
    )
    assert {Path(v["file_path"]).name: v["line"] for v in staged["violations"]} == {
        f"{label}.{ext}": line
        for label, line in (("partial", 2), ("single", 2), ("documented", 3))
        for ext in MODULES
    }


def removed(before, after, ext="js"):
    return NoErrorHandlingRemoval().evaluate(write("item." + ext, before=before, after=after))


@pytest.mark.parametrize("ext", MODULES)
def test_real_handler_kinds_are_independent(ext):
    typed = ": number" if ext in ("ts", "mts", "cts", "tsx") else ""
    lhs = "const load = (id" + typed + ") => "
    original = lhs + "fetch(id)\n  .catch(handle)\n"
    replacement = lhs + "{ try { return fetch(id) } finally { close() } }\n"
    [notice] = removed(original, replacement, ext)
    assert notice.line == 2 and "load" in notice.message and ".catch" in notice.message
    assert not removed(original, original.replace(".catch(handle)", "?.catch?.(warn)"), ext)
    [notice] = removed(replacement, original, ext)
    assert "finally" in notice.message
    assert not removed("const x = {catch: () => 1}; x.catch;", "", ext)


@pytest.mark.parametrize("ext", ["jsx", "tsx", "js"])
def test_jsx_elements_do_not_mask_others_or_count_text(ext):
    first = "const First = () => <ErrorBoundary><App/></ErrorBoundary>\n"
    other = "function Other(){ return <UI.ErrorBoundary/> }\n"
    [notice] = removed(first + other, "const First = () => <App/>\n" + other, ext)
    assert "First" in notice.message and "ErrorBoundary" in notice.message
    assert not removed("const n = <p>Example .catch( )</p>", "const n = <p/>", ext)
    assert len(removed(other, "function Other(){ return null }", ext)) == 1


@pytest.mark.parametrize(
    "literal",
    [
        'const msg = "try { } catch {}"',
        "const msg = 'task.catch(handler)'",
        "const pattern = /try {.*}/",
        "/*\ntry { ... } finally { ... }\n*/",
        "const doc = `<ErrorBoundary>\\n.try { .catch(`",
    ],
)
def test_examples_cannot_manufacture_or_hide_handlers(literal):
    assert not removed(literal, "")
    [issue] = removed(PROTECTED + literal, PLAIN + literal)
    assert issue.line == 2


@pytest.mark.parametrize(
    "before,after,scope",
    [
        (PROTECTED, PROTECTED.replace("amount", "entry"), "amount"),
        ("function outer(){" + PROTECTED + "}", "function outer(){" + OTHER + "}", "outer.amount"),
        (
            "class A { load(){ task().catch(fail) } }",
            "class B { load(){ task().catch(fail) } }",
            "A.load",
        ),
        (
            "const a = { run(){ task().catch(fail) } }",
            "const b = { run(){ task().catch(fail) } }",
            "a.run",
        ),
        (
            "service.run = function (){ task().catch(fail) }",
            "service.check = function (){ task().catch(fail) }",
            "service.run",
        ),
        (
            "const obj = { work: () => task().catch(fail) }",
            "const obj = { send: () => task().catch(fail) }",
            "obj.work",
        ),
        (
            "class A { work = () => task().catch(fail) }",
            "class A { send = () => task().catch(fail) }",
            "A.work",
        ),
        ("export default () => task().catch(fail)", "export default () => task()", ".catch"),
    ],
)
def test_count_alone_cannot_cover_a_different_function(before, after, scope):
    [issue] = removed(before, after)
    assert scope in issue.message


def test_retained_sites_match_once_and_identify_the_original_line():
    a = "one().catch(fallback);\n"
    b = "two().catch(fallback);\n"
    assert [v.line for v in removed(a + b, b)] == [1]
    assert [v.line for v in removed(a + b, a)] == [2]
    assert [v.line for v in removed(a + b, "")] == [1, 2]
    assert len(removed(a + a, a)) == 1
    assert not removed(a + b, b + a)
    assert not removed(a + b, b + a.replace("fallback", "another"))
    assert not removed(a + "const code = 1\n", a)


def test_syntax_failure_is_visible_and_cannot_claim_coverage(tmp_path):
    repo = GitRepo()
    repo._run_ci(
        tmp_path,
        config="packs: [quality]\n",
        files={"old.ts": "function privateMarker( { try {", "next.js": PROTECTED},
    )
    stage(tmp_path, {"old.ts": PLAIN, "next.js": "function privateMarker( { "})
    data = scan(tmp_path, "--staged", "--rule-coverage", "--require-complete", exit_code=1)
    assert data["status"] == "incomplete" and data["files_incomplete"] == 2
    assert {d["snapshot"] for d in data["analysis_diagnostics"]} == {"before", "after"}
    assert "privateMarker" not in str(data["analysis_diagnostics"])
    [issue] = data["violations"]
    assert "Could not verify" in issue["message"]
    for suffix in (".js", ".ts"):
        assert data["rule_coverage"][suffix]["checks"]["no-error-handling-removal"] == 0


def test_unfinished_try_is_incomplete_even_if_the_parser_accepts_it():
    context = write("logic.ts", before=PROTECTED, after="try { other() }")
    [finding] = NoErrorHandlingRemoval().evaluate(context)
    assert "Could not verify" in finding.message
    [issue] = context.analysis.diagnostics
    assert issue.snapshot == "after" and issue.line == 1


def test_live_module_syntax_failure_does_not_recommend_switching_python(tmp_path):
    (tmp_path / "agentlint.yml").write_text("packs: [quality]\n")
    path = tmp_path / "logic.mts"
    path.write_text(PROTECTED)
    result = hook(
        tmp_path, "Write", {"file_path": str(path), "content": "function privateMarker( {"}
    )
    assert result.exit_code == 0
    assert "analysis-incomplete" in result.output and "JavaScript/TypeScript" in result.output
    assert "privateMarker" not in result.output and "Python" not in result.output


def test_one_deletion_warning_counts_all_removed_handlers():
    context = write("item.js", before=PROTECTED + OTHER, after="")
    context.tool_input["patch_action"] = "delete"
    context.related_files = {"item.js": ""}
    [issue] = NoErrorHandlingRemoval().evaluate(context)
    assert issue.operation == "delete" and "2 error-handling sites" in issue.message


def test_real_code_in_a_template_and_handlers_inside_anonymous_callbacks():
    template = "const msg = `${fetch(url).catch(recover)}`"
    assert len(removed(template, "")) == 1
    assert len(removed("run(() => work().catch(report));", "run(() => work());")) == 1
