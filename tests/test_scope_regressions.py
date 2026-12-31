"""Regressions discovered by cross-checking the shared semantic facts."""

from __future__ import annotations

import shlex

import pytest

from agentlint.core import Certainty, HookEvent, RuleContext
from agentlint.core.script import ScriptFacts
from agentlint.packs.quality.no_dead_imports import _find_unused
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite
from tests.packs.test_empty_rendering import scan


@pytest.mark.parametrize(
    "expression, same",
    [
        ("items.reverse()", True),
        ("items.sort()", True),
        ("items.sort(compare).reverse()", True),
        ("items.toSorted()", False),
        ("[...items].reverse()", False),
        ("items.slice().sort()", False),
        ("items.toReversed()", False),
    ],
)
def test_in_place_and_copying_reorders_have_distinct_mutation_effects(expression, same):
    body = (
        f"function Menu(items) {{ const ordered = {expression}; "
        "if (!items.length) return <Empty/>; ordered.pop(); return items.map(render) }"
    )
    findings, diagnostics = scan(body)
    assert not diagnostics and bool(findings) is same


def test_commonjs_repeated_local_names_require_linear_scope_lookups(monkeypatch):
    calls = 0
    original = ScriptFacts.scope

    def count(self, node, name):
        nonlocal calls
        calls += 1
        return original(self, node, name)

    monkeypatch.setattr(ScriptFacts, "scope", count)
    count_functions = 45
    code = "\n".join(
        f"function f{n}() {{ const tool = require('module'); tool() }}"
        for n in range(count_functions)
    )
    assert _find_unused("example.cjs", code) == []
    assert calls <= count_functions * 3


@pytest.mark.parametrize(
    "code, expected",
    [
        ("def f(tool): return tool()", ["tool"]),
        ("def f(tool): return tool()\ndef g(): return tool()", []),
        ("def f():\n    tool = lambda: 1\n    return tool()", ["tool"]),
        ("def f(tool=tool): return tool()", []),
        ("data = {'tool': 1}", ["tool"]),
        ("def f() -> 'tool': pass", []),
        ("__all__=['tool']", []),
        ("__all__=[]\n__all__.append('tool')", []),
        ("__all__=[]\n__all__.extend(['other','tool'])", []),
        ("__all__=[]\n__all__.extend(('other','tool'))", []),
        ("others=[]\nothers.append('tool')", ["tool"]),
        ("__all__=[]\n__all__.append('tool extra')", ["tool"]),
        ("__all__=[]\n__all__.extend(['tool.child'])", ["tool"]),
        ("__all__: list[str] = ['tool']", []),
        ("__all__ = []\n__all__ += ['tool']", []),
        ("def f(x: tool): return x", []),
        ("from typing import cast\nx = cast('tool', obj)", []),
        ("def f(tool):\n    def g(): return tool\n    return g", ["tool"]),
        ("def f():\n    global tool\n    return tool", []),
        ("def f():\n    def g(): return tool\n    return g", []),
    ],
)
def test_python_imports_respect_local_names_and_deferred_annotations(code, expected):
    assert _find_unused("example.py", "from mod import tool\n" + code) == expected


def writes(command, config=None):
    return NoBashFileWrite().evaluate(
        RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": command}, ".", config=config or {})
    )


@pytest.mark.parametrize("target", ["$out", "${out}", "${out:-default}", "$1"])
def test_unresolved_write_cannot_use_glob_exemption(target):
    config = {"no-bash-file-write": {"allow_paths": ["logs/*"]}}
    assert not writes("cp file logs/current", config)
    assert writes("cp file logs/../other", config)
    issues = writes(f'cp file "logs/{target}"', config)
    assert issues and issues[0].severity.is_blocking and issues[0].certainty == Certainty.UNKNOWN


@pytest.mark.parametrize(
    "source",
    [
        "def f(open): return open('x', 'w')",
        "def f(open): return open('x')",
        "def f(io): return io.open('x', 'r')",
        "open = factory()\nopen('x', 'w')",
        "def open(name, mode): return None\nopen('x', 'w')",
        "import io\nio.open = custom\nio.open('x', 'r')",
    ],
)
def test_shadowed_open_is_an_unknown_effect(source):
    [finding] = writes("python -c " + shlex.quote(source))
    assert finding.severity.is_blocking and finding.certainty == Certainty.UNKNOWN


@pytest.mark.parametrize("prefix", ["", "import io; io.", "import builtins; builtins."])
def test_known_open_read_and_write_controls(prefix):
    def inspect(mode):
        return writes("python -c " + shlex.quote(prefix + "open('x', '" + mode + "')"))

    assert not inspect("r")
    [issue] = inspect("w")
    assert issue.severity.is_blocking and issue.certainty == Certainty.CONFIRMED


@pytest.mark.parametrize("ext", ["jsx", "tsx"])
@pytest.mark.parametrize("origin", ["props.items", "props['items']"])
def test_member_alias_followed_by_mutation_invalidates_guard(ext, origin):
    code = (
        f"function Menu(props) {{ const ref = {origin}; const a = ref; "
        "if (!props.items.length) return <Empty/>; a.splice(0); return props.items.map(render) }"
    )
    problems, gaps = scan(code, ext)
    assert problems and not gaps


def test_var_and_let_resolve_to_distinct_scopes():
    for kind, unused in [("var", []), ("let", ["x"])]:
        code = "function f() { if(ok) { " + kind + " x=require('m') } return x }"
        assert _find_unused("example.cjs", code) == unused
    problems, gaps = scan(
        "const rows=[1]; function C(){ if(ok){var rows=[]} return rows.map(render) }"
    )
    assert problems and not gaps


@pytest.mark.parametrize("source", ["function C(){x.map(", "async def broken(:"])
def test_repeat_evaluation_keeps_unknown_without_duplicate_scan_diagnostics(source):
    from agentlint.config import AgentLintConfig
    from agentlint.engine import Engine
    from agentlint.packs.python.no_unnecessary_async import NoUnnecessaryAsync
    from agentlint.packs.react.react_empty_state import ReactEmptyState

    is_py = source.startswith("async")
    rule = NoUnnecessaryAsync() if is_py else ReactEmptyState()
    path = "broken.py" if is_py else "broken.tsx"
    context = RuleContext(
        rule.events[0], "Write", {"file_path": path, "content": source}, ".", file_content=source
    )
    engine = Engine(AgentLintConfig(packs=[rule.pack]), [rule])
    first = engine.evaluate(context)
    again = engine.evaluate(context)
    assert first.analysis_diagnostics
    assert first.analysis_diagnostics == again.analysis_diagnostics == context.analysis.diagnostics
    assert len(context.analysis.diagnostics) == 1


@pytest.mark.parametrize(
    "dest, certainty",
    [
        ("local.mp4", Certainty.CONFIRMED),
        ("$out", Certainty.UNKNOWN),
        ("local.mp4 --unknown", Certainty.UNKNOWN),
    ],
)
def test_storage_copy_retains_destination_certainty(dest, certainty):
    [issue] = writes("gcloud storage cp gs://test/object " + dest)
    assert issue.severity.is_blocking
    assert issue.certainty == certainty
    if certainty == Certainty.UNKNOWN:
        assert not issue.file_path
        assert dest not in issue.message
    else:
        assert issue.file_path == dest


@pytest.mark.parametrize(
    "value, expected",
    [
        ("items", True),
        ("(items)", True),
        ("items.reverse()", True),
        ("items.slice()", False),
        ("items.toReversed()", False),
        ("[...items]", False),
    ],
)
@pytest.mark.parametrize("action", ["(items).splice(0)", "items.length = 0"])
def test_mutating_original_invalidates_guard_on_alias_only(value, expected, action):
    from agentlint.packs.react.react_empty_state import ReactEmptyState

    code = (
        f"function C(items) {{ const first = {value}; const rows = first;"
        f"if (!rows.length) return <Empty/>; {action}; return rows.map(render) }}"
    )
    context = RuleContext(
        HookEvent.PRE_TOOL_USE, "Write", {"file_path": "Menu.tsx", "content": code}, "."
    )
    assert bool(ReactEmptyState().evaluate(context)) is expected
    assert bool(context.analysis.verified) is not expected


@pytest.mark.parametrize("ext", ["js", "tsx"])
def test_function_body_declarations_never_hide_outer_parameter_initializers(ext):
    prefix = 'import {clock} from "time"; '
    for kind in ("var", "let", "const"):
        local = f"if(ok) {{ {kind} clock = 1 }} return x"
        assert _find_unused(f"module.{ext}", prefix + "function f(x=clock()){" + local + "}") == []
    assert _find_unused(
        f"module.{ext}", prefix + "function f(x){if(x){var clock=1}return clock}"
    ) == ["clock"]


@pytest.mark.parametrize("ext", ["jsx", "tsx"])
@pytest.mark.parametrize(
    "binding,guard,mutation",
    [
        ("const {items} = props", "items", "props.items.pop()"),
        ("const {items: rows} = props", "props.items", "rows.splice(0)"),
        ("const {items: rows = []} = props", "props.items", "rows.splice(0)"),
        ("const {items = []} = props", "props.items", "items.splice(0)"),
        ("const {...rest} = props", "props.items", "rest.items.pop()"),
        ("let rows = props.items", "props.items", "rows.pop()"),
        ("const rows = props.items; const copy = rows", "rows", "copy.pop()"),
    ],
)
def test_destructured_and_mutable_receivers_share_known_mutations(ext, binding, guard, mutation):
    code = f"function List(props) {{ {binding}; if(!{guard}.length) return <p>Empty</p>; {mutation}; return {guard}.map(render) }}"
    problems, gaps = scan(code, ext)
    assert problems and not gaps


@pytest.mark.parametrize("decl_first", [True, False])
def test_later_bound_receivers_do_not_hide_mutations(decl_first):
    declaration = "const items = [1]; const alias = items; "
    app = "function View(){const copy=alias;copy.pop();return items.map(x=><p>{x}</p>)}"
    code = declaration + app if decl_first else app + declaration
    assert scan(code)[0]
    assert not scan(code.replace("pop", "reverse"))[0]
