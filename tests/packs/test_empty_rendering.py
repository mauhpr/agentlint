"""A fallback protects one displayed collection, within one render path."""

import pytest

from agentlint.packs.react.react_empty_state import ReactEmptyState
from tests.packs.test_react import _ctx


def scan(source, ext="tsx"):
    ctx = _ctx("Write", {"file_path": f"Menu.{ext}", "content": source})
    return ReactEmptyState().evaluate(ctx), ctx.analysis.diagnostics


@pytest.mark.parametrize("ext", ["tsx", "jsx"])
@pytest.mark.parametrize(
    "body",
    [
        "return tabs.length ? <ul>{links.map(render)}</ul> : <Empty/>",
        "return <ul>{!tabs.length && <Empty/>}{links.map(render)}</ul>",
        "return <ul>{links.length} links {links.map(render)}</ul>",
        "return links && links.map(render)",
        "return links.length >= 0 && links.map(render)",
        "return links.length === 0 && links.map(render)",
        "return links.length !== 2 && links.map(render)",
        "return <ul><p hidden>{!links.length && <Empty/>}</p>{links.map(render)}</ul>",
        "return <ul>{!links.length && <p hidden>No links</p>}{links.map(render)}</ul>",
        "return <ul>{links.length ? null : <Empty hidden={true}/>}{links.map(render)}</ul>",
        "return <ul>{!links.length ? <p hidden>Empty</p> : null}{links.map(render)}</ul>",
        "return <ul>{!links.length && log('no rows')}{links.map(render)}</ul>",
        "return <ul>{links.length ? <Title/> : null}{links.map(render)}</ul>",
        "return links.length ? links.filter(isPublic).map(render) : <Empty/>",
        "return links.slice(4).map(render)",
        "return links.length ? links.slice(1, 3).map(render) : null",
        "return links.length ? links.slice(0, 0).map(render) : null",
        "return links.length ? links.filter(isPublic).slice(0, 3).map(render) : null",
        "if (!links.length) return null; links = links.filter(isPublic); return links.map(render)",
        "if (!links.length) return null; links.pop(); return links.map(render)",
        "if (links.length) { const links = getData(); return links.map(render) }",
        "return <ul>{!links.length && debug && <Empty/>}{links.map(render)}</ul>",
        "return <ul>{tabs.length ? 'Full' : 'Empty'}{links.map(render)}</ul>",
        "const views = links.filter(show).map(render); return <ul>{views}</ul>",
        "const views = links.filter(show).map(render); return links.length ? views : null",
        "const views = links.map(render); return <div>{views}{views.length && views}</div>",
        "const shown = links.filter(isPublic); return links.length ? shown.map(render) : null",
        "if (!links.length) log(); return links.map(render)",
        "if (tabs.length) { if (!links.length) return null } return links.map(render)",
        "if (!links.length) return null; return links.filter(isPublic).map(render)",
        "if (!links.length) return null; return <Menu>{links => links.map(render)}</Menu>",
        "return props.a.length ? props.b.map(render) : null",
        "return <div><p>links.length</p>{links?.map(render)}</div>",
    ],
)
def test_dynamic_map_needs_its_own_check(body, ext):
    found, diagnostics = scan(f"function Menu(links, tabs) {{\n{body}\n}}", ext)
    assert not diagnostics
    assert [item.line for item in found] == [2]


@pytest.mark.parametrize(
    "body",
    [
        "return links.length > 0 ? links.map(render) : <Empty/>",
        "return 0 === links.length ? <Empty/> : links.map(render)",
        "return links.length > 3 ? links.map(render) : <Empty/>",
        "return links.length === 1 && links.map(render)",
        "return 1 <= links.length && links.map(render)",
        "return !links.length ? null : <Menu>{links.map(render)}</Menu>",
        "return links?.length && links?.map(render)",
        "return links.length > 0 && links.slice(0, 5).map(render)",
        "return links.length ? links.slice().map(render) : null",
        "const views = links.filter(show).map(render); return views.length ? views : <Empty/>",
        "const views = tabs ? links.map(render) : users.map(draw); return views?.length ? views : null",
        "const views = links.map(render); if (!views.length) return null; return <div>{views}</div>",
        "return <ul><p>{links.length ? full() : empty()}</p>{links.map(render)}</ul>",
        "return <ul>{links.length ? null : <Empty/>}{links.map(render)}</ul>",
        "return <ul>{!links.length ? <Empty/> : null}{links.map(render)}</ul>",
        "return <ul>{!links.length && <p hidden={false}>No links</p>}{links.map(render)}</ul>",
        "return <ul><p className='empty'>{!links.length && <Empty/>}</p>{links.map(render)}</ul>",
        "return links.length < 1 || links.map(render)",
        "if (!links.length) { return <Empty/> } return links.map(render)",
        "if (links.length === 0) return null; else return links.map(render)",
        "if (links.length) return links.map(render); return <Empty/>",
        "const shown = links.filter(isPublic); return shown.length ? shown.map(render) : null",
        "return <ul>{!links.length && <Empty/>}{links.map(render)}</ul>",
        "return <ul>{links.map(render)}{links.length === 0 && <li>Empty</li>}</ul>",
        "return <div>{props.links.length ? props.links.map(render) : null}</div>",
        "return <div>{/* unrelated */}{links.length !== 0 && links.map(render)}</div>",
        "return links.length ? <ul>{(links).map(render)}</ul> : null",
    ],
)
def test_explicit_checks_for_the_displayed_collection(body):
    assert scan(f"function Menu(links) {{ {body} }}") == ([], [])


def test_only_report_uncovered_map_at_its_own_line():
    source = """function Menu(items) {
    if (!items.length) return <Empty/>;
    return <div>{items.map(render)}</div>
}
function Next(items) {
    return <main>{items
        .map(render)}{!more.length && <Empty/>}{more.map(render)}</main>;
}"""
    found, diagnostics = scan(source)
    assert not diagnostics
    assert [item.line for item in found] == [7]


@pytest.mark.parametrize(
    "source",
    [
        'return ["x", "y"].map(render)',
        'return [...other, "z"].map(render)',
        "return Object.entries({active: true}).map(render)",
        "const modes = {on: 1} as const; return Object.keys(modes).map(render)",
        'const names = ["x"]; function Menu(){ return names.map(render) }',
        'export const names = ["x"] as const; const Menu = () => names.map(render)',
        'function Menu(){ const names = ["x"]; return names.map(render) }',
        "function Menu(names: [string, ...string[]]){ return names.map(render) }",
        "const Menu = ({names}: {names: [string]}) => names.map(render)",
        "const Menu = ({names: labels}: {names: readonly [string, string?]}) => labels.map(render)",
        "const Menu = (props: {names: [first: string, ...string[]]}) => props.names.map(render)",
        "const example = 'items.map(render)'; // items.map(render)",
        "const page = <div>put items.map(render) here</div>",
        "const [data] = useState(() => values.map(normalize) ?? []); return <Menu/>",
        "const options = {values: values.map(normalize)}; return <Menu/>",
        "const payload = [first, ...values.map(normalize)]; submit(payload)",
        "const ids = items.map(item => item.id); return <Form ids={ids}/>",
        "const flags = items.map(item => item.count < 4); return <Form flags={flags}/>",
        "const tags = items.map(() => '<li/>'); return <Form tags={tags}/>",
        "const names = [1]; function Other(names) { names.pop() } return names.map(render)",
        "const names = [1]; return names.slice(0, 3).map(render)",
        "function Menu({names}: {names: [string]}) { return names.map(render) }",
        "const titles = [1]; function main(){ const titles = [2]; return titles.map(render) }",
        "function icons() { return [1].map(render) }",
        "const x = 1;",
    ],
)
def test_nonempty_literals_constants_tuples_and_noncode(source):
    assert scan(source) == ([], [])


@pytest.mark.parametrize(
    "source",
    [
        "return [].map(render)",
        "return [,,].map(render)",
        "return [...items].map(render)",
        "return Object.entries({}).map(render)",
        "return Object.values({...defaults}).map(render)",
        "const names = [1]; return names.filter(show).map(render)",
        "const names = []; return names.map(render)",
        "const names = [1]; function Menu(names) { return names.map(render) }",
        "const names = [1]; try { work() } catch (names) { return names.map(render) }",
        "const names = [1]; try { work() } catch ({names}) { return names.map(render) }",
        "const names = [1]; const Menu = ({names}) => names.map(render)",
        "const names = [1]; const Menu = ({names = []}) => names.map(render)",
        "const names = [1]; const Menu = ({props: {names}}) => names.map(render)",
        "const names = [1]; const Menu = (names?: string[]) => names?.map(render)",
        "const names = [1]; names.pop(); return names.map(render)",
        "const names = [1]; names.length = 0; return names.map(render)",
        "const names = [1]; names.length--; return names.map(render)",
        "const names = [1]; delete names[0]; return names.map(render)",
        "const obj = { x: 1 }; delete obj.x; return Object.entries(obj).map(render)",
        "return Object.keys().map(render)",
        "const props = []; const element = props.map(x => <Item/>); mount(element)",
        "const Menu = ({names, /* hint */ ...rest}) => names.map(render)",
        "return Object.entries({__proto__: null}).map(render)",
        "const names = [1]; for (const names of collections) { render(names.map(x => <Item/>)) }",
        "const names = [1]; function Menu() { const names = getNames(); return names.map(render) }",
        "const Menu = ({names}: {names: string[], other: [string]}) => names.map(render)",
        "const Menu = (names: [string?, ...string[]]) => names.map(render)",
        "const Menu = (names: [first?: string]) => names.map(render)",
        "const Menu = (names: [...rest: string[]]) => names.map(render)",
        "const Menu = (props: {names?: [string]}) => props.names?.map(render)",
        "const Menu = (names: readonly [string]) => names.map(render.bind(null)).filter(accept).map(render)",
        "const Menu = (names: [string] | []) => names.map(render)",
        "const Menu = (names: [string]) => names.filter(accept).map(render)",
    ],
)
def test_empty_or_uncertain_inputs_still_need_review(source):
    found, diagnostics = scan(source)
    assert len(found) == 1 and not diagnostics


def test_incomplete_syntax_is_visible_without_source_text():
    found, diagnostics = scan("function View( { return secretItems.map(render)")
    assert not found
    assert len(diagnostics) == 1 and diagnostics[0].rule_id == "react-empty-state"
    assert "secretItems" not in diagnostics[0].describe()


def test_bad_syntax_below_a_parent_node_never_looks_clean():
    issues, diagnostics = scan("function Page() { return <p>{items.map(x => )}</p> }")
    assert not issues and diagnostics
    assert diagnostics[0].line == 1
