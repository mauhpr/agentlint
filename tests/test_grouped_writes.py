"""Parse group boundaries for file guards without establishing execution evidence."""

import pytest

from agentlint.utils.shell import parse_operations, split_operations
from tests.test_awk_writes import evaluate
from tests.test_shell_semantics import _rule_ids

_COMPARE = """cat input | awk 'NF>=4 {print $1}' | sort"""
_STATUS = 'test -z "$(git status --porcelain)"'


@pytest.mark.parametrize(
    "command",
    [
        _STATUS,
        '[ -n "$(git status --porcelain)" ]',
        _STATUS + " && git diff --stat",
        "{ " + _COMPARE + "; }",
        "(" + _COMPARE + ") > /tmp/preview 2>&1",
        "{\n" + _COMPARE + "\n} | head",
        "printf data | (awk 'NF>=4 {print $1}') | head",
        "{ (cp a /tmp/copy); sed -n '1p' data; } 2>/dev/null",
        "{ cp a /tmp/copy; } && (ls docs/{a,b})",
    ],
)
def test_file_guards_alone_understand_literal_reads(command):
    assert split_operations(command) is None
    assert split_operations(command, for_writes=True)
    assert not evaluate(command)


@pytest.mark.parametrize(
    "command",
    [
        'test -z "$(git status --porcelain; helper)"',
        'test -z "$(git status --porcelain > out)"',
        'test -z "$(git status --porcelain | helper)"',
        'test -z "$(git status --porcelain $(helper))"',
        'test -z "$(git status --porcelain)"suffix',
        '(test -z "$(helper)")',
        '{ test -z "$(helper)"; }',
        _STATUS + ' && test -z "$(helper)"',
    ],
)
def test_opaque_predicates_stay_blocked(command):
    [issue] = evaluate(command)
    assert issue.operation == "shell command substitution"
    assert "helper" not in repr(issue)


@pytest.mark.parametrize(
    ("command", "path"),
    [
        (_STATUS + " > out", "out"),
        (_STATUS + "; cp a b", "b"),
        ("(cp a b) >/tmp/preview 2>&1", "b"),
        ("{ cp a b; } > /tmp/preview", "b"),
        ("{ cp a /tmp/safe; } > real.log", "real.log"),
        ("{ cp a /tmp/safe; } > /tmp/log; cp a b", "b"),
        ("(ls; (tee /tmp/a b) | cat) 2>/tmp/log", "b"),
        ("{ " + _COMPARE + "; } > .env", ".env"),
        ("""(awk 'NF>=4 {print $1 > "out"}' data) >/tmp/log""", "out"),
        ("""cat input | { awk 'NF>=4 {print $1 >> ".env"}'; }""", ".env"),
        ("(cp a b) > log", "b"),
        ("{ printf x > .env; } > /tmp/log", ".env"),
        ("(cp a /tmp/log; ls) > /tmp/log 2>errors", "errors"),
    ],
)
def test_group_outputs_do_not_replace_command_destinations(command, path):
    [issue] = evaluate(command)
    assert issue.file_path == path
    if path == ".env":
        assert "no-env-commit" in _rule_ids(command)


@pytest.mark.parametrize(
    "command",
    [
        '(cp config.yml "$scratch/"; ls) > /tmp/log 2>&1',
        '{ cp config.yml "$scratch/"; ls; } >/tmp/log',
        'cp config.yml "$scratch/" > /tmp/log',
        '(cp config.yml "$scratch/" && run "$(lookup)") >/tmp/log',
        '{ cp config.yml "$scratch/"; helper "$(lookup)"; } > /tmp/log',
        'cp config.yml "/tmp/$scratch/"',
    ],
)
def test_unresolved_copy_destination_is_not_the_log(command):
    [issue] = evaluate(command)
    assert issue.operation == "cp"
    assert issue.file_path is None
    assert "unresolved" in issue.message.lower()
    assert "/tmp/log" not in repr(issue)


@pytest.mark.parametrize("suffix", [".pdf", ".webp", ".PNG"])
def test_binary_guidance_preserves_denial(suffix):
    [issue] = evaluate("cp input assets/export" + suffix)
    assert issue.file_path == "assets/export" + suffix
    assert "generator" in issue.suggestion
    assert "apply_patch" not in issue.suggestion


@pytest.mark.parametrize(
    "command",
    [
        "{ cat input",
        "(cp input test",
        "{ cp input test )",
        "cat <(echo input)",
        "(( i > 3 ))",
        "echo a | (bash)",
        "echo a | { sh; }",
        "echo a | (cat; bash)",
        "cat input | (xargs sh)",
        "printf x > (cat)",
    ],
)
def test_unmodelled_group_syntax_keeps_conservative_fallback(command):
    assert parse_operations(command, for_writes=True) is None
