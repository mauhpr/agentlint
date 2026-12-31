"""Per-change syntax, shared semantic facts and source-free analysis diagnostics."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from tree_sitter import Node

    from agentlint.core.script import ScriptFacts


class Certainty(StrEnum):
    """Strength of a particular observation, independent of policy severity."""

    CONFIRMED = "confirmed"
    POSSIBLE = "possible"
    UNKNOWN = "unknown"
    VERIFIED = "verified"


@dataclass(frozen=True)
class VerifiedFact:
    """A positive proof with a narrow claim. Silence alone never produces a fact."""

    rule_id: str
    file_path: str
    snapshot: str
    reason: str
    line: int | None = None
    certainty: Certainty = field(default=Certainty.VERIFIED, init=False)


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
    certainty: Certainty = field(default=Certainty.UNKNOWN, init=False)

    def describe(self) -> str:
        location = f"{self.file_path}:{self.line}" if self.line else self.file_path
        return f"{location}  [{self.rule_id}] {self.status} ({self.snapshot}, {self.reason})"


@dataclass
class PatchAnalysis:
    """Derived facts shared by one patch, without retaining its source trees."""

    snapshots: dict[str, Any] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    advisory_index: dict[tuple[str, str], list[dict]] | None = None
    inspected: dict[Path, str] | None = None


@dataclass
class FileAnalysis:
    """Share one parse per source within an edit, never across projects or scans."""

    snapshot: str = "after"
    diagnostics: list[AnalysisDiagnostic] = field(default_factory=list)
    verified: list[VerifiedFact] = field(default_factory=list)
    _trees: dict[str, ast.Module | tuple[str, int | None]] = field(default_factory=dict, repr=False)
    _bindings: dict[ast.AST, Counter[str]] = field(default_factory=dict, repr=False)
    _roots: dict[tuple[str, str], Node] = field(default_factory=dict, repr=False)
    _scripts: dict[Node, ScriptFacts] = field(default_factory=dict, repr=False)
    # Count a rule only after its language, input and exemption checks.
    checked_rules: set[str] = field(default_factory=set, repr=False)
    skipped_rules: dict[str, str] = field(default_factory=dict, repr=False)

    patch: PatchAnalysis | None = field(default=None, repr=False)

    def release_parses(self) -> None:
        """Retain the evidence for reports without retaining the source trees."""
        self.patch = None
        self._trees.clear()
        self._bindings.clear()
        self._roots.clear()
        self._scripts.clear()

    def bindings(self, tree: ast.AST) -> Counter[str]:
        if tree not in self._bindings:
            self._bindings[tree] = binding_counts(tree)
        return self._bindings[tree]

    def _cached_root(self, source: str, suffix: str) -> Node:
        from agentlint.utils.syntax import parse

        key = suffix, source
        if key not in self._roots:
            self._roots[key] = parse(source, suffix)
        return self._roots[key]

    def syntax_root(
        self,
        source: str,
        rule_id: str,
        file_path: str,
        *,
        language: str = "JS/TS",
        snapshot: str | None = None,
        fragment: bool = False,
    ) -> Node | None:
        """Cache the actual parse separately from any JSX fragment recovery."""
        suffix = Path(file_path).suffix
        root = self._cached_root(source, suffix)
        if root.has_error and fragment and source.lstrip().startswith("<"):
            root = self._cached_root("<>" + source + "</>", suffix)
        if not root.has_error:
            return root
        while not (root.is_error or root.is_missing):
            root = next(child for child in root.children if child.has_error)
        diagnostic = AnalysisDiagnostic(
            rule_id,
            file_path,
            snapshot or self.snapshot,
            "skipped",
            f"{language} syntax error",
            root.start_point.row + 1,
        )
        if diagnostic not in self.diagnostics:
            self.diagnostics.append(diagnostic)
        return None

    def script_facts(self, root: Node) -> ScriptFacts:
        from agentlint.core.script import ScriptFacts

        if root not in self._scripts:
            self._scripts[root] = ScriptFacts(root)
        return self._scripts[root]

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
