"""Native and JSX label ownership should agree on the same form."""

import pytest

from agentlint.packs.frontend.a11y_form_labels import A11yFormLabels
from tests.packs.test_frontend import _ctx


def warnings(source, suffix):
    ctx = _ctx("Write", {"file_path": "Form." + suffix, "content": source})
    return [issue.line for issue in A11yFormLabels().evaluate(ctx)]


@pytest.mark.parametrize("suffix", ["html", "tsx", "jsx", "vue", "svelte"])
@pytest.mark.parametrize(
    "attribute", ['hidden aria-hidden="true"', "hidden", 'style="display:none"']
)
def test_ancestor_visibility_ends_before_next_field(suffix, attribute):
    markup = f"""<main><section {attribute}>
    <div><input tabIndex="-1" /><br /><select /></div>
    </section>
    <input tabIndex="-1" /></main>"""
    assert warnings(markup, suffix) == [4]


@pytest.mark.parametrize(
    "markup",
    [
        '<div aria-hidden="true"><input tabindex="-1" /></div>',
        '<section class="hidden"><input /></section>',
        "<dialog><input /></dialog>",
        "<label><span hidden>Name</span><input /></label>",
        '<label hidden for="first">Name</label><input id="first" />',
        "<input hidden /><input />",
        '<section style="display:none;display:block"><textarea /></section>',
    ],
)
def test_visible_or_potentially_interactive_control_still_needs_a_name(markup):
    assert warnings(markup, "html") == [1]


@pytest.mark.parametrize("flag,lines", [("true", []), ("false", [1]), ("pending", [1])])
def test_jsx_visibility_requires_a_static_value(flag, lines):
    assert warnings(f"<section hidden={{{flag}}}><input /></section>", "tsx") == lines


@pytest.mark.parametrize("suffix", ["html", "tsx", "jsx", "vue", "svelte"])
@pytest.mark.parametrize(
    ("markup", "lines"),
    [
        ('<label>When<input type="date" /></label>', []),
        ('<div>When<input type="date" /></div>', [1]),
        ("<label><span>Name</span>\n<input\n name='name' /></label>", []),
        ("<label><textarea name='description' /> Description</label>", []),
        ("<label>City<select name='city'><option>A</option></select></label>", []),
        ("<label><select name='city'><option>A</option></select></label>", [1]),
        ("<label>\n  <input type='text' />\n</label>", [2]),
        ("<label><textarea name='memo'>A</textarea></label>", [1]),
        ("<label>Name<input name='first' />\n<input name='last' /></label>", [1, 2]),
        ("<label>First<input /><button>Submit</button></label>", [1]),
        ("<label>Title<input type='hidden' /><input /></label>", []),
        ("<label for='other'>Name<input type='text' id='name' /></label>", [1]),
        ("<div><label for='other'>Name</label><input id='name' /></div>", [1]),
        ("<div><label for='name'> </label><input id='name' /></div>", [1]),
        ("<div><input id='a'/><label for='a'>Name</label></div>", []),
        ("<div><input aria-label='' /><input data-aria-label='Name' /></div>", [1, 1]),
        ("<div>\n<input\n name='city' />\n<textarea />\n</div>", [2, 4]),
        ("<div><label>First<input /></label>\n<input name='second' /></div>", [2]),
        ("<label><label>Nested<input /></label></label>", [1]),
    ],
)
def test_associations(suffix, markup, lines):
    assert warnings(markup, suffix) == lines


@pytest.mark.parametrize(
    ("markup", "lines"),
    [
        ("<LABEL>City<INPUT name=city></LABEL>", []),
        ("<label><!-- not a name --><input></label>", [1]),
        ("<label>&nbsp;<input></label>", [1]),
        ("<script>let sample = '<input name=x>'</script><input>", [1]),
        ("<label>Name<input>", [1]),
        (
            "<template><label>When<input type='date'></label>"
            "<label>Status<select><option>A</option></select></label>"
            "<label>Priority<select></select></label></template>",
            [],
        ),
        ("<template><label><select></select></label></template>", [1]),
        ("<template><label>When<input>\n<input></label></template>", [1, 2]),
        ("<label>City<input name='city'></label>\n<input name='another'>", [2]),
    ],
)
def test_native_html(markup, lines):
    assert warnings(markup, "html") == lines


@pytest.mark.parametrize("suffix", ["tsx", "jsx"])
@pytest.mark.parametrize(
    ("markup", "lines"),
    [
        (
            "const view = <label>{translate('when')}<input onChange={e => set(e.target.value)} /></label>",
            [],
        ),
        ("const view = <label>{/* not a name */}<input /></label>", [1]),
        ("const view = <label>{' '}<input /></label>", [1]),
        ("const view = <label>{null}<input /></label>", [1]),
        ("const view = <label><input aria-label={label} /></label>", []),
        ("const view = <label><input aria-label={''} /></label>", [1]),
        ("const view = <><label htmlFor={field.id}>Age</label><input id={field.id} /></>", []),
        ("const view = <><label htmlFor={field.id}>Age</label><input id={other.id} /></>", [1]),
        ("const view = <><label htmlFor='age'>Age</label><input id='age' /></>", []),
        ("const view = <Label>Title<input /></Label>", [1]),
        ("const view = <label>Title<Input /></label>", []),
        ("const view = <label>{ready && <input />}</label>", [1]),
        ("const sample = '<input name=sample />';\nconst view = <input />", [2]),
    ],
)
def test_jsx(markup, lines, suffix):
    assert warnings(markup, suffix) == lines
