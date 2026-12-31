"""Rule: warn when error handling patterns are removed from code."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from agentlint.core.analysis import scoped_statements
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import JS_TS_EXTENSIONS, NATIVE_HANDLERS
from agentlint.packs.quality.guard_sites import (
    EmptyClause,
    GuardIndex,
    PythonGuard,
    exposed_calls,
    first_action,
    local_sites,
    match_sites,
)
from agentlint.utils.git import ignored_output

_TEST_PATTERNS = re.compile(
    r"(?:^|/)(?:tests?|specs?)(?:_|/)|_test\.|\.test\.|\.spec\.", re.IGNORECASE
)


def _python_guards(tree: ast.Module, *, include_empty: bool = False) -> list[PythonGuard]:
    """Track None checks, conditional raises, handlers and cleanup by lexical owner."""
    guards = []
    for scope, node in scoped_statements(tree):
        if isinstance(node, ast.If):
            test = node.test
            checks_none = (
                isinstance(test, ast.Compare)
                and any(
                    isinstance(value, ast.Constant) and value.value is None
                    for value in [test.left, *test.comparators]
                )
                and any(isinstance(op, ast.Is | ast.IsNot) for op in test.ops)
            )
            # A nested function or child branch owns its own raises. An empty
            # replacement can match a previous guard but cannot establish one.
            if (
                checks_none
                or any(isinstance(stmt, ast.Raise) for stmt in node.body)
                or (include_empty and first_action(node.body) is None)
            ):
                guards.append(
                    PythonGuard(scope, "guard", ast.dump(test), node, node.lineno, node.body)
                )
            direct_else_raise_line = next(
                (stmt.lineno for stmt in node.orelse if isinstance(stmt, ast.Raise)), None
            )
            if node.orelse and (
                direct_else_raise_line or (include_empty and first_action(node.orelse) is None)
            ):
                guards.append(
                    PythonGuard(
                        scope,
                        "guard",
                        "else:" + ast.dump(test),
                        node,
                        direct_else_raise_line or node.orelse[0].lineno,
                        node.orelse,
                    )
                )
        elif isinstance(node, ast.Try | ast.TryStar):
            for handler in node.handlers:
                caught = ast.dump(handler.type) if handler.type else "*"
                guards.append(
                    PythonGuard(scope, "handler", caught, node, handler.lineno, handler.body)
                )
            if node.finalbody:
                guards.append(
                    PythonGuard(scope, "handler", "finally", node, node.lineno, node.finalbody)
                )
    return guards


def _compare_guards(
    old: list[PythonGuard], new: list[PythonGuard], after: str
) -> tuple[list[PythonGuard], list[EmptyClause]]:
    """Compare clause bodies independently, including siblings on the same try."""
    statements = {g.statement for g in old + new}
    # All except/finally clauses on a try share the same (potentially large) tree.
    signatures = {node: ast.dump(node) for node in statements}
    bodies = {
        node: tuple(ast.dump(item) for item in node.body)
        for node in statements
        if isinstance(node, ast.Try | ast.TryStar)
    }

    def protected_block(guard: PythonGuard):
        if guard.kind == "handler" and guard.condition != "finally":
            # Changing the exception type on the same protected block keeps
            # a handler. The Python pack checks a bare exception separately.
            return guard.scope, "except", bodies[guard.statement]
        return guard.key

    missing, pairs = match_sites(
        old,
        new,
        lambda g: (g.key, signatures[g.statement]),
        lambda g: (g.key, bodies.get(g.statement)),
        protected_block,
        lambda g: g.key,
    )
    lines = after.splitlines()
    emptied = [
        EmptyClause(".".join(before.scope), before.kind, action, current.clause_line(lines))
        for before, current in pairs
        if (action := before.action) is not None and current.action is None
    ]
    return missing, emptied


def _is_generator(function: ast.FunctionDef) -> bool:
    """Calling a generator does not execute its guard."""
    pending = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Yield | ast.YieldFrom):
            return True
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            pending.extend(ast.iter_child_nodes(node))
    return False


def _verified_relocation(
    context: RuleContext,
    old: ast.Module,
    new: ast.Module,
    missing: PythonGuard,
    relocated: dict[ast.Call, ast.stmt],
) -> bool:
    """Recognize a direct extraction only from the same inspected patch.

    Require the same guard AST, direct invocation in the original scope, exact
    import target and unchanged argument bindings. A helper-like name alone is
    not evidence that handling survived.
    """
    try:
        new_bindings = context.analysis.bindings(new)
        root = Path(context.project_dir).resolve()
        current = (root / (context.file_path or "")).resolve()
        patch = context.analysis.patch
        if patch is not None and patch.inspected is not None:
            inspected = patch.inspected
        else:
            inspected = {Path(path).resolve(): text for path, text in context.related_files.items()}
            if patch is not None:
                patch.inspected = inspected
        helpers = {}
        for stmt in new.body:
            if not isinstance(stmt, ast.ImportFrom) or not stmt.module:
                continue
            base = current.parent
            for _ in range(max(0, stmt.level - 1)):
                base = base.parent
            relative = Path(*stmt.module.split(".")).with_suffix(".py")
            targets = (
                [base / relative] if stmt.level else [root / relative, root / "src" / relative]
            )
            targets = [
                path
                for path in (candidate.resolve() for candidate in targets)
                if path in inspected and path.is_relative_to(root)
            ]
            if len(targets) != 1:
                continue
            path = targets[0]
            module = context.analysis.python_tree(
                inspected[path],
                NoErrorHandlingRemoval.id,
                str(path),
                snapshot="related",
                status="partial",
            )
            if module is None:
                return False
            module_bindings = context.analysis.bindings(module)
            for alias in stmt.names:
                functions = [
                    node
                    for node in module.body
                    if isinstance(node, ast.FunctionDef) and node.name == alias.name
                ]
                if (
                    len(functions) == 1
                    and module_bindings[alias.name] == 1
                    and new_bindings[alias.asname or alias.name] == 1
                ):
                    helpers[alias.asname or alias.name] = functions[0]

        def scopes(tree):
            if not missing.scope:
                return [tree]
            return [
                node
                for parent, node in scoped_statements(tree)
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and (*parent, node.name) == missing.scope
            ]

        guard = missing.statement
        # A helper has its own frame: exits and local bindings cannot be
        # moved there without changing the caller's behavior.
        if any(
            isinstance(node, ast.Return | ast.Break | ast.Continue | ast.Yield | ast.YieldFrom)
            or isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Store | ast.Del)
            for node in ast.walk(guard)
        ):
            return False
        guarded_names = {node.id for node in ast.walk(guard) if isinstance(node, ast.Name)}
        old_scopes = [scope for scope in scopes(old) if guard in scope.body]
        new_scopes = scopes(new)
        if len(old_scopes) != 1 or len(new_scopes) != 1:
            return False
        dependencies = guarded_names.intersection(context.analysis.bindings(old_scopes[0]))
        reachable = []
        for statement in new_scopes[0].body:
            reachable.append(statement)
            if any(
                isinstance(node, ast.Return | ast.Raise | ast.Break | ast.Continue)
                for node in ast.walk(statement)
            ):
                break
        for index, stmt in enumerate(reachable):
            call = getattr(stmt, "value", None)
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name):
                continue
            if any(
                isinstance(node, ast.Name) and node.id in guarded_names
                for preceding in reachable[:index]
                for node in ast.walk(preceding)
            ):
                continue
            helper = helpers.get(call.func.id)
            if helper is None or helper.decorator_list or call.keywords or _is_generator(helper):
                continue
            params = helper.args.posonlyargs + helper.args.args
            if (
                helper.args.vararg
                or helper.args.kwarg
                or helper.args.kwonlyargs
                or len(params) != len(call.args)
                or not dependencies.issubset(param.arg for param in params)
                or any(
                    not isinstance(arg, ast.Name) or arg.id != param.arg
                    for arg, param in zip(call.args, params, strict=True)
                )
            ):
                continue
            body = helper.body
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                body = body[1:]
            if (
                body
                and ast.dump(body[0]) == ast.dump(guard)
                and relocated.setdefault(call, guard) is guard
            ):
                return True
        return False
    except (SyntaxError, ValueError, RecursionError, OSError):
        return False


def _is_code_file(path: str) -> bool:
    return path.endswith((".py", *JS_TS_EXTENSIONS, *NATIVE_HANDLERS))


def _deleted_file(context: RuleContext, rule: Rule, line: int, count: int) -> list[Violation]:
    if ignored_output(
        context.project_dir,
        context.relative_file_path or "",
        {"test-results", "test-output", "tmp", ".tmp"},
    ):
        return []
    return [
        Violation(
            rule_id=rule.id,
            message=(
                f"Deleting this file removes {count} error-handling sites"
                if count > 1
                else "Deleting this file removes error handling"
            ),
            severity=rule.severity,
            file_path=context.file_path,
            line=line,
            operation="delete",
            suggestion="Verify the protected behavior is retired or preserved by the replacement.",
        )
    ]


class NoErrorHandlingRemoval(Rule):
    """Warn when error handling is removed from code."""

    id = "no-error-handling-removal"
    description = "Warns when an edit removes or empties a guard, handler or cleanup block"
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "quality"
    tool_names = ("Write", "Edit")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        file_path = context.file_path or ""
        if not file_path or not _is_code_file(file_path):
            context.analysis.skipped_rules[self.id] = "unsupported"
            return []

        old_content = context.file_content_before
        if not old_content:
            context.analysis.skipped_rules[self.id] = "no_baseline"
            return []

        # Skip test files
        if _TEST_PATTERNS.search((context.relative_file_path or file_path).replace("\\", "/")):
            context.analysis.skipped_rules[self.id] = "exempt"
            return []

        new_content = context.proposed_content
        move = context.file_move
        if (
            move
            and move.source == file_path
            and Path(move.destination).suffix == Path(file_path).suffix
        ):
            new_content = move.after
        if new_content is None:
            return []

        rule_config = context.config.get(self.id, {})
        if not rule_config.get("enabled", True):
            return []

        context.analysis.checked_rules.add(self.id)
        deleting = (
            not move
            and context.tool_input.get("patch_action") == "delete"
            and context.related_files.get(file_path) == ""
        )
        review = {}
        exposed = []
        if file_path.endswith(".py"):
            old = context.analysis.python_tree(old_content, self.id, file_path, snapshot="before")
            new = context.analysis.python_tree(new_content, self.id, file_path)
            guards = _python_guards(old) if old is not None else []
            if not guards:
                return []
            if deleting:
                return _deleted_file(context, self, min(g.line for g in guards), len(guards))
            if new is None:
                return [
                    Violation(
                        rule_id=self.id,
                        message="Could not verify that existing error handling survived this edit",
                        severity=self.severity,
                        file_path=file_path,
                        suggestion="Check the Python syntax and verify the original guard is preserved.",
                    )
                ]
            relocated: dict[ast.Call, ast.stmt] = {}
            current = _python_guards(new, include_empty=True)
            missing, emptied = _compare_guards(guards, current, new_content)
            unverified = [
                guard
                for guard in missing
                if not context.related_files
                or not _verified_relocation(context, old, new, guard, relocated)
            ]
            locations = [(g.line, g.kind, ".".join(g.scope)) for g in unverified]
            by_line = local_sites(
                file_path, old_content, new_content, old, new, unverified, current
            )
            review = {loc: by_line.get(loc[0], []) for loc in locations}
            removed = {guard.statement for guard in missing}
            retained = {
                guard.statement: guard.scope
                for guard in guards
                if guard.kind == "handler"
                and guard.condition != "finally"
                and guard.statement not in removed
            }
            exposed = exposed_calls(old, new, retained)
        else:
            from agentlint.packs.quality.tree_guards import removed_handlers

            changes = removed_handlers(
                file_path, old_content, new_content, context.analysis, self.id
            )
            if changes is None:
                return [
                    Violation(
                        rule_id=self.id,
                        message="Could not verify that existing error handling survived this edit",
                        severity=self.severity,
                        file_path=file_path,
                        suggestion="Check the module syntax and verify the original handler is preserved.",
                    )
                ]
            locations, emptied, review = changes
            if deleting and locations:
                return _deleted_file(context, self, locations[0][0], len(locations))
        previous = old_content.splitlines()

        def message(line: int, kind: str, scope: str) -> str:
            owner = f" in {scope}" if scope else ""
            sites = review.get((line, kind, scope), [])
            if len(sites) == 3 and sites[1]["kind"] == "call" and sites[2]["kind"] == "handler":
                candidate = sites[2]
                path = context.relative_file_path or file_path
                return (
                    f"Local {kind} removed{owner}. Possible relocation to "
                    f"{candidate['symbol']} at {path}:{candidate['line']} via call on line {sites[1]['line']}."
                )
            return f"Local {kind} removed or relocated{owner}: {previous[line - 1].strip()}"

        findings = [
            Violation(
                rule_id=self.id,
                message=message(line, kind, scope),
                severity=self.severity,
                file_path=file_path,
                line=line,
                review_sites=review.get((line, kind, scope), []),
                suggestion=(
                    "Verify equivalent handling in the called helper. This per-file "
                    "check cannot establish removal across files. Preserve the guard "
                    "or confirm its relocation."
                ),
            )
            for line, kind, scope in sorted(locations)
        ]
        for empty in emptied:
            path = context.relative_file_path or file_path
            findings.append(
                Violation(
                    rule_id=self.id,
                    message=f"Previously active {empty.kind} now has an empty body"
                    + (f" in {empty.scope}" if empty.scope else ""),
                    severity=self.severity,
                    file_path=file_path,
                    line=empty.action,
                    review_sites=[
                        dict(
                            file_path=file_path,
                            line=line,
                            kind=kind,
                            symbol=empty.scope,
                            snapshot=snapshot,
                        )
                        for snapshot, kind, line in (
                            ("before", "action", empty.action),
                            ("after", empty.kind, empty.clause),
                        )
                    ],
                    suggestion=(
                        f"Compare the action at {path}:{empty.action} before with "
                        f"the empty clause at {path}:{empty.clause} after. "
                        "Verify the original protection still runs."
                    ),
                )
            )
        if review and context.ci_scan is None and context.analysis.patch is None:
            index = GuardIndex()
            index.add(file_path, context.analysis, old_content, new_content)
            for path, text in context.related_files.items():
                if path != file_path:
                    index.add(path, context.analysis, None, text)
            index.annotate(findings, context.project_dir)
        for before, after, symbol in exposed:
            path = context.relative_file_path or file_path
            findings.append(
                Violation(
                    rule_id=self.id,
                    message=f"Call to {symbol} moved outside its try block",
                    severity=self.severity,
                    file_path=file_path,
                    line=before,
                    review_sites=[
                        dict(
                            file_path=file_path,
                            line=line,
                            kind="call",
                            symbol=symbol,
                            snapshot=snapshot,
                        )
                        for snapshot, line in (("before", before), ("after", after))
                    ],
                    suggestion=(
                        f"Compare {path}:{before} before with {path}:{after} after. "
                        "Check whether the caller should handle exceptions from this call."
                    ),
                )
            )
        return findings
