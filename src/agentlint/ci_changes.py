"""Read CI inputs from the same Git comparison that supplies the line counts."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Change:
    path: str
    before: str | None = None
    after: str | None = None
    added: int = 0
    removed: int = 0
    skipped: str | None = None
    tool: str = "Write"


def _git(root: str, *args: str) -> bytes:
    return subprocess.run(
        ["git", *args],
        cwd=root,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def _read(root: str, change: Change, old: str, new: str | None) -> Change:
    try:
        before = _git(root, "cat-file", "blob", old) if old.strip("0") else None
        if new is None:
            path = Path(change.path)
            if (
                path.is_symlink()
                or not path.is_file()
                or not path.resolve().is_relative_to(Path(root).resolve())
            ):
                raise OSError("not a regular project file")
            with open(path, "rb") as stream:
                after = stream.read()
        else:
            after = _git(root, "cat-file", "blob", new)
        if b"\0" in after:
            change.skipped = "binary"
        else:
            change.before = before.decode(errors="replace") if before is not None else None
            change.after = after.decode(errors="replace")
            if not old:
                change.added = len(after.splitlines())
    except (OSError, subprocess.SubprocessError):
        change.skipped = "unreadable"
    return change


def changes(root: str, diff: str | None, staged: bool):
    """Use raw blob IDs so merge bases, renames and index versions agree with Git."""
    if diff and diff.startswith("-"):
        raise ValueError("Expected a Git revision or range")
    args = [
        "diff",
        "--raw",
        "--numstat",
        "-z",
        "--no-abbrev",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--relative",
        "--find-renames",
    ]
    untracked = []
    if not staged and not diff:
        untracked = _git(root, "ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    if staged:
        args.append("--cached")
    elif diff:
        args.append(diff)
    elif (
        subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD"], cwd=root, capture_output=True, timeout=10
        ).returncode
        == 0
    ):
        args.append("HEAD")
    else:
        # An unborn branch has no base commit. Compare against the empty tree.
        args.append(_git(root, "hash-object", "-t", "tree", "--stdin").decode().strip())
    snapshot = staged or bool(diff and ".." in diff)
    fields = iter(_git(root, *args, "--").split(b"\0"))
    # --raw and --numstat emit two blocks in the same order. A rename
    # consumes two paths in each block, even when a path contains tabs.
    records = []
    field = next(fields)
    while field.startswith(b":"):
        _, mode, old, new, status = field.decode().split()
        path = next(fields)
        if status.startswith(("R", "C")):
            path = next(fields)
        records.append((mode, old, new, status, path))
        field = next(fields)
    for mode, old, new, status, path in records:
        added, removed, name = field.split(b"\t", 2)
        if not name:
            next(fields)
            name = next(fields)
        if name != path:
            raise ValueError("Git change and line counts disagree")
        field = next(fields)
        change = Change(
            os.path.join(root, os.fsdecode(path)), tool="Edit" if status == "M" else "Write"
        )
        if added != b"-":
            change.added, change.removed = int(added), int(removed)
        if status == "D":
            change.skipped = "deleted"
        elif added == b"-":
            change.skipped = "binary"
        elif not mode.startswith("100") or status == "U":
            change.skipped = "unreadable"
        else:
            _read(root, change, old, new if snapshot else None)
        yield change
    for path in untracked:
        if path:
            yield _read(root, Change(os.path.join(root, os.fsdecode(path))), "", None)
