"""Source locations to review when a local Python guard disappears.

A changed call or a nearby condition suggests where to look. Neither proves
equivalence. Only index inspected snapshots and never import project modules.
"""

from __future__ import annotations

import ast
import os
from collections import defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from agentlint.core.analysis import FileAnalysis, scoped_statements
from agentlint.models import Violation


def _site(path: str, line: int, kind: str, symbol: str) -> dict:
    return dict(file_path=path, line=line, kind=kind, symbol=symbol, snapshot="after")


def _call_name(call: ast.Call) -> str:
    target = call.func
    attributes = []
    while isinstance(target, ast.Attribute):
        attributes.append(target.attr)
        target = target.value
    if isinstance(target, ast.Name):
        return ".".join((target.id, *reversed(attributes)))
    return ""


def _unique_calls(tree: ast.Module, scopes: set[tuple[str, ...]]) -> dict:
    """Index each unambiguous call with its enclosing exception handler, if any."""
    calls = {}
    pending = [(tree, (), None)]
    while pending:
        node, scope, protected = pending.pop()
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            pending.extend((stmt, (*scope, node.name), None) for stmt in node.body)
            continue
        if isinstance(node, ast.Lambda | ast.GeneratorExp):
            # Deferred expressions can execute outside their enclosing try.
            continue
        if isinstance(node, ast.Try | ast.TryStar) and node.handlers:
            pending.extend((stmt, scope, node) for stmt in node.body)
            # These clauses can still be covered by an outer try.
            pending.extend(
                (stmt, scope, protected) for stmt in (*node.handlers, *node.orelse, *node.finalbody)
            )
            continue
        if isinstance(node, ast.Call) and scope in scopes and _call_name(node):
            key = (scope, ast.dump(node))
            calls[key] = None if key in calls else (node, protected)
        pending.extend((child, scope, protected) for child in ast.iter_child_nodes(node))
    return calls


def exposed_calls(old: ast.Module, new: ast.Module, retained: dict) -> list[tuple[int, int, str]]:
    """Find unchanged calls that left a retained try and lost all local protection."""
    if not retained:
        return []
    scopes = set(retained.values())
    previous = _unique_calls(old, scopes)
    current = _unique_calls(new, scopes)
    moves = {}
    for key, before in previous.items():
        if not before or before[1] not in retained:
            continue
        after = current.get(key)
        if after and after[1] is None:
            # Nested calls on the same line need only one review prompt.
            moves.setdefault((before[0].lineno, after[0].lineno), _call_name(before[0]))
    return [(source, target, name) for (source, target), name in sorted(moves.items())]


def local_sites(
    path: str, before: str, after: str, tree: ast.Module, locations: list[tuple[int, str, str]]
) -> dict[int, list[dict]]:
    """Pair old lines with changed calls or checks in the same edit hunk."""
    if not locations:
        return {}
    matches = {
        line: [dict(file_path=path, line=line, kind=kind, symbol=scope, snapshot="before")]
        for line, kind, scope in locations
    }
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and (name := _call_name(node)):
            sites.append(_site(path, node.lineno, "call", name))
        elif isinstance(node, ast.If | ast.ExceptHandler):
            sites.append(
                _site(
                    path, node.lineno, "condition", "if" if isinstance(node, ast.If) else "except"
                )
            )
    sites.sort(key=lambda site: site["line"])
    matcher = SequenceMatcher(None, before.splitlines(), after.splitlines())
    for group in matcher.get_grouped_opcodes(1):
        for index, (op, start, end, first, last) in enumerate(group):
            if op != "replace":
                continue
            # A single unchanged assignment header can separate the lookup
            # from validation of the returned value.
            if index + 2 < len(group) and group[index + 1][2] - end == 1:
                last = group[index + 2][4]
            for line, entries in matches.items():
                if start < line <= end:
                    candidates = [site for site in sites if first < site["line"] <= last]
                    entries.extend(candidates[:3])
    return matches


def _imports(tree: ast.Module) -> dict[str, tuple[str, str]]:
    names = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                key = alias.asname or alias.name
                names[key] = (node.module, alias.name) if key not in names else None
    return {key: name for key, name in names.items() if name}


def _assigned_calls(tree: ast.Module, imports: dict) -> dict:
    """Only a unique assignment to the same name in the same scope links two calls."""
    calls = defaultdict(list)
    for scope, node in scoped_statements(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        value = node.value
        while isinstance(value, ast.IfExp | ast.Await):
            value = value.body if isinstance(value, ast.IfExp) else value.value
        if isinstance(value, ast.Call) and (name := _call_name(value)) in imports:
            calls[scope, target.id].append((imports[name], value.lineno, name))
    return {key: items[0] for key, items in calls.items() if len(items) == 1}


class GuardIndex:
    """Compact call and validation index shared by the files of one CI comparison."""

    def __init__(self):
        self.imports = {}
        self.definitions = defaultdict(list)
        self.replacements = defaultdict(list)

    def add(self, path: str, analysis: FileAnalysis, before: str | None, after: str) -> None:
        new = analysis.parsed_tree(after)
        # New helper modules have no previous guard to compare and may be
        # untouched by the other rules. Inspect potential validation sites.
        if new is None and not before and "def " in after and ("if " in after or "except" in after):
            new = analysis.python_tree(
                after, "no-error-handling-removal", path, snapshot="related", status="partial"
            )
        if new is None:
            return
        imports = self.imports[path] = _imports(new)
        for node in new.body:
            if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            checks = {}
            for scope, stmt in scoped_statements(node):
                if scope == (node.name,) and isinstance(stmt, ast.If | ast.ExceptHandler):
                    kind = "guard" if isinstance(stmt, ast.If) else "handler"
                    checks.setdefault(kind, _site(path, stmt.lineno, "validation", node.name))
            self.definitions[node.name].append((path, checks))

        old = analysis.parsed_tree(before) if before else None
        if old is None:
            return
        previous = _assigned_calls(old, _imports(old))
        for key, (target, line, name) in _assigned_calls(new, imports).items():
            if key in previous and previous[key][0] != target:
                self.replacements[previous[key][0]].append(_site(path, line, "call", name))

    @staticmethod
    def _matches(path: str, module: str) -> bool:
        return Path(path).as_posix().endswith("/" + module.replace(".", "/") + ".py")

    def annotate(self, findings: list[Violation], root: str) -> None:
        for issue in findings:
            if issue.rule_id != "no-error-handling-removal" or not issue.review_sites:
                continue
            sites = issue.review_sites
            source = sites[0]
            if source["kind"] == "call":
                # An exact before/after pair already identifies the moved call.
                continue
            for (module, name), calls in self.replacements.items():
                if source["symbol"] == name and self._matches(source["file_path"], module):
                    sites.extend(calls[:2])
            for call in list(sites):
                if call["kind"] != "call":
                    continue
                target = self.imports.get(call["file_path"], {}).get(call["symbol"])
                if not target:
                    continue
                module, name = target
                found = [
                    checks for path, checks in self.definitions[name] if self._matches(path, module)
                ]
                if (
                    len(found) == 1
                    and (check := found[0].get(source["kind"]))
                    and check not in sites
                ):
                    sites.append(check)

            def location(site: dict) -> str:
                path = os.path.relpath(os.path.join(root, site["file_path"]), root)
                return f"{path}:{site['line']} ({site['symbol'] or 'module'})"

            if len(sites) > 1:
                candidates = ", ".join(location(site) for site in sites[1:])
                issue.suggestion = (
                    f"Before {location(source)}. Review possible replacements at {candidates}. "
                    "Check the new condition or helper. Equivalent handling is unverified."
                )
            else:
                issue.suggestion = (
                    f"Before {location(source)}. No replacement identified in the inspected changes. "
                    "Check the caller and any extracted helper."
                )
