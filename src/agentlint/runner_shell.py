"""Literal shell operations and outcome ownership for test evidence."""

from __future__ import annotations

import re
import shlex
from dataclasses import replace

from agentlint.utils.shell import (
    VARIABLE_REF,
    Operation,
    invocation_words,
    split_operations,
)

# Only a literal, immediate capture followed by optional log display and
# exit with that same variable preserves the runner's status. Other shell
# programs stay on the ordinary, conservative parser.
_END = r"(?:;[ \t]*\n?|\n)[ \t]*"
_LOG_PATH = rf"""(?:[\w./-]+|'[\w ./-]+'|"(?:[\w ./-]+|{VARIABLE_REF.pattern})")"""
_SAVED_EXIT = re.compile(
    _END
    # The shell rewrites $_ after every command, including tail.
    + r"(?P<name>(?!_=)[a-z_][a-zA-Z0-9_]*|RC|STATUS|CODE|EXIT_CODE|TEST_STATUS)"
    + r'=(?:"\$\?"|\$\?)'
    + _END
    + r"(?:(?:/usr/bin/)?tail(?:[ \t]+-(?:n[ \t]*)?\d+)?[ \t]+"
    + rf"(?P<tail>{_LOG_PATH})"
    + _END
    + r')?exit[ \t]+(?P<quote>"?)\$(?:(?P=name)|\{(?P=name)\})(?P=quote)[ \t]*;?\Z'
)
_LOG_VARIABLE = re.compile(
    r'[ \t]+(?:[12]?>>?|&>>?)[ \t]*"' + VARIABLE_REF.pattern + r'"(?:[ \t]+2>&1)?\Z'
)
_GROUP_LOG = re.compile(r"(?:[12]?>>?|&>>?)[ \t]*" + _LOG_PATH + r"(?:[ \t]+2>&1)?")
_SETUP = re.compile(
    r"(?:export[ \t]+)?[A-Za-z_]\w*=[\w./$-]+(?:[ \t]+[A-Za-z_]\w*=[\w./$-]+)*[ \t]*[;\n][ \t]*"
)


def _with_literal_setup(source: str) -> list[Operation] | None:
    """Recognize a path prefix such as d=/tmp/check; export TMPDIR=$d/tmp.

    No environment lookup or expansion in the command, options, or redirect.
    Require a literal value earlier in this same invocation for each reference.
    """
    defined = set()
    prefix = []
    offset = 0
    while match := _SETUP.match(source, offset):
        text = match[0].rstrip(" \t;\n")
        words = text.split()
        values = words[1:] if words[0] == "export" else words
        keys = set()
        for word in values:
            name, value = word.split("=", 1)
            if "$" in value:
                ref, _, suffix = value.partition("/")
                if not ref.startswith("$") or ref[1:] not in defined or "$" in suffix:
                    return None
            keys.add(name)
        defined.update(keys)
        prefix.append(Operation(tuple(words), source=text, separator=";"))
        offset = match.end()
    rest = split_operations(source[offset:]) if prefix else None
    return prefix + rest if rest else None


def summary_source(command: str, operations: list[Operation]) -> bool:
    """Link text-only activity to one runner, with optional setup and its own log."""
    for op in operations[:-1]:
        if op.redirects:
            return False
        if op.binary == "cd" and op.separator == "&&":
            continue
        args = op.words[1:] if op.binary in {"export", "unset"} else op.words
        if not args or not all(
            re.fullmatch(
                r"[A-Za-z_]\w*" if op.binary == "unset" else r"[A-Za-z_]\w*=[\w.$/-]+", arg
            )
            for arg in args
        ):
            return False
    runner = operations[-1]
    if not runner.redirects:
        return "$?" not in command
    saved = _SAVED_EXIT.search(command.strip())
    if not saved or not saved["tail"]:
        return False
    target = shlex.split(saved["tail"])[0]
    return runner.redirects in (((">", target),), ((">", target), ("2>&", "1")))


def _group_body(source: str) -> str:
    """Unwrap one complete group with only optional output logging.

    The body still goes through the strict runner parser. File-guard tokenization
    accepts more syntax and cannot establish what the shell actually executed.
    """
    if not source.startswith(("(", "{")):
        return source
    braces = source[0] == "{"
    body, closing, rest = source[1:].rpartition("}" if braces else ")")
    if not closing or (rest.strip() and not _GROUP_LOG.fullmatch(rest.strip())):
        return source
    if braces:
        body = body.rstrip(" \t")
        if not body[:1].isspace() or not body.endswith((";", "\n")):
            return source
        body = body[:-1]
    return body.strip()


def runner_operations(command: str, suites=()) -> list[Operation] | None:
    """Use the same literal invocation for discovery, attribution and receipts."""
    source = command.strip()
    operations = split_operations(source)
    if operations is None:
        if saved := _SAVED_EXIT.search(source):
            source = source[: saved.start()].rstrip()
        # A quoted log path is data. No expansion in a command name, option
        # or test selector is accepted as evidence.
        source = _group_body(_LOG_VARIABLE.sub("", source))
        operations = split_operations(source) if source != command.strip() else None
        if operations is None:
            operations = _with_literal_setup(source)
        if not operations or not source.endswith(operations[-1].source):
            return None
    if not operations or len(operations) != 1:
        return operations
    op = operations[0]
    # A shell can wrap a literal test, including a directory change. Keep
    # the outer spelling so it cannot impersonate an exact project command.
    words = invocation_words(list(op.words)) or []
    if (
        len(words) == 3
        and words[0].rsplit("/", 1)[-1] in {"sh", "bash", "zsh"}
        and words[1] in {"-c", "-lc"}
    ):
        if any(word.startswith("PYTEST_ADDOPTS=") for word in op.words[:-3]):
            return None
        inner = split_operations(words[2])
        if (
            not inner
            or op.separator != "\n"
            or any("<" in operator for operator, _ in op.redirects)
            or any(step.binary != "cd" or step.separator != "&&" for step in inner[:-1])
            or inner[-1].separator != "\n"
        ):
            return None
        return [
            *inner[:-1],
            replace(inner[-1], source=op.source, redirects=inner[-1].redirects + op.redirects),
        ]
    if not suites:
        return operations
    # Bind the configured command to the tested argv, never to a filter,
    # another command, a changed stdin, or the path of a log file.
    if (
        op.source == source
        and op.redirects
        and all(
            re.fullmatch(r"(?:[12]?>>?|&>>?|2>&)", operator)
            and (operator != "2>&" or target == "1")
            for operator, target in op.redirects
        )
    ):
        for suite in suites:
            exact = suite["command"]
            if source.startswith(exact) and tuple(shlex.split(exact)) == op.words:
                return [replace(op, source=exact)]
    return operations


def observed_group(command: str, suites=()) -> list[Operation] | None:
    """Locate the first literal shell group for diagnostics only.

    A following command or ambiguous redirect makes ownership of the host
    result uncertain. Never use this parser for receipts or project selection.
    """
    source = command.strip()
    if not source.startswith(("(", "{")):
        return None
    closing = ")" if source.startswith("(") else "}"
    body, sep, rest = source.partition(closing)
    if not sep or not rest.strip() or not re.match(r"^[ \t]*(?:\n|[;|&<>]|[12]>)", rest):
        return None
    group = body + sep
    if _group_body(group) == group:
        return None
    return runner_operations(group, suites)


def shell_reliable(operations: list[Operation], runners: list[str | None]) -> bool:
    """Whether the shell's exit status can stand for the recognized test run.

    Recognizing a runner is weaker than observing its result. Background jobs,
    failure recovery, and later independent commands can hide failure. Pipelines
    qualify only after a literal, successful `set -o pipefail &&` in this call.
    """
    if sum(bool(r) for r in runners) != 1 or any(op.separator in {"&", "||"} for op in operations):
        return False
    if any(
        word.startswith(("PYTEST_ADDOPTS=", "MAKEFLAGS=", "npm_config_ignore_scripts="))
        for op in operations
        for word in op.words
    ):
        return False
    pipefail = False
    test_index = None
    for index, op in enumerate(operations):
        words = list(op.words)
        # An earlier command can return success without ever reaching the
        # runner. A group preserves that status just like a command list.
        prefix = invocation_words(words) or words
        binary = prefix[0].rsplit("/", 1)[-1]
        if binary in {
            "eval",
            "source",
            ".",
            "exit",
            "return",
            "exec",
            "builtin",
            "break",
            "continue",
        }:
            return False
        if binary == "set" and any(
            arg == "noexec" or (arg.startswith("-") and "n" in arg) for arg in prefix[1:]
        ):
            return False
        if op.binary == "set" and len(words) == 3 and words[2] == "pipefail":
            flag = words[1]
            if flag.startswith("+") and "o" in flag:
                pipefail = False
            elif flag.startswith("-") and flag.endswith("o"):
                pipefail = op.separator == "&&"
        if runners[index]:
            test_index = index
            break
    assert test_index is not None
    if test_index and operations[test_index - 1].separator == "|":
        return False
    for index in range(test_index, len(operations)):
        separator = operations[index].separator
        if separator == "|" and not pipefail:
            return False
        if index < len(operations) - 1 and separator not in {"&&", "|"}:
            return False
        # A later set could disable pipefail before a later pipeline.
        if index > test_index and operations[index].binary == "set":
            return False
    return True
