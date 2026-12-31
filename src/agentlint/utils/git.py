"""Git utilities for AgentLint."""

from __future__ import annotations

import logging
import os
import re
import stat
import subprocess
import time
from pathlib import Path

from agentlint.offline import OfflineUnavailable, run_offline

logger = logging.getLogger("agentlint")

_MAX_LCS_CELLS = 64_000_000


def _git_metadata(path: Path) -> bytes:
    """Only inspect bounded, regular config and worktree pointer files."""
    if path == Path(os.devnull):
        return b""
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
        raise OSError("Cannot inspect Git configuration safely")
    with path.open("rb") as stream:
        data = stream.read(65537)
    if len(data) != info.st_size:
        raise OSError("Git configuration changed during inspection")
    return data


def _config_files(root: Path, env: dict[str, str]):
    """Locate Git's configuration in an ordinary checkout or linked worktree."""
    if env.get("GIT_CONFIG_SYSTEM") and env.get("GIT_CONFIG_NOSYSTEM") != "1":
        yield Path(env["GIT_CONFIG_SYSTEM"])
    if "GIT_CONFIG_GLOBAL" in env:
        yield Path(env["GIT_CONFIG_GLOBAL"])
    else:
        home = Path.home()
        yield Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "git/config"
        yield home / ".gitconfig"

    for directory in (root, *root.parents):
        git = directory / ".git"
        if git.is_file():
            pointer = _git_metadata(git).rstrip(b"\r\n")
            if not pointer.startswith(b"gitdir: "):
                raise OSError("Unknown Git directory layout")
            git = directory / os.fsdecode(pointer[8:])
        if git.is_dir():
            yield git / "config.worktree"
            common = git / "commondir"
            if common.is_file():
                git = git / os.fsdecode(_git_metadata(common).rstrip(b"\r\n"))
            yield git / "config"
            return
        if (directory / "HEAD").is_file() and (directory / "objects").is_dir():
            raise OSError("Unknown Git worktree layout")


def _may_run_filters(root: str, env: dict[str, str]) -> bool:
    """Avoid another process on ordinary reads. Never guess at includes or filters.

    Even status or a name-only diff can run a clean/process filter for a
    same-size edit. Preserve Git's conversions inside the offline boundary.
    """
    overrides = ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_CONFIG_PARAMETERS")
    if any(env.get(key) for key in overrides) or env.get("GIT_CONFIG_COUNT") not in (None, "", "0"):
        return True
    try:
        directory = Path(root).resolve()
        for path in _config_files(directory, env):
            try:
                data = _git_metadata(directory / path)
            except FileNotFoundError:
                continue
            if re.search(rb"\[\s*(filter|include)", data, re.I):
                return True
    except (OSError, RuntimeError, ValueError):
        return True
    return False


def _compares_checkout(operation: str, options: list[str]) -> bool:
    if operation != "diff":
        return operation == "status"
    # Keep literal paths out of option detection. Unusual revision expressions
    # take the conservative path, even when they might describe two trees.
    before_paths = options[: options.index("--")] if "--" in options else options
    return "--cached" not in before_paths and not any(
        re.fullmatch(r"[\w./@~^-]+\.{2,3}[\w./@~^-]+", arg) for arg in before_paths
    )


def local_git(
    root: str,
    *args: str,
    timeout: int,
    text: bool = False,
    check: bool = False,
) -> subprocess.CompletedProcess:
    """Read local Git data without prompting or resolving missing objects remotely."""
    env = dict(
        os.environ,
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_TERMINAL_PROMPT="0",
        GIT_ASKPASS="",
        SSH_ASKPASS="",
        GIT_OPTIONAL_LOCKS="0",
    )
    env.pop("GIT_EXTERNAL_DIFF", None)
    command = ["git", "--no-pager"]
    for setting in (
        "core.fsmonitor=false",
        f"core.hooksPath={os.devnull}",
        "core.askPass=",
        "credential.helper=",
        "submodule.recurse=false",
        "status.submoduleSummary=false",
        "log.showSignature=false",
    ):
        command.extend(["-c", setting])
    # Some readers use Git's global --literal-pathspecs or -c options.
    while args[0].startswith("-"):
        count = 2 if args[0] == "-c" else 1
        command.extend(args[:count])
        args = args[count:]
    operation, *options = args
    command.append(operation)
    if operation in {"diff", "status"}:
        # Keep changes to the gitlink itself, never inspect a nested worktree.
        command.append("--ignore-submodules=dirty")
    if operation == "diff":
        command.extend(["--no-ext-diff", "--no-textconv", "--submodule=short"])
    command.extend(options)
    # Checkpoints modify the worktree. Even their cleanup must stay local.
    isolated = operation in {"stash", "log"}
    if _compares_checkout(operation, options):
        # Pin the system file on the fast path. Git otherwise uses an implicit
        # build-specific prefix whose filters we cannot detect without a probe.
        config = env.copy()
        config.setdefault("GIT_CONFIG_SYSTEM", "/etc/gitconfig")
        if _may_run_filters(root, config):
            isolated = True
        else:
            env = config
    run = run_offline if isolated else subprocess.run
    return run(
        command,
        cwd=root,
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=timeout,
        check=check,
        text=text,
    )


def snapshot_counts(before: str | None, after: str) -> tuple[int, int] | None:
    """Count minimal added and removed lines, or return None for an unbounded diff."""
    old, new = (before or "").splitlines(), after.splitlines()
    left = 0
    while left < min(len(old), len(new)) and old[left] == new[left]:
        left += 1
    while min(len(old), len(new)) > left and old[-1] == new[-1]:
        old.pop()
        new.pop()
    removed, added = len(old) - left, len(new) - left
    if not min(added, removed):
        return added, removed

    del old[:left]
    del new[:left]
    common = set(old).intersection(new)
    a = [line for line in old if line in common]
    b = [line for line in new if line in common]
    if a == b:
        matched = len(a)
    elif len(a) * len(b) > _MAX_LCS_CELLS:
        return None
    else:
        matched = _bit_parallel_lcs_length(a, b)
    return added - matched, removed - matched


def _bit_parallel_lcs_length(a: list[str], b: list[str]) -> int:
    if len(a) > len(b):
        a, b = b, a
    positions: dict[str, int] = {}
    for i, line in enumerate(a):
        positions[line] = positions.get(line, 0) | (1 << i)
    row = 0
    for line in b:
        candidates = row | positions[line]
        row = candidates & ~(candidates - ((row << 1) | 1))
    return row.bit_count()


def ignored_output(project_dir: str, path: str | Path, directories: set[str]) -> bool:
    """Require an ignored, untracked file in a known output folder in this checkout."""
    candidate = Path(path)
    if ".." in candidate.parts or not directories.intersection(candidate.parts[:-1]):
        return False
    if candidate.is_absolute():
        try:
            candidate = candidate.relative_to(project_dir)
        except ValueError:
            # The host can spell a checkout differently to Git (e.g. macOS
            # /tmp). Match a real ancestor, never follow links inside the repo.
            try:
                alias = next(parent for parent in candidate.parents if parent.samefile(project_dir))
                candidate = candidate.relative_to(alias)
            except (OSError, StopIteration):
                return False
        if not directories.intersection(candidate.parts[:-1]):
            return False
    path = candidate.as_posix()
    try:
        # check-ignore excludes indexed files. A staged deletion can also
        # disappear from the index, so check that case separately.
        for args in (
            ("check-ignore", "--quiet", "--", "./" + path),
            ("--literal-pathspecs", "diff", "--cached", "--quiet", "--", path),
        ):
            result = local_git(project_dir, *args, timeout=1)
            if result.returncode:
                return False
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def get_changed_files(project_dir: str) -> list[str]:
    """Get list of files changed (staged + unstaged) vs HEAD, plus untracked files."""
    root = Path(project_dir)
    files: set[str] = set()

    for args in (
        ("diff", "--name-only", "-z", "HEAD", "--"),
        ("ls-files", "--others", "--exclude-standard", "-z", "--"),
    ):
        try:
            output = local_git(project_dir, *args, timeout=10, check=True).stdout
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("Local Git %s unavailable (%s)", args[0], type(exc).__name__)
            continue
        files.update(str(root / os.fsdecode(f)) for f in output.split(b"\0") if f)

    return sorted(files)


def get_diff_files(project_dir: str, diff_range: str | None = None) -> list[str]:
    """Get files from a git diff range. Falls back to get_changed_files if no range."""
    if not diff_range:
        return get_changed_files(project_dir)

    if diff_range.startswith("-"):
        raise ValueError("Expected a Git revision or range")
    try:
        output = local_git(
            project_dir, "diff", "--name-only", "-z", diff_range, "--", timeout=10, check=True
        ).stdout
        return sorted(os.path.join(project_dir, os.fsdecode(f)) for f in output.split(b"\0") if f)
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Local Git comparison unavailable (%s)", type(exc).__name__)
    return []


def is_git_repo(project_dir: str, *, strict: bool = False) -> bool:
    """Check if the directory is inside a git repository."""
    try:
        result = local_git(project_dir, "rev-parse", "--is-inside-work-tree", timeout=5)
        if strict and result.returncode:
            # No worktree is a normal skip. A damaged checkout or a failed
            # Git process cannot establish that a checkpoint is unnecessary.
            root = Path(project_dir).resolve()
            if result.returncode != 128 or any(
                os.path.lexists(p / ".git") for p in (root, *root.parents)
            ):
                result.check_returncode()
        return result.returncode == 0
    except (subprocess.TimeoutExpired, OSError):
        if strict:
            raise
        return False


def git_has_changes(project_dir: str, *, strict: bool = False) -> bool:
    """Check if the working tree has uncommitted changes (staged or unstaged)."""
    try:
        result = local_git(project_dir, "status", "--porcelain", timeout=5)
        if strict:
            result.check_returncode()
        return result.returncode == 0 and bool(result.stdout.strip())
    except OfflineUnavailable:
        raise
    except (subprocess.TimeoutExpired, OSError):
        if strict:
            raise
        return False


def git_stash_push(project_dir: str, message: str, *, strict: bool = False) -> bool:
    """Create a git stash with the given message. Returns True if stash was created."""
    try:
        result = local_git(project_dir, "stash", "push", "-m", message, text=True, timeout=5)
        if strict:
            result.check_returncode()
            if "No local changes" in result.stdout:
                raise ValueError("Git did not create a checkpoint for the reported changes.")
        return result.returncode == 0 and "No local changes" not in result.stdout
    except OfflineUnavailable:
        raise
    except (subprocess.TimeoutExpired, OSError):
        if strict:
            raise
        logger.debug("git stash push failed", exc_info=True)
        return False


def git_clean_stashes(project_dir: str, prefix: str, max_age_hours: int) -> int:
    """Remove stashes matching prefix older than max_age_hours. Returns count removed."""
    try:
        result = local_git(project_dir, "stash", "list", text=True, timeout=5)
        if result.returncode != 0:
            return 0
    except OfflineUnavailable:
        raise
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return 0

    now = time.time()
    cutoff = now - (max_age_hours * 3600)
    removed = 0

    # Parse stash list, find matching entries.
    # Format: stash@{N}: On branch: message
    lines = result.stdout.strip().splitlines()
    # Process from highest index to lowest to avoid index shifting.
    stash_indices: list[int] = []
    for line in lines:
        if prefix not in line:
            continue
        # Extract stash index.
        try:
            idx_str = line.split("stash@{")[1].split("}")[0]
            stash_indices.append(int(idx_str))
        except (IndexError, ValueError):
            continue

    # Get stash creation times and drop old ones.
    for idx in sorted(stash_indices, reverse=True):
        try:
            ts_result = local_git(
                project_dir, "log", "-1", "--format=%ct", f"stash@{{{idx}}}", text=True, timeout=5
            )
            if ts_result.returncode != 0:
                continue
            stash_time = int(ts_result.stdout.strip())
            if stash_time < cutoff:
                drop_result = local_git(
                    project_dir, "stash", "drop", f"stash@{{{idx}}}", text=True, timeout=5
                )
                if drop_result.returncode == 0:
                    removed += 1
        except OfflineUnavailable:
            raise
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError, ValueError):
            continue

    return removed
