"""Detect async functions that do not need an asynchronous body or contract."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from hashlib import sha256
from pathlib import PurePosixPath

from agentlint.config import get_rule_setting
from agentlint.core.analysis import AnalysisDiagnostic
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_FASTAPI_METHODS = {
    "get",
    "post",
    "put",
    "patch",
    "delete",
    "options",
    "head",
    "trace",
    "websocket",
    "api_route",
    "exception_handler",
    "middleware",
    "on_event",
}
_SKIP_DECORATORS = {"property", "override", "abstractmethod", "overload"}


def _target(node: ast.expr) -> ast.expr:
    return node.func if isinstance(node, ast.Call) else node


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_stub(function: ast.AsyncFunctionDef) -> bool:
    body = function.body[1:] if ast.get_docstring(function) is not None else function.body
    if not body:
        return True
    if len(body) != 1:
        return False
    match body[0]:
        case ast.Pass():
            return True
        case ast.Expr(value=ast.Constant(value=value)) if value is Ellipsis:
            return True
        case ast.Raise(exc=exc) if exc is not None:
            return _name(_target(exc)) == "NotImplementedError"
    return False


def _uses_async(function: ast.AsyncFunctionDef) -> bool:
    """Only the current scope counts. Definitions evaluate defaults in the outer scope."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Await, ast.AsyncFor, ast.AsyncWith, ast.Yield)):
            return True
        if isinstance(node, ast.comprehension) and node.is_async:
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            pending.extend(node.args.defaults)
            pending.extend(arg for arg in node.args.kw_defaults if arg is not None)
            if not isinstance(node, ast.Lambda):
                pending.extend(node.decorator_list)
        elif isinstance(node, ast.ClassDef):
            pending.extend([*node.decorator_list, *node.bases, *node.keywords])
        else:
            pending.extend(ast.iter_child_nodes(node))
    return False


def _functions(tree: ast.Module) -> Iterator[tuple[tuple[str, ...], ast.AsyncFunctionDef]]:
    pending: list[tuple[tuple[str, ...], ast.AST]] = [((), tree)]
    while pending:
        scope, node = pending.pop()
        if isinstance(node, ast.AsyncFunctionDef):
            yield scope, node
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = (*scope, node.name)
        # Expressions cannot contain a function definition.
        children = [
            child
            for child in ast.iter_child_nodes(node)
            if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))
        ]
        pending.extend((scope, child) for child in reversed(children))


def _fastapi_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    names = {"app"}
    constructors = {"FastAPI", "APIRouter"}
    dependencies = {"Depends", "Security"}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "fastapi":
            for alias in node.names:
                if alias.name in dependencies:
                    dependencies.add(alias.asname or alias.name)
                if alias.name in constructors:
                    constructors.add(alias.asname or alias.name)
        if (
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and isinstance(node.value, ast.Call)
            and _name(node.value.func) in constructors
        ):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.update(_name(target) for target in targets)
    return names, dependencies


def _fastapi_callback(
    function: ast.AsyncFunctionDef, receivers: set[str], dependencies: set[str]
) -> bool:
    for decorator in function.decorator_list:
        target = _target(decorator)
        if isinstance(target, ast.Attribute) and target.attr in _FASTAPI_METHODS:
            owner = _name(target.value)
            if owner in receivers or owner.lower().endswith("router"):
                return True
    # Inspect parameter annotations (including Annotated) and defaults, never the body.
    return any(
        isinstance(node, ast.Call) and _name(node.func) in dependencies
        for node in ast.walk(function.args)
    )


class NoUnnecessaryAsync(Rule):
    """Find async definitions with no async work in their own scope."""

    id = "no-unnecessary-async"
    description = "Flags async functions without asynchronous work in their own scope"
    severity = Severity.INFO
    events = [HookEvent.POST_TOOL_USE]
    pack = "python"
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        file_path = context.file_path
        if (
            context.tool_name not in {"Write", "Edit"}
            or not file_path
            or not file_path.endswith(".py")
        ):
            return []

        path = PurePosixPath((context.relative_file_path or file_path).replace("\\", "/").lower())
        if (
            path.name.startswith("test_")
            or path.name.endswith("_test.py")
            or path.name == "conftest.py"
            or {"test", "tests"}.intersection(path.parts[:-1])
        ):
            return []

        source = (
            context.file_content
            if context.file_content is not None
            else context.tool_input.get("content")
        )
        if not source:
            return []
        tree = context.analysis.python_tree(source, self.id, file_path)
        if tree is None:
            return []

        ignored = _SKIP_DECORATORS.union(
            get_rule_setting(context.config, self.id, "ignore_decorators", [])
        )
        ignore_routes = get_rule_setting(context.config, self.id, "ignore_fastapi_routes", True)
        receivers, dependencies = _fastapi_names(tree)
        violations = []
        for scope, function in _functions(tree):
            if any(_name(_target(d)) in ignored for d in function.decorator_list):
                continue
            if _is_stub(function) or _uses_async(function):
                continue
            if ignore_routes and _fastapi_callback(function, receivers, dependencies):
                continue

            # Only comparison needs structural identity. A deeply nested expression
            # may parse successfully but exceed ast.dump's recursion limit.
            identity = None
            if context.analysis.snapshot == "before" or (
                context.ci_scan is not None and context.file_content_before is not None
            ):
                try:
                    identity = sha256(repr((scope, ast.dump(function))).encode()).hexdigest()
                except RecursionError:
                    context.analysis.diagnostics.append(
                        AnalysisDiagnostic(
                            self.id,
                            file_path,
                            context.analysis.snapshot,
                            "partial",
                            "RecursionError",
                            function.lineno,
                        )
                    )
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=f"async def {function.name}() has no await expression",
                    severity=self.severity,
                    file_path=file_path,
                    line=function.lineno,
                    suggestion=f"Check callers and interface requirements before making {function.name}() synchronous.",
                    comparison_key=identity,
                )
            )
        return violations
