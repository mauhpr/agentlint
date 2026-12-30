"""Resolve unambiguous Python receivers in literal shell input without evaluating it."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Collection

_PATH_CLASSES = {"pathlib.Path", "pathlib.PosixPath", "pathlib.WindowsPath"}
ZIP_CLASSES = {"zipfile.ZipFile", "zipfile.PyZipFile"}
_TEXT_METHODS = {
    "removeprefix",
    "removesuffix",
    "strip",
    "lstrip",
    "rstrip",
    "lower",
    "upper",
    "casefold",
    "replace",
}


def _precedes(definition: ast.expr | ast.stmt, use: ast.expr) -> bool:
    return (definition.end_lineno, definition.end_col_offset) <= (use.lineno, use.col_offset)


class PythonReceivers:
    """Only trust preceding, single bindings. Any shadowing invalidates a proof."""

    def __init__(self, tree: ast.Module):
        self.nodes = list(ast.walk(tree))
        self.aliases: dict[str, str] = {}
        self.imports: Counter[str] = Counter()
        self.archive_names: set[str] = set()
        self.rebound: Counter[str] = Counter()
        self._top_imports: dict[str, ast.Import | ast.ImportFrom] = {}
        self._assignments: dict[str, ast.expr] = {}
        self._origins: dict[str, ast.expr] = {}
        self._text_results: set[ast.Attribute] = set()
        self._handles: dict[str, tuple[ast.expr, ast.With]] = {}
        self._changed_attrs: set[str] = set()
        for stmt in tree.body:
            if isinstance(stmt, ast.Import | ast.ImportFrom):
                if isinstance(stmt, ast.ImportFrom) and stmt.level:
                    continue
                for alias in stmt.names:
                    self._top_imports[alias.asname or alias.name] = stmt
            elif (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
            ):
                self._assignments[stmt.targets[0].id] = stmt.value

        for node in self.nodes:
            if isinstance(node, ast.Import | ast.ImportFrom):
                module = f"{node.module}." if isinstance(node, ast.ImportFrom) else ""
                for alias in node.names:
                    binding = alias.asname or alias.name
                    self.aliases[binding] = module + alias.name
                    self.imports[binding] += 1
                    if self.aliases[binding] in {
                        "gzip",
                        "gzip.open",
                        "tarfile",
                        "tarfile.open",
                        "zipfile",
                        *ZIP_CLASSES,
                    }:
                        self.archive_names.add(binding)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
                self.rebound[node.id] += 1
            elif isinstance(node, ast.arg):
                self.rebound[node.arg] += 1
            elif (
                isinstance(
                    node,
                    ast.FunctionDef
                    | ast.AsyncFunctionDef
                    | ast.ClassDef
                    | ast.ExceptHandler
                    | ast.MatchAs
                    | ast.MatchStar,
                )
                and node.name
            ):
                self.rebound[node.name] += 1
            elif isinstance(node, ast.MatchMapping) and node.rest:
                self.rebound[node.rest] += 1
            elif isinstance(node, ast.With):
                for item in node.items:
                    if isinstance(item.optional_vars, ast.Name):
                        self._handles[item.optional_vars.id] = (item.context_expr, node)

        self._dynamic = "*" in self.imports
        for node in self.nodes:
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del):
                self._changed_attrs.add(self.name_of(node))
            elif isinstance(node, ast.Call) and self.name_of(node.func) in {"setattr", "delattr"}:
                self._dynamic = True

    def name_of(self, node: ast.expr) -> str:
        attributes: list[str] = []
        while isinstance(node, ast.Attribute):
            attributes.append(node.attr)
            node = node.value
        base = self.aliases.get(node.id, node.id) if isinstance(node, ast.Name) else ""
        return ".".join([base, *reversed(attributes)])

    def imported(self, call: ast.Call, openers: Collection[str] | None = None) -> bool:
        """A real module-level import must precede the call, including same-line uses."""
        root = call.func.value if isinstance(call.func, ast.Attribute) else call.func
        return (
            not self._dynamic
            and (
                not self._changed_attrs
                or openers is not None
                and self._changed_attrs.isdisjoint(openers)
            )
            and isinstance(root, ast.Name)
            and not self.rebound[root.id]
            and self.imports[root.id] == 1
            and (binding := self._top_imports.get(root.id)) is not None
            and _precedes(binding, call)
        )

    def standard_open(self, call: ast.Call) -> bool:
        """Only an unshadowed builtin or a proven import has the file/mode signature."""
        if self.name_of(call.func) in {"builtins.open", "io.open"}:
            return self.imported(call, {"builtins.open", "io.open"})
        return (
            isinstance(call.func, ast.Name)
            and call.func.id == "open"
            and not self.imports["open"]
            and not self.rebound["open"]
            and not self._dynamic
            and "builtins.open" not in self._changed_attrs
        )

    def _stable(self, value: ast.expr) -> bool:
        return (
            isinstance(value, ast.Name)
            and not self._dynamic
            and self.rebound[value.id] == 1
            and not self.imports[value.id]
        )

    def _origin(self, value: ast.expr) -> ast.expr:
        # Every step goes strictly backwards. Self-references and cycles stop here.
        names = []
        while self._stable(value):
            assigned = self._assignments.get(value.id)
            if assigned is None or not _precedes(assigned, value):
                break
            names.append(value.id)
            value = self._origins.get(value.id, assigned)
        for name in names:
            self._origins[name] = value
        return value

    def path(self, value: ast.expr) -> bool:
        value = self._origin(value)
        return (
            isinstance(value, ast.Call)
            and self.name_of(value.func) in _PATH_CLASSES
            and self.imported(value)
        )

    def zip_handle(self, value: ast.expr) -> bool:
        """The caller checks every ZipFile constructor's mode before inspecting uses."""
        value = self._origin(value)
        if self._stable(value) and value.id in self._handles:
            context, block = self._handles[value.id]
            if not _precedes(context, value) or _precedes(block, value):
                return False
            value = self._origin(context)
        return isinstance(value, ast.Call) and self.name_of(value.func) in ZIP_CLASSES

    def string_replace(self, node: ast.expr) -> bool:
        """Inspect the receiver only. Nested arguments still get their own write checks."""
        if not isinstance(node, ast.Attribute) or node.attr != "replace":
            return False
        # Reuse evidence within this tree only. Repeated replacements of a
        # prior result should not traverse the entire chain for each use.
        chain = [node]
        value = self._origin(node.value)
        while isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
            if value.func in self._text_results:
                break
            if value.func.attr == "read_text":
                if not self.path(value.func.value):
                    return False
                break
            if value.func.attr not in _TEXT_METHODS:
                return False
            chain.append(value.func)
            value = self._origin(value.func.value)
        else:
            literal = isinstance(value, ast.Constant) and isinstance(value.value, str | bytes)
            if not literal and not (
                isinstance(value, ast.Attribute)
                and value.attr in {"stem", "name", "suffix"}
                and self.path(value.value)
            ):
                return False
        self._text_results.update(chain)
        return True
