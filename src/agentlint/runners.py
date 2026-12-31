"""Literal test runner and argument recognition, independent of shell outcome."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from agentlint.runner_shell import runner_operations, shell_reliable
from agentlint.utils.shell import executable_words, invocation_words, resolve_launcher

_RUN_WRAPPERS = {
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
    words = invocation_words(words)
    if not words:
        return []
    if words[0].rsplit("/", 1)[-1] == "uv":
        return executable_words(words) or []
    for wrapper in _RUN_WRAPPERS:
        if tuple(words[: len(wrapper)]) == wrapper:
            return _skip_options(words[len(wrapper) :])
    return words


_DIRECTORY_OPTIONS = {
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
    if binary == "uv":
        result = resolve_launcher([binary, *args])
        if not result or result[1] is None:
            return None
        command, directory = result
        binary, args = Path(command[0]).name, command[1:]
    else:
        directory = "."
    options = _DIRECTORY_OPTIONS.get(binary)
    if not options:
        return directory
    override = None
    words = iter(args)
    for word in words:
        if word == "--":
            break
        option, equals, value = word.partition("=")
        if option in options:
            if override is not None:
                return None
            override = value if equals else next(words, "")
            if not override or override.startswith("-"):
                return None
    return str(Path(directory) / override) if override is not None else directory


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


def suite_words(command: str) -> list[str]:
    """Inspect the same literal runner as live hooks, including shell wrappers."""
    operations = runner_operations(command)
    if not operations or len(operations) != 1 or operations[0].separator in {"&", "|", "||", "&&"}:
        return []
    return list(operations[0].words)


def selection_limit(words: list[str]) -> str | None:
    """Identify options that list or narrow tests, independently of a suite's exit code."""
    return selection_detail(words)[0]


def selection_detail(words: list[str]) -> tuple[str | None, str | None]:
    """Return only a known selector name. Its argument may contain sensitive data."""
    if not words or any(word.startswith("PYTEST_ADDOPTS=") for word in words):
        return "unknown", None
    for word in words:
        option = word.split("=", 1)[0]
        if option in _NON_EXECUTION:
            return "not_executed", option
    args = _strip_wrappers(words)
    if not args:
        return None, None
    binary = args[0].rsplit("/", 1)[-1]
    if binary == "swift" and args[1:3] == ["test", "list"]:
        return "not_executed", "list"
    selectors = {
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
    }
    if binary in {"swift", "vitest", "cargo"}:
        selectors.update(("--filter", "--skip"))
    for arg in args[1:]:
        flag = arg.split("=", 1)[0].split(":", 1)[0]
        if flag in selectors:
            return "filtered", flag
    if binary == "go" and args[1:2] == ["test"]:
        for word in args[2:]:
            flag = word.partition("=")[0]
            if flag in {"-c", "-n", "-test.list", "--test.list"}:
                return "not_executed", flag
            if flag.lstrip("-") in {
                "run",
                "skip",
                "test.run",
                "test.skip",
                "short",
                "test.short",
            } and flag.startswith("-"):
                return "filtered", flag
    module = args[1:2] == ["-m"] and len(args) >= 3 and re.fullmatch(r"python(3(\.\d+)?)?", binary)
    runner = args[2] if module else binary
    if runner in {"pytest", "py.test", "unittest"}:
        for word in args[3 if module else 1 :]:
            selector = re.match(r"^-[qvxsfb]*([km])", word)
            if selector and (runner != "unittest" or selector[1] == "k"):
                return "filtered", "-" + selector[1]
            option = word.partition("=")[0]
            if runner != "unittest" and option in {"--ignore", "--ignore-glob"}:
                return "filtered", option
    return None, None


def identify_runner(words: list[str], commands: tuple[str, ...] = ()) -> str | None:
    """Identify actual test invocations. No shell text or substring matching."""
    if any(w.split("=", 1)[0] in _NON_EXECUTION for w in words):
        return None
    if any(w.startswith("PYTEST_ADDOPTS=") for w in words):
        # An override can turn an ordinary invocation into collection only.
        return None
    original = words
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
    if re.fullmatch(r"python(3(\.\d+)?)?", binary) and args[:1] == ["-m"]:
        if args[1:2] in (["pytest"], ["unittest"]):
            return args[1]
        if args[1:3] == ["playwright", "test"]:
            return "playwright"
    if binary == "cypress" and args[:1] == ["run"]:
        return "cypress"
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
        if prefix and (original[: len(prefix)] == prefix or words[: len(prefix)] == prefix):
            return "project"
    # A conventional name is a useful hint, never a contract for what the
    # script executes. Only an explicit project command can vouch for it.
    if args and (
        (binary == "make" and args[0] == "smoke")
        or (
            re.fullmatch(r"python(3(\.\d+)?)?", binary)
            and re.fullmatch(r"smoke(?:[_-][\w.-]+)?\.py", args[0].rsplit("/", 1)[-1])
        )
    ):
        return "candidate"
    return None


_LEGACY_TEST_RUNNERS = ("pytest", "vitest", "jest", "npm test", "make test")


def runner_label(command: str) -> str:
    """Show a known runner and ordinary switches, never test data or paths."""
    from agentlint.utils.shell import split_operations

    ops = split_operations(command)
    if not ops or len(ops) != 1:
        return "[test command redacted]"
    words = list(ops[0].words)
    runner = identify_runner(words)
    if not runner:
        return "[project command redacted]"
    safe = {
        "uv",
        "run",
        "--no-sync",
        "--frozen",
        "--locked",
        "python",
        "python3",
        "-m",
        "npm",
        "bun",
        "npx",
        "pnpm",
        "yarn",
        "test",
        "test:browser",
        "test:unit",
        "test:e2e",
        "playwright",
        "pytest",
        "py.test",
        "unittest",
        "cypress",
        "node",
        "--test",
        "make",
        "check",
        "swift",
        "cargo",
        "go",
        "jest",
        "vitest",
        "-q",
        "-v",
        "-x",
        "--quiet",
    }
    if all(word in safe for word in words) and len(words) <= 10:
        return " ".join(words)
    return f"{runner} [arguments redacted]"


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
    """Some runners can exit successfully without executing a single test."""
    operations = runner_operations(command) or []
    runners = [identify_runner(list(op.words), commands) for op in operations]
    return shell_reliable(operations, runners) and not any(
        r in {"instrumentation", "connected", "candidate"} or "--pass-with-no-tests" in op.words
        for op, r in zip(operations, runners, strict=True)
    )
