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


def test_unsupported_programs_keep_fallback():
    for command in ("awk -f program.awk input", "awk", "awk '{print (x}'", "awk '{system(cmd)}'"):
        [operation] = split_operations(command, for_writes=True)
        assert write_operands(operation) is None
    assert evaluate("""awk -e '{print > "dest.txt"}' input""")
    assert not evaluate("""awk '{print > "generated.tsv"}' input""", allow_paths=["generated.tsv"])
