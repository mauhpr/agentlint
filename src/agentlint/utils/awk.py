"""Recognize literal AWK programs and their output destinations without running them."""

from __future__ import annotations

import re

AWK_BINARIES = {"awk", "gawk", "nawk", "mawk"}

_AWK_TOKEN = re.compile(r'"(?:[^"\\\n]|\\.)*"|#[^\n]*|[A-Za-z_]\w*|>>|>=|&&|\|\||[^ \t\r]')
_AWK_REGEX_PREFIXES = frozenset("\n~!(,{};?:=") | {"", "&&", "||", "print", "printf"}
_AWK_REGEX = re.compile(
    r"""
    /(?:
        \\. | [^/\\\n\[]                     # Escaped or ordinary character
      | \[ \^?+ \]?+                         # A leading ] is a class member
        (?: \[:\w+:\] | \\. | [^\]\\\n] )*+  # Slashes inside [] stay in the pattern
        \]
    )*+ /
    """,
    re.VERBOSE,
)
_AWK_LITERAL_TARGET = re.compile(r'[ \t]*"([^"\\\n]+)"[ \t]*(?=[;}#\n]|$)')


def awk_outputs(args: list[str]) -> tuple[str, list[str]] | None:
    """A bare > redirects only at the outer level of a print/printf statement.

    The shell redirects are checked separately. Keep conservative handling for
    unmodelled programs and computed destinations.
    """
    tokens = iter(args)
    for arg in tokens:
        if arg in {"-F", "-v"}:
            next(tokens, None)
        elif arg.startswith(("-F", "-v")):
            continue
        elif arg == "--":
            program = next(tokens, None)
            if program is None:
                return None
            break
        elif arg.startswith("-"):
            return None
        else:
            program = arg
            break
    else:
        return None

    outputs = []
    printing = False
    depth = 0
    previous = ""
    program = program.replace("\\\n", "")
    pos = 0
    while match := _AWK_TOKEN.search(program, pos):
        pos = match.end()
        token = match[0]
        # A slash can start a pattern where an expression is expected. After
        # a value it can be division, so never scan ahead to a second slash.
        if token == "/" and previous in _AWK_REGEX_PREFIXES:
            literal = _AWK_REGEX.match(program, match.start())
            if literal is None:
                return None
            pos = literal.end()
            previous = literal[0]
            continue
        # Calls, command pipes and extension directives can load or run code.
        if token in {"system", "|", "@"}:
            return None
        if token in {'"', "\\"} or (token == "/" and not re.search(r"[\w)\]]$", previous)):
            # Keep ambiguous literals on the conservative text path.
            return None
        previous = token
        if token in {"(", "["}:
            depth += 1
        elif token in {")", "]"}:
            depth -= 1
        elif not depth:
            if token in {"print", "printf"}:
                printing = True
            elif token in {";", "{", "}", "\n"}:
                printing = False
            elif printing and token in {">", ">>"}:
                target = _AWK_LITERAL_TARGET.match(program, match.end())
                outputs.append(target[1] if target else "<computed AWK output>")
    return None if depth else ("awk output", outputs)
