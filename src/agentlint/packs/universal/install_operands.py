"""Literal install operands shared by local package and version checks."""

from __future__ import annotations

import re
from collections.abc import Iterator

from agentlint.utils.bash import strip_string_args
from agentlint.utils.shell import executable_words, invocation_words, split_operations

_MANAGERS = {
    "npm": ("npm", {"install", "i", "add"}),
    "yarn": ("npm", {"add", "install", "i"}),
    "pnpm": ("npm", {"add", "install", "i"}),
    "pip": ("PyPI", {"install"}),
    "pip3": ("PyPI", {"install"}),
    "gem": ("RubyGems", {"install"}),
    "cargo": ("crates.io", {"install", "add"}),
    "apt": ("Debian", {"install"}),
    "apt-get": ("Debian", {"install"}),
}
_OPTIONS = {
    "npm": {
        "--registry",
        "--workspace",
        "-w",
        "--prefix",
        "--cwd",
        "--cache",
        "--dir",
        "-C",
        "--filter",
        "--tag",
        "--userconfig",
        "--loglevel",
        "--omit",
        "--include",
        "--save-prefix",
    },
    "PyPI": {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "-i",
        "--index-url",
        "--extra-index-url",
        "--target",
        "-t",
        "-f",
        "--find-links",
        "-e",
        "--editable",
        "--prefix",
        "--root",
        "--platform",
        "--python-version",
        "--cache-dir",
    },
    "crates.io": {
        "--features",
        "-F",
        "--registry",
        "--path",
        "--git",
        "--branch",
        "--rev",
        "--tag",
        "--root",
        "--target",
        "--target-dir",
        "--bin",
        "--package",
        "-p",
    },
    "RubyGems": {"--source", "-s", "-i", "--install-dir"},
    "Debian": {"-t", "--target-release", "-o", "--option"},
}
_MANAGER = re.compile(r"\b(?:" + "|".join(_MANAGERS) + r")\b", re.I)
_NAME = re.compile(r"(?:@[\w.-]+/)?[\w][\w.+-]*")
_VERSION = re.compile(r"[\w][\w.:\-+~]*")


def _install_words(words: list[str]) -> list[str]:
    """Resolve common package launchers without scanning unrelated command arguments."""
    args = invocation_words(words) or []
    if args and args[0].rsplit("/", 1)[-1] == "sudo":
        options = iter(args[1:])
        for flag in options:
            if not flag.startswith("-") or flag == "--":
                args = invocation_words(([] if flag == "--" else [flag]) + list(options)) or []
                break
            if flag in {"-u", "--user", "-g", "--group"}:
                next(options, None)
    if not args:
        return []
    if args[0].rsplit("/", 1)[-1] == "uv" and args[1:2] == ["pip"]:
        return args[1:]
    args = executable_words(args) or args
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", args[0].rsplit("/", 1)[-1]) and args[1:3] == [
        "-m",
        "pip",
    ]:
        return args[2:]
    return args


def _commands(command: str) -> Iterator[list[str]]:
    operations = split_operations(command)
    if operations is None:
        # Opaque shell syntax retains conservative inspection of unquoted commands.
        for fragment in re.split(r"[;&|\n]", strip_string_args(command)):
            if match := _MANAGER.search(fragment):
                yield fragment[match.start() :].split()
        return
    for op in operations:
        words = _install_words(list(op.words))
        if not words:
            continue
        if (
            words[0].rsplit("/", 1)[-1] in {"sh", "bash", "zsh"}
            and len(words) == 3
            and words[1] in {"-c", "-lc"}
        ):
            for inner in split_operations(words[2]) or ():
                yield _install_words(list(inner.words))
        else:
            yield words


def install_operands(command: str) -> Iterator[tuple[str, str, str]]:
    """Yield ecosystem, package name and exact version (empty when unpinned)."""
    if not _MANAGER.search(command):
        return
    for words in _commands(command):
        if not words or (manager := _MANAGERS.get(words[0].rsplit("/", 1)[-1].lower())) is None:
            continue
        ecosystem, actions = manager
        names = []
        pin = ""
        installing = False
        values = iter(words[1:])
        for word in values:
            flag, eq, value = word.partition("=")
            if word.startswith("-"):
                if flag in _OPTIONS[ecosystem] and not eq:
                    next(values, None)
                elif (ecosystem == "crates.io" and flag == "--version") or (
                    ecosystem == "RubyGems" and flag in {"-v", "--version"}
                ):
                    pin = value if eq else next(values, "")
                continue
            if not installing:
                if word not in actions:
                    break
                installing = True
                continue
            if not (match := _NAME.match(word)):
                continue
            name = match[0].lower()
            suffix = word[match.end() :]
            if ecosystem == "PyPI":
                suffix = re.sub(r"^\[[\w.,-]+\]", "", suffix)
            delimiter = {"npm": "@", "PyPI": "==", "Debian": "=", "crates.io": "@"}.get(ecosystem)
            if suffix and not (
                delimiter
                and suffix.startswith(delimiter)
                or ecosystem == "PyPI"
                and suffix.startswith((">", "<", "!", "~", ";"))
            ):
                continue
            version = suffix.removeprefix(delimiter) if delimiter else ""
            names.append((name, version))
        for name, version in names:
            version = version or pin
            yield ecosystem, name, version if _VERSION.fullmatch(version) else ""
