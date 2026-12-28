"""Literal test runner and argument recognition, independent of shell outcome."""

from __future__ import annotations

import re
import shlex
from dataclasses import replace

from agentlint.utils.shell import VARIABLE_REF, Operation, split_operations, unwrap_simple_command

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
    + _LOG_PATH
    + _END
    + r')?exit[ \t]+(?P<quote>"?)\$(?:(?P=name)|\{(?P=name)\})(?P=quote)[ \t]*;?\Z'
)
_LOG_VARIABLE = re.compile(
    r'[ \t]+(?:[12]?>>?|&>>?)[ \t]*"' + VARIABLE_REF.pattern + r'"(?:[ \t]+2>&1)?\Z'
)
_GROUP_LOG = re.compile(r"(?:[12]?>>?|&>>?)[ \t]*" + _LOG_PATH + r"(?:[ \t]+2>&1)?")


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
        if not saved and source == command.strip():
            return None
        operations = split_operations(source)
        if not operations or not source.endswith(operations[-1].source):
            return None
    if not operations or len(operations) != 1 or not suites:
        return operations
    op = operations[0]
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


_RUN_WRAPPERS = {
    ("uv", "run"),
    ("poetry", "run"),
    ("pipenv", "run"),
    ("pdm", "run"),
    ("rye", "run"),
    ("hatch", "run"),
    ("npx",),
    ("pnpm", "exec"),
    ("yarn", "exec"),
    ("bunx",),
}
# Wrapper and package-manager options that consume the following argument.
_VALUE_OPTIONS = {
    "--prefix",
    "--cwd",
    "--dir",
    "-C",
    "--workspace",
    "-w",
    "--filter",
    "--package",
    "--userconfig",
    "--registry",
    "--loglevel",
    "--with",
    "--extra",
    "--group",
    "--python",
    "-p",
    "--directory",
    "--project",
    "--env-file",
}


def _skip_options(words: list[str]) -> list[str]:
    args = list(words)
    while args and args[0].startswith("-"):
        option = args.pop(0)
        if option == "--":
            break
        if option in _VALUE_OPTIONS and args:
            args.pop(0)
    return args


def _strip_wrappers(words: list[str]) -> list[str]:
    words = unwrap_simple_command(words) or words
    for wrapper in _RUN_WRAPPERS:
        if tuple(words[: len(wrapper)]) == wrapper:
            return _skip_options(words[len(wrapper) :])
    return words


_DIRECTORY_OPTIONS = {
    "uv": {"--directory"},
    "npm": {"--prefix"},
    "yarn": {"--cwd"},
    "pnpm": {"--dir", "-C"},
    "swift": {"--package-path"},
    "gradle": {"-p", "--project-dir"},
    "gradlew": {"-p", "--project-dir"},
    "make": {"-C", "--directory"},
}


def runner_directory(binary: str, args: list[str]) -> str | None:
    """Return '.' for no override and None for an ambiguous directory selection."""
    options = _DIRECTORY_OPTIONS.get(binary)
    if not options:
        return "."
    if binary == "uv" and args[:1] == ["run"]:
        # Arguments following the wrapped executable belong to that executable.
        args = args[1:]
        args = args[: len(args) - len(_skip_options(args))]
    directory = None
    words = iter(args)
    for word in words:
        if word == "--":
            break
        option, equals, value = word.partition("=")
        if option in options:
            if directory is not None:
                return None
            directory = value if equals else next(words, "")
            if not directory or directory.startswith("-"):
                return None
    return directory or "."


_NON_EXECUTION = {
    "--collect-only",
    "--co",
    "--collectonly",
    "--dry-run",
    "--dryrun",
    "--test-dry-run",
    "--list",
    "--list-tests",
    "--listTests",
    "--showConfig",
    "--help",
    "--version",
    "--no-run",
    "--showBuildSettings",
    "-showBuildSettings",
    "--plan",
    "--if-present",
    "--ignore-scripts",
    "--list-only",
    "--show-only",
    "--fixtures",
    "--fixtures-per-test",
    "--setup-only",
    "--setup-plan",
    "--markers",
    "--trace-config",
    "--completion",
    "-h",
    "-V",
    "-dry-run",
    "-list",
    "-enumerate-tests",
}
GRADLE_TEST_TASK = re.compile(
    r"(?:test(?:[A-Z]\w*UnitTest)?|connected(?:[A-Z]\w*)?AndroidTest|connectedCheck)"
)
_ADB = re.compile(r"^(?:(?:-[de]|-(?:s|t|H|P|L) [^ ]+) )*shell am instrument(?: |$)")


def _positionals(args: list[str], value_options: set[str]):
    """Skip option arguments that may look like build actions."""
    values = iter(args)
    for arg in values:
        if arg in value_options:
            next(values, None)
        elif not arg.startswith("-"):
            yield arg


def selection_limit(words: list[str]) -> str | None:
    """Identify options that list or narrow tests, independently of a suite's exit code."""
    if any(w.split("=", 1)[0] in _NON_EXECUTION for w in words):
        return "not_executed"
    args = _strip_wrappers(words)
    if not args:
        return None
    binary = args[0].rsplit("/", 1)[-1]
    if binary == "swift" and args[1:3] == ["test", "list"]:
        return "not_executed"
    flags = {arg.split("=", 1)[0].split(":", 1)[0] for arg in args[1:]}
    if flags & {
        "--tests",
        "--test-name-pattern",
        "--test-skip-pattern",
        "--grep",
        "--grep-invert",
        "-only-testing",
        "-skip-testing",
        "--deselect",
        "--last-failed",
        "--lf",
        "--testPathPattern",
        "--testNamePattern",
        "--shard",
        "--only-changed",
    }:
        return "filtered"
    if binary in {"swift", "vitest", "cargo"} and flags & {"--filter", "--skip"}:
        return "filtered"
    module = args[1:3] == ["-m", "pytest"]
    if (binary in {"pytest", "py.test"} or module) and any(
        w.startswith(("-k", "-m")) for w in args[3 if module else 1 :]
    ):
        return "filtered"
    return None


def identify_runner(words: list[str], commands: tuple[str, ...] = ()) -> str | None:
    """Identify actual test invocations. No shell text or substring matching."""
    if any(w.split("=", 1)[0] in _NON_EXECUTION for w in words):
        return None
    words = _strip_wrappers(words)
    if not words:
        return None
    binary = words[0].rsplit("/", 1)[-1]
    args = words[1:]
    if binary in {"echo", "printf", "cat", "true", "false"}:
        return None
    if binary == "adb" and _ADB.match(" ".join(args)):
        if any(
            args[i : i + 3] in (["-e", "log", "true"], ["-e", "listTestsForOrchestrator", "true"])
            for i in range(len(args))
        ):
            return None
        return "instrumentation"
    if binary in {"gradle", "gradlew"}:
        if "-m" in args or any(a.startswith("--exclude-task") or a == "-x" for a in args):
            return None
        options = {
            "-p",
            "--project-dir",
            "--tests",
            "--include-build",
            "-b",
            "--build-file",
            "-I",
            "--init-script",
        }
        tasks = [a.rsplit(":", 1)[-1] for a in _positionals(args, options)]
        tests = [task for task in tasks if GRADLE_TEST_TASK.fullmatch(task)]
        if tests:
            return "connected" if any(task.startswith("connected") for task in tests) else "gradle"
    if binary == "xcodebuild":
        options = {
            "-scheme",
            "-project",
            "-workspace",
            "-configuration",
            "-destination",
            "-sdk",
            "-target",
            "-testPlan",
        }
        if {"test", "test-without-building"}.intersection(_positionals(args, options)):
            return binary
    if binary == "swift" and args[:2] == ["test", "list"]:
        return None
    if binary in {"swift", "playwright", "go", "hatch"} and args[:1] == ["test"]:
        return binary
    if (
        binary == "node"
        and "--test" in args
        and not {"-e", "--eval", "-p", "--print", "--"}.intersection(args)
    ):
        return binary
    if binary in {"pytest", "py.test", "vitest", "jest", "tox", "nox"}:
        return binary
    if re.fullmatch(r"python(3(\.\d+)?)?", binary) and args[:2] == ["-m", "pytest"]:
        return "pytest"
    if binary == "make":
        if any(
            a in {"--just-print", "--recon", "--question", "--touch"}
            or re.fullmatch(r"-[a-zA-Z]*[nqt][a-zA-Z]*", a)
            for a in args
        ):
            return None
        if any(re.fullmatch(r"test[\w-]*|check", a) for a in args):
            return binary
    if binary in {"npm", "pnpm", "yarn", "bun"}:
        args = _skip_options(args)
        if args[:1] in (["run"], ["run-script"]):
            args = _skip_options(args[1:])
        if args and re.fullmatch(r"test(?:[:_-][\w:.-]+)?", args[0]):
            return binary
    if binary == "cargo" and (args[:1] == ["test"] or args[:2] == ["nextest", "run"]):
        return binary
    for command in commands:
        if not isinstance(command, str):
            continue
        try:
            prefix = shlex.split(command)
        except ValueError:
            continue
        if prefix and words[: len(prefix)] == prefix:
            return "project"
    return None


_LEGACY_TEST_RUNNERS = ("pytest", "vitest", "jest", "npm test", "make test")


def find_test_command(command: str, commands: tuple[str, ...] = ()) -> str | None:
    """Return the test-runner part of a command, if one is present.

    Output redirection (`> log 2>&1`) and piping into a logger (`| tee log`)
    are fine. Display text such as `echo pytest` is not a test run. Commands the
    parser cannot model are discovery-only when they start with a known runner.
    """
    operations = runner_operations(command)
    if operations is None:
        return command if command.lstrip().startswith(_LEGACY_TEST_RUNNERS) else None
    for operation in operations:
        if operation.kind != "display" and identify_runner(list(operation.words), commands):
            return operation.text
    return None


def test_result_is_reliable(command: str, commands: tuple[str, ...] = ()) -> bool:
    """Instrumentation requires a runner report in addition to shell proof."""
    operations = runner_operations(command) or []
    runners = [identify_runner(list(op.words), commands) for op in operations]
    return shell_reliable(operations, runners) and not any(
        r in {"instrumentation", "connected"} for r in runners
    )


def shell_reliable(operations: list[Operation], runners: list[str | None]) -> bool:
    """Whether the shell's exit status can stand for the recognized test run.

    Recognizing a runner is weaker than observing its result. Background jobs,
    failure recovery, and later independent commands can hide failure. Pipelines
    qualify only after a literal, successful `set -o pipefail &&` in this call.
    """
    if sum(bool(r) for r in runners) != 1 or any(op.separator in {"&", "||"} for op in operations):
        return False
    pipefail = False
    test_index = None
    for index, op in enumerate(operations):
        words = list(op.words)
        # An earlier command can return success without ever reaching the
        # runner. A group preserves that status just like a command list.
        prefix = unwrap_simple_command(words) or words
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
