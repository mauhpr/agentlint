"""File-local Python parsing and source-free diagnostics for incomplete checks."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field


def binding_counts(tree: ast.AST) -> Counter[str]:
    """Count possible bindings across scopes to reject ambiguous static links."""
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            names.append(node.id)
        elif isinstance(node, ast.arg):
            names.append(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.append(node.name)
        elif isinstance(node, ast.Import | ast.ImportFrom):
            names.extend(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            names.append(node.name)
    return Counter(names)


def scoped_statements(tree: ast.AST) -> Iterator[tuple[tuple[str, ...], ast.AST]]:
    """Yield statements in source order with their lexical class and function path."""
    pending: list[tuple[tuple[str, ...], ast.AST]] = [((), tree)]
    while pending:
        scope, node = pending.pop()
        yield scope, node
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            scope = (*scope, node.name)
        # Nested declarations and handlers can occur below match cases and
        # control flow, but never inside an expression.
        children = [
            child
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.stmt | ast.ExceptHandler | ast.match_case)
        ]
        pending.extend((scope, child) for child in reversed(children))


@dataclass(frozen=True)
class PythonProject:
    source: str
    requires_python: str
    interpreter_matches: bool
    retry_command: str | None

    def describe(self) -> str:
        requirement = f"{self.source} requires Python {self.requires_python}."
        if self.interpreter_matches:
            return requirement + " The running interpreter matches. Check source syntax."
        return requirement + f" Retry from the project root with {self.retry_command}"


@dataclass(frozen=True)
class AnalysisDiagnostic:
    rule_id: str
    file_path: str
    snapshot: str
    status: str
    reason: str
    line: int | None = None
    python_project: PythonProject | None = None

    def describe(self) -> str:
        location = f"{self.file_path}:{self.line}" if self.line else self.file_path
        return f"{location}  [{self.rule_id}] {self.status} ({self.snapshot}, {self.reason})"


@dataclass
class FileAnalysis:
    """Share one parse per source within an edit, never across projects or scans."""

    snapshot: str = "after"
    diagnostics: list[AnalysisDiagnostic] = field(default_factory=list)
    _trees: dict[str, ast.Module | tuple[str, int | None]] = field(default_factory=dict, repr=False)
    # Count a rule only after its language, input and exemption checks.
    checked_rules: set[str] = field(default_factory=set, repr=False)
    skipped_rules: dict[str, str] = field(default_factory=dict, repr=False)

    def parsed_tree(self, source: str) -> ast.Module | None:
        """Only expose a tree successfully inspected by a selected rule."""
        tree = self._trees.get(source)
        return tree if isinstance(tree, ast.Module) else None

    def python_tree(
        self,
        source: str,
        rule_id: str,
        file_path: str,
        *,
        snapshot: str | None = None,
        status: str = "skipped",
    ) -> ast.Module | None:
        if source not in self._trees:
            try:
                self._trees[source] = ast.parse(source)
            except (SyntaxError, ValueError, RecursionError) as exc:
                # A SyntaxError's message and traceback can contain private source.
                self._trees[source] = (type(exc).__name__, getattr(exc, "lineno", None))
        parsed = self._trees[source]
        if isinstance(parsed, ast.Module):
            return parsed
        diagnostic = AnalysisDiagnostic(
            rule_id, file_path, snapshot or self.snapshot, status, *parsed
        )
        if diagnostic not in self.diagnostics:
            self.diagnostics.append(diagnostic)
        return None
