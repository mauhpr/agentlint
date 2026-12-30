"""Synthetic AWK inputs only. No command or program under test is executed."""

from __future__ import annotations

import pytest

from agentlint.models import HookEvent, RuleContext
from agentlint.packs.security.no_bash_file_write import NoBashFileWrite
from agentlint.packs.universal.no_env_commit import NoEnvCommit
from agentlint.utils.shell import split_operations
from agentlint.utils.shell_writes import write_operands


def evaluate(command, rule=NoBashFileWrite, **config):
    ctx = RuleContext(
        event=HookEvent.PRE_TOOL_USE,
        tool_name="Bash",
        tool_input={"command": command},
        project_dir="/project",
        config={rule.id: config},
    )
    return rule().evaluate(ctx)


@pytest.mark.parametrize(
    "command",
    [
        "awk 'NR > 1 {print $1}' report.tsv",
        "awk '{if ($2 > 0) print $1}' report.tsv",
        "awk '{if (NR >= 2 && $2 > $3) print $1}' report.tsv",
        "awk '{print ($1 > $2)}' report.tsv",
        "awk -F '\\t' -v min=2 '$2 > min {print $1}' report.tsv",
        "/usr/bin/awk -F, -vmin=2 -- '$2>min {print $1}' report.csv",
        "awk 'NR>1 { print ($1 > $2 ? $1 : $2) }' report.tsv | head",
        """awk 'BEGIN { print " > example/.env" }'""",
        """awk '{ printf "%s > %s", $1, $2 }' input""",
        """awk '{print $1; if ($2 > 0) print $2}' input""",
        """awk '{print $1} # print > "file"\\n' input""",
        """awk 'NR>0 {print $1 > "/dev/null"}' input""",
        "awk 'NR > 1 {print $1}' report.tsv 2>/dev/null",
        "env LC_ALL=C awk '$2 >= 1 {print $1}' example/.env; wc -l example/.env",
        "awk 'NR > 1 {print $2 / 10}' input",
        "awk '$1 ~ /foo/ && NR > 1 {print $1}' input",
        "awk 'NR>1 && /x/' input",
        "cat input | awk 'NR>1&&/x/'",
        "awk 'NR>1 && !/x/' input",
        "awk 'NR>1 || (/x/ && !/y/)' input",
        r"awk 'NR>1 && /a\/b[>#]/ {print $2 / 10}' input",
        "awk 'NR>1 && /[^/]+/ {print $1}' input",
        """awk 'NR>1 && !/^skip/ && $2=="ready" {n++} END {print n+0}' input""",
        r"""awk 'NR>1 && /print > "example\/.env"/' example/.env""",
        "awk 'NR>1 && /x/ {print $1, (length($2)>0)}' input",
    ],
)
def test_comparisons_are_not_writes(command):
    assert not evaluate(command)
    assert not evaluate(command, NoEnvCommit)


@pytest.mark.parametrize(
    "command,path",
    [
        ("awk 'NR > 1 {print $1}' report.tsv > summary.tsv", "summary.tsv"),
        ("awk 'NR > 1 {print $1}' report.tsv >> summary.tsv", "summary.tsv"),
        ("""awk '{print $1 > "summary.tsv"}' report.tsv""", "summary.tsv"),
        ("""awk '{if ($1 > 0) printf "%s", $1 >> "summary.tsv"}' report.tsv""", "summary.tsv"),
        ("""awk 'NR > 1 {print ($1 > $2) > "report out"}' input""", "report out"),
        ("""awk '{print > output}' report.tsv""", "<computed AWK output>"),
        ("""awk '{print $1 > "/tmp/" name}' input""", "<computed AWK output>"),
        ("""awk '{print > "/dev/null"; print $1 > "app.py"}' input""", "app.py"),
        ("""awk '{print $1 > "app.py"}' input > /tmp/report""", "app.py"),
        ("""awk 'NR > 1 {print $1}' input; printf ok > main.py""", "main.py"),
        ("""awk '{print $1 > "example/.env"}' input""", "example/.env"),
        ("""awk 'NR>1 {print $1}' input > example/.env""", "example/.env"),
    ],
)
def test_awk_and_shell_destinations_are_independent(command, path):
    [issue] = evaluate(command)
    assert issue.file_path == path and issue.severity.is_blocking
    if path.endswith(".env"):
        [env] = evaluate(command, NoEnvCommit)
        assert env.file_path == path


@pytest.mark.parametrize(
    "program,path",
    [
        ('NR>1 && /x/ {print > "out.txt"}', "out.txt"),
        ('NR>1&&!/x/ {printf "%s", $1 >> "example/.env"}', "example/.env"),
        ('NR>1 || /x/ {print $1 / 2 > "average.txt"}', "average.txt"),
        ('NR>1 && /x/ {print /#/ > "flag.txt"}', "flag.txt"),
        ('NR>1 && /[/#]/ {print > "out.txt"}', "out.txt"),
        ('NR>1 && /[[:alpha:]/#]/ {print >> "log.txt"}', "log.txt"),
        ('NR>1 && /[]/#]/ {print > "result.txt"}', "result.txt"),
        ("NR>1 && /x/ {print $1, length($2)>0}", "<computed AWK output>"),
        ("NR>1 && /x/ {print > dest}", "<computed AWK output>"),
        ('NR>1 && /x/ {print x / y > "ratio"; print a / b}', "ratio"),
    ],
)
def test_regex_filters_preserve_the_actual_output(program: str, path: str) -> None:
    command = f"cat input | awk '{program}'"
    [issue] = evaluate(command)
    assert issue.severity.is_blocking
    assert (issue.operation, issue.file_path) == ("awk output", path)
    if path.endswith(".env"):
        [env] = evaluate(command, NoEnvCommit)
        assert env.file_path == path


@pytest.mark.parametrize("launcher", ["env LC_ALL=C awk", "/usr/bin/env /usr/bin/awk -F,"])
def test_piped_env_filter_is_only_resolved_for_file_checks(launcher: str) -> None:
    command = f"cat input | {launcher} 'NR>1 && !/^skip/'"
    assert split_operations(command) is None
    assert not evaluate(command)
    assert not evaluate(command + " | head")
    [redirect] = evaluate(command + " >> log.txt")
    assert (redirect.operation, redirect.file_path) == ("shell output redirect", "log.txt")
    write = f"""cat input | {launcher} 'NR>1 && /x/ {{print $1 > "example/.env"}}'"""
    [issue] = evaluate(write)
    assert (issue.operation, issue.file_path) == ("awk output", "example/.env")
    [env] = evaluate(write, NoEnvCommit)
    assert env.file_path == "example/.env"


@pytest.mark.parametrize(
    "sink",
    [
        "env",
        "env -S awk",
        "env LC_ALL=C sh",
        "env LC_ALL=C python3",
        "env $runner 'NR>1 && /x/'",
        "env awk -f -",
        "env awk --",
        """env gawk '@include "other.awk"'""",
        'env awk "$program"',
        "env awk '{system($0)}'",
        "env awk '{print | cmd}'",
        "env awk '{ $0 | getline result }'",
        "(env LC_ALL=C awk -f -)",
    ],
)
def test_unknown_piped_programs_stay_opaque(sink: str) -> None:
    assert split_operations(f"cat input | {sink}", for_writes=True) is None


def test_unsupported_programs_keep_fallback():
    for command in (
        "awk -f program.awk input",
        "awk",
        "awk '{print (x}'",
        "awk '{system(cmd)}'",
        "awk 'NR>1 && /unterminated' input",
        "awk 'NR>1 && /[abc/' input",
        """awk '{print "unfinished}' input""",
        "awk 'NR>1 && /x/ {system(cmd)}' input",
        "awk 'NR>1 && /x/ {print | cmd}' input",
    ):
        [operation] = split_operations(command, for_writes=True)
        assert write_operands(operation) is None
    assert evaluate("""awk -e '{print > "dest.txt"}' input""")
    assert not evaluate("""awk '{print > "generated.tsv"}' input""", allow_paths=["generated.tsv"])
