"""Literal output operands shared by the Bash and environment file guards."""

from __future__ import annotations

import re

from agentlint.utils.shell import Operation, executable_words


def output_redirects(op: Operation) -> list[str]:
    paths = []
    for operator, target in op.redirects:
        redirect = operator.lstrip("0123456789")
        if redirect not in {">", ">>", ">|", "&>", "&>>", ">&"}:
            continue
        if redirect == ">&" and (target.isdigit() or target == "-"):
            continue
        paths.append(target)
    return paths


def write_operands(op: Operation) -> tuple[str, list[str]] | None:
    """Return a label and destinations, or None for commands needing fallback checks."""
    words = executable_words(list(op.words))
    if not words:
        return None
    binary, args = words[0].rsplit("/", 1)[-1], words[1:]
    if binary in {"rg", "grep", "egrep", "fgrep"}:
        # Literal search terms are data, even when they look like a shell
        # operation. Shell redirects are checked separately for every tool.
        # Keep executable ripgrep options on the conservative fallback path.
        if binary == "rg" and any(
            arg.partition("=")[0] in {"--pre", "--hostname-bin"} for arg in args
        ):
            return None
        return binary, []
    if binary == "sed":
        return _sed_outputs(args)
    if binary in {"awk", "gawk", "nawk", "mawk"}:
        return _awk_outputs(args)
    if binary not in {"cp", "mv", "tee"}:
        return None

    files = []
    for i, arg in enumerate(args):
        if arg == "--":
            files.extend(args[i + 1 :])
            break
        if binary != "tee":
            if arg in {"-t", "--target-directory"}:
                return binary, args[i + 1 : i + 2]
            if arg.startswith("--target-directory=") or arg.startswith("-t"):
                return binary, [arg.split("=", 1)[1] if "=" in arg else arg[2:]]
        if not arg.startswith("-") or arg == "-":
            files.append(arg)
    return binary, files if binary == "tee" else files[-1:]


_AWK_TOKEN = re.compile(
    r'"(?:[^"\\\n]|\\.)*"|(?:^|~)[ \t]*/(?:[^/\\\n]|\\.)*/|#[^\n]*|'
    r"[A-Za-z_]\w*|>>|>=|\|\||[^ \t\r]",
    re.MULTILINE,
)
_AWK_LITERAL_TARGET = re.compile(r'[ \t]*"([^"\\\n]+)"[ \t]*(?=[;}#\n]|$)')


def _awk_outputs(args: list[str]) -> tuple[str, list[str]] | None:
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
            program = next(tokens, "")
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
    for match in _AWK_TOKEN.finditer(program):
        token = match[0]
        if token == "system" or (printing and token == "|"):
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


def _sed_outputs(args: list[str]) -> tuple[str, list[str]]:
    """Only in-place edits and explicit w commands write files. Scripts are data."""
    files, scripts = [], []
    in_place = explicit_script = False
    tokens = iter(args)
    for arg in tokens:
        if arg == "--":
            files.extend(tokens)
            break
        script_option = re.fullmatch(r"-[Enrbsuz]*([ef])(.*)", arg)
        if script_option or arg.partition("=")[0] in {"--expression", "--file"}:
            explicit_script = True
            if script_option:
                expression = script_option[1] == "e"
                value = script_option[2] or next(tokens, "")
            else:
                expression = arg.startswith("--expression")
                value = arg.partition("=")[2] if "=" in arg else next(tokens, "")
            if expression:
                scripts.append(value)
        elif re.fullmatch(r"-[Enrbsuz]*[iI].*|--in-place(?:=.*)?", arg):
            in_place = True
        elif arg and not arg.startswith("-"):
            files.append(arg)
    # An empty positional script is valid on GNU sed. BSD sed also uses
    # an empty argument after -i for the no-backup extension.
    if not explicit_script and files and not (in_place and "" in args and len(files) == 1):
        scripts.append(files.pop(0))
    targets = [
        match[1].strip()
        for script in scripts
        for match in re.finditer(r"(?:^|[;/\s\d])\s*[wW]\s+([^\n;]+)", script)
    ]
    if in_place:
        return "sed -i", targets + files
    return "sed w", targets
