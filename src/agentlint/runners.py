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


def runner_operations(command: str, suites=()) -> list[Operation] | None:
    """Use the same literal invocation for discovery, attribution and receipts."""
    source = command.strip()
    operations = split_operations(source)
    if operations is None:
        if saved := _SAVED_EXIT.search(source):
            source = source[: saved.start()].rstrip()
        # A quoted log path is data. No expansion in a command name, option
        # or test selector is accepted as evidence.
        source = _LOG_VARIABLE.sub("", source)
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
