"""Commands here are text for the rules. Never resolve variables or run substitutions."""

import json

import pytest

from agentlint.utils.shell import split_operations
from tests.test_shell_semantics import evaluate

_FIELD = "TEST_API_KEY"
_SAMPLE = "example-value-42978"
_PATTERN = "grep -E '^    [0-9]+ => [+-.0-9]+$' | awk '{print $3}'"


def test_empty_export_has_no_secret_value():
    assert not evaluate(f"export {_FIELD}=").is_blocking


@pytest.mark.parametrize("prefix", ["env ", "export ", ""])
@pytest.mark.parametrize(
    "reference",
    [
        '"$LOCAL_TEST_KEY"',
        '"${LOCAL_TEST_KEY}"',
        '"$(cat /tmp/sample.key)"',
        '"$(cat "$HOME/.config/app/test-key")"',
        '"$(< "$HOME/fixtures/key")"',
        '"$(printenv LOCAL_TEST_KEY)"',
        "$(security find-generic-password -s example -w)",
        '"$(op read op://example/item/value)"',
    ],
)
def test_runtime_credential_lookup_is_not_a_literal(prefix, reference, monkeypatch):
    monkeypatch.setenv("LOCAL_TEST_KEY", _SAMPLE)
    result = evaluate(f"{prefix}{_FIELD}={reference} pytest -q")
    assert not result.is_blocking
    assert _SAMPLE not in repr(result.violations)


@pytest.mark.parametrize(
    "value",
    [
        "VALUE",
        '"VALUE"',
        "'VALUE'",
        '"$(echo VALUE)"',
        '"$(echo "VALUE")"',
        '"$(printf %s VALUE)"',
        '"$(cat file; echo VALUE)"',
        '"$(cat $(echo VALUE))"',
        '$(cat "$(echo VALUE)")',
        '"$(cat "$(echo VALUE)")"',
        '"$(< file; echo VALUE)"',
        '"$(cat file > output)"',
        '"$(security add-generic-password -w VALUE)"',
        '"$(printenv X || echo VALUE)"',
        '"${MISSING:-VALUE}"',
        "${MISSING:=VALUE}",
        '"${REF}VALUE"',
        '"$LOCAL_TEST_KEY"VALUE',
        '"$(cat file)"VALUE',
        '"$(cat file)" env OTHER_PASSWORD="VALUE"',
    ],
)
def test_sensitive_assignment_finds_literals_without_printing_them(value):
    command = f"env {_FIELD}={value.replace('VALUE', _SAMPLE)} pytest -q"
    result = evaluate(command)
    assert result.is_blocking
    assert any(v.rule_id == "no-secrets" for v in result.violations)
    assert _SAMPLE not in json.dumps([v.to_dict() for v in result.violations])


def test_substitution_preserves_independent_credential_checks():
    from agentlint.models import HookEvent, RuleContext
    from agentlint.packs.universal.no_secrets import NoSecrets

    context = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Bash",
        tool_input={"command": f'{_FIELD}="$(cat /tmp/marker_{_SAMPLE})"'},
        project_dir="/project",
        config={"no-secrets": {"extra_prefixes": ["marker_"]}},
    )
    [finding] = NoSecrets().evaluate(context)
    assert "prefix" in finding.message and _SAMPLE not in str(finding.to_dict())


@pytest.mark.parametrize("source", ["", "cat list | ", 'cat "$input" | ', "cat ${input} | "])
def test_pattern_and_pipeline_boundaries(source):
    read = source + _PATTERN
    assert not evaluate(read).is_blocking
    if "$" in source:
        assert split_operations(read) is None  # No broader read exemption or evidence.
    write = evaluate(read + " > 'report file'")
    [denial] = [v for v in write.violations if v.rule_id == "no-bash-file-write"]
    assert denial.operation == "shell output redirect" and denial.file_path == "report file"
    assert {"no-bash-file-write", "no-env-commit"} <= {
        v.rule_id for v in evaluate(read + " >> config/.env").violations
    }


@pytest.mark.parametrize(
    "command",
    [
        'cat "$in" | awk \'{print $3 > "output"}\'',
        'cat "$(echo sample > output)" | ' + _PATTERN,
        'cat "${in:-$(echo data > output)}" | ' + _PATTERN,
        'cat "$input" | ' + _PATTERN + ' > "$destination"',
        'cat "$input" | ' + _PATTERN + " | tee result.txt",
    ],
)
def test_real_nested_and_external_writes_stay_blocked(command):
    assert "no-bash-file-write" in {v.rule_id for v in evaluate(command).violations}


@pytest.mark.parametrize(
    "command",
    [
        "cat # <<'EOF'\necho changed > maintained.py\nEOF",
        "tee maintained.py <<'DATA'\ntext\nDATA",
        "python3 - <<'PY'\nprint(1)\nPY\necho x > file\nPY",
        "python3 - <<'PY' > /tmp/out\nopen(path, 'w')\nPY",
        "python3 - <<'PY'\nopen(path, 'w')\nPY\n",
        "python3 - <<'PY'\nprint(1)\nPY\npython3 - <<'PY'\nopen(path, 'w')\nPY",
    ],
)
def test_literal_stdin_cannot_cover_another_operation(command):
    assert "no-bash-file-write" in {v.rule_id for v in evaluate(command).violations}


_READ = "import json\nfrom pathlib import Path\nprint(len(json.loads(Path('cases').read_text())))"


@pytest.mark.parametrize(
    "binary", ["python3", "python3 -", "python3 -I -", "/usr/bin/python3 -B -u"]
)
@pytest.mark.parametrize("quote", ["'", '"'])
def test_quoted_python_stdin_uses_the_same_analysis_as_command_line(binary, quote):
    header = f"{binary} <<{quote}PY{quote}\n"
    assert not evaluate(header + _READ + "\nPY\n").is_blocking
    for program, expected in [
        ("open(name, 'w')", "Confirmed Python file write"),
        ("open(name, mode)", "Cannot classify Python operation"),
    ]:
        result = evaluate(header + program + "\nPY")
        [finding] = [v for v in result.violations if v.rule_id == "no-bash-file-write"]
        assert expected in finding.message and "open" in finding.operation
        assert "quote its delimiter" not in finding.suggestion


@pytest.mark.parametrize(
    ("header", "target"),
    [
        ("python3 -I - <<'PY' > maintained.py", "maintained.py"),
        ("python3 > maintained.py <<'PY'", "maintained.py"),
        ("python3 -I - <<PY", None),
        ("python3 -X unknown - <<'PY'", None),
    ],
)
def test_unclassified_input_and_actual_redirects_are_different(header, target):
    result = evaluate(header + "\n" + _READ + "\nPY")
    [finding] = [v for v in result.violations if v.rule_id == "no-bash-file-write"]
    if target:
        assert finding.operation == "shell output redirect" and finding.file_path == target
    else:
        assert "Cannot classify" in finding.message
        assert ("unquoted" in finding.message) == ("'" not in header)
        assert ("quote its delimiter" in finding.suggestion) == ("'" not in header)
