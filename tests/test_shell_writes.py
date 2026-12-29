"""File write guards must keep flags and destinations local to each command."""

import json

import pytest

from agentlint.utils.shell import split_operations
from tests.test_awk_writes import evaluate
from tests.test_reliable_evaluation import hook
from tests.test_shell_semantics import _rule_ids

_READ = """python3.14 -I -c 'from pathlib import Path; print(Path("guide.md").read_bytes())'"""
_WRITE = """python3.14 -I -c 'from pathlib import Path; Path("guide.md").write_text("x")'"""
_REVISION = 'test "$(git rev-parse HEAD)" = "fixture"'


@pytest.mark.parametrize("adapter", ["codex", "claude"])
@pytest.mark.parametrize(
    ("command", "reason"),
    [
        (_READ, None),
        (_REVISION, None),
        (_READ + "\n" + _REVISION, None),
        (_REVISION + "\n" + _READ, None),
        (_WRITE, "Confirmed Python file write"),
        (_WRITE + "\n" + _REVISION, "Confirmed Python file write"),
        (_REVISION + "\n" + _WRITE, "Confirmed Python file write"),
        (_READ + '\ntest "$(helper private-marker)" = expected', "command substitution"),
    ],
)
def test_revision_check_and_python_keep_separate_decisions(tmp_path, adapter, command, reason):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, security]\n")
    result = hook(tmp_path, "Bash", {"command": command}, adapter=adapter)
    assert result.exit_code == 0, result.output
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") is bool(reason)
    if reason:
        message = decision["permissionDecisionReason"]
        assert "no-bash-file-write" in message and reason in message
        assert "private-marker" not in result.output
    assert not (tmp_path / "guide.md").exists()


@pytest.mark.parametrize("separator", ["\n", "; ", " && ", " || "])
@pytest.mark.parametrize(
    "check",
    [
        _REVISION,
        'test "$expected" != "$( git\trev-parse  HEAD )"',
        '[ "$(git rev-parse HEAD)" = "$expected" ]',
    ],
)
def test_quoted_head_lookup_preserves_boundaries_for_write_checks_only(separator, check):
    from agentlint.evidence import test_result_is_reliable

    command = check + separator + _READ
    assert not evaluate(command)
    assert split_operations(command) is None
    first, second = split_operations(command, for_writes=True)
    assert (first.source, first.separator, second.source) == (check, separator.strip(" "), _READ)
    assert not test_result_is_reliable(check + " && pytest")


@pytest.mark.parametrize(
    "operation",
    [
        'test "$(git rev-parse HEAD; helper private-marker)" = value',
        'test "$(git rev-parse HEAD > private-marker)" = value',
        'test "$(git rev-parse HEAD | helper private-marker)" = value',
        'test "$(git rev-parse $ref)" = value',
        'test "$(git rev-parse $(helper))" = value',
        'test "$(git -C private-marker rev-parse HEAD)" = value',
        'test "$(git rev-parse HEAD)"suffix = value',
        'test "prefix$(git rev-parse HEAD)" = value',
        'test "$(git rev-parse HEAD)" = "$(helper)"',
        'test "$(git rev-parse HEAD" = value',
        "test $(git rev-parse HEAD) = value",
        'test "`helper private-marker`" = value',
        "test `helper private-marker` = value",
        'echo "$(git rev-parse HEAD)"',
        '"$(git rev-parse HEAD)"',
        'test "$expected" = value > "$(git rev-parse HEAD)"',
    ],
)
def test_ambiguous_lookup_identifies_the_active_substitution_only(operation):
    command = _READ + " # $(ignored)\n  " + operation
    assert split_operations(command, for_writes=True) is None
    [finding] = evaluate(command)
    assert finding.operation == "shell command substitution"
    assert finding.line == 2
    assert "line 2, column" in finding.message
    assert "private-marker" not in str(finding.to_dict())


def test_quoted_text_and_comments_are_not_live_substitutions():
    command = _READ + r"""; echo '$(helper)' "\$(helper)" # $(helper)"""
    assert not evaluate(command)
    [issue] = evaluate(command + '\ntest "$(helper)" = value')
    assert "line 2, column 7" in issue.message
    assert "helper" not in issue.message


def test_arithmetic_is_not_reported_as_a_command_substitution():
    comparison = 'test "$((1 + 1))" = 2'
    assert split_operations(comparison, for_writes=True) is None
    assert not evaluate(comparison)
    assert evaluate(_WRITE + "\n" + comparison)


@pytest.mark.parametrize(
    "command",
    [
        'test "$(helper private-marker)" = expected',
        '[ "$(helper private-marker)" != expected ]',
        'test "$(git rev-parse HEAD > private-marker)" = expected',
        _READ + '\ntest "$(cp input private-marker)" = expected',
        "gcloud run services list; " + _WRITE + '\ntest "$(helper private-marker)" = expected',
        "gcloud run services list; " + _WRITE + '\necho "$(helper private-marker)"',
    ],
)
def test_unsupported_lookup_does_not_borrow_trust_or_infer_a_destination(command):
    [issue] = evaluate(command)
    assert issue.operation == "shell command substitution"
    assert issue.file_path is None and "private-marker" not in str(issue.to_dict())


@pytest.mark.parametrize(
    ("suffix", "target"),
    [
        (" > output.txt", "output.txt"),
        (" 2> config/.env", "config/.env"),
        (" && cp source destination", "destination"),
        ("\ntee /tmp/log maintained.txt", "maintained.txt"),
        ("; printf data >> report.txt", "report.txt"),
    ],
)
def test_revision_comparison_keeps_write_destinations(suffix, target):
    command = _READ + " >/tmp/check\n" + _REVISION + suffix
    [issue] = evaluate(command)
    assert issue.file_path == target
    if target.endswith(".env"):
        assert "no-env-commit" in _rule_ids(command)


@pytest.mark.parametrize(
    "command",
    [
        "sed -n '1p' README.md; wc -l example/.env",
        "sed -n '1,12p' example.txt",
        "sed -n '1,12p' example.txt; rg -i 'sample' example.txt",
        "sed -n '1,12p' example.txt\nrg -i 'sample' example.txt",
        "sed -n '1,12p' example.txt | grep -i 'sample'",
        'export TEST_APP_API_KEY="${APP_API_KEY}"',
        'env APP_API_KEY="$auth" pytest -q',
        "sed -n '1p' README.md; grep -n -i abc docs/README.md | head; ls docs/{a,b}",
        "sed -n '1p' README.md; grep -n -i abc docs/README.md | head",
        "sed -n '1p' example/.env; ls docs/{a,b}",
        "sed -n '/ -i /p' example/.env | wc -l",
        "sed -n '1p' README.md; grep -i abc example/.env; ls \"$dir\"",
        "sed -n '1p' README.md; cp example/.env /tmp/backup",
        "sed -i '' 's/a/b/' /tmp/file; wc -l .env; ls docs/{a,b}",
    ],
)
def test_read_only_operands_cannot_complete_another_commands_write(command):
    assert not _rule_ids(command) & {"no-env-commit", "no-bash-file-write"}


@pytest.mark.parametrize(
    "write",
    [
        "sed -i 's/a/b/' example/.env",
        "sed -ni.bak -e '1p' example/.env /tmp/file",
        "sed --in-place=.bak 's/a/b/' 'a b/.env.local'",
        "sed -i '' 's/a/b/' example/.env > /tmp/log",
        "sed -n 'w example/.env' README.md",
        "sed --in-place --expression='s/a/b/' -- example/.env",
        "sed -i -ne1p example/.env",
        "sed -i -f edits.sed example/.env",
        "sed --in-place '' example/.env",
        "tee -a /tmp/log example/.env",
        "mv -f other example/.env",
        "cp -- example/.env.example 'example/.env'",
        "wc -l README.md 2> 'example/.env'",
    ],
)
def test_writes_survive_brace_arguments_and_scratch_destinations(write):
    command = f"ls docs/{{a,b}}; {write}; grep -i abc /tmp/log"
    assert {"no-env-commit", "no-bash-file-write"} <= _rule_ids(command)
    assert split_operations(command) is None


@pytest.mark.parametrize("copy", ["cp -t lib source", "mv --target-directory=lib source"])
def test_target_directory_flags_are_writes(copy):
    assert "no-bash-file-write" in _rule_ids(copy)


def test_opaque_syntax_stays_conservative_with_literal_targets():
    assert {"no-env-commit", "no-bash-file-write"} <= _rule_ids("sed -i \"$script\" 'example/.env'")
    assert "no-env-commit" not in _rule_ids('sed -i "$script" /tmp/example; wc -l example/.env')


def test_in_place_edit_still_denied_for_regular_files():
    assert "no-bash-file-write" in _rule_ids("sed -i 's/a/b/' example.txt")


@pytest.mark.parametrize("adapter", ["codex", "claude"])
@pytest.mark.parametrize(
    ("command", "deny"),
    [
        ("rg -n 'copy' input.txt", False),
        ("rg -n '^cp ' input.txt", False),
        ("rg -n 'before|^cp |after' input.txt", False),
        (r"rg -n '^trap|^cp |^\s*(if|source|exec|command)|server|^#' input.txt", False),
        ("cp source.txt destination.txt", True),
    ],
)
def test_only_the_executable_can_supply_copy_operands(tmp_path, adapter, command, deny):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, security]\n")
    result = hook(tmp_path, "Bash", {"command": command}, adapter=adapter)
    assert result.exit_code == 0
    decision = json.loads(result.output or "{}").get("hookSpecificOutput", {})
    assert (decision.get("permissionDecision") == "deny") is deny
    assert ("no-bash-file-write" in result.output) is deny


@pytest.mark.parametrize(
    "search",
    [
        "env LC_ALL=C /usr/bin/rg -n '^cp |tee report|^mv ' src/{one,two}",
        "grep -E 'cp src dst|sed -i /text/|tee output' input.txt",
        "rg -e 'cp a b' -e 'mv x y' README.md | head",
        "command rg -F 'cat > example/.env' example/.env",
        "rg -n 'cp file output' input.txt > /tmp/search.log",
    ],
)
def test_literal_patterns_do_not_supply_write_destinations(search):
    assert not _rule_ids(search) & {"no-env-commit", "no-bash-file-write"}


@pytest.mark.parametrize(
    ("command", "target"),
    [
        ("rg '^cp ' input.txt; cp -f -- source.txt 'out file.txt'", "out file.txt"),
        ("rg '^cp ' input.txt && env LANG=C /bin/cp -t src a b", "src"),
        ("rg 'cp a b' README.md > result.txt", "result.txt"),
        ("rg 'cp a b' README.md | tee results.log", "results.log"),
        ("rg 'cp a b' README.md\nmv /tmp/source target", "target"),
        ("rg 'cp a b' README.md; cp src .env", ".env"),
    ],
)
def test_search_data_does_not_exempt_real_writes(command, target):
    [issue] = evaluate(command)
    assert issue.file_path == target


@pytest.mark.parametrize(
    "command",
    [
        "sh -c 'cp source destination'",
        "rg --pre 'cp source destination' pattern docs",
        "rg --hostname-bin='cp source destination' pattern docs",
        'rg "$(cp source destination)" docs',
        "rg 'cp source destination' docs | xargs cp file destination",
    ],
)
def test_opaque_or_executable_inputs_keep_conservative_checks(command):
    assert evaluate(command)


@pytest.mark.parametrize("adapter", ["codex", "claude"])
@pytest.mark.parametrize(
    ("command", "deny"),
    [
        ("java -cp . -version", False),
        ("java -classpath . -version", False),
        ("java --class-path . -version", False),
        ("env LANG=C /opt/bin/java -cp 'lib with spaces:classes' App", False),
        ("java -cp . -version > output.txt", True),
        ("java -cp lib Main && cp source.txt output.txt", True),
        ("cp source.txt output.txt", True),
        ("awk '{print $1, length($2)>0}' input", True),
        ("awk '{print $1, (length($2)>0)}' input", False),
        ("awk '{print $1 > \"output.txt\"}' input", True),
        ('test "link" = "file.txt"', False),
        ('test "$(readlink link)" = "file.txt"', False),
        ('[ "$(readlink -- ./links/current)" != "old" ]', False),
        ('test "$(readlink link)" = file.txt; cp a b', True),
        ('test "$(readlink link)" = file.txt > output.txt', True),
        ('test "$(helper link)" = file.txt', True),
    ],
)
def test_launcher_options_and_literal_comparisons(tmp_path, adapter, command, deny):
    (tmp_path / "agentlint.yml").write_text("packs: [universal, quality, security]\n")
    run = hook(tmp_path, "Bash", {"command": command}, adapter=adapter)
    assert run.exit_code == 0
    response = json.loads(run.output or "{}").get("hookSpecificOutput", {})
    assert (response.get("permissionDecision") == "deny") is deny, run.output
    if deny:
        assert "no-bash-file-write" in response["permissionDecisionReason"]
    assert not (tmp_path / "output.txt").exists()


@pytest.mark.parametrize(
    "lookup",
    [
        "readlink link; other",
        "readlink link | other",
        "readlink link > private-marker",
        "readlink $(helper)",
        "readlink $link",
        "readlink *",
        "readlink --unknown link",
        "readlink one two",
        "readlink",
        "other readlink link",
    ],
)
def test_dynamic_or_compound_readlink_stays_opaque(lookup):
    [issue] = evaluate(f'java -cp lib Main\ntest "$({lookup})" = expected')
    assert issue.operation == "shell command substitution" and issue.line == 2
    assert "column 7" in issue.message and "private-marker" not in str(issue.to_dict())


def test_readlink_only_in_a_quoted_predicate_operand():
    from agentlint.evidence import test_result_is_reliable

    word = '"$(readlink ./link)"'
    check = f"test {word} = expected"
    assert not evaluate(check)
    assert split_operations(check) is None
    assert not test_result_is_reliable(check + " && pytest")
    for raw in (
        f"test {word}suffix = expected",
        f"test x = y > {word}",
        "test $(readlink link) = expected",
    ):
        [issue] = evaluate(raw)
        assert issue.operation == "shell command substitution"
    assert "no-env-commit" not in _rule_ids("java -cp classes .env")
    assert {"no-env-commit", "no-bash-file-write"} <= _rule_ids(check + "; /bin/cp source .env")
