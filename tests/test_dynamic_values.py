"""Command samples are test data. No lookups or command execution."""

import json
import shlex

import pytest

from tests.test_awk_writes import evaluate
from tests.test_reliable_evaluation import hook
from tests.test_shell_semantics import _rule_ids

_RANDOM = "require('node:crypto').randomBytes(24).toString('hex')"
_KEY = "SERVICE_API_KEY"
_PRIVATE = "unprinted-synthetic-value"
_PATH = 'from pathlib import Path; path=Path("slide-1.xml"); '
_STEM = 'path.stem.removeprefix("slide").replace("-",".",1)'


def node(value):
    return f'node -e "const password={value};console.log(password.length)"'


def python(code):
    return "python3 -c " + shlex.quote(code)


def export(command):
    return f'export {_KEY}="$({command})"'


@pytest.mark.parametrize("adapter", ["claude", "codex"])
@pytest.mark.parametrize(
    ("command", "rule"),
    [
        (node(_RANDOM), None),
        (node(repr(_PRIVATE)), "no-secrets"),
        (export("grep '^SERVICE_KEY=' .env.test | cut -d= -f2-"), None),
        (export("printf " + _PRIVATE), "no-secrets"),
        (python(_PATH + "print(" + _STEM + ")"), None),
        (python(_PATH + 'path.replace("out")'), "no-bash-file-write"),
        (python("unknown.replace('a', 'b')"), "no-bash-file-write"),
    ],
)
def test_hook_decisions_do_not_disclose_values(tmp_path, adapter, command, rule):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, security]\n")
    tool, key = ("exec_command", "cmd") if adapter == "codex" else ("Bash", "command")
    result = hook(tmp_path, tool, {key: command}, adapter=adapter)
    assert result.exit_code == 0
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") == bool(rule)
    if rule:
        assert rule in decision["permissionDecisionReason"]
    assert _PRIVATE not in result.output and _RANDOM not in result.output


@pytest.mark.parametrize(
    "command",
    [
        node(_RANDOM.replace("node:crypto", "crypto")),
        node(_RANDOM) + " && " + node(_RANDOM),
        "echo 'é'; " + node(_RANDOM),
        node("require('crypto').randomUUID()"),
        """node --eval 'let password = require("crypto").randomBytes(32).toString("base64url")'""",
        export("grep '^SERVICE_KEY=' .env | cut -d '=' -f 2-"),
        export("sed -n 's/^SERVICE_KEY=//p' .env.local"),
    ],
)
def test_runtime_values(command):
    assert "no-secrets" not in _rule_ids(command)


@pytest.mark.parametrize(
    "command",
    [
        node(_RANDOM + " + " + repr(_PRIVATE)),
        node(_RANDOM + " || " + repr(_PRIVATE)),
        node(f"{_RANDOM}; const token={_PRIVATE!r}"),
        node(_RANDOM.replace("24", repr(_PRIVATE))),
        node(_RANDOM.replace("crypto", "unverified")),
        node(_RANDOM).replace("const password", "const require = fake; const password"),
        node(_RANDOM).replace("const ", "const = "),
        node(_RANDOM) + " && " + node(repr(_PRIVATE)),
        "echo " + shlex.quote(f"password={_RANDOM}"),
        f"export {_KEY}=" + shlex.quote(_RANDOM),
        export("grep '^SERVICE_KEY=' .env | cut -d= -f2- || echo " + _PRIVATE),
        export("grep '^SERVICE_KEY=' .env | cut -d= -f2- > file"),
        export("sed -n 's/^SERVICE_KEY=/" + _PRIVATE + "/p' .env"),
        export("grep '^SERVICE_KEY=' .env | printf " + _PRIVATE),
        export("grep '^SERVICE_KEY=' .env | cut -d= -f2-") + _PRIVATE,
    ],
)
def test_opaque_or_mixed_assignments_stay_blocked(command):
    assert "no-secrets" in _rule_ids(command)


def test_dynamic_assignment_of_unknown_origin_asks_for_review_without_printing_values():
    from tests.test_shell_semantics import evaluate as evaluate_command

    [issue] = [
        v
        for v in evaluate_command(export("lookup " + _PRIVATE)).violations
        if v.rule_id == "no-secrets"
    ]
    assert "dynamic" in issue.message
    assert "environment-file option" in issue.suggestion
    assert _PRIVATE not in repr(issue)


@pytest.mark.parametrize(
    "command",
    [
        export("grep '^SERVICE_KEY=' - | cut -d= -f2-"),
        export("grep '^SERVICE_KEY=' .env | cut -d= -f2-;"),
        export("grep '^SERVICE_KEY=' .env | cut -d= -f2- < file"),
        export("sed -n 's/^SERVICE_KEY=//p' -"),
    ],
)
def test_non_file_and_redirected_lookups_stay_unverified(command):
    assert "no-secrets" in _rule_ids(command)


@pytest.mark.parametrize(
    "source",
    [
        _PATH + "print(" + _STEM + ")",
        """import pathlib as p; print(p.Path("a").name.lower().replace("a","b"))""",
        """from pathlib import Path as P; print(P("a").suffix.replace(".",""))""",
        """from pathlib import Path; p = Path("a"); print(p.stem.replace("a", "b"))""",
    ],
)
def test_path_text_has_a_definite_string_receiver(source):
    assert not evaluate(python(source))
    assert not evaluate("python - <<'PY'\n" + source + "\nPY")
    assert evaluate(python(source) + " > maintained.txt")


@pytest.mark.parametrize(
    "source",
    [
        _PATH + 'path.replace("other")',
        _PATH + 'path.parent.replace("other")',
        _PATH + 'path.stem.strip().replace("a", open("file", "w"))',
        _PATH + 'path.stem.replace("a", path.replace("out"))',
        _PATH + "path = lookup(); " + _STEM,
        _PATH + "\ndef f(path):\n    return " + _STEM,
        "from other import Path; path = Path('a'); " + _STEM,
        "from pathlib import Path; Path = other; path = Path('a'); " + _STEM,
        "import pathlib; pathlib.Path = fake; path = pathlib.Path('a'); " + _STEM,
        "path = Path('a'); " + _STEM + "; from pathlib import Path",
        "path = unknown(); " + _STEM,
        _PATH + "path.custom().replace('a', 'b')",
        _PATH + "path.stem.unknown().replace('a', 'b')",
        _PATH + _STEM + "; open('x', 'a')",
    ],
)
def test_mutation_and_unknown_receivers_stay_blocked(source):
    assert evaluate(python(source))
    assert evaluate("python - <<'PY'\n" + source + "\nPY")
