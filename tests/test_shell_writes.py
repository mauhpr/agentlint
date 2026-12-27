"""File write guards must keep flags and destinations local to each command."""

import json

import pytest

from agentlint.utils.shell import split_operations
from tests.test_awk_writes import evaluate
from tests.test_reliable_evaluation import hook
from tests.test_shell_semantics import _rule_ids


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
