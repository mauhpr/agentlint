"""The unit of reuse is the analyzed input. Proof and policy action remain independent."""

import ast
from dataclasses import replace
from unittest.mock import patch

import pytest

from agentlint.core import Certainty, HookEvent, RuleContext
from agentlint.core.analysis import FileAnalysis
from agentlint.core.script import ScriptFacts
from agentlint.packs.frontend.a11y_form_labels import A11yFormLabels
from agentlint.packs.frontend.a11y_heading_hierarchy import A11yHeadingHierarchy
from agentlint.packs.quality.no_dead_imports import NoDeadImports, _find_unused
from agentlint.packs.quality.no_error_handling_removal import NoErrorHandlingRemoval
from agentlint.packs.react.react_empty_state import ReactEmptyState
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite
from agentlint.utils.syntax import parse
from tests.test_ci import GitRepo

SOURCE = """import {clock} from './time'
function show(clock){return clock()}
function Menu({items}){
  try { return <><h1>Hello</h1><input/>{items.map(show)}</> } catch (error) {throw error}
}
"""


def inspect(ctx):
    findings = []
    for rule in (
        A11yFormLabels(),
        A11yHeadingHierarchy(),
        ReactEmptyState(),
        NoDeadImports(),
        NoErrorHandlingRemoval(),
    ):
        findings.extend(rule.evaluate(replace(ctx, event=rule.events[0])))
    return findings


def example(source=SOURCE):
    return RuleContext(
        HookEvent.PRE_TOOL_USE,
        "Edit",
        {"file_path": "Menu.tsx"},
        "/project",
        file_content=source,
        file_content_before=SOURCE.replace("Hello", "Old"),
        config={"no-dead-imports": {"grace_period": False}},
    )


def test_one_syntax_tree_and_binding_index_per_snapshot():
    ctx = example()
    with (
        patch("agentlint.utils.syntax.parse", wraps=parse) as parser,
        patch("agentlint.core.script.ScriptFacts", wraps=ScriptFacts) as index,
    ):
        observed = inspect(ctx)
        assert {v.rule_id for v in observed} == {
            "react-empty-state",
            "no-dead-imports",
            "a11y-form-labels",
        }
        assert all(v.certainty == Certainty.POSSIBLE for v in observed)
        assert not ctx.analysis.diagnostics
        assert parser.call_count == 2 and index.call_count == 1
        assert inspect(ctx) == observed
        assert parser.call_count == 2 and index.call_count == 1
        assert inspect(example()) == observed
        assert parser.call_count == 4 and index.call_count == 2


def test_unavailable_syntax_is_explicit_per_rule_without_echoing_source():
    ctx = example(SOURCE + "function private_token(\n")
    inspect(ctx)
    inspect(ctx)
    diagnostics = ctx.analysis.diagnostics
    assert len(diagnostics) == 5
    assert all(
        d.certainty == "unknown" and "private_token" not in d.describe() for d in diagnostics
    )
    assert len({d.rule_id for d in diagnostics}) == 5


def test_fragment_recovery_does_not_certify_a_full_module():
    analysis = FileAnalysis()
    fragment = "<h1>One</h1><h1>Two</h1>"
    assert analysis.syntax_root(fragment, "outline", "app.jsx", fragment=True)
    assert not analysis.diagnostics
    assert not analysis.syntax_root(fragment, "imports", "app.jsx")
    assert analysis.diagnostics[0].rule_id == "imports"
    assert analysis.syntax_root(fragment, "labels", "app.jsx", fragment=True)


def test_python_binding_cache_respects_snapshot_and_file():
    analysis = FileAnalysis()
    a = analysis.python_tree("x = 1", "a", "x.py")
    b = analysis.python_tree("x = 1\nx = 2", "b", "x.py")
    assert isinstance(a, ast.Module)
    assert replace(analysis, snapshot="before").bindings(a) is analysis.bindings(a)
    assert analysis.bindings(a)["x"] == 1 and analysis.bindings(b)["x"] == 2
    assert FileAnalysis().bindings(a) is not analysis.bindings(a)


def test_positive_map_evidence_is_about_a_specific_rendered_use():
    ctx = example(
        "function Menu({items}) {const unused = items.map(encode);"
        " return items.length ? items.map(render) : <p>Empty</p>}"
    )
    assert not ReactEmptyState().evaluate(ctx)
    [proof] = ctx.analysis.verified
    assert proof.rule_id == "react-empty-state" and proof.line == 1
    assert proof.certainty == "verified" and "guard" in proof.reason
    assert not ReactEmptyState().evaluate(
        replace(ctx, analysis=replace(ctx.analysis, snapshot="before"))
    )
    assert ctx.analysis.verified == [proof]


@pytest.mark.parametrize(
    ("body", "unused"),
    [
        ("function run(clock){ return clock.now }", True),
        ("function run({clock}){return {clock}}", True),
        ("function run(){const clock=1;return clock}", True),
        ("function run(){try { work() } catch(clock) { warn(clock) }}", True),
        ("function run(){return {clock}}", False),
        ("function run(clock){return clock}; export {clock}", False),
        ("function run(clock){return clock}; log(clock)", False),
        ("function run(){const clock = require('other');return clock()}", True),
    ],
)
def test_import_usage_refers_to_the_actual_binding(body, unused):
    result = _find_unused("sample.tsx", "import { clock } from 'time'; " + body)
    assert result == (["clock"] if unused else [])


def test_types_and_parameters_can_share_a_name():
    start = "import type {User} from './model'; "
    assert _find_unused("x.ts", start + "function f(User: User){return User}") == []
    assert _find_unused("x.ts", start + "function f(User: string){return User}") == ["User"]
    generic = "function f<User>(value: User){return value}"
    assert _find_unused("x.ts", start + generic) == ["User"]
    assert _find_unused("x.ts", start + generic + " type T=User") == []
    local = "function f(){type User=string; return 0 as User}"
    assert _find_unused("x.ts", start + local) == ["User"]


def test_optional_parameter_cannot_certify_a_nonempty_tuple():
    ctx = example("const items=[1]; function C(items?: [number]){return items?.map(render)}")
    assert ReactEmptyState().evaluate(ctx)
    assert not ctx.analysis.verified


@pytest.mark.parametrize("suffix", [".tsx", ".jsx"])
@pytest.mark.parametrize("pattern", ["v=clock()", "{v=clock()}", "[v=clock()]", "{key:v=clock()}"])
def test_parameter_defaults_reference_the_outer_import(suffix, pattern):
    text = "import {clock} from 'time'; function now(" + pattern + ") {return v}"
    assert _find_unused("clock" + suffix, text) == []


@pytest.mark.parametrize(
    ("command", "certainty"),
    [
        ("cp a.txt b.txt", "confirmed"),
        ('test -n "$(unknown)"', "unknown"),
        ("python -c 'import zipfile; zipfile.ZipFile(path, mode)'", "unknown"),
    ],
)
def test_uncertainty_does_not_relax_security_policy(tmp_path, command, certainty):
    ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": command}, str(tmp_path))
    [issue] = NoBashFileWrite().evaluate(ctx)
    assert issue.severity.is_blocking and issue.to_dict()["certainty"] == certainty


def test_ci_distinguishes_positive_proof_from_no_findings(tmp_path):
    repo = GitRepo()
    repo._run_ci(tmp_path, config="packs: [quality, react]\n")
    for path, content in {
        "small.py": "x=1\n",
        "big.py": "x=1\n" * 250,
        "view.tsx": SOURCE,
        "opaque.tsx": "function broken(items) { items.map(",
        "readme.md": "ignored",
    }.items():
        (tmp_path / path).write_text(content)
    repo.git(tmp_path, "add", ".")
    data = repo.scan(tmp_path, "--staged", "--rule-coverage")
    assert data["status"] == "incomplete"
    assert {v["certainty"] for v in data["violations"]} >= {"confirmed", "possible"}
    assert {d["certainty"] for d in data["analysis_diagnostics"]} == {"unknown"}
    proofs = data["verified_facts"]
    assert proofs and all(
        p["certainty"] == "verified" and p["rule_id"] == "no-large-diff" for p in proofs
    )
    assert any(p["file_path"].endswith("small.py") for p in proofs)
    assert not any(p["file_path"].endswith(("readme.md", "big.py")) for p in proofs)
