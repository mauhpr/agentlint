"""Rule: block file writes via Bash that bypass Write/Edit guardrails."""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import PurePosixPath

from agentlint.config import get_rule_setting
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.utils.shell import (
    VARIABLE_REF,
    Operation,
    UnsupportedSubstitution,
    parse_operations,
    split_operations,
)
from agentlint.utils.shell_input import StdinProgram, python_inline, stdin_heredoc
from agentlint.utils.shell_writes import output_redirects, write_operands

_BASH_TOOLS = {"Bash"}

# Parse only literal, simple Python invocations. Shell expansion/compound commands
# retain the conservative text check; this never executes Python or imports modules.

_WRITE_METHODS = {
    "write",
    "write_text",
    "write_bytes",
    "writelines",
    "truncate",
    "touch",
    "mkdir",
    "unlink",
    "rmdir",
    "rename",
    "replace",
    "chmod",
    "symlink_to",
    "hardlink_to",
}
_OPAQUE_CALLS = {"eval", "exec", "compile", "getattr", "__import__", "globals", "locals", "vars"}
_OPAQUE_ACCESS = {"__builtins__", "__dict__"}
_PATH_CLASSES = {"pathlib.Path", "pathlib.PosixPath", "pathlib.WindowsPath"}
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
_ARCHIVE_READ_MODES = {
    "gzip.open": {"r", "rb", "rt", "br", "tr"},
    "tarfile.open": {"r"}
    | {
        "r" + separator + codec
        for separator in (":", "|")
        for codec in ("", "*", "gz", "bz2", "xz", "zst")
    },
}
_QUALIFIED_UNSAFE_CALLS = {
    "os.remove",
    "os.makedirs",
    "os.removedirs",
    "os.symlink",
    "os.link",
    "shutil.copy",
    "shutil.copy2",
    "shutil.copyfile",
    "shutil.copytree",
    "shutil.move",
    "shutil.rmtree",
    "os.system",
    "os.popen",
    "subprocess.run",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.Popen",
}
_QUALIFIED_UNSAFE_LEAVES = {name.rsplit(".", 1)[-1] for name in _QUALIFIED_UNSAFE_CALLS}
# Unknown interpreter flags and attached -c arguments do not gain read exemptions.
_PYTHON_WRITE_TEXT = re.compile(
    r"\bpython(?:[23](?:\.\d+)?)?\s+(?:(?!-c)\S+\s+)*-c\s*.*"
    r"(?:\b(?:open|Path|__builtins__|__dict__|os|shutil|subprocess)\b|\b(?:"
    + "|".join(sorted(_WRITE_METHODS | _OPAQUE_CALLS))
    + r")\s*\()",
    re.DOTALL,
)


@dataclass(frozen=True)
class _PythonFinding:
    kind: str
    expression: str
    line: int | None = None
    column: int | None = None


def _python_finding(command: str) -> _PythonFinding | None:
    """Detect visible writes without treating path construction/reads as writes.

    This is a syntax check, not proof that arbitrary imported functions are pure.
    Unknown open modes and dynamic execution remain conservative. Unsupported
    shell syntax keeps the previous text-based detection.
    """
    fallback = bool(_PYTHON_WRITE_TEXT.search(command))
    operations = split_operations(command)
    source = python_inline(operations[0]) if operations and len(operations) == 1 else None
    opaque = _PythonFinding("unknown", "unsupported Python or shell syntax") if fallback else None
    if source is None or len(source) > 64 * 1024:
        return opaque
    return _python_source_finding(source, fallback=fallback)


def _archive_read(call: ast.Call, name: str) -> bool:
    """Admit only the literal (filename, mode) subset of the archive APIs."""
    filename = "filename" if name == "gzip.open" else "name"
    params = (filename, "mode")
    if len(call.args) > len(params):
        return False
    bound = dict(zip(params, call.args, strict=False))
    for kw in call.keywords:
        if kw.arg not in params or kw.arg in bound:
            return False
        bound[kw.arg] = kw.value
    if filename not in bound or not all(
        isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in bound.values()
    ):
        return False
    return "mode" not in bound or bound["mode"].value in _ARCHIVE_READ_MODES[name]


def _python_source_finding(source: str, *, fallback: bool = True) -> _PythonFinding | None:
    """Inspect Python source only; never execute it or resolve imports."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return _PythonFinding("unknown", "unparseable Python source") if fallback else None

    aliases: dict[str, str] = {}
    import_bindings: dict[str, int] = {}
    archive_imports = {}
    path_imports = {}
    assignments = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name in {"gzip", "tarfile"}:
                    archive_imports[alias.asname or alias.name] = stmt
                elif alias.name == "pathlib":
                    path_imports[alias.asname or alias.name] = stmt
        elif isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module == "pathlib":
            for alias in stmt.names:
                if "pathlib." + alias.name in _PATH_CLASSES:
                    path_imports[alias.asname or alias.name] = stmt
        elif (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            assignments[stmt.targets[0].id] = stmt
        elif (
            isinstance(stmt, ast.ImportFrom)
            and not stmt.level
            and stmt.module in {"gzip", "tarfile"}
        ):
            for alias in stmt.names:
                if alias.name == "open":
                    archive_imports[alias.asname or alias.name] = stmt
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                aliases[name.asname or name.name] = name.name
                binding = name.asname or name.name
                import_bindings[binding] = import_bindings.get(binding, 0) + 1
        elif isinstance(node, ast.ImportFrom):
            for name in node.names:
                aliases[name.asname or name.name] = f"{node.module}.{name.name}"
                binding = name.asname or name.name
                import_bindings[binding] = import_bindings.get(binding, 0) + 1

    def name_of(node: ast.expr) -> str:
        attributes: list[str] = []
        while isinstance(node, ast.Attribute):
            attributes.append(node.attr)
            node = node.value
        base = aliases.get(node.id, node.id) if isinstance(node, ast.Name) else ""
        return ".".join([base, *reversed(attributes)])

    called_functions = {id(node.func) for node in ast.walk(tree) if isinstance(node, ast.Call)}
    rebound = Counter(
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)
    )
    rebound.update(node.arg for node in ast.walk(tree) if isinstance(node, ast.arg))
    rebound.update(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
    )
    rebound.update(
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name
    )
    rebound.update(
        node.rest for node in ast.walk(tree) if isinstance(node, ast.MatchMapping) and node.rest
    )
    changed_attrs = {
        name_of(node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del)
    }
    dynamic_bindings = "*" in import_bindings or any(
        isinstance(node, ast.Call) and name_of(node.func) in {"setattr", "delattr"}
        for node in ast.walk(tree)
    )
    uses_tarfile = any(name in {"tarfile", "tarfile.open"} for name in aliases.values())

    def opens_tarfile(expr: ast.AST) -> bool:
        return isinstance(expr, ast.Call) and name_of(expr.func) == "tarfile.open"

    # A set used to collect member names can also have an add() method.
    tar_handles = set()
    if uses_tarfile:
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign) and opens_tarfile(node.value):
                tar_handles.update(t.id for t in node.targets if isinstance(t, ast.Name))
            elif (
                isinstance(node, ast.withitem)
                and opens_tarfile(node.context_expr)
                and isinstance(node.optional_vars, ast.Name)
            ):
                tar_handles.add(node.optional_vars.id)

    safe_subprocess = set()
    subprocess_hazard = None
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call) or name_of(call.func) != "subprocess.run":
            continue
        root = call.func
        while isinstance(root, ast.Attribute):
            root = root.value
        if (
            not isinstance(root, ast.Name)
            or root.id in rebound
            or import_bindings.get(root.id) != 1
        ):
            continue
        if subprocess_hazard is None:
            subprocess_hazard = any(
                isinstance(node, ast.Call)
                and name_of(node.func) in {"setattr", "delattr"}
                or isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Store | ast.Del)
                and name_of(node.value) == "os.environ"
                or isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store | ast.Del)
                and (name_of(node) == "os.environ" or name_of(node).startswith("subprocess."))
                or isinstance(node, ast.Call)
                and name_of(node.func)
                in {
                    "os.putenv",
                    "os.unsetenv",
                    "os.environ.update",
                    "os.environ.clear",
                    "os.environ.pop",
                    "os.environ.setdefault",
                }
                for node in ast.walk(tree)
            )
        if subprocess_hazard:
            continue
        if len(call.args) != 1 or not isinstance(call.args[0], ast.List | ast.Tuple):
            continue
        args = call.args[0].elts
        if len(args) != 4 or not all(
            isinstance(arg, ast.Constant) and isinstance(arg.value, str) for arg in args
        ):
            continue
        values = [arg.value for arg in args]
        if values[:3] != ["git", "cat-file", "-e"] or not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_./:@{}~^+-]*", values[3]
        ):
            continue
        if not all(
            isinstance(kw.value, ast.Constant)
            and (
                kw.arg in {"check", "capture_output", "text"}
                and isinstance(kw.value.value, bool)
                or kw.arg == "shell"
                and kw.value.value is False
                or kw.arg == "timeout"
                and isinstance(kw.value.value, int | float)
                and not isinstance(kw.value.value, bool)
                and kw.value.value > 0
            )
            for kw in call.keywords
        ):
            continue
        safe_subprocess.add(id(call.func))

    def expression(node: ast.AST, depth: int = 0) -> str:
        # Preserve the callee, never echo command values or string contents.
        if depth > 20:
            return "..."
        if isinstance(node, ast.Call):
            return expression(node.func, depth + 1) + "(...)"
        if isinstance(node, ast.Attribute):
            return expression(node.value, depth + 1) + "." + node.attr
        if isinstance(node, ast.Name):
            return node.id
        return "..."

    def finding(node: ast.AST, kind: str = "unknown") -> _PythonFinding:
        return _PythonFinding(kind, expression(node), node.lineno, node.col_offset + 1)

    def known_path(value: ast.expr) -> bool:
        """Only a preceding, unshadowed pathlib constructor proves the receiver."""
        if not path_imports or dynamic_bindings or changed_attrs:
            return False
        if isinstance(value, ast.Name):
            stmt = assignments.get(value.id)
            if (
                stmt is None
                or rebound[value.id] != 1
                or value.id in import_bindings
                or (stmt.lineno, stmt.col_offset) >= (value.lineno, value.col_offset)
            ):
                return False
            value = stmt.value
        if not isinstance(value, ast.Call) or name_of(value.func) not in _PATH_CLASSES:
            return False
        root = value.func.value if isinstance(value.func, ast.Attribute) else value.func
        return (
            isinstance(root, ast.Name)
            and root.id not in rebound
            and import_bindings.get(root.id) == 1
            and (binding := path_imports.get(root.id)) is not None
            and (binding.lineno, binding.col_offset) < (value.lineno, value.col_offset)
        )

    def string_replace(node: ast.AST) -> bool:
        if not isinstance(node, ast.Attribute) or node.attr != "replace":
            return False
        value = node.value
        # Inspect the receiver only. ast.walk still checks calls inside every argument.
        while isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute):
            if value.func.attr not in _TEXT_METHODS:
                return False
            value = value.func.value
        if isinstance(value, ast.Constant):
            return isinstance(value.value, (str, bytes))
        return (
            isinstance(value, ast.Attribute)
            and value.attr in {"stem", "name", "suffix"}
            and known_path(value.value)
        )

    def mutation_kind(node: ast.AST) -> str:
        if isinstance(node, ast.Attribute) and known_path(node.value):
            return "write"
        return "unknown"

    for node in ast.walk(tree):
        # An opener or dynamic execution function passed/assigned elsewhere cannot
        # have its eventual arguments checked (save = open; save(path, 'w')).
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            if (
                isinstance(node, ast.Name)
                and node.id in archive_imports
                and import_bindings[node.id] > 1
            ):
                return finding(node)
            leaf = (
                node.attr
                if isinstance(node, ast.Attribute)
                else aliases.get(node.id, node.id).rsplit(".", 1)[-1]
            )
            if leaf in _OPAQUE_ACCESS:
                return finding(node)
            if leaf in _QUALIFIED_UNSAFE_LEAVES and name_of(node) in _QUALIFIED_UNSAFE_CALLS:
                if id(node) in safe_subprocess:
                    continue
                kind = (
                    "unknown"
                    if id(node) not in called_functions
                    or leaf
                    in {"system", "popen", "run", "call", "check_call", "check_output", "Popen"}
                    else "write"
                )
                return finding(node, kind)
            if id(node) not in called_functions and leaf in {"open", *_OPAQUE_CALLS}:
                return finding(node)
        # Calling a string-keyed opener bypasses normal mode inspection. Ordinary
        # data reads such as payload['open'] are not callable builtin lookups.
        if (
            isinstance(node, ast.Subscript)
            and id(node) in called_functions
            and isinstance(node.slice, ast.Constant)
            and node.slice.value in ("open", *_OPAQUE_CALLS)
        ):
            return finding(node)
        # Extraction writes to disk even when the archive itself was opened for reading.
        if (
            uses_tarfile
            and isinstance(node, ast.Attribute)
            and (
                node.attr in {"extract", "extractall", "addfile"}
                or node.attr == "add"
                and (
                    opens_tarfile(node.value)
                    or isinstance(node.value, ast.Name)
                    and node.value.id in tar_handles
                )
            )
        ):
            return finding(node)
        # Include method references: save = path.write_text; save(...) writes too.
        if isinstance(node, ast.Attribute) and node.attr in _WRITE_METHODS:
            if string_replace(node):
                continue
            return finding(node, mutation_kind(node) if id(node) in called_functions else "unknown")
        if not isinstance(node, ast.Call):
            continue
        name = name_of(node.func)
        leaf = name.rsplit(".", 1)[-1]
        if leaf in _WRITE_METHODS:
            if string_replace(node.func):
                continue
            return finding(node, mutation_kind(node.func))
        if leaf in _OPAQUE_CALLS:
            return finding(node)
        if leaf != "open":
            continue
        if name in _ARCHIVE_READ_MODES:
            root = node.func.value if isinstance(node.func, ast.Attribute) else node.func
            if (
                not isinstance(root, ast.Name)
                or root.id in rebound
                or import_bindings.get(root.id) != 1
                or not (binding := archive_imports.get(root.id))
                or (binding.lineno, binding.col_offset) >= (node.lineno, node.col_offset)
                or dynamic_bindings
                or changed_attrs.intersection(_ARCHIVE_READ_MODES)
                or not _archive_read(node, name)
            ):
                return finding(node)
            continue
        # builtins/io open take (file, mode); pathlib/handle.open take (mode).
        # os.open uses integer flags, so cannot qualify as a proven read here.
        mode_index = 1 if name in {"open", "builtins.open", "io.open", "os.open"} else 0
        if name == "os.open" or (
            mode_index == 0
            and any(kw.arg in {"file", "filename", "name", "fileobj"} for kw in node.keywords)
        ):
            return finding(node)
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
            keyword.arg is None for keyword in node.keywords
        ):
            return finding(node)
        mode = next((kw.value for kw in node.keywords if kw.arg == "mode"), None)
        if mode is not None and len(node.args) > mode_index:
            return finding(node)
        if mode is None and len(node.args) > mode_index:
            mode = node.args[mode_index]
        if mode is not None and not (
            isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt", "br", "tr")
        ):
            known_write = (
                isinstance(mode, ast.Constant)
                and isinstance(mode.value, str)
                and any(flag in mode.value for flag in "wax+")
            )
            kind = (
                "write"
                if known_write
                and (
                    name in {"open", "builtins.open", "io.open"}
                    or mutation_kind(node.func) == "write"
                )
                else "unknown"
            )
            return finding(node, kind)
    return None


# Default safe patterns — narrow idioms that are not security-relevant.
# Only echo >> (append) to config dotfiles. NOT > (overwrite), NOT cat/tee/sed.
_DEFAULT_SAFE_PATTERNS = [
    r"^\s*echo\s+.*>>\s*\.(?:git|docker|npm|eslint|prettier)ignore\s*$",
]

# --- File-write patterns in Bash commands ---
# When a compound statement cannot be split, remove only a complete literal
# descriptor duplication or close. A pathname such as >&2log still opens a file.
_FD_DUPLICATION = re.compile(r"(?<!>)>&[ \t]*(?:[0-9]+|-)(?=$|[\s;&|)])")

# Each tuple: (compiled_regex, human-readable label).
_WRITE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # cat/echo/printf redirecting to a file.
    # Negative lookbehind excludes fd redirects like 2>/dev/null.
    (re.compile(r"\b(?:cat|echo|printf)\b.*(?<!\d)>{1,2}\s*(\S+)"), "redirect (>/>>)"),
    # tee writing to a file.
    (re.compile(r"\btee\s+(?:-a\s+)?(\S+)"), "tee"),
    # sed -i (in-place edit).
    (re.compile(r"\bsed[ \t]+(?:[^;&|\n]*[ \t])?(?:-[Enrbsuz]*[iI]\S*|--in-place\S*)\s"), "sed -i"),
    # cp — copying to a target (exclude git cp).
    (re.compile(r"(?<!\bgit )\bcp\s+\S+\s+(\S+)"), "cp"),
    # mv — moving to a target (exclude git mv which is a VCS rename).
    (re.compile(r"(?<!\bgit )\bmv\s+\S+\s+(\S+)"), "mv"),
    # perl -pi -e (in-place edit).
    (re.compile(r"\bperl\s+.*-[a-zA-Z]*p[a-zA-Z]*i"), "perl -pi -e"),
    # awk outputting to a file (exclude fd redirects).
    (re.compile(r"\bawk\b.*(?<!\d)>\s*(\S+)"), "awk >"),
    # dd of= (output file).
    (re.compile(r"\bdd\b.*\bof=(\S+)"), "dd of="),
    # Python is inspected separately so Path(...) and read-only open(...) are allowed.
    (_PYTHON_WRITE_TEXT, "python -c write"),
    # Unsupported stdin programs remain conservative; literal quoted bodies
    # are inspected above, and their output redirect is not their write target.
    (re.compile(r"\bpython(?:[23](?:\.\d+)?)?\b[^\n]*<<"), "python stdin heredoc"),
    # Heredoc: cat << EOF > file or cat > file << EOF.
    (re.compile(r"\bcat\b.*<<\s*['\"\\]?\w+"), "heredoc"),
]

# Command substitution heredocs: $(cat <<'EOF' ...) used for passing
# multi-line strings as arguments (e.g. git commit -m, gh pr create --body).
# These are NOT file writes and should be excluded.
_HEREDOC_CMD_SUB = re.compile(r"\$\(\s*cat\s+<<")

# Patterns that extract the target file path from a command.
_TARGET_EXTRACTORS: list[re.Pattern[str]] = [
    # echo/cat/printf ... > file (exclude fd redirects like 2>/dev/null)
    re.compile(r"(?<!\d)>{1,2}\s*(\S+)"),
    # tee file
    re.compile(r"\btee\s+(?:-a\s+)?(\S+)"),
    # cp src dest (exclude git cp)
    re.compile(r"(?<!\bgit )\bcp\s+\S+\s+(\S+)"),
    # mv src dest (exclude git mv)
    re.compile(r"(?<!\bgit )\bmv\s+\S+\s+(\S+)"),
    # dd of=file
    re.compile(r"\bdd\b.*\bof=(\S+)"),
    # sed -i '' 's/old/new/' filename (macOS) or sed -i 's/old/new/' filename (Linux)
    re.compile(r"\bsed\s+(?:.*\s)?-i\s*(?:''?\s+)?(?:'[^']*'\s+|\"[^\"]*\"\s+)?(\S+)\s*$"),
]


def _extract_target_paths(command: str) -> list[str]:
    """Extract target file paths from a Bash command."""
    paths: list[str] = []
    for pattern in _TARGET_EXTRACTORS:
        for match in pattern.finditer(command):
            path = match.group(1).strip("'\"")
            if path:
                paths.append(path)
    return paths


def _path_allowed(
    path: str,
    allow_paths: list[str],
    safe_path_prefixes: list[str] | None = None,
) -> bool:
    """Return True if path is safe-by-default or matches any allow_paths glob.

    Paths under known ephemeral/scratch prefixes (``/tmp/``, ``/var/folders/``
    by default; extended via ``safe_path_prefixes``) are always considered
    allowed since they are scratch space, not project source files.
    """
    from agentlint.utils.paths import is_safe_path

    if not VARIABLE_REF.search(path) and is_safe_path(path, extra_prefixes=safe_path_prefixes):
        return True
    return any(fnmatch(path, pattern) for pattern in allow_paths)


def _command_allowed(command: str, allow_patterns: list[str]) -> bool:
    """Return True if command matches any allow_patterns regex."""
    return any(re.search(pattern, command) for pattern in allow_patterns)


_BINARY_ASSETS = {
    ".pdf",
    ".png",
    ".webp",
    ".jpg",
    ".jpeg",
    ".avif",
    ".gif",
    ".ico",
    ".bmp",
    ".tiff",
    ".heic",
    ".pptx",
    ".zip",
    ".mp4",
    ".webm",
    ".mov",
    ".m4v",
    ".mkv",
    ".mp3",
    ".wav",
    ".m4a",
    ".ogg",
    ".woff",
    ".woff2",
    ".ttf",
    ".otf",
    ".eot",
}


def _write_guidance(path: str, sources: tuple[str, ...] = ()) -> str:
    if any(PurePosixPath(name).suffix.lower() in _BINARY_ASSETS for name in (path, *sources)):
        return (
            "Use the project's trusted renderer, reviewed generator or binary import process. "
            "Use /tmp/ for scratch output."
        )
    return (
        "Use apply_patch (Codex) or Write/Edit for maintained files. Use /tmp/ for scratch output."
    )


class NoBashFileWrite(Rule):
    """Block file writes via Bash that bypass Write/Edit guardrails."""

    id = "no-bash-file-write"
    description = "Blocks file writes via Bash (cat >, tee, sed -i, cp, heredocs, etc.)"
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "security"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in _BASH_TOOLS:
            return []

        command: str = context.command or ""
        if not command:
            return []

        if doc := stdin_heredoc(command):
            head = command[: len(command) - len(doc.remainder)]
            issues = self._check_command(context, head, doc.invocation, heredoc=doc)
            if not doc.remainder.strip():
                return issues
            if issues:
                return self._segment(issues, 1, 1)
            return self._following_stdin(context, doc.remainder, head.count("\n") + 1)

        # Keep flags, targets and exemptions within their shell operation.
        parsed = parse_operations(command, for_writes=True)
        if isinstance(parsed, list) and parsed:
            for operation in parsed:
                violations = self._check_command(context, operation.source, operation)
                if violations:
                    return violations
            return []
        return self._check_command(context, command, parsed or None)

    @staticmethod
    def _segment(issues: list[Violation], index: int, line: int) -> list[Violation]:
        for issue in issues:
            issue.message = f"Shell segment {index}, line {line}: {issue.message}"
            issue.line = line if issue.line is None else line + issue.line - 1
        return issues

    def _following_stdin(self, context: RuleContext, tail: str, first_line: int) -> list[Violation]:
        parsed = parse_operations(tail, for_writes=True)
        if not isinstance(parsed, list) or not parsed:
            offset = parsed.offset if isinstance(parsed, UnsupportedSubstitution) else 0
            syntax = (
                "shell command substitution"
                if isinstance(parsed, UnsupportedSubstitution)
                else "additional heredoc"
                if "<<" in tail
                else "unsupported shell syntax after stdin"
            )
            return self._segment(
                self._unknown_stdin(syntax), 2, first_line + tail.count("\n", 0, offset)
            )
        for index, op in enumerate(parsed, 2):
            issues = self._check_command(context, op.source, op)
            # The literal document only accounts for stdin. Do not make
            # unrecognised executables or dynamic side effects safe by association.
            if not issues and op.kind not in {"read", "display"} and op.binary != "cp":
                issues = self._unknown_stdin("unverified command after stdin")
            if issues:
                return self._segment(issues, index, first_line + tail.count("\n", 0, op.offset))
        return []

    def _destination(
        self, label: str, path: str | None, sources: tuple[str, ...] = ()
    ) -> Violation:
        unresolved = path is None or VARIABLE_REF.search(path) is not None
        return Violation(
            rule_id=self.id,
            message=f"Bash file write detected via {label}"
            + (" (unresolved destination)" if unresolved else ""),
            severity=self.severity,
            file_path=None if unresolved else path,
            operation=label,
            suggestion=_write_guidance(path or "", sources),
        )

    def _check_command(
        self,
        context: RuleContext,
        command: str,
        parsed: Operation | UnsupportedSubstitution | None,
        *,
        heredoc: StdinProgram | None = None,
    ) -> list[Violation]:
        operation = parsed if isinstance(parsed, Operation) else None

        # Strip quoted string arguments to avoid false positives on content
        # like: gh pr create --body "... cat > file ..."
        from agentlint.utils.bash import KNOWN_CLI_TOOLS, get_command_binary, strip_string_args

        stripped = strip_string_args(command)

        rule_config = context.config.get(self.id, {}) if context.config else {}
        safe_binaries = set(rule_config.get("safe_binaries", []))
        binary = get_command_binary(command)

        # Load config.
        allow_patterns: list[str] = get_rule_setting(context.config, self.id, "allow_patterns", [])
        allow_paths: list[str] = get_rule_setting(context.config, self.id, "allow_paths", [])
        safe_path_prefixes: list[str] = get_rule_setting(
            context.config, self.id, "safe_path_prefixes", []
        )
        strict_mode: bool = get_rule_setting(context.config, self.id, "strict_mode", False)

        # Merge default safe patterns unless strict mode is on.
        effective_patterns = (
            allow_patterns if strict_mode else _DEFAULT_SAFE_PATTERNS + allow_patterns
        )

        # Check if the entire command is whitelisted.
        if not heredoc and effective_patterns and _command_allowed(command, effective_patterns):
            return []

        # An opaque comparison or Python operation cannot borrow trust from a
        # preceding CLI. Do not infer or print targets from its unparsed body.
        if isinstance(parsed, UnsupportedSubstitution) and (
            parsed.in_shell_test or _PYTHON_WRITE_TEXT.search(command)
        ):
            line = command.count("\n", 0, parsed.offset) + 1
            column = parsed.offset - command.rfind("\n", 0, parsed.offset)
            return [
                Violation(
                    rule_id=self.id,
                    severity=self.severity,
                    message=(
                        "Cannot classify shell command substitution safely "
                        f"at line {line}, column {column}"
                    ),
                    line=line,
                    operation="shell command substitution",
                    suggestion="Run the lookup separately and compare literal values.",
                )
            ]

        # The shell opens output files independently of the executable's behavior.
        # Neither read-only Python nor a trusted CLI exempts those writes.
        if operation:
            for target in output_redirects(operation):
                if target == "/dev/null" or _path_allowed(target, allow_paths, safe_path_prefixes):
                    continue
                return [self._destination("shell output redirect", target)]

        if heredoc:
            return self._check_stdin(heredoc)

        # Cloud/infra subcommands (cp, mv) are not local shell file operations.
        if binary == "gcloud" and operation:
            from agentlint.utils.shell import storage_copy_endpoints, unwrap_simple_command

            words = unwrap_simple_command(list(operation.words)) or []
            try:
                endpoints = storage_copy_endpoints(words)
            except ValueError:
                return [
                    Violation(
                        rule_id=self.id,
                        severity=self.severity,
                        message="Cannot classify cloud storage copy file effects safely",
                        suggestion="Use an exact source and destination with supported literal flags.",
                    )
                ]
            if endpoints:
                destination = endpoints[-1]
                if not destination.startswith("gs://") and not _path_allowed(
                    destination, allow_paths, safe_path_prefixes
                ):
                    return [
                        Violation(
                            rule_id=self.id,
                            severity=self.severity,
                            file_path=destination,
                            message="Cloud storage copy writes a local file",
                            operation="gcloud storage cp local destination",
                            suggestion="Use a scoped scratch destination or the normal file-edit workflow.",
                        )
                    ]
        if binary in KNOWN_CLI_TOOLS or binary in safe_binaries:
            return []

        operands = write_operands(operation) if operation else None
        if operands is not None:
            label, paths = operands
            for path in paths:
                if path == "/dev/null" or _path_allowed(path, allow_paths, safe_path_prefixes):
                    continue
                sources = operation.words[1:] if operation and label in {"cp", "mv"} else ()
                return [self._destination(label, path, sources)]
            return []

        violations: list[Violation] = []

        for pattern, label in _WRITE_PATTERNS:
            candidate = stripped
            if label == "redirect (>/>>)":
                if operation and binary in {"cat", "echo", "printf"}:
                    # output_redirects already checked the shell operands.
                    # A quoted argument or a duplicate descriptor is not a path.
                    continue
                candidate = _FD_DUPLICATION.sub(" ", stripped)
            finding = _python_finding(command) if label == "python -c write" else None
            # Python code lives in quoted arguments; inspect syntax, never execute it.
            matched = (
                finding is not None
                if label == "python -c write"
                else bool(pattern.search(candidate))
            )
            if matched:
                if label in {"cp", "mv"}:
                    # The parser could not determine this operation's arguments.
                    # A redirect elsewhere cannot identify or exempt its target.
                    return [self._destination(label, None)]
                if label == "python stdin heredoc":
                    return self._unknown_stdin("unsupported Python stdin invocation")
                # Heredocs inside $(cat <<'EOF' ...) are command substitution
                # (e.g. git commit -m, gh pr create --body), not file writes.
                if label == "heredoc" and _HEREDOC_CMD_SUB.search(command):
                    continue

                # Check if all target paths are in allowed paths.
                # A shell redirect is not the destination of a Python file write.
                # Python destinations are not extracted, so path exemptions cannot apply.
                target_paths = [] if label.startswith("python") else _extract_target_paths(command)

                # /dev/null is never a real file write.
                target_paths = [p for p in target_paths if p != "/dev/null"]
                if not target_paths and label == "redirect (>/>>)":
                    continue

                # Targets may be allowed by either:
                # - an explicit allow_paths glob, OR
                # - sitting under a default/extra ephemeral safe path
                #   prefix (/tmp/, /var/folders/, ...).
                # Skip the violation if every target satisfies one of these.
                if target_paths and all(
                    _path_allowed(p, allow_paths, safe_path_prefixes) for p in target_paths
                ):
                    continue

                file_path = next(
                    (
                        p
                        for p in target_paths
                        if not _path_allowed(p, allow_paths, safe_path_prefixes)
                    ),
                    None,
                )
                violations.append(
                    Violation(
                        rule_id=self.id,
                        message=self._python_message(finding)
                        if finding
                        else f"Bash file write detected via {label}",
                        severity=self.severity,
                        file_path=file_path,
                        line=finding.line if finding else None,
                        operation=finding.expression if finding else label,
                        suggestion=self._python_guidance(finding)
                        if finding
                        else (
                            "Use apply_patch (Codex) or Write/Edit for maintained files. "
                            "For local test logs, use `set -o pipefail && pytest -q 2>&1 | tee /private/tmp/tests.log`. "
                            "For a literal stdin heredoc, quote its delimiter and omit output redirects."
                        ),
                    )
                )
                # One violation per command is sufficient.
                break

        return violations

    def _unknown_stdin(self, operation: str) -> list[Violation]:
        return [
            Violation(
                rule_id=self.id,
                message=f"Cannot classify {operation} safely",
                operation=operation,
                severity=self.severity,
                suggestion=(
                    "For literal input, quote its delimiter to prevent shell expansion."
                    if operation.startswith("unquoted")
                    else "Use one literal stdin invocation. Use apply_patch or Write/Edit for changes."
                ),
            )
        ]

    def _check_stdin(self, doc: StdinProgram) -> list[Violation]:
        op, source = doc.invocation, doc.source
        if not doc.quoted:
            return self._unknown_stdin("unquoted heredoc with shell expansion")
        if op.binary == "cat":
            return [] if len(op.words) == 1 else self._unknown_stdin("cat stdin arguments")
        if not doc.is_python:
            return self._unknown_stdin("unsupported Python stdin arguments")
        finding = None
        if len(source) <= 64 * 1024:
            finding = _python_source_finding(source)
            if not finding:
                return []
        return [
            Violation(
                rule_id=self.id,
                message=self._python_message(finding) + " (Python stdin heredoc)",
                severity=self.severity,
                line=finding.line if finding else None,
                operation=finding.expression if finding else "oversized Python stdin heredoc",
                suggestion=self._python_guidance(finding),
            )
        ]

    @staticmethod
    def _python_guidance(finding: _PythonFinding | None) -> str:
        if finding is None or not finding.line:
            return "Use a short literal Python invocation or run a checked-in test script."
        if finding.kind == "write":
            return "Use apply_patch (Codex) or Write/Edit for maintained files."
        if "open" in finding.expression:
            return "Use a known file opener with an explicit literal read mode such as 'rb'."
        if "subprocess" in finding.expression:
            return "The child command's effects are unknown. Run the test command directly."
        return (
            "The call target or receiver could not be established. "
            "Use a known read-only operation or run the project's test script directly."
        )

    @staticmethod
    def _python_message(finding: _PythonFinding | None) -> str:
        if finding is None:
            return "Cannot classify oversized Python source safely"
        reason = (
            "Confirmed Python file write"
            if finding.kind == "write"
            else "Cannot classify Python operation safely"
        )
        location = f" at line {finding.line}, column {finding.column}" if finding.line else ""
        return f"{reason}{location}: {finding.expression}"
