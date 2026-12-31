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
        "if (links.length) return links.map(render); /* note */ return <p hidden>Empty</p>",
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
        "if (links.length) return links.map(render); /* note */ return <Empty/>",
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


@pytest.mark.parametrize("ext", ["tsx", "jsx"])
@pytest.mark.parametrize(
    ("fallback", "needs_notice"),
    [
        ("<li>Empty</li>", False),
        ('<p>{expanded && "Empty"}</p>', True),
        ('<p>{expanded ? "Empty" : null}</p>', True),
        ('<p>{expanded ? "Empty" : "None"}</p>', False),
        ('<p>{!items.length && "Empty"}</p>', False),
        ('<p>{items.length || "Empty"}</p>', False),
        ('<p>{items.length ? null : "Empty"}</p>', False),
        ('<p>{expanded && "Empty"}None</p>', False),
        ('<p>{expanded || "Empty"}</p>', True),
        ('<p>{expanded ? <i hidden>Empty</i> : "None"}</p>', True),
        ("<li hidden>Empty</li>", True),
        ("<li><span hidden>Empty</span></li>", True),
        ("<li>{/* hidden */}<span hidden>Empty</span></li>", True),
        ("<li>{null}<span hidden>Empty</span></li>", True),
        ("<li style={{display: 'none'}}>Empty</li>", True),
        ("<li style={{display: 'block'}}>Empty</li>", False),
        ("<><span hidden={true}>Empty</span></>", True),
        ("<li>Empty<span hidden>Details</span></li>", False),
        ("<li hidden={false}>Empty</li>", False),
        ("<li hidden={expanded}>Empty</li>", True),
        ("<li hidden={/* empty */}>Empty</li>", False),
        ("<li hidden={items.length > 0}>Empty</li>", False),
        ("<li hidden={!items.length}>Empty</li>", True),
        ("<li hidden={other.length > 0}>Empty</li>", True),
    ],
)
def test_fallback_visibility_on_each_render_path(ext, fallback, needs_notice):
    for body in (
        f"return items.length ? items.map(render) : {fallback}",
        f"return !items.length ? {fallback} : items.map(render)",
        f"if (!items.length) {{ return {fallback} }} return items.map(render)",
        f"if (!items.length) return {fallback}; else return items.map(render)",
        f"if (items.length) return items.map(render); else return {fallback}",
        f"if (items.length) return items.map(render); return {fallback}",
        f"return <ul>{{items.map(render)}}{{!items.length && {fallback}}}</ul>",
    ):
        found, diagnostics = scan(f"function Menu(items) {{ {body} }}", ext)
        assert not diagnostics
        assert len(found) == int(needs_notice), body


@pytest.mark.parametrize(
    ("callback", "needs_notice"),
    [
        ("item => item.enabled ? <Row/> : null", True),
        ("(item => item.enabled ? <Row/> : null)", True),
        ("(item => item.enabled ? <Row/> : <Placeholder/>)", False),
        ("item => item > 0 ? <Row/> : null", True),  # A list of zeroes can be blank.
        ("item => item.enabled && <Row/>", True),
        ("item => { return item ? <Row/> : false }", True),
        ("item => { if (!item.active) return null; return <Row/> }", True),
        ("item => { if (!item.active) return; return <Row/> }", True),
        ("item => { return /* explanation */; }", True),
        ("item => { <Row/> }", True),
        ("item => { if (item.active) return <Row/> }", True),
        ("item => { if (item.active) return <Row/>; else return <Inactive/> }", False),
        ("item => { return /* explanation */ <Row/>; }", False),
        ("item => { const child = () => null; return <Row/> }", False),
        ("function(item) { return item ? <Row/> : <Row hidden/> }", True),
        ("item => item.enabled ? <Row/> : <Placeholder/>", False),
        ("item => <Row>{item.value}</Row>", False),
    ],
)
def test_guarded_list_can_still_render_no_rows(callback, needs_notice):
    found, diagnostics = scan(
        f"function View(items) {{ if (!items.length) return <Empty/>; return items.map({callback}) }}"
    )
    assert not diagnostics
    assert len(found) == int(needs_notice)
    if needs_notice:
        assert "callback" in found[0].message


@pytest.mark.parametrize(
    ("source", "needs_notice"),
    [
        ("items.slice().reverse()", False),
        ("items.slice(0, 1).sort()", False),
        ("[...items].reverse()", False),
        ("[...items.filter(show)].reverse()", True),
        ("items.filter(show).toSorted()", True),
        ("items.slice(1).reverse()", True),
        ("items.slice(0, 0).reverse()", True),
        ("items.sort(compare)", True),
        ("(full ? items : items.slice(0, 3))", False),
        ("(full ? items.slice(0, 2) : items.slice(0, 1))", False),
        ("(full ? items : items.slice(1))", True),
        ("(full ? items : other)", True),
        ("items.slice(0, limit)", False),
        ("items.slice(0, full ? 2 : 0)", True),
        ("items.slice(0, unknown)", True),
        ("load().reverse()", True),
    ],
)
def test_require_every_transformation_to_preserve_a_row(source, needs_notice):
    found, diagnostics = scan(
        "function View(items, full) { if (!items.length) return <Empty/>;"
        f" const limit = full ? 5 : 1; return {source}.map(render) }}"
    )
    assert not diagnostics
    assert len(found) == int(needs_notice)


@pytest.mark.parametrize("ext", ["tsx", "jsx"])
@pytest.mark.parametrize(
    ("body", "needs_notice"),
    [
        ("return <Rows entries={items}/>", False),
        ("return full ? <Rows entries={items}/> : <Rows entries={items}/>", False),
        ("return <Rows entries={items.filter(show)}/>", True),
        ("return <Rows entries={items.slice(1)}/>", True),
        ("return <Rows entries={other}/>", True),
        ("return <Rows entries={items} {...other}/>", True),
        ("const alias = items; alias.reverse(); return <Rows entries={items}/>", False),
        ("const alias = items; alias.pop(); return <Rows entries={items}/>", True),
        ("const alias = items; mutate(alias); return <Rows entries={items}/>", True),
        ("let alias = items; alias.pop(); return <Rows entries={items}/>", True),
        ("const alias = items; alias.reverse().pop(); return <Rows entries={items}/>", True),
        ("mutate(items); return <Rows entries={items}/>", True),
        ("items.length = 0; return <Rows entries={items}/>", True),
        ("return <Rows entries/>", True),
        ("return <Rows other={items}/>", True),
        ("const props = { entries: items }; return <Rows {...props}/>", False),
        ("const props = { other: items }; return <Rows {...props}/>", True),
        ("const props = { entries: items, ...other }; return <Rows {...props}/>", True),
        ("const props = { entries: items }; {const items = []; return <Rows {...props}/>}", True),
        ("const props = { entries: items.slice(1) }; return <Rows {...props}/>", True),
        ("const props = { entries: items }; props.entries = []; return <Rows {...props}/>", True),
        ("const props = { entries: items }; mutate(props); return <Rows {...props}/>", True),
    ],
)
def test_only_follow_stable_props_and_identified_aliases(ext, body, needs_notice):
    source = (
        "function Rows({entries}) { return entries.map(render) }\n"
        f"function Page({{items}}) {{ if (!items.length) return <Empty/>; {body} }}"
    )
    found, diagnostics = scan(source, ext)
    assert not diagnostics
    assert [v.line for v in found] == ([1] if needs_notice else [])


@pytest.mark.parametrize(
    "unverified",
    [
        "export { Rows }",
        "const exposed = {Rows}",
        "const alias = Rows",
        "render(Rows)",
        "function Other(items) { return <Rows items={items}/> }",
        "function Other({Rows, items}) { return <Rows items={items}/> }",
    ],
)
def test_unverified_component_use_preserves_notice(unverified):
    found, diagnostics = scan(
        "function Rows({items}) { return items.map(render) }\n"
        "function Page({items}) { if (!items.length) return <Empty/>; return <Rows items={items}/> }\n"
        + unverified
    )
    assert not diagnostics and len(found) == 1


def test_known_alias_mutation_after_a_guard_invalidates_the_original_list():
    found, diagnostics = scan(
        "function Menu(items) { const alias = items; if (!items.length) return <Empty/>;"
        "alias.shift(); return items.slice().reverse().map(render) }"
    )
    assert not diagnostics and len(found) == 1


def test_multiple_calls_from_same_scope_each_need_a_guard():
    source = """
    function Rows({items}) { return items.map(render) }
    function Menu({items, full}) {
        if (full) { if (!items.length) return <Empty/>; return <Rows items={items}/> }
        if (!items.length) return <Empty/>;
        const props = {items};
        return <Rows {...props}/>
    }"""
    assert scan(source) == ([], [])
    found, diagnostics = scan(source.replace("if (!items.length) return <Empty/>;", "", 1))
    assert not diagnostics and len(found) == 1


def test_guarding_the_length_after_mapping_does_not_count_null_rows():
    found, diagnostics = scan(
        "function Menu(items) { const nodes = items.map(i => i.active ? <Row/> : null);"
        "return nodes.length ? nodes : <Empty/> }"
    )
    assert not diagnostics and len(found) == 1 and "callback" in found[0].message


def test_large_component_fanout_keeps_the_notice():
    callers = "<Rows items={items}/>" * 32
    found, diagnostics = scan(
        "function Rows({items}) { return items.map(render) }\n"
        f"function Menu({{items}}) {{ if (!items.length) return null; return <>{callers}</> }}"
    )
    assert not diagnostics and len(found) == 1


def test_deep_conditional_fallback_is_not_a_proof():
    nested = "expanded ? <p>Empty</p> : " * 40 + "<p>None</p>"
    source = f"function View(items){{return items.length ? items.map(render) : {nested}}}"
    assert scan(source)[0]


def test_missing_mapper_has_no_nonempty_proof():
    assert scan("function View(items){return items.map()}")[0]
