"""Opt-in shell examples synthesized only from a closed vocabulary.

Never redact by substitution in the original text. No argument, path, variable
name, program, or user-defined executable is copied to the diagnostic sample.
"""

from __future__ import annotations

import re

from agentlint.utils.awk import AWK_BINARIES
from agentlint.utils.shell import VARIABLE_REF, Operation, split_operations
from agentlint.utils.shell_writes import write_operands

_READS = {"cat", "head", "tail", "ls", "wc", "grep", "rg", "cut"}
_SEPARATORS = {"&&": " && ", "||": " || ", "|": " | ", ";": "; ", "\n": "\n"}


def _destination(target: str) -> str:
    if target == "/dev/null":
        return "/dev/null"
    if target.rsplit("/", 1)[-1] in {
        ".env",
        ".env.local",
        ".env.staging",
        ".env.production",
        ".env.development",
    }:
        return "example/.env"
    return "output.txt"


def _example(op: Operation) -> str | None:
    """Construct one approximate operation from known syntax, without expanding it."""
    name = op.binary
    args = op.words[1:]
    if name in {"echo", "printf"}:
        quoted = '"sample"' if '"' in op.source and "'" not in op.source else "'sample'"
        return f"{name} {quoted}"
    if name == "exit":
        return "exit 1"
    if name in _READS:
        flags = "".join(
            " " + arg for arg in args if arg in {"-n", "-i", "-l", "-F", "-E", "-r", "-a"}
        )
        pattern = " 'example'" if name in {"grep", "rg"} else ""
        path = "example/{a,b}.txt" if "{" in op.source else "input.txt"
        return f"{name}{flags}{pattern} {path}"
    operands = write_operands(op)
    if operands is None:
        return None
    label, files = operands
    destination = _destination(files[0]) if files else "output.txt"
    if name == "sed":
        if label == "sed -i":
            return f"sed -i 's/old/new/' {destination}"
        if files:
            return f"sed -n 'w {destination}' input.txt"
        return "sed -n '1,12p' input.txt"
    if name in AWK_BINARIES:
        body = 'printf "%s", $1' if "printf" in op.source else "print $1"
        if files:
            operator = ">>" if ">>" in op.source else ">"
            body += f' {operator} "{destination}"'
        if re.search(r"\bif\s*\(", op.source):
            return f"{name} '{{if ($2 > 1) {body}}}' input.tsv"
        return f"{name} 'NR > 1 {{{body}}}' input.tsv"
    if name in {"cp", "mv"} and files:
        return f"{name} input.txt {destination}"
    if name == "tee":
        return f"tee {destination}" if files else "tee"
    return None


def _redirect(operator: str, target: str) -> str | None:
    if not re.fullmatch(r"[012]?(?:>>|>&|>\||>|<|&>>|&>)", operator):
        return None
    if operator.endswith(">&") and (target.isdigit() or target == "-"):
        return operator + target if target in {"0", "1", "2", "-"} else None
    return operator + " " + _destination(target)


def synthetic_sample(command: str, adapter: str, event: str, tool: str) -> dict:
    """Create a new hook input only for supported, bounded shell operations."""
    unavailable = {"status": "unavailable", "reason": "Unsupported hook input or shell syntax"}
    if (
        event != "PreToolUse"
        or tool != "Bash"
        or adapter not in {"codex", "claude"}
        or not isinstance(command, str)
        or len(command) > 8192
        or VARIABLE_REF.search(command)
    ):
        return unavailable
    operations = split_operations(command, for_writes=True)
    if not operations or len(operations) > 32:
        return unavailable
    parts = []
    for op in operations:
        example = _example(op)
        if not example or op.separator not in _SEPARATORS:
            return unavailable
        parts.append(example)
        for operator, target in op.redirects:
            redirect = _redirect(operator, target)
            if not redirect:
                return unavailable
            parts.append(" " + redirect)
        parts.append(_SEPARATORS[op.separator])
    name, key = ("exec_command", "cmd") if adapter == "codex" else ("Bash", "command")
    return {
        "status": "partial",
        "reason": "Synthetic arguments and paths. Compare the decision and rule IDs before sharing.",
        "payload": {"tool_name": name, "tool_input": {key: "".join(parts[:-1])}},
    }
