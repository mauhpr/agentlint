"""Source locations to review when a local Python guard disappears.

A changed call or a nearby condition suggests where to look. Neither proves
equivalence. Only index inspected snapshots and never import project modules.
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from agentlint.core.analysis import FileAnalysis, scoped_statements
from agentlint.models import Violation

_Site = TypeVar("_Site")


def match_sites(
    old: list[_Site], new: list[_Site], *keys: Callable
) -> tuple[list[_Site], list[tuple[_Site, _Site]]]:
    """Consume each retained site once, strongest evidence first, then source order."""
    pairs = []
    for key in keys:
        if not old or not new:
            break
        available = defaultdict(deque)
        for index, site in enumerate(new):
            available[key(site)].append(index)
        missing, used = [], set()
        for site in old:
            if matches := available.get(key(site)):
                index = matches.popleft()
                pairs.append((site, new[index]))
                used.add(index)
            else:
                missing.append(site)
        old = missing
        new = [site for i, site in enumerate(new) if i not in used]
    return old, pairs


@dataclass(frozen=True)
class EmptyClause:
    scope: str
    kind: str
    action: int
    clause: int


def first_action(body: list[ast.stmt]) -> int | None:
    """Ignore placeholders and standalone literal expressions in a protected clause."""
    for stmt in body:
        if isinstance(stmt, ast.Pass) or (
            isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant)
        ):
            continue
        return stmt.lineno
    return None


@dataclass(frozen=True)
class PythonGuard:
    scope: tuple[str, ...]
    kind: str
    condition: str
    statement: ast.If | ast.Try | ast.TryStar
    line: int
    body: list[ast.stmt]

    @property
    def action(self) -> int | None:
        return first_action(self.body)

    def clause_line(self, lines: list[str]) -> int:
        # Neither finally nor else has its own header node in the Python AST.
        if self.condition == "finally" or self.condition.startswith("else:"):
            header = r"\s*finally\b" if self.condition == "finally" else r"\s*else\b"
            return next(
                (
                    line
                    for line in range(self.body[0].lineno, self.statement.lineno, -1)
                    if re.match(header, lines[line - 1])
                ),
                self.body[0].lineno,
            )
        return self.line

    @property
    def key(self) -> tuple[tuple[str, ...], str, str]:
        return self.scope, self.kind, self.condition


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


def _functions(tree: ast.Module) -> dict:
    functions = defaultdict(list)
    for parent, node in scoped_statements(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            functions[(*parent, node.name)].append(node)
    return dict(functions)


def _replacement(
    path: str, source: PythonGuard, current: list[PythonGuard], old: dict, new: dict, calls: dict
) -> list[dict]:
    """Link only a unique renamed owner or a directly called local helper."""
    scope = source.scope
    if not scope or len(old.get(scope, ())) != 1 or len(new.get(scope, ())) > 1:
        return []
    original = old[scope][0]
    candidates = []
    for guard in current:
        if (
            not guard.scope
            or guard.scope == scope
            or guard.scope[:-1] != scope[:-1]
            or len(new.get(guard.scope, ())) != 1
            or guard.kind != source.kind
            or guard.condition != source.condition
            or not guard.action
        ):
            continue
        target = new[guard.scope][0]
        symbol = ".".join(guard.scope)
        sites = []
        if scope in new:
            name = target.name
            links = [
                call
                for call in calls[scope]
                if _call_name(call) in {name, f"self.{name}", f"cls.{name}"}
            ]
            if not links:
                continue
            # Several call sites can still point to a single validation site.
            sites.extend(
                _site(path, call.lineno, "call", _call_name(call))
                for call in sorted(links, key=lambda call: call.lineno)[:2]
            )
        elif (
            guard.scope in old
            or type(original) is not type(target)
            or ast.dump(original.args) != ast.dump(target.args)
        ):
            continue
        sites.append(_site(path, guard.line, "validation", symbol))
        if guard.condition == "finally":
            sites.append(_site(path, guard.action, "action", symbol))
        candidates.append(sites)
    return candidates[0] if len(candidates) == 1 else []


def local_sites(
    path: str,
    before: str,
    after: str,
    old: ast.Module,
    tree: ast.Module,
    missing: list[PythonGuard],
    current: list[PythonGuard],
) -> dict[int, list[dict]]:
    """Prefer structural evidence, then changes in the same scope and edit hunk."""
    if not missing:
        return {}
    from difflib import SequenceMatcher

    previous, functions = _functions(old), _functions(tree)
    calls, sites = defaultdict(list), defaultdict(list)
    for (scope, _), entry in _unique_calls(tree, {g.scope for g in missing}).items():
        if entry:
            call = entry[0]
            calls[scope].append(call)
            sites[scope].append(_site(path, call.lineno, "call", _call_name(call)))
    for scope, node in scoped_statements(tree):
        if isinstance(node, ast.If | ast.ExceptHandler):
            sites[scope].append(
                _site(
                    path, node.lineno, "condition", "if" if isinstance(node, ast.If) else "except"
                )
            )
    matches = {}
    for guard in missing:
        source = dict(
            file_path=path,
            line=guard.line,
            kind=guard.kind,
            symbol=".".join(guard.scope),
            snapshot="before",
        )
        matches[guard.line] = [
            source,
            *_replacement(path, guard, current, previous, functions, calls),
        ]
    matcher = SequenceMatcher(None, before.splitlines(), after.splitlines())
    for group in matcher.get_grouped_opcodes(1):
        for index, (op, start, end, first, last) in enumerate(group):
            if op != "replace":
                continue
            # A single unchanged assignment header can separate the lookup
            # from validation of the returned value.
            if index + 2 < len(group) and group[index + 1][2] - end == 1:
                last = group[index + 2][4]
            for guard in missing:
                entries = matches[guard.line]
                if len(entries) == 1 and start < guard.line <= end:
                    candidates = [s for s in sites[guard.scope] if first < s["line"] <= last]
                    entries.extend(sorted(candidates, key=lambda s: s["line"])[:3])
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
        self.departures = {}
        self.arrivals = defaultdict(list)
        self.origins = defaultdict(set)

    def _moves(self, path: str, old: ast.Module | None, new: ast.Module) -> None:
        """Link a unique intact top-level function across the compared modules.

        Comments and wrapping can change line numbers. Pair statements by tree
        position after comparing the entire definition, including the signature.
        """
        previous = _functions(old) if old else {}
        current = _functions(new)
        for functions, other, arriving in ((previous, current, False), (current, previous, True)):
            for scope, nodes in functions.items():
                if len(scope) != 1 or scope in other or len(nodes) != 1:
                    continue
                function = nodes[0]
                guards = [
                    node.lineno
                    for owner, node in scoped_statements(function)
                    if owner == scope
                    and isinstance(node, ast.If | ast.ExceptHandler | ast.Try | ast.TryStar)
                ]
                if not guards:
                    continue
                signature = hashlib.sha256(ast.dump(function).encode()).digest()
                if arriving:
                    self.arrivals[signature].append((path, guards))
                else:
                    self.origins[signature].add(path)
                    for i, line in enumerate(guards):
                        self.departures[path, line] = (signature, i)

    def add(self, path: str, analysis: FileAnalysis, before: str | None, after: str) -> None:
        # Codex groups all languages from a patch in the same set of related files.
        if not path.endswith(".py"):
            return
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
                    checks[kind] = (
                        _site(path, stmt.lineno, "validation", node.name)
                        if kind not in checks
                        and any(not isinstance(s, ast.Pass) for s in stmt.body)
                        else None
                    )
            self.definitions[node.name].append((path, checks))

        old = analysis.parsed_tree(before) if before else None
        if old is not None or not before:
            self._moves(path, old, new)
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
            if source["kind"] in {"call", "action"}:
                # An exact before/after pair already identifies the change.
                continue
            if moved := self.departures.get((source["file_path"], source["line"])):
                signature, position = moved
                targets = self.arrivals[signature]
                if len(self.origins[signature]) == len(targets) == 1:
                    path, lines = targets[0]
                    sites.append(_site(path, lines[position], "validation", source["symbol"]))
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
                relocation = any(s["kind"] in {"validation", "handler"} for s in sites[1:])
                summary = "Possible relocation. " if relocation else ""
                issue.suggestion = (
                    f"{summary}Before {location(source)}. Review possible replacements at {candidates}. "
                    "Check the new condition or helper. Equivalent handling is unverified."
                )
            else:
                issue.suggestion = (
                    f"Before {location(source)}. No replacement identified in the inspected changes. "
                    "Check the caller and any extracted helper."
                )
