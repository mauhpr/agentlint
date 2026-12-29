"""Check the mounted heading outline and each statically hidden view separately."""

import pytest

from agentlint.packs.frontend.a11y_heading_hierarchy import A11yHeadingHierarchy
from tests.packs.test_frontend import _ctx


def issues(markup, ext="html", maximum=1):
    ctx = _ctx("Write", {"file_path": "view." + ext, "content": markup})
    ctx.config = {"a11y-heading-hierarchy": {"max_h1": maximum}}
    return [(item.line, item.message.split()[0]) for item in A11yHeadingHierarchy().evaluate(ctx)]


@pytest.mark.parametrize("ext", ["html", "tsx", "jsx", "vue", "svelte"])
@pytest.mark.parametrize(
    "attr", ["hidden", 'aria-hidden="true"', 'style="display: none;"', 'style="visibility:hidden"']
)
def test_group_by_static_visibility(ext, attr):
    markup = f"""<main><div><h1>Inbox</h1></div>
        <section {attr}><h1>Detail</h1>
        <h3>Problems</h3>
        <h1>Duplicate</h1></section>
        <section hidden><h1>Submit</h1></section>
        <h2>Other</h2></main>"""
    assert issues(markup, ext) == [(3, "Skipped"), (4, "Multiple")]


@pytest.mark.parametrize(
    "html",
    [
        "<h1>Current</h1><template><h1>Later</h1></template>",
        "<h1>Current</h1><dialog><h1>Later</h1></dialog>",
        '<h1>Header</h1><!-- <h1>Other</h1> --><script>let tag="<h1>"</script>',
        "<h1>Header</h1><section hidden><div><img><input><h2>B</h2></div></section><h2>More</h2>",
    ],
)
def test_html_inactive_or_non_markup_text(html):
    assert not issues(html)


@pytest.mark.parametrize(
    "attrs",
    [
        'aria-hidden="false"',
        'data-view="page"',
        'class="hidden"',
        'style="display:block"',
        'id="hidden"',
    ],
)
def test_unknown_visibility_is_not_an_exemption(attrs):
    assert issues(f"<h1>One</h1>\n<section {attrs}><h1>Two</h1></section>") == [(2, "Multiple")]


def test_an_open_dialog_and_visible_siblings_can_duplicate_headings():
    assert issues("<h1>A</h1>\n<dialog open><h1>B</h1></dialog>") == [(2, "Multiple")]
    assert issues(
        "<header><h1>A</h1></header>\n<section hidden><h1>B</h1></section>\n<h1>C</h1>"
    ) == [(3, "Multiple")]
    assert issues("<h1>A</h1>\n<h1>B</h1>\n<h1>C</h1>", maximum=2) == [(3, "Multiple")]


@pytest.mark.parametrize(
    "content",
    [
        "const page = <><h1>A</h1><div hidden={true}><h1>B</h1></div></>",
        "const page = ready ? <h1>A</h1> : <h1>B</h1>",
        "function View() { if (ready) return <h1>A</h1>; return <h1>B</h1> }",
        "const a = '<h1>literal</h1>'; const page = <h1>Actual</h1>",
        "const page = <><h1>A</h1><div aria-hidden={true}><h1>B</h1></div></>",
        "const page = <><h1>A</h1><div aria-hidden={'true'}><h1>B</h1></div></>",
        "const page = <><h1>A</h1><dialog open={false}><h1>B</h1></dialog></>",
    ],
)
def test_jsx_alternatives_and_literals(content):
    assert not issues(content, "tsx")


@pytest.mark.parametrize(
    "content",
    [
        "const page = <><h1>A</h1><div hidden={false}><h1>B</h1></div></>",
        "const page = <><h1>A</h1><div hidden={active}><h1>B</h1></div></>",
        "const page = <><h1>A</h1><div hidden={TRUE}><h1>B</h1></div></>",
        "const page = <><h1>A</h1><dialog open={active}><h1>B</h1></dialog></>",
        "const page = <><h1>A</h1>{ready && <h1>B</h1>}</>",
        "const page = <><h1>A</h1>{ready ? <h1>B</h1> : null}</>",
        "const page = ready ? <><h1>A</h1><h1>B</h1></> : <h1>C</h1>",
    ],
)
def test_jsx_coexisting_headings_still_warn(content):
    assert issues(content, "tsx") == [(1, "Multiple")]


@pytest.mark.parametrize("ext", ["jsx", "tsx"])
@pytest.mark.parametrize(
    "first,second",
    [
        ("active", "!active"),
        ("!active", "active"),
        ("!!active", "!(active)"),
        ("active", "!active && ready"),
    ],
)
def test_opposite_render_conditions(first, second, ext):
    view = f"return <>{{{first} && <h1>Inbox</h1>}}<p>Body</p>{{{second} && <h1>Archive</h1>}}</>"
    assert not issues(view, ext)


@pytest.mark.parametrize(
    "view",
    [
        "{active && <h1>Inbox</h1>}{active && <h1>Archive</h1>}",
        "{active && <h1>Inbox</h1>}{!ready && <h1>Archive</h1>}",
        "{active && <h1>Inbox</h1>}<h1>Archive</h1>",
        "{active && <h1>Inbox</h1>}{(!active || debug) && <h1>Archive</h1>}",
        "{next() && <h1>Inbox</h1>}{!next() && <h1>Archive</h1>}",
    ],
)
def test_unrelated_or_repeated_conditions_can_render_together(view):
    assert issues("return <>" + view + "</>", "tsx") == [(1, "Multiple")]


def test_opposite_arms_keep_the_shared_heading_in_each_outline():
    content = "return <><h1>Home</h1>{ready && <h1>List</h1>}{!ready && <h1>Wait</h1>}</>"
    assert issues(content, "tsx") == [(1, "Multiple"), (1, "Multiple")]
    assert not issues(content, "tsx", maximum=2)


def test_intervening_heading_preserves_render_requirements():
    branches = "return <>{ready && <h1>A</h1>}MIDDLE{!ready && <h1>B</h1>}</>"
    assert not issues(branches.replace("MIDDLE", "<h2>Details</h2>"), "tsx")
    assert not issues(branches.replace("MIDDLE", "<h1>Details</h1>"), "tsx", maximum=2)
    assert not issues(
        "return <>{active ? <h1>Inbox</h1> : null}{!active && <h1>Archive</h1>}</>", "tsx"
    )
