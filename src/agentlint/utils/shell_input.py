"""Read literal inline programs without expanding shell words or running code."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import PurePosixPath

from agentlint.utils.shell import Operation, executable_words, split_operations

_PYTHON_BINARY = re.compile(r"python(?:[23](?:\.\d+)?)?$")
_PYTHON_FLAGS = {"-B", "-E", "-I", "-O", "-OO", "-q", "-s", "-S", "-u"}


def python_inline(op: Operation) -> str | None:
    words = executable_words(list(op.words))
    if not words or not _PYTHON_BINARY.fullmatch(PurePosixPath(words[0]).name):
        return None
    index = 1
    while index < len(words) and words[index] in _PYTHON_FLAGS:
        index += 1
    if index + 1 >= len(words) or words[index] != "-c":
        return None
    return words[index + 1]


@dataclass(frozen=True)
class StdinProgram:
    invocation: Operation
    source: str
    quoted: bool
    remainder: str

    @property
    def is_python(self) -> bool:
        if self.invocation.binary == "cat":
            return False
        args = self.invocation.words[1:]
        if args[-1:] == ("-",):
            args = args[:-1]
        return all(arg in _PYTHON_FLAGS for arg in args)


def stdin_heredoc(command: str) -> StdinProgram | None:
    """Separate stdin from a single literal invocation and its output operands."""
    header, sep, rest = command.partition("\n")
    if not sep or header.count("<<") != 1:
        return None
    match = re.search(r"""<<\s*(['"]?)([A-Za-z_]\w*)\1(?=$|\s|[<>])""", header)
    if not match or not split_operations(header[: match.start()]):
        return None
    invocation = header[: match.start()] + " " + header[match.end() :]
    operations = split_operations(invocation)
    if not operations or len(operations) != 1 or operations[0].source != invocation.strip():
        return None
    op = operations[0]
    if op.binary != "cat":
        words = executable_words(list(op.words))
        if not words or not _PYTHON_BINARY.fullmatch(PurePosixPath(words[0]).name):
            return None
        op = replace(op, words=tuple(words))
    # Only an exact line terminates the document. Everything after the first
    # delimiter is shell input and must pass independent inspection.
    end = re.search(rf"^{re.escape(match[2])}(?:\n|$)", rest, re.MULTILINE)
    if end is None:
        return None
    return StdinProgram(op, rest[: end.start()], bool(match[1]), rest[end.end() :])
