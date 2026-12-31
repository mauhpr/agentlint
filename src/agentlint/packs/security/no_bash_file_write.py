"""Rule: block file writes via Bash that bypass Write/Edit guardrails."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import PurePosixPath

from agentlint.config import get_rule_setting
from agentlint.core.analysis import Certainty
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.security.python_receivers import ZIP_CLASSES, PythonReceivers
from agentlint.utils.shell import (
    Operation,
    UnsupportedSubstitution,
    parse_operations,
    split_operations,
)
from agentlint.utils.shell_input import StdinProgram, python_inline, stdin_heredoc
from agentlint.utils.shell_writes import output_redirects, write_operands

# Parse only literal, simple Python invocations. Shell expansion/compound commands
# retain the conservative text check; this never executes Python or imports modules.

_WRITE_METHODS = {
    "write",
    "write_text",
    "write_bytes",
    "writelines",
    "writestr",
    "writepy",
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
_ZIP_MUTATORS = {"write", "writestr", "writepy", "mkdir", "extract", "extractall"}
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
    r"(?:\b(?:open|Path|__builtins__|__dict__|os|shutil|subprocess|zipfile|ZipFile|PyZipFile)\b|\b(?:"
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
    zip_api: bool = False

    @property
    def certainty(self) -> Certainty:
        return Certainty.CONFIRMED if self.kind == "write" else Certainty.UNKNOWN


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


def _bound_arguments(
    call: ast.Call, params: tuple[str, ...], keyword_only: tuple[str, ...] = ()
) -> dict[str, ast.expr]:
    """Refuse duplicate, unknown or expanded arguments instead of guessing the mode."""
    if len(call.args) > len(params) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return {}
    bound = dict(zip(params, call.args, strict=False))
    for kw in call.keywords:
        if kw.arg not in (*params, *keyword_only) or kw.arg in bound:
            return {}
        bound[kw.arg] = kw.value
    return bound


def _zip_mode(call: ast.Call, *, member: bool) -> str | None:
    params = (
        ("name", "mode", "pwd")
        if member
        else ("file", "mode", "compression", "allowZip64", "compresslevel")
    )
    options = ("force_zip64",) if member else ("strict_timestamps", "metadata_encoding")
    bound = _bound_arguments(call, params, options)
    if params[0] not in bound:
        return None
    if "mode" not in bound:
        return "r"
    mode = bound["mode"]
    return mode.value if isinstance(mode, ast.Constant) and isinstance(mode.value, str) else None


def _archive_read(call: ast.Call, name: str) -> bool:
    """Admit only the literal (filename, mode) subset of the archive APIs."""
    filename = "filename" if name == "gzip.open" else "name"
    bound = _bound_arguments(call, (filename, "mode"))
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

    receivers = PythonReceivers(tree)
    nodes = receivers.nodes
    name_of = receivers.name_of
    called_functions = {
        node.func: name_of(node.func) for node in nodes if isinstance(node, ast.Call)
    }
    uses_tarfile = any(name in {"tarfile", "tarfile.open"} for name in receivers.aliases.values())
    uses_zipfile = any(name in {"zipfile", *ZIP_CLASSES} for name in receivers.aliases.values())

    def opens_tarfile(expr: ast.AST) -> bool:
        return isinstance(expr, ast.Call) and called_functions[expr.func] == "tarfile.open"

    # A set used to collect member names can also have an add() method.
    tar_handles = set()
    if uses_tarfile:
        for node in nodes:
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
    for call in nodes:
        if not isinstance(call, ast.Call) or called_functions[call.func] != "subprocess.run":
            continue
        root = call.func
        while isinstance(root, ast.Attribute):
            root = root.value
        if (
            not isinstance(root, ast.Name)
            or root.id in receivers.rebound
            or receivers.imports[root.id] != 1
        ):
            continue
        if subprocess_hazard is None:
            subprocess_hazard = any(
                isinstance(node, ast.Call)
                and called_functions[node.func] in {"setattr", "delattr"}
                or isinstance(node, ast.Subscript)
                and isinstance(node.ctx, ast.Store | ast.Del)
                and name_of(node.value) == "os.environ"
                or isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store | ast.Del)
                and (name_of(node) == "os.environ" or name_of(node).startswith("subprocess."))
                or isinstance(node, ast.Call)
                and called_functions[node.func]
                in {
                    "os.putenv",
                    "os.unsetenv",
                    "os.environ.update",
                    "os.environ.clear",
                    "os.environ.pop",
                    "os.environ.setdefault",
                }
                for node in nodes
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

    def finding(node: ast.AST, kind: str = "unknown", *, zip_api: bool = False) -> _PythonFinding:
        return _PythonFinding(kind, expression(node), node.lineno, node.col_offset + 1, zip_api)

    def mutation_kind(node: ast.AST) -> str:
        if isinstance(node, ast.Attribute) and receivers.path(node.value):
            return "write"
        return "unknown"

    # A constructor may create or truncate an archive even without a subsequent
    # method call. Check it first, including inside an outer member read.
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        name = called_functions[node.func]
        if name.rsplit(".", 1)[-1] in {"ZipFile", "PyZipFile"}:
            if name not in ZIP_CLASSES or not receivers.imported(node):
                return finding(node, zip_api=True)
            mode = _zip_mode(node, member=False)
            if mode != "r":
                kind = "write" if mode in {"w", "a", "x"} else "unknown"
                return finding(node, kind, zip_api=True)

    for node in nodes:
        # An opener or dynamic execution function passed/assigned elsewhere cannot
        # have its eventual arguments checked (save = open; save(path, 'w')).
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            if (
                isinstance(node, ast.Name)
                and node.id in receivers.archive_names
                and receivers.imports[node.id] > 1
            ):
                return finding(node)
            leaf = (
                node.attr
                if isinstance(node, ast.Attribute)
                else receivers.aliases.get(node.id, node.id).rsplit(".", 1)[-1]
            )
            if leaf in _OPAQUE_ACCESS:
                return finding(node)
            if leaf in _QUALIFIED_UNSAFE_LEAVES and name_of(node) in _QUALIFIED_UNSAFE_CALLS:
                if id(node) in safe_subprocess:
                    continue
                kind = (
                    "unknown"
                    if node not in called_functions
                    or leaf
                    in {"system", "popen", "run", "call", "check_call", "check_output", "Popen"}
                    else "write"
                )
                return finding(node, kind)
            if node not in called_functions and leaf in {"open", *_OPAQUE_CALLS}:
                member = (
                    leaf == "open"
                    and isinstance(node, ast.Attribute)
                    and receivers.zip_handle(node.value)
                )
                return finding(node, zip_api=member)
            if node not in called_functions and (
                leaf in {"ZipFile", "PyZipFile"} or (uses_zipfile and leaf in _ZIP_MUTATORS)
            ):
                return finding(node, zip_api=True)
        # Calling a string-keyed opener bypasses normal mode inspection. Ordinary
        # data reads such as payload['open'] are not callable builtin lookups.
        if (
            isinstance(node, ast.Subscript)
            and node in called_functions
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
            if receivers.string_replace(node):
                continue
            return finding(node, mutation_kind(node) if node in called_functions else "unknown")
        if not isinstance(node, ast.Call):
            continue
        name = called_functions[node.func]
        leaf = name.rsplit(".", 1)[-1]
        if uses_zipfile and isinstance(node.func, ast.Attribute):
            if leaf in _ZIP_MUTATORS and receivers.zip_handle(node.func.value):
                return finding(node, "write", zip_api=True)
            if leaf in {"extract", "extractall"}:
                return finding(node, zip_api=True)
            if leaf == "open" and receivers.zip_handle(node.func.value):
                mode = _zip_mode(node, member=True)
                if mode == "r":
                    continue
                return finding(node, "write" if mode == "w" else "unknown", zip_api=True)
        if leaf in _WRITE_METHODS:
            if receivers.string_replace(node.func):
                continue
            return finding(node, mutation_kind(node.func))
        if leaf in _OPAQUE_CALLS:
            return finding(node)
        if leaf != "open":
            continue
        if name in _ARCHIVE_READ_MODES:
            if not receivers.imported(node, _ARCHIVE_READ_MODES) or not _archive_read(node, name):
                return finding(node)
            continue
        # Builtins/io open take (file, mode). Only a proven pathlib receiver
        # establishes (mode) here. Other APIs may use the second slot to write.
        mode_index = 1 if name in {"open", "builtins.open", "io.open"} else 0
        if mode_index == 1 and not receivers.standard_open(node):
            return finding(node)
        if mode_index == 0 and (
            not isinstance(node.func, ast.Attribute)
            or not receivers.path(node.func.value)
            or any(kw.arg in {"file", "filename", "name", "fileobj"} for kw in node.keywords)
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

# Bare copy and move commands in opaque shell bodies. A launcher option
# such as java -cp is not an executable. Keep redirects independent.
_COPY = re.compile(r"(?<!\bgit )(?<!-)\bcp\s+\S+\s+(\S+)")
_MOVE = re.compile(r"(?<!\bgit )(?<!-)\bmv\s+\S+\s+(\S+)")

# Each tuple: (compiled_regex, human-readable label).
_WRITE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # cat/echo/printf redirecting to a file.
    # Negative lookbehind excludes fd redirects like 2>/dev/null.
    (re.compile(r"\b(?:cat|echo|printf)\b.*(?<!\d)>{1,2}\s*(\S+)"), "redirect (>/>>)"),
    # tee writing to a file.
    (re.compile(r"\btee\s+(?:-a\s+)?(\S+)"), "tee"),
    # sed -i (in-place edit).
    (re.compile(r"\bsed[ \t]+(?:[^;&|\n]*[ \t])?(?:-[Enrbsuz]*[iI]\S*|--in-place\S*)\s"), "sed -i"),
    (_COPY, "cp"),
    (_MOVE, "mv"),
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
    _COPY,
    _MOVE,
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


def _unresolved(path: str | None) -> bool:
    # The shell tokenizer discards quoting. Never infer a path exemption
    # from the unevaluated text of a variable or a positional parameter.
    return not path or "$" in path or "`" in path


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

    if _unresolved(path) or ".." in path.split("/"):
        return False
    return is_safe_path(path, extra_prefixes=safe_path_prefixes) or any(
        fnmatch(path, pattern) for pattern in allow_paths
    )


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
    tool_names = ("Bash",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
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
        parsed = parse_operations(
            command,
            for_writes=True,
            project_dir=context.project_dir,
            working_directory=context.working_directory,
        )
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
        parsed = parse_operations(
            tail,
            for_writes=True,
            project_dir=context.project_dir,
            working_directory=context.working_directory,
        )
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
        unresolved = _unresolved(path)
        return Violation(
            rule_id=self.id,
            message=f"Bash file write detected via {label}"
            + (" (unresolved destination)" if unresolved else ""),
            severity=self.severity,
            file_path=None if unresolved else path,
            certainty=Certainty.UNKNOWN if unresolved else Certainty.CONFIRMED,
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
            if parsed.checkout_unknown:
                return [
                    Violation(
                        rule_id=self.id,
                        severity=self.severity,
                        message=f"Cannot verify Git lookup stays inside the selected checkout at line {line}, column {column}",
                        line=line,
                        operation="Git checkout boundary",
                        certainty=Certainty.UNKNOWN,
                        suggestion="Use an existing directory inside this checkout and run the lookup separately.",
                    )
                ]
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
                    certainty=Certainty.UNKNOWN,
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
                        operation="gcloud storage cp",
                        certainty=Certainty.UNKNOWN,
                        suggestion="Use an exact source and destination with supported literal flags.",
                    )
                ]
            if endpoints:
                destination = endpoints[-1]
                if _unresolved(destination):
                    return [self._destination("gcloud storage cp", destination)]
                if not destination.startswith("gs://") and not _path_allowed(
                    destination, allow_paths, safe_path_prefixes
                ):
                    return [
                        Violation(
                            rule_id=self.id,
                            severity=self.severity,
                            file_path=destination,
                            message="Cloud storage copy writes a local file",
                            certainty=Certainty.CONFIRMED,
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
                        certainty=finding.certainty if finding else Certainty.POSSIBLE,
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
                certainty=Certainty.UNKNOWN,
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
                certainty=finding.certainty if finding else Certainty.UNKNOWN,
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
        if finding.zip_api:
            return (
                "Use literal 'r' mode for ZIP archives and member streams. "
                "Use an approved archive tool for creation, updates or extraction."
            )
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
