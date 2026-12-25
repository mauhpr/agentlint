"""A diagnostic to another descriptor is independent of any actual file target."""

import pytest

from tests.test_awk_writes import evaluate


@pytest.mark.parametrize(
    "command",
    [
        "echo 'bad input' >&2; exit 1",
        'if [ -L "$SCRATCH_ROOT" ]; then echo "unsafe scratch directory" >&2; exit 1; fi;',
        "echo warning >& 2",
        "printf '%s' warning 1>&2",
        "cat report >&2",
        "echo warning >&-",
        "echo warning 2>&1 | head",
        "printf 'ok' >/dev/null 2>&1",
        "echo 'warning' >&2 && printf '%s' ok > /tmp/only.log",
        "echo 'literal > output' >&2",
        "grep -nE '^(<<<<<<<|=======|>>>>>>>)' merge.txt",
        "grep -F '>>' example.txt",
    ],
)
def test_descriptor_diagnostics_and_quoted_reads(command):
    assert not evaluate(command)


@pytest.mark.parametrize(
    "command",
    [
        "echo 'bad input' >&2; printf 'data' > result.tsv",
        'if [ -L "$SCRATCH_ROOT" ]; then echo bad >&2; echo bad > result.tsv; exit 1; fi;',
        "echo warn >&2 > result.tsv",
        "printf data > result.tsv 2>&1",
        "printf result >&report.tsv",
        "printf result >&2notes",
        "echo data >2",
        "echo data 2>errors.txt",
        "echo data >> report",
        "echo warning >&2; cp in result.tsv",
        "awk 'NR > 1 {print $1}' report.tsv 2>errors.txt",
    ],
)
def test_mixed_redirects_still_deny_writes(command):
    [issue] = evaluate(command)
    assert issue.rule_id == "no-bash-file-write" and issue.severity.is_blocking


@pytest.mark.parametrize("prefix", ["echo data >&2", "awk 'NR>1 {print $1}' input", "cat README"])
def test_clobber_override_is_a_file_destination(prefix):
    from agentlint.packs.universal.no_env_commit import NoEnvCommit

    for issue in (
        evaluate(prefix + " >| example/.env"),
        evaluate(prefix + " >| example/.env", NoEnvCommit),
    ):
        assert len(issue) == 1 and issue[0].file_path == "example/.env"
