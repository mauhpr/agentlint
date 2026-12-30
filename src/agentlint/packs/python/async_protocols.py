"""File-local evidence that a Python method must remain awaitable."""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Iterator

from agentlint.core.analysis import FileAnalysis, binding_counts


def body_nodes(function: ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    """Skip nested bodies. Defaults and decorators execute in the enclosing scope."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            pending.extend(node.args.defaults)
            pending.extend(arg for arg in node.args.kw_defaults if arg is not None)
            if not isinstance(node, ast.Lambda):
                pending.extend(node.decorator_list)
        elif isinstance(node, ast.ClassDef):
            pending.extend([*node.decorator_list, *node.bases, *node.keywords])
        else:
            pending.extend(ast.iter_child_nodes(node))


def _name(node: ast.expr | None) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return ""


def _protocols(tree: ast.Module, classes: list[ast.ClassDef], counts: dict) -> list[ast.ClassDef]:
    modules = {"typing", "typing_extensions"}
    imported, qualified = set(), set()
    for item in tree.body:
        if isinstance(item, ast.ImportFrom) and item.module in modules and not item.level:
            imported.update(
                a.asname or a.name
                for a in item.names
                if a.name == "Protocol" and counts[a.asname or a.name] == 1
            )
        if isinstance(item, ast.Import):
            qualified.update(
                a.asname or a.name
                for a in item.names
                if a.name in modules and counts[a.asname or a.name] == 1
            )
    return [
        cls
        for cls in classes
        if len(cls.bases) == 1
        and not any(isinstance(item, ast.AnnAssign) for item in cls.body)
        and any(
            _name(base) in imported
            or (
                isinstance(base, ast.Attribute)
                and base.attr == "Protocol"
                and _name(base.value) in qualified
            )
            for base in cls.bases
        )
    ]


def _methods(cls: ast.ClassDef) -> dict:
    methods = {}
    for node in cls.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in methods:
                return {}  # Duplicate declarations or overloads are ambiguous.
            methods[node.name] = node
    return methods


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple:
    return type(fn), ast.dump(fn.args), ast.dump(fn.returns) if fn.returns else None


def _awaited(tree: ast.Module, counts: dict) -> set[tuple[str, str, str]]:
    """Connect await param.method() to a concrete argument of the typed caller."""
    calls = defaultdict(list)
    evidence = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls[node.func.id].append(node)
        elif isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            target = node.value.func
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Call):
                evidence.add((_name(target.value.func), "", target.attr))
    for fn in tree.body:
        if not isinstance(fn, ast.AsyncFunctionDef) or counts[fn.name] != 1 or fn.decorator_list:
            continue
        methods = defaultdict(set)
        for node in body_nodes(fn):
            if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
                callee = node.value.func
                if isinstance(callee, ast.Attribute) and isinstance(callee.value, ast.Name):
                    methods[callee.value.id].add(callee.attr)
        if not methods:
            continue
        local = binding_counts(fn)
        positional = fn.args.posonlyargs + fn.args.args
        for call in calls.get(fn.name, ()):
            if any(isinstance(a, ast.Starred) for a in call.args) or any(
                k.arg is None for k in call.keywords
            ):
                continue
            args = {a.arg: value for a, value in zip(positional, call.args, strict=False)}
            if any(k.arg in args for k in call.keywords):
                continue
            args.update((k.arg, k.value) for k in call.keywords)
            for param in [*positional, *fn.args.kwonlyargs]:
                value = args.get(param.arg)
                if local[param.arg] != 1 or not isinstance(value, ast.Call):
                    continue
                for name in methods.get(param.arg, ()):
                    if protocol := _name(param.annotation):
                        evidence.add((_name(value.func), protocol, name))
    return evidence


def protocol_matches(
    tree: ast.Module, analysis: FileAnalysis
) -> dict[ast.AsyncFunctionDef, tuple[str, bool]]:
    """Keep structural matches advisory unless inheritance or a local call confirms one."""
    classes = [c for c in tree.body if isinstance(c, ast.ClassDef)]
    if len(classes) < 2:
        return {}
    counts = analysis.bindings(tree)
    protocols = _protocols(tree, classes, counts)
    if not protocols:
        return {}
    calls = _awaited(tree, counts)
    implementations = {
        cls: _methods(cls) for cls in classes if cls not in protocols and counts[cls.name] == 1
    }
    result = {}
    for protocol in protocols:
        declared = _methods(protocol)
        if counts[protocol.name] != 1 or not declared:
            continue
        for cls, methods in implementations.items():
            if not methods.keys() >= declared.keys():
                continue
            try:
                if any(_signature(methods[key]) != _signature(fn) for key, fn in declared.items()):
                    continue
            except RecursionError:
                continue
            inherits = any(_name(base) == protocol.name for base in cls.bases)
            for name, fn in declared.items():
                method = methods[name]
                if (
                    not isinstance(fn, ast.AsyncFunctionDef)
                    or method.decorator_list
                    or fn.decorator_list
                ):
                    continue
                required = (
                    inherits
                    or (cls.name, protocol.name, name) in calls
                    or (cls.name, "", name) in calls
                )
                if required or method not in result:
                    result[method] = protocol.name, required
    return result
