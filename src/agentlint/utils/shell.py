"""Conservative recognition of simple commands; never execute or expand shell input.

Unsupported syntax keeps the original text for the existing guards. In particular,
interpreter/SSH bodies, pipelines, redirections and substitutions are not exempted.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

from agentlint.utils.awk import AWK_BINARIES, awk_outputs


def simple_words(command: str) -> list[str] | None:
    """Return words only when no shell expansion or compound syntax is present."""
    if any(char in command for char in ("$", "`", "\n", "\r", "\x00")):
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>()")
        lexer.whitespace_split = True
        lexer.commenters = ""
        words = list(lexer)
    except ValueError:
        return None
    if any(word and all(char in ";&|<>()" for char in word) for word in words):
        return None
    return words


def mutation_command(command: str) -> str:
    """Hide literal display arguments from mutation guards, preserving other syntax."""
    words = simple_words(command)
    unwrapped = unwrap_simple_command(words) if words else None
    if unwrapped and unwrapped[0] in {"echo", "printf", "/bin/echo", "/usr/bin/printf"}:
        return unwrapped[0]
    return command


_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=.*", re.DOTALL)


def unwrap_simple_command(words: list[str]) -> list[str] | None:
    """Strip only literal env/command wrappers; never evaluate shell syntax."""
    words = words[:]
    while words:
        if words[0] == "command":
            words = words[1:]
        elif Path(words[0]).name == "wag-storage":
            if len(words) < 3 or words[1] != "guard":
                return None
            i = 2
            while i < len(words) and words[i] != "--":
                flag, equals, value = words[i].partition("=")
                if flag not in {"--path", "--allow-low-space"}:
                    break
                if equals:
                    if not value:
                        return None
                    i += 1
                else:
                    if i + 1 >= len(words) or words[i + 1].startswith("-"):
                        return None
                    i += 2
            if i < len(words) and words[i] == "--":
                i += 1
            if i >= len(words) or words[i].startswith("-"):
                return None
            words = words[i:]
        elif words[0] in {"env", "/usr/bin/env"}:
            words = words[1:]
            while words and _ASSIGNMENT.fullmatch(words[0]):
                words = words[1:]
            if words and words[0].startswith("-"):
                return None
        else:
            return words
    return None


_GCLOUD_READS = {
    ("run", "services", "describe"),
    ("run", "services", "list"),
    ("run", "jobs", "describe"),
    ("run", "jobs", "list"),
    ("run", "jobs", "executions", "describe"),
    ("run", "jobs", "executions", "list"),
    ("scheduler", "jobs", "describe"),
    ("scheduler", "jobs", "list"),
    ("sql", "instances", "describe"),
    ("sql", "instances", "list"),
    ("compute", "instances", "describe"),
    ("compute", "instances", "list"),
    ("projects", "describe"),
    ("projects", "list"),
    ("artifacts", "docker", "images", "describe"),
}
_AWS_READS = {
    ("sts", "get-caller-identity"),
    ("ec2", "describe-instances"),
    ("rds", "describe-db-instances"),
    ("s3api", "list-buckets"),
}
_VALUE_FLAGS = {
    "--project",
    "--region",
    "--location",
    "--zone",
    "--format",
    "--filter",
    "--limit",
    "--page-size",
    "--sort-by",
    "--account",
    "--profile",
    "--output",
    "--query",
}


def storage_copy_endpoints(words: list[str]) -> tuple[str, str] | None:
    """Classify literal GCS copies; unknown flags cannot prove a local-write exemption.

    None means another command. ValueError means a storage copy whose file
    effects cannot be classified with the supported grammar.
    """
    if not words or Path(words[0]).name != "gcloud":
        return None
    if not any(words[i : i + 2] == ["storage", "cp"] for i in range(1, len(words) - 1)):
        return None
    positional = []
    i = 1
    value_flags = _VALUE_FLAGS | {
        "--billing-project",
        "--if-generation-match",
        "--if-metageneration-match",
    }
    bool_flags = {"--quiet", "-q", "--recursive", "-r", "--no-clobber", "-n"}
    while i < len(words):
        word = words[i]
        i += 1
        if word == "--":
            positional.extend(words[i:])
            break
        if word.startswith("-"):
            name, equals, value = word.partition("=")
            if name in bool_flags and not equals:
                continue
            if name not in value_flags:
                raise ValueError("unsupported cloud storage copy option")
            if not equals:
                if i == len(words) or words[i].startswith("-"):
                    raise ValueError("missing cloud storage copy option value")
                i += 1
            elif not value:
                raise ValueError("missing cloud storage copy option value")
        else:
            positional.append(word)
    if positional[:2] != ["storage", "cp"] or len(positional) != 4:
        raise ValueError("cloud storage copy requires exact source and destination")
    return positional[2], positional[3]


def is_readonly_cloud_command(command: str) -> bool:
    """Recognize a narrow set of cloud inspection operations with known flags."""
    parsed = simple_words(command)
    words = unwrap_simple_command(parsed) if parsed else None
    if not words or words[0] not in {"gcloud", "aws"}:
        return False
    positional: list[str] = []
    i = 1
    while i < len(words):
        word = words[i]
        i += 1
        if word.startswith("-"):
            name, equals, value = word.partition("=")
            if name not in _VALUE_FLAGS:
                return False
            if not equals:
                if i == len(words) or words[i].startswith("-"):
                    return False
                i += 1
            elif not value:
                return False
        else:
            positional.append(word)
    reads = _GCLOUD_READS if words[0] == "gcloud" else _AWS_READS
    return any(
        tuple(positional[: len(operation)]) == operation
        and len(positional) == len(operation) + (1 if operation[-1] == "describe" else 0)
        for operation in reads
    )


def is_readonly_psql_command(command: str, project_dir: str) -> bool:
    """Recognize psql scripts explicitly enclosed by a read-only transaction."""
    parsed = simple_words(command)
    words = unwrap_simple_command(parsed) if parsed else None
    if not words or words[0] != "psql":
        return False
    script: str | None = None
    i = 1
    while i < len(words):
        word = words[i]
        i += 1
        if word in {"-h", "-d", "-U", "-p", "--host", "--dbname", "--username", "--port"}:
            if i >= len(words):
                return False
            i += 1
        elif (
            word.startswith("postgresql://")
            or word.startswith("postgres://")
            or word in {"-X", "--no-psqlrc", "-A", "-t", "-q"}
        ):
            continue
        elif word in {"-c", "--command"} and script is None and i < len(words):
            script = words[i]
            i += 1
        elif word in {"-f", "--file"} and script is None and i < len(words):
            path = Path(project_dir, words[i]).resolve()
            i += 1
            try:
                path.relative_to(Path(project_dir).resolve())
                if path.stat().st_size > 64 * 1024:
                    return False
                script = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError, ValueError):
                return False
        else:
            return False
    if script is None or "\\" in script or "--" in script or "/*" in script:
        return False
    statements = [part.strip() for part in script.split(";") if part.strip()]
    if len(statements) < 3 or not re.fullmatch(
        r"BEGIN(?:\s+TRANSACTION)?\s+READ\s+ONLY", statements[0], re.IGNORECASE
    ):
        return False
    if not re.fullmatch(r"(?:COMMIT|ROLLBACK)", statements[-1], re.IGNORECASE):
        return False
    return all(
        re.match(r"^(?:SELECT|SHOW|EXPLAIN\s+SELECT)\b", stmt, re.IGNORECASE)
        and not re.search(r"\b(?:INTO|FOR\s+(?:UPDATE|SHARE))\b", stmt, re.IGNORECASE)
        for stmt in statements[1:-1]
    )


# ---------------------------------------------------------------------------
# Parsed operations (v2.9.0)
#
# A deliberately small, quote-aware tokenizer for simple command lists. It never
# expands or executes anything. Any construct it does not fully understand
# (substitutions, subshells, heredocs, unterminated quotes) makes the whole
# command unparseable, and callers fall back to raw-text matching.
# ---------------------------------------------------------------------------

from dataclasses import dataclass, field  # noqa: E402

_CONTROL_OPS = ("&&", "||", ";", "|", "&")
_REDIRECT_RE = re.compile(r"^(\d*)(>>|>&|>\||>|<&|<|&>>|&>)$")
_BRACE_NAMES = re.compile(r"\{\w[\w.-]*(?:,\w[\w.-]*)+\}")
VARIABLE_REF = re.compile(r"\$(?:[a-zA-Z_]\w*|\{[a-zA-Z_]\w*\})")
# A single quoted lookup in a test operand. Only literal arguments, no
# expansion, redirects, pipelines or additional commands inside the word.
_TEST_LOOKUP = re.compile(
    r'"\$\([ \t]*(?:'
    r"pwd|git[ \t]+(?:rev-parse[ \t]+HEAD|"
    r"(?:--no-optional-locks[ \t]+)?"
    r"""(?:-C[ \t]+(?P<directory>[\w./@:+-]+|'[\w ./@:+-]+'|"[\w ./@:+-]+")[ \t]+)?"""
    r"(?P<status>status)[ \t]+--porcelain)"
    r"|readlink[ \t]+(?:--[ \t]+)?[\w./][\w./@:+-]*"
    r')[ \t]*\)"(?=$|[ \t\n;&|<>)])'
)


@dataclass(frozen=True)
class UnsupportedSubstitution:
    """The position and context of an expansion, without its sensitive contents."""

    offset: int
    in_shell_test: bool
    checkout_unknown: bool = False


def _local_git_directory(value: str, project_dir: str | None, cwd: str | None) -> bool:
    """Require a fixed status directory inside the selected tree, never a nested one."""
    if not project_dir:
        return False
    try:
        root = Path(project_dir).resolve(strict=True)
        directory = (root / (cwd or ".") / value.strip("'\"")).resolve(strict=True)
        if not directory.is_dir() or not directory.is_relative_to(root):
            return False
        while directory != root:
            if directory.name == ".git" or (directory / ".git").exists():
                return False
            directory = directory.parent
        return True
    except (OSError, RuntimeError):
        return False


@dataclass(frozen=True)
class Operation:
    """One simple command inside a command list."""

    words: tuple[str, ...]
    redirects: tuple[tuple[str, str], ...] = field(default=())
    kind: str = "mutate"  # display | read | mutate | unknown
    # Exact source text of this operation, so unquoted `~`, globs and quoting
    # keep their original meaning for pattern-based rules.
    source: str = ""
    separator: str = ""  # Shell operator after this command, not part of its arguments.
    offset: int = field(default=0, compare=False)  # Character offset of source in the input.

    @property
    def binary(self) -> str:
        return self.words[0].rsplit("/", 1)[-1] if self.words else ""

    @property
    def text(self) -> str:
        return self.source


def _tokenize(command: str, *, for_writes: bool = False) -> list[tuple[str, bool, int, int]] | None:
    """Split into (token, is_operator, start, end); stop at unsupported syntax."""
    tokens: list[tuple[str, bool, int, int]] = []
    word: list[str] = []
    in_word = False
    word_start = 0
    i, n = 0, len(command)

    def flush() -> None:
        nonlocal word, in_word
        if in_word:
            tokens.append(("".join(word), False, word_start, i))
        word, in_word = [], False

    def begin() -> None:
        nonlocal in_word, word_start
        if not in_word:
            word_start = i
            in_word = True

    def unsupported(offset: int) -> list[tuple[str, bool, int, int]] | None:
        # Only file checks need the location of command substitutions. Stop
        # before the body, leaving the complete preceding tokens for context.
        if not for_writes or command.startswith("$((", offset):
            return None
        if command[offset] == "`":
            marker = "`"
        elif command.startswith("$(", offset):
            marker = "$("
        else:
            return None
        tokens.append((marker, True, offset, offset + len(marker)))
        return tokens

    while i < n:
        c = command[i]
        # File guards need command boundaries even if a later path contains
        # a brace list. Keep names opaque. Never use this to authorize a
        # command, classify it as read-only, or prove a test ran.
        if for_writes and c == "{" and (names := _BRACE_NAMES.match(command, i)):
            begin()
            word.append(names.group())
            i = names.end()
            continue
        # Keep simple references opaque when locating writes. Never expand
        # them or grant other callers a read exemption.
        if for_writes and c == "$" and (ref := VARIABLE_REF.match(command, i)):
            begin()
            word.append(ref.group())
            i = ref.end()
            continue
        if for_writes and c == '"' and not in_word and (lookup := _TEST_LOOKUP.match(command, i)):
            # Preserve the spelling and source span. The operation parser checks
            # that this is a test operand, never a program or a redirect target.
            begin()
            word.append(lookup.group()[1:-1])
            i = lookup.end()
            continue
        if for_writes and c in "(){}":
            # Group operators are distinct from brace lists, arithmetic,
            # function definitions and process substitutions.
            if c == "(" and (in_word or command.startswith(("((", "()"), i)):
                return None
            if c in "{}" and (in_word or (i + 1 < n and command[i + 1] not in " \t\n;&|<>)")):
                return None
            flush()
            tokens.append((c, True, i, i + 1))
            i += 1
            continue
        if c in "\x00\r`$(){}":
            return unsupported(i)
        if c == "'":
            end = command.find("'", i + 1)
            if end < 0:
                return None
            begin()
            word.append(command[i + 1 : end])
            i = end + 1
            continue
        if c == '"':
            j = i + 1
            buf: list[str] = []
            while j < n and command[j] != '"':
                ch = command[j]
                if for_writes and ch == "$" and (ref := VARIABLE_REF.match(command, j)):
                    buf.append(ref.group())
                    j = ref.end()
                    continue
                if ch in "$`":
                    return unsupported(j)
                if ch == "\\" and j + 1 < n and command[j + 1] in '"\\$`\n':
                    buf.append(command[j + 1])
                    j += 2
                    continue
                buf.append(ch)
                j += 1
            if j >= n:
                return None
            begin()
            word.append("".join(buf))
            i = j + 1
            continue
        if c == "\\":
            if i + 1 >= n:
                return None
            if command[i + 1] != "\n":
                begin()
                word.append(command[i + 1])
            i += 2
            continue
        if c == "#" and not in_word:
            end = command.find("\n", i)
            i = n if end < 0 else end
            continue
        if c == "\n":
            flush()
            tokens.append(("\n", True, i, i + 1))
            i += 1
            continue
        if c in " \t":
            flush()
            i += 1
            continue
        if c in "&|;<>":
            # Attach a numeric file descriptor prefix (2>&1) to the operator.
            fd = ""
            joined = "".join(word)
            op_start = i
            if in_word and c in "<>" and joined.isdigit() and command[i - 1].isdigit():
                fd, word, in_word, op_start = joined, [], False, word_start
            flush()
            for op in ("&>>", ">>", ">&", ">|", "<&", "&>", "&&", "||", "<<"):
                if command.startswith(op, i):
                    if op == "<<":
                        return None  # heredocs are not modelled
                    tokens.append((fd + op, True, op_start, i + len(op)))
                    i += len(op)
                    break
            else:
                tokens.append((fd + c, True, op_start, i + 1))
                i += 1
            continue
        begin()
        word.append(c)
        i += 1
    flush()
    return tokens


_READ_BINARIES = {
    "cat",
    "head",
    "tail",
    "less",
    "more",
    "wc",
    "ls",
    "pwd",
    "which",
    "type",
    "sort",
    "uniq",
    "cut",
    "tr",
    "jq",
    "yq",
    "diff",
    "stat",
    "file",
    "tree",
    "grep",
    "egrep",
    "fgrep",
    "rg",
    "ag",
    "date",
    "whoami",
    "basename",
    "dirname",
    "realpath",
    "readlink",
    "true",
    "false",
    "test",
    "[",
    "column",
    "nl",
    "comm",
    "cmp",
    "md5",
    "md5sum",
    "sha256sum",
    "shasum",
    "du",
    "df",
    "env",
    "printenv",
    "uname",
    "hostname",
    "id",
}
_DISPLAY_BINARIES = {"echo", "printf"}
_GIT_READS = {
    "status",
    "log",
    "diff",
    "show",
    "rev-parse",
    "ls-files",
    "ls-tree",
    "grep",
    "blame",
    "describe",
    "shortlog",
    "rev-list",
    "cat-file",
    "merge-base",
    "name-rev",
    "for-each-ref",
}
_GH_READS = {
    ("pr", "view"),
    ("pr", "list"),
    ("pr", "diff"),
    ("pr", "checks"),
    ("pr", "status"),
    ("issue", "view"),
    ("issue", "list"),
    ("run", "list"),
    ("run", "view"),
    ("release", "view"),
    ("release", "list"),
    ("repo", "view"),
}
_FIND_ACTIONS = {"-delete", "-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprintf", "-fls"}


def _classify(words: list[str], redirects: list[tuple[str, str]]) -> str:
    unwrapped = unwrap_simple_command(words)
    if not unwrapped:
        return "unknown"
    binary = unwrapped[0].rsplit("/", 1)[-1]
    args = unwrapped[1:]
    writes_file = any(
        op.lstrip("0123456789&") in {">", ">>", ">|"} and target != "/dev/null"
        for op, target in redirects
    )
    if binary in _DISPLAY_BINARIES:
        return "display"
    if writes_file:
        return "mutate"
    if binary == "env" and args:
        return "mutate"
    if binary in _READ_BINARIES:
        return "read"
    if binary == "find" and not _FIND_ACTIONS & set(args):
        return "read"
    if binary == "sed" and not any(a.startswith("-i") or a == "--in-place" for a in args):
        return "read"
    if binary == "git":
        sub = next((a for a in args if not a.startswith("-")), "")
        if sub in _GIT_READS:
            return "read"
        if sub == "branch" and not {"-d", "-D", "-m", "-M", "--delete", "--move"} & set(args):
            return "read"
        if sub == "remote" and args[-1:] in (["remote"], ["-v"]):
            return "read"
    if binary == "gh" and tuple(args[:2]) in _GH_READS:
        return "read"
    if is_readonly_cloud_command(" ".join(shlex.quote(w) for w in words)):
        return "read"
    return "mutate"


# Binaries that turn their stdin into commands. Piping data into them means the
# "data" is code, so the command is treated as unparseable (raw-text matching).
_EXEC_SINKS = {
    "sh",
    "bash",
    "zsh",
    "dash",
    "ksh",
    "fish",
    "python",
    "python3",
    "node",
    "perl",
    "ruby",
    "php",
    "xargs",
    "parallel",
    "ssh",
    "eval",
    "source",
    ".",
    "sudo",
    "su",
    "psql",
    "mysql",
    "sqlite3",
    "kubectl",
    "docker",
    "env",
    "exec",
    "nohup",
    "time",
}


def split_operations(command: str, *, for_writes: bool = False) -> list[Operation] | None:
    """Split a simple command list into classified operations.

    Returns None when the command contains syntax that is not fully modelled;
    callers must then keep matching against the raw command text.
    """
    result = parse_operations(command, for_writes=for_writes)
    return None if isinstance(result, UnsupportedSubstitution) else result


def parse_operations(
    command: str,
    *,
    for_writes: bool = False,
    project_dir: str | None = None,
    working_directory: str | None = None,
) -> list[Operation] | UnsupportedSubstitution | None:
    """Like split_operations, retaining the location of an unsupported substitution."""
    tokens = _tokenize(command, for_writes=for_writes)
    if tokens is None:
        return None
    operations: list[Operation] = []
    words: list[str] = []
    redirects: list[tuple[str, str]] = []
    expect_target: str | None = None
    piped = False
    piped_env = False
    span: list[int] = []
    groups: list[tuple[str, int, bool]] = []
    closed_group = False

    def close(separator: str) -> bool:
        nonlocal piped_env
        if not words and not (for_writes and redirects):
            # Blank lines are fine; an operator with no command before it is not.
            return not redirects and (separator == "\n" or closed_group)
        if piped_env:
            # env can launch an interpreter. Require an inline AWK program
            # we can inspect before treating the pipe as input records.
            child = unwrap_simple_command(words)
            if (
                not child
                or child[0].rsplit("/", 1)[-1] not in AWK_BINARIES
                or any(VARIABLE_REF.search(word) for word in words)
                or awk_outputs(child[1:]) is None
            ):
                return False
            piped_env = False
        operations.append(
            Operation(
                tuple(words),
                tuple(redirects),
                _classify(list(words), list(redirects)),
                command[span[0] : span[1]],
                separator,
                offset=span[0],
            )
        )
        return True

    for token, is_op, start, end in tokens:
        if (is_op and token in {"$(", "`"}) or command.startswith('"$(', start):
            in_test = bool(words) and words[0] in {"test", "["}
            if is_op or expect_target or not in_test:
                return UnsupportedSubstitution(start if is_op else start + 1, in_test)
            lookup = _TEST_LOOKUP.match(command, start)
            if lookup and lookup["status"]:
                directory = lookup["directory"]
                if any(op.binary not in {"test", "["} for op in operations) or (
                    (directory or working_directory)
                    and not _local_git_directory(directory or ".", project_dir, working_directory)
                ):
                    return UnsupportedSubstitution(start + 1, True, checkout_unknown=True)
        if expect_target is not None:
            if is_op:
                return None
            redirects.append((expect_target, token))
            expect_target = None
            span[1] = end
            continue
        # For file guards only, flatten simple groups into their individual
        # commands. The group's own stream redirects form a separate operation.
        if is_op and token in {"(", "{"}:
            if words or redirects or closed_group:
                return None
            stdin_is_code = piped or bool(groups and groups[-1][2])
            groups.append((")" if token == "(" else "}", len(operations), stdin_is_code))
            continue
        if is_op and token in {")", "}"}:
            if not groups or (token == "}" and (words or redirects)):
                return None
            expected, initial, _ = groups.pop()
            if token != expected or not close("\n") or len(operations) == initial:
                return None
            words, redirects, span = [], [], []
            closed_group = True
            continue
        if is_op and (token in _CONTROL_OPS or token == "\n"):
            if not close(token):
                return None
            words, redirects, span = [], [], []
            closed_group = False
            piped = token == "|"
            continue
        if closed_group and not is_op:
            return None
        if not words and (piped or (groups and groups[-1][2])):
            if for_writes and token in {"env", "/usr/bin/env"}:
                piped_env = True
            elif token.rsplit("/", 1)[-1] in _EXEC_SINKS:
                return None
            piped = False
        if not span:
            span = [start, end]
        span[1] = end
        if is_op:
            if not _REDIRECT_RE.match(token):
                return None
            expect_target = token
            continue
        words.append(token)
    if groups or expect_target is not None or not close("\n"):
        return None
    if piped:
        return None
    return operations


def active_operations(command: str) -> list[Operation] | None:
    """Operations that can change state (display/read-only ones removed)."""
    operations = split_operations(command)
    if operations is None:
        return None
    return [op for op in operations if op.kind not in {"display", "read"}]


def invocation_words(words: list[str]) -> list[str] | None:
    """Remove leading literal assignments before resolving env and command."""
    index = 0
    while index < len(words) and _ASSIGNMENT.fullmatch(words[index]):
        index += 1
    return unwrap_simple_command(words[index:])


_LAUNCHER_VALUES = {
    "--python",
    "-p",
    "--with",
    "--extra",
    "--group",
    "--project",
    "--directory",
    "--env-file",
}
_LAUNCHER_FLAGS = {"--frozen", "--locked", "--no-project", "--no-sync", "--offline", "--isolated"}
_UV_GLOBAL_FLAGS = {
    "-q",
    "--quiet",
    "--offline",
    "--no-progress",
    "--no-cache",
    "-n",
    "--no-config",
}


def _uv_run(args: list[str]) -> tuple[list[str], str] | None:
    """Resolve a literal uv run command and its working directory in one pass.

    Options after the executable belong to the child. --project changes
    environment discovery, while --directory changes the actual checkout.
    """
    directory = None
    running = False
    tokens = iter(args)
    for arg in tokens:
        if not running and arg == "run":
            running = True
        elif running and (arg == "--" or not arg.startswith("-")):
            command = list(tokens) if arg == "--" else [arg, *tokens]
            return (command, directory or ".") if command and command[0] else None
        elif arg in _UV_GLOBAL_FLAGS or (running and arg in _LAUNCHER_FLAGS):
            continue
        else:
            option, equals, value = arg.partition("=")
            if option not in (_LAUNCHER_VALUES if running else {"--directory", "--project"}):
                return None
            value = value if equals else next(tokens, "")
            if not value or value.startswith("-"):
                return None
            if option == "--directory":
                if directory is not None:
                    return None
                directory = value
    return None


def executable_words(words: list[str]) -> list[str] | None:
    """Unwrap literal launchers without interpreting their payloads."""
    resolved = resolve_launcher(words)
    return resolved[0] if resolved else None


def resolve_launcher(words: list[str]) -> tuple[list[str], str | None] | None:
    """Return the executable and its directory, even if only the former is known."""
    directory: str | None = "."
    seen_uv = False
    while words:
        words = invocation_words(words)
        if not words:
            return None
        binary = words[0].rsplit("/", 1)[-1]
        if binary == "uv":
            result = _uv_run(words[1:])
            if not result:
                return None
            words, target = result
            # Nested environments still need write inspection. Only a single
            # uv invocation can establish a checkout for test evidence.
            directory = None if seen_uv else target
            seen_uv = True
            continue
        if binary not in {
            "poetry",
            "pipenv",
            "pdm",
            "rye",
            "hatch",
            "npx",
            "bunx",
            "pnpm",
            "yarn",
            "bun",
        }:
            return words, directory
        if binary in {"npx", "bunx"}:
            words = words[1:]
        elif words[1:2] == ["run"] or (
            binary in {"pnpm", "yarn", "bun"} and words[1:2] == ["exec"]
        ):
            words = words[2:]
        else:
            return None
        while words and words[0].startswith("-"):
            option = words.pop(0)
            if option == "--":
                break
            name, equals, _ = option.partition("=")
            if name in _LAUNCHER_VALUES:
                if not equals:
                    if not words:
                        return None
                    words.pop(0)
            elif option not in _LAUNCHER_FLAGS:
                return None
    return None


def executable_operations(command: str, binaries: set[str]) -> list[Operation] | None:
    """Select actual executable commands, keeping opaque execution conservative.

    An unrelated program's literal arguments are data. Shell/interpreter bodies,
    substitutions and unsupported wrappers still require raw-text inspection.
    """
    operations = split_operations(command)
    if operations is None:
        return None
    selected = []
    for operation in operations:
        words = executable_words(list(operation.words))
        if not words:
            return None
        binary = words[0].rsplit("/", 1)[-1]
        if binary in binaries:
            selected.append(operation)
        elif any(word.rsplit("/", 1)[-1] in binaries for word in words[1:]):
            # Unknown launchers may execute a following command. Literal
            # metadata such as "terraform apply" is one argument, not two.
            return None
        elif binary in _EXEC_SINKS or re.fullmatch(r"python(?:[23](?:\.\d+)?)?", binary):
            # A script filename is data, while -c/-m or stdin can carry code.
            if re.fullmatch(r"python(?:[23](?:\.\d+)?)?", binary) and (
                len(words) > 1 and not words[1].startswith("-")
            ):
                continue
            return None
    return selected
