"""No programs or values in the tests are executed or looked up."""

import shlex

import pytest

from agentlint import __version__
from agentlint.config import AgentLintConfig
from agentlint.engine import Engine
from agentlint.models import HookEvent, RuleContext, Severity
from agentlint.packs.universal.no_secrets import NoSecrets


def synthetic_keyword(key):
    return key + "=" + repr("synthetic-value-42")


def context(kind, source):
    if kind == "file":
        return RuleContext(
            HookEvent.PRE_TOOL_USE, "Write", {"file_path": "setup.py", "content": source}, "."
        )
    cmd = {
        "display": "printf '%s\\n' " + shlex.quote(source),
        "inline": "python -c " + shlex.quote(source),
        "uv": "uv run --locked python -I -c " + shlex.quote(source),
        "stdin": "python - <<'PY'\n" + source + "\nPY",
    }[kind]
    return RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": cmd}, ".")


RENDER = "url.render_as_string(hide_password=False)"


DB_FIELD = "DB_PASSWORD"


def forwarded(value):
    return "def build(db_password): return dict(" + DB_FIELD + "=" + value + ")"


def membership():
    return "secret" + ' = "[no-secrets]" in response'


@pytest.mark.parametrize("kind", ["file", "inline", "stdin", "display", "uv"])
def test_nonliteral_operands_have_the_same_meaning_on_all_surfaces(kind):
    for expression in (
        forwarded("db_password"),
        membership(),
        "title = 'café'; " + membership().replace(" in ", " not in "),
        "def build(*, db_password):\n    return dict(" + DB_FIELD + "=" + "db_password)",
    ):
        assert NoSecrets().evaluate(context(kind, expression)) == []
    for expression in (
        forwarded(repr("synthetic-value-42")),
        membership() + "\n" + synthetic_keyword("password"),
        synthetic_keyword("secret") + " if enabled else None",
        membership().replace("[no-secrets]", "ghp_" + "syntheticexample"),
    ):
        findings = NoSecrets().evaluate(context(kind, expression))
        assert findings and all(v.severity == Severity.ERROR for v in findings)
        assert "synthetic-value" not in repr(findings)


def test_displaying_source_does_not_log_a_url_or_mask_a_raw_argument():
    displayed = context("display", f"print({RENDER})")
    assert NoSecrets().evaluate(displayed) == []
    forged = context("display", membership())
    forged.tool_input["command"] += " " + synthetic_keyword("password")
    assert NoSecrets().evaluate(forged)


def test_opaque_shell_and_unbound_names_still_block():
    for command in (
        DB_FIELD + "=" + "db_password",
        context("display", forwarded("db_password")).command + " | sh",
        context("display", forwarded("other_password")).command,
        context("display", membership()).command + " > settings.env",
        context(
            "inline",
            "def build(db_password):\n    db_password = 0\n    return dict("
            + DB_FIELD
            + "="
            + "db_password)",
        ).command,
        context("inline", forwarded("db_password")).command + "; " + synthetic_keyword("password"),
    ):
        ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": command}, ".")
        assert NoSecrets().evaluate(ctx)
    ctx = context("file", membership())
    ctx.tool_input["file_path"] = "unknown.ini"
    assert NoSecrets().evaluate(ctx)


@pytest.mark.parametrize("kind", ["inline", "uv", "stdin", "file"])
@pytest.mark.parametrize(
    "expr",
    [
        RENDER,
        "connect(" + RENDER + ")",
        "db = " + RENDER + ".replace('app', 'test')",
        "db = " + RENDER + "\nconnect(db)",
        "print(url.render_as_string(hide_password=True).strip())",
        "print(url.render_as_string())",
        "dsn = " + RENDER + "\ndsn = 'hidden'\nprint(dsn)",
        "prefix = 'Á'; db = " + RENDER + ".strip()",
        "def build():\n    value = " + RENDER + "\ndef show(value):\n    print(value)",
    ],
)
def test_rendering_and_boolean_keywords_are_not_literal_credentials(kind, expr):
    assert NoSecrets().evaluate(context(kind, expr)) == []


@pytest.mark.parametrize("kind", ["file", "inline", "stdin", "uv"])
@pytest.mark.parametrize(
    "expr,line",
    [
        (f"print({RENDER})", 1),
        ("print(f'db is {" + RENDER + "}')", 1),
        (f"logger.info('address %s', {RENDER})", 1),
        ("logging.error('db = %s' % " + RENDER + ")", 1),
        ("dsn: str = " + RENDER + "\nself.log.debug(dsn)", 2),
        ("dsn = " + RENDER + ".replace('one','two')\nprint(dsn)", 2),
        ("dsn = " + RENDER + "\nlogger.warning('address {}'.format(dsn))", 2),
        ("print('á'); url_text = " + RENDER + "\nlogging.info(msg=url_text)", 2),
    ],
)
def test_direct_output_warns_without_printing_values(kind, expr, line):
    ctx = context(kind, expr)
    [issue] = NoSecrets().evaluate(ctx)
    assert issue.severity == Severity.WARNING
    assert "Unredacted database URL" in issue.message and "hide_password" not in repr(issue)
    assert issue.line == line + (kind == "stdin")
    assert issue.finding_id and "address" not in repr(issue)
    assert Engine(AgentLintConfig(severity="strict"), [NoSecrets()]).evaluate(ctx).is_blocking


@pytest.mark.parametrize("kind", ["file", "inline", "stdin", "uv"])
def test_boolean_does_not_cover_a_password_next_to_it(kind):
    value = "synthetic-" + "value-42"
    source = f"print({RENDER}); db = create({synthetic_keyword('password')})"
    found = NoSecrets().evaluate(context(kind, source))
    assert sorted(v.severity.value for v in found) == ["error", "warning"]
    assert value not in repr(found)
    disguised = f"create({synthetic_keyword('hide_password')})"
    assert NoSecrets().evaluate(context(kind, disguised))[0].severity == Severity.ERROR


def test_ordinary_shell_assignment_and_adjacent_command_stay_blocking():
    command = "=".join(("hide_password", "False-value-test"))
    for chain in [
        command,
        command + " python -c 'print(" + RENDER + ")'",
        "python -c '" + RENDER + "'; " + command,
    ]:
        ctx = RuleContext(HookEvent.PRE_TOOL_USE, "Bash", {"command": chain}, ".")
        assert any(v.severity == Severity.ERROR for v in NoSecrets().evaluate(ctx))


@pytest.mark.parametrize("kind,source", [("file", "file content"), ("stdin", "shell input")])
def test_assignment_has_a_redacted_source_span_and_engine_release(kind, source):
    [finding] = NoSecrets().evaluate(context(kind, "# harmless\n" + synthetic_keyword("password")))
    assert "literal assignment" in finding.operation and source in finding.operation
    assert f"no-secrets v{__version__}" in finding.operation
    assert ("L2:C11–L2:C29" if kind == "file" else "L3:C10–L3:C30") in finding.operation
    assert "synthetic-value" not in str(finding.to_dict())


def test_only_new_log_sites_are_reported_in_edits():
    print_url = f"print({RENDER})"
    ctx = context("file", print_url + "\n# log(" + RENDER + ")\nmarker='print(" + RENDER + ")'")
    ctx.tool_name = "Edit"
    ctx.file_content_before = print_url
    assert NoSecrets().evaluate(ctx) == []
    ctx.tool_input["content"] += "\n" + print_url
    [added] = NoSecrets().evaluate(ctx)
    assert added.line == 4


@pytest.mark.parametrize("kind", ["inline", "file"])
def test_broken_program_does_not_exempt_real_assignments(kind):
    source = synthetic_keyword("password") + "\n" + RENDER + "("
    assert any(v.severity == Severity.ERROR for v in NoSecrets().evaluate(context(kind, source)))
