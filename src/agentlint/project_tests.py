"""Project selection for test evidence, independent of the runner's verdict."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Iterable
from fnmatch import fnmatchcase
from pathlib import Path

from agentlint.config import project_prefix
from agentlint.runners import identify_runner, runner_operations
from agentlint.session import operation_directory
from agentlint.utils.shell import split_operations


def validate_suites(suites: object, projects: dict) -> None:
    """Validate the merged policy. A suite is one literal, root-relative invocation."""
    if not isinstance(suites, list):
        raise ValueError("evidence.suites must be a list")
    known = {prefix.rstrip("/") for prefix in projects} | {"."}
    seen = set()
    for suite in suites:
        if not isinstance(suite, dict) or set(suite) != {"command", "projects"}:
            raise ValueError("Each evidence suite needs a command and projects")
        command, targets = suite["command"], suite["projects"]
        if (
            not isinstance(command, str)
            or not command.strip()
            or len(command) > 500
            or re.search(r"[\x00-\x1f\x60\x7f$;&|<>()*?{}]", command)
        ):
            raise ValueError("Each evidence suite needs one literal test command")
        operations = split_operations(command) or []
        if (
            len(operations) != 1
            or operations[0].kind == "display"
            or operations[0].text != command
            or not identify_runner(list(operations[0].words), (command,))
        ):
            raise ValueError("An evidence suite must run tests, without shell operators")
        argv = tuple(shlex.split(command))
        if argv in seen:
            raise ValueError("List all covered projects on one evidence suite per command")
        seen.add(argv)
        if (
            not isinstance(targets, list)
            or not targets
            or any(not isinstance(p, str) or p.rstrip("/") not in known for p in targets)
        ):
            raise ValueError(
                "evidence.suites projects must name declared project directories or '.'"
            )


def validate_requirements(settings: dict) -> None:
    """Require explicit paths and exact registered commands or named human reviews."""
    rules = settings["requirements"]
    known = {s["command"] for s in settings.get("suites", [])}
    names = set()
    if not isinstance(rules, list):
        raise ValueError("evidence.requirements must be a list")
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) - {
            "name",
            "paths",
            "commands",
            "reviews",
            "critical",
        }:
            raise ValueError("Invalid evidence.requirements entry")
        name = rule.get("name")
        if (
            not isinstance(name, str)
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name)
            or name in names
        ):
            raise ValueError("Each evidence requirement needs a unique lowercase name")
        names.add(name)
        for field in ("paths", "commands", "reviews"):
            values = rule.get(field, [])
            if (
                not isinstance(values, list)
                or any(
                    not isinstance(item, str) or not item.strip() or not item.isprintable()
                    for item in values
                )
                or len(set(values)) != len(values)
            ):
                raise ValueError(f"Invalid evidence requirement {name} {field}")
        if (
            not rule.get("paths")
            or any(
                set(path.split("/")) & {"", ".", ".."}
                or "\\" in path
                or re.match(r"^[A-Za-z]:", path)
                for path in rule["paths"]
            )
            or type(rule.get("critical", False)) is not bool
        ):
            raise ValueError(f"Invalid evidence requirement {name} paths or critical flag")
        if (
            not (rule.get("commands") or rule.get("reviews"))
            or set(rule.get("commands", [])) - known
            or any(not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", r) for r in rule.get("reviews", []))
        ):
            raise ValueError(
                f"Declare exact suite commands or review IDs for evidence requirement {name}"
            )


def triggers(rule: dict, path: str) -> bool:
    """Match a repository-relative path with the same wildcard convention as external checks."""
    return any(fnmatchcase(path, pattern) for pattern in rule["paths"])


def project_of(path: str, root: str, projects: Iterable[str]) -> str:
    """Canonical project name for a path. '.' is the remainder of the worktree."""
    relative = os.path.relpath(os.path.join(root, path), root)
    return (project_prefix(relative, projects) or ".").rstrip("/")


def suite_commands(settings: dict, project: str) -> list[str]:
    return [
        suite["command"]
        for suite in settings.get("suites", [])
        if project in {name.rstrip("/") for name in suite["projects"]}
    ]


def scoped(settings: dict) -> bool:
    return bool(settings.get("_projects") or settings.get("suites"))


def test_projects(context, command: str, root: str) -> tuple[str, ...]:
    """Attribute a run without guessing what a root command or filtered suite covers."""
    settings = context.config.get("_evidence", {})
    if not scoped(settings):
        return (".",)
    # A command configured in one checkout never describes a different worktree.
    if Path(root) != Path(context.project_dir).resolve():
        return ()
    workdir = Path(context.working_directory or context.project_dir).resolve()
    suites = settings.get("suites", [])
    operations = runner_operations(context.command or "", suites) or []
    if workdir == Path(root) and len(operations) == 1 and operations[0].text == command:
        for suite in settings.get("suites", []):
            if command == suite["command"]:
                return tuple(dict.fromkeys(name.rstrip("/") for name in suite["projects"]))

    # Infer the target of a native runner only from an unambiguous directory.
    # An explicit contract for that target always requires the exact invocation.
    if (
        not operations
        or operations[-1].text != command
        or any(op.binary != "cd" or op.separator != "&&" for op in operations[:-1])
    ):
        return ()
    directory = operation_directory(context, command)
    if directory is None or not directory.is_relative_to(root):
        return ()
    project = directory.relative_to(root).as_posix()
    if project == "." or project not in {p.rstrip("/") for p in settings.get("_projects", [])}:
        return ()
    if suite_commands(settings, project):
        return ()
    return (project,)
