"""Rule: detect SQL injection via string interpolation in Python files."""

from __future__ import annotations

import ast
import re
from pathlib import PurePosixPath

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.file_patterns import exempt_test_file

_SQL_KEYWORDS = {"SELECT", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE"}
_SQL_ALTERNATION = "|".join(_SQL_KEYWORDS)

# f-string SQL: f"SELECT ... {
_FSTRING_SQL_RE = re.compile(
    r"""f['"](""" + _SQL_ALTERNATION + r""")\b""",
    re.IGNORECASE,
)

# .format() SQL: "SELECT ...".format(
_FORMAT_SQL_RE = re.compile(
    r"""['"](?:""" + _SQL_ALTERNATION + r""")\b[^'"]*['"]\.format\s*\(""",
    re.IGNORECASE,
)

# String concat: "SELECT " +
_CONCAT_SQL_RE = re.compile(
    r"""['"](?:""" + _SQL_ALTERNATION + r""")\b[^'"]*['"]\s*\+""",
    re.IGNORECASE,
)

# % operator: "SELECT ... %s" %
_PERCENT_SQL_RE = re.compile(
    r"""['"](?:""" + _SQL_ALTERNATION + r""")\b[^'"]*%[sd][^'"]*['"]\s*%""",
    re.IGNORECASE,
)


def _literal(node: ast.expr) -> str:
    while isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        node = node.left
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""


def _template(node: ast.expr) -> str:
    """Read only literal fragments, keeping clauses after a dynamic table name."""
    if isinstance(node, ast.JoinedStr):
        return "".join(
            _literal(part) if isinstance(part, ast.Constant) else "?" for part in node.values
        )
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Add):
            return _template(node.left) + _template(node.right)
        if isinstance(node.op, ast.Mod):
            return _literal(node.left)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"format", "format_map"}
    ):
        return _literal(node.func.value)
    return _literal(node) or "?"


def _name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id.lower()
    return node.attr.lower() if isinstance(node, ast.Attribute) else ""


def _sql_expression(node: ast.expr, keyword: str, parents: dict[ast.AST, ast.AST]) -> bool:
    """Distinguish statements and query fragments from instructions in UI copy."""
    if keyword not in _SQL_KEYWORDS:
        return True  # Explicit project keywords retain their configured meaning.
    parent = parents.get(node)
    while isinstance(parent, ast.BinOp) and isinstance(parent.op, ast.Add) and parent.left is node:
        node, parent = parent, parents.get(parent)
    if isinstance(parent, ast.keyword):
        parent = parents.get(parent)
    if isinstance(parent, ast.Call) and _name(parent.func) in {
        "execute",
        "executemany",
        "executescript",
        "query",
        "raw",
        "sql",
        "text",
        "read_sql",
    }:
        return True
    if isinstance(parent, ast.Assign | ast.AnnAssign):
        targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
        if any(
            _name(target).split("_")[-1] in {"q", "query", "sql", "statement", "stmt"}
            for target in targets
        ):
            return True

    tail = _template(node).lstrip()[len(keyword) :].strip().upper()
    if keyword == "UPDATE":
        return bool(re.search(r"\bSET\s+(?:[?{%]|[^;]*=)", tail))
    if keyword == "INSERT":
        return bool(re.search(r"^(?:(?:OR \w+|IGNORE)\s+)?INTO\b|\b(?:VALUES\s*\(|SELECT\b)", tail))
    if keyword == "DELETE":
        return bool(re.search(r"^(?:\w+\s+)?FROM\b|\bWHERE\b", tail))
    if keyword == "SELECT":
        return bool(
            re.search(
                r"^(?:[*?{%('\"\x60\d]|\w+\s*\()|\b(?:AS|FROM|WHERE|LIMIT|UNION|DISTINCT|GROUP BY|ORDER BY)\b",
                tail,
            )
        )
    return bool(
        re.match(
            r"(?:(?:OR\s+REPLACE|GLOBAL|LOCAL|TEMP(?:ORARY)?|VIRTUAL|UNLOGGED|UNIQUE|MATERIALIZED)\s+)*"
            r"(?:TABLE|INDEX|VIEW|SCHEMA|DATABASE|TRIGGER|PROCEDURE|FUNCTION|SEQUENCE|ROLE|USER|TYPE|EXTENSION|POLICY)\b",
            tail,
        )
    )


def _interpolations(tree: ast.Module, keywords: set[str]) -> dict[int, str]:
    """Locate executable interpolations. Never search strings for embedded Python."""
    findings = {}
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr) and any(
            isinstance(arg, ast.FormattedValue) for arg in node.values
        ):
            prefix = _literal(node.values[0])
            kind = "f-string SQL interpolation"
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"format", "format_map"}
            and (node.args or node.keywords)
        ):
            prefix = _literal(node.func.value)
            kind = ".format() SQL interpolation"
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mod):
            if isinstance(node.op, ast.Add) and isinstance(node.right, ast.Constant):
                continue
            prefix = _literal(node.left)
            kind = (
                "string concatenation in SQL"
                if isinstance(node.op, ast.Add)
                else "% operator SQL interpolation"
            )
        else:
            continue
        if (
            (match := re.match(r"\s*(\w+)\b", prefix))
            and (keyword := match[1].upper()) in keywords
            and _sql_expression(node, keyword, parents)
        ):
            findings.setdefault(node.lineno, kind)
    return findings


def _partial_matches(content: str, extra_keywords: list[str]) -> dict[int, str]:
    """Keep conservative text checks available while an edit is incomplete."""
    patterns = [
        (_FSTRING_SQL_RE, "f-string SQL interpolation"),
        (_FORMAT_SQL_RE, ".format() SQL interpolation"),
        (_CONCAT_SQL_RE, "string concatenation in SQL"),
        (_PERCENT_SQL_RE, "% operator SQL interpolation"),
    ]
    if extra_keywords:
        joined = "|".join(re.escape(k) for k in extra_keywords)
        patterns.append(
            (
                re.compile(r"""f['"](?:""" + joined + r""")\b""", re.IGNORECASE),
                "f-string interpolation with custom keyword",
            )
        )
    findings = {}
    for line_num, line in enumerate(content.splitlines(), start=1):
        if not line.lstrip().startswith("#"):
            for pattern, desc in patterns:
                if pattern.search(line):
                    findings[line_num] = desc
                    break
    return findings


class NoSqlInjection(Rule):
    """Detect SQL injection via string interpolation in Python files."""

    id = "no-sql-injection"
    description = "Prevents SQL injection via string interpolation"
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "python"
    tool_names = ("Write", "Edit")
    compare_snapshots = True

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        file_path = context.file_path
        if not file_path or not file_path.endswith(".py"):
            return []

        relative = (context.relative_file_path or file_path).replace("\\", "/")
        if exempt_test_file(relative, {}) or {"tests", "test"}.intersection(
            PurePosixPath(relative).parts[:-1]
        ):
            return []

        content = context.proposed_content
        if not content:
            return []
        extra_keywords = get_rule_setting(context.config, self.id, "extra_keywords", [])
        keywords = _SQL_KEYWORDS.union(key.upper() for key in extra_keywords)
        if not keywords.intersection(re.findall(r"\w+", content.upper())):
            return []
        tree = context.analysis.python_tree(content, self.id, file_path, status="partial")
        findings = (
            _interpolations(tree, keywords)
            if tree is not None
            else _partial_matches(content, extra_keywords)
        )
        return [
            Violation(
                rule_id=self.id,
                message=f"Possible SQL injection: {desc}",
                severity=self.severity,
                file_path=file_path,
                line=line,
                suggestion="Use parameterized queries instead of string interpolation.",
            )
            for line, desc in sorted(findings.items())
        ]
