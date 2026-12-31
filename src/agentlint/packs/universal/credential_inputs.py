"""Classify generated values, Boolean options and direct credential output."""

from __future__ import annotations

import ast
import re
import shlex

from agentlint import __version__
from agentlint.utils.shell import split_operations
from agentlint.utils.shell_input import python_inline, stdin_heredoc

_NODE_RANDOM = re.compile(
    rb"""require\(\s*(['"])(?:node:)?crypto\1\s*\)\s*\.\s*"""
    rb"""(?:randomUUID\(\s*\)|randomBytes\(\s*[1-9][0-9]{0,5}\s*\)"""
    rb"""\s*\.\s*toString\(\s*(['"])(?:hex|base64|base64url)\2\s*\))"""
)


def generated_keys(command: str) -> set[int]:
    """Identify complete Node crypto initializers, never exempt an entire program."""
    if "require(" not in command or "random" not in command or len(command) > 65536:
        return set()
    from tree_sitter import Parser

    from agentlint.utils.syntax import language

    positions = set()
    for op in split_operations(command) or ():
        if op.binary != "node" or len(op.words) != 3 or op.words[1] not in {"-e", "--eval"}:
            continue
        source = op.words[2]
        # Map only a verbatim program to the original shell text. Escaping or
        # ambiguous occurrences cannot justify skipping a particular finding.
        if not source or op.source.count(source) != 1:
            continue
        start = op.offset + op.source.index(source)
        encoded = source.encode()
        tree = Parser(language(".js")).parse(encoded)
        # A local binding for require could change which generator is called.
        if tree.root_node.has_error or len(re.findall(rb"\brequire\b", encoded)) != 1:
            continue
        for statement in tree.root_node.named_children:
            if statement.type not in {"lexical_declaration", "variable_declaration"}:
                continue
            for decl in statement.named_children:
                name = decl.child_by_field_name("name")
                value = decl.child_by_field_name("value")
                if (
                    name
                    and name.type == "identifier"
                    and value
                    and _NODE_RANDOM.fullmatch(value.text)
                ):
                    positions.add(start + len(encoded[: name.start_byte].decode()))
    return positions


def redacted_span(context, content, expression, span):
    """One-based character positions with an exclusive end. Never emit source text."""
    source = (
        "shell input"
        if context.tool_name == "Bash"
        else ("edit fragment" if context.proposed_content is None else "file content")
    )

    def position(offset):
        line = content.count("\n", 0, offset) + 1
        column = offset - content.rfind("\n", 0, offset)
        return f"L{line}:C{column}"

    return (
        f"{expression} in {source} · redacted span "
        f"{position(span[0])}–{position(span[1])} · no-secrets v{__version__}"
    )


def _programs(command):
    # Positions must correspond to the original shell input. Do not grant an
    # exception for a different argument, a runtime expansion or a second key.
    if doc := stdin_heredoc(command):
        if doc.quoted and doc.is_python:
            yield doc.source, command.index("\n") + 1, False, False
        return
    operations = split_operations(command) or ()
    for op in operations:
        source = python_inline(op)
        # Displayed source is data. Require one verbatim, single-purpose printf
        # operand, never a redirect, pipeline, interpolation or format program.
        displayed = (
            len(operations) == 1
            and op.source == command.strip()
            and not op.redirects
            and len(op.words) == 3
            and op.words[0] == "printf"
            and op.words[1] in {"%s", r"%s\n"}
            and op.source.endswith(shlex.quote(op.words[2]))
        )
        if displayed:
            source = op.words[2]
        if not source:
            continue
        if op.source.count(source) == 1:
            yield source, op.offset + op.source.index(source), False, displayed
        elif op.source.count(quoted := shlex.quote(source)) == 1 and quoted.startswith("'"):
            yield source, op.offset + op.source.index(quoted) + 1, True, displayed


def _sink(func):
    if isinstance(func, ast.Name):
        return func.id == "print"
    if not isinstance(func, ast.Attribute) or func.attr not in {
        "log",
        "debug",
        "info",
        "warning",
        "warn",
        "error",
        "exception",
        "critical",
        "fatal",
    }:
        return False
    owner = func.value
    base = owner.id if isinstance(owner, ast.Name) else getattr(owner, "attr", "")
    return base.lower().strip("_") in {"log", "logger", "logging"}


def _unredacted(expr, names):
    """Follow direct values and formatting only, not arbitrary calls or predicates."""
    if isinstance(expr, ast.Name):
        return expr.id in names
    if isinstance(expr, ast.Call):
        func = expr.func
        if isinstance(func, ast.Attribute):
            if func.attr == "render_as_string":
                return any(
                    k.arg == "hide_password"
                    and isinstance(k.value, ast.Constant)
                    and k.value.value is False
                    for k in expr.keywords
                )
            if func.attr in {"replace", "strip", "lstrip", "rstrip"}:
                return _unredacted(func.value, names)
            if func.attr == "format":
                return any(_unredacted(arg, names) for arg in expr.args)
        if isinstance(func, ast.Name) and func.id in {"str", "repr"} and expr.args:
            return _unredacted(expr.args[0], names)
    if isinstance(expr, ast.JoinedStr):
        return any(
            isinstance(v, ast.FormattedValue) and _unredacted(v.value, names) for v in expr.values
        )
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Mod)):
        return _unredacted(expr.left, names) or _unredacted(expr.right, names)
    return False


class _Outputs(ast.NodeVisitor):
    """Track direct local bindings in source order, never across functions."""

    def __init__(self, shell):
        self.shell = shell
        self.names = set()
        self.sinks = []
        self.parameters = set()
        self.references = []

    def visit_FunctionDef(self, node):
        outer, parameters = self.names, self.parameters
        self.names, self.parameters = set(), set()
        if not isinstance(node, ast.ClassDef):
            args = node.args
            self.parameters = {arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
        self.generic_visit(node)
        self.names, self.parameters = outer, parameters

    visit_AsyncFunctionDef = visit_FunctionDef
    visit_ClassDef = visit_FunctionDef
    visit_Lambda = visit_FunctionDef

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store | ast.Del):
            self.parameters.discard(node.id)

    def visit_keyword(self, node):
        if (node.arg and isinstance(node.value, ast.Name) and node.value.id in self.parameters) or (
            self.shell
            and node.arg == "hide_password"
            and isinstance(node.value, ast.Constant)
            and type(node.value.value) is bool
        ):
            self.references.append((node, node.arg))
        self.generic_visit(node)

    def visit_Assign(self, node):
        self.generic_visit(node)
        exposed = _unredacted(node.value, self.names)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        for target in targets:
            if isinstance(target, ast.Name):
                if isinstance(node.value, ast.Compare) and all(
                    isinstance(op, ast.In | ast.NotIn | ast.Is | ast.IsNot) for op in node.value.ops
                ):
                    # Membership and identity tests produce booleans, even when
                    # the left operand is a long string. Token scans still run.
                    self.references.append((target, target.id))
                if exposed:
                    self.names.add(target.id)
                else:
                    self.names.discard(target.id)

    visit_AnnAssign = visit_Assign

    def visit_Call(self, node):
        if _sink(node.func) and any(
            _unredacted(arg, self.names)
            for arg in [*node.args, *(kw.value for kw in node.keywords)]
        ):
            self.sinks.append(node)
        self.generic_visit(node)


def python_credentials(content, *, shell, analysis, file_path, snapshot=None):
    """Locate nonliteral assignments and unredacted output without exempting a program."""
    flags = set()
    logged = []
    programs = _programs(content) if shell else [(content, 0, False, False)]
    for source, start, escaped, displayed in programs:
        if shell and len(source) > 65536:
            continue
        try:
            tree = (
                ast.parse(source)
                if shell
                else analysis.python_tree(
                    source, "no-secrets", file_path, status="partial", snapshot=snapshot
                )
            )
            if tree is None:
                continue
            outputs = _Outputs(shell)
            outputs.visit(tree)
        except (SyntaxError, ValueError, RecursionError):
            continue
        positions, calls = _collect(source, start, escaped, outputs)
        flags.update(offset for offset, key in positions if content.startswith(key, offset))
        if not displayed:
            logged.extend(calls)
    return flags, logged


def _collect(source, start, escaped, outputs):
    flags = set()
    logged = []
    lines = source.split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)

    def position(node):
        # CPython reports UTF-8 byte columns. shlex.quote represents an
        # embedded apostrophe as five characters in the original command.
        col = len(lines[node.lineno - 1].encode()[: node.col_offset].decode())
        offset = offsets[node.lineno - 1] + col
        return start + offset + (4 * source.count("'", 0, offset) if escaped else 0)

    flags.update((position(node), key) for node, key in outputs.references)
    for call in outputs.sinks:
        logged.append((position(call), ast.dump(call)))
    return flags, logged
