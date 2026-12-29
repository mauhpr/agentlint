"""Local checkout attribution. A Git change alone cannot identify its author."""

from __future__ import annotations

import hashlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from agentlint.session import workspace_dir

MAX_PATHS = 4096


def digest(value: str) -> str:
    return hashlib.sha256(os.fsencode(value)).hexdigest()


def file_stamp(path: Path) -> str | None:
    """Cheap conservative equality for presentation only, never test evidence."""
    try:
        stat = path.lstat()
    except FileNotFoundError:
        return "missing"
    except OSError:
        return None
    return digest(str((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)))


def checkout(root: str, *, limit: int | None = None) -> dict[str, str] | None:
    """Include staged, unstaged, deleted and untracked paths, preserving unusual names.

    Each stamp includes Git's index and HEAD blob information as well as
    checkout metadata. Avoid a second Git process and any file content reads.
    """
    if not (Path(root) / ".git").exists():
        return None
    try:
        raw = subprocess.run(
            [
                "git",
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "status",
                "--porcelain=v2",
                "-z",
                "--no-renames",
                "--untracked-files=all",
            ],
            cwd=root,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=2,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    files = {}
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        fields = {b"1": 8, b"u": 10, b"?": 1}.get(entry[:1])
        if not fields:
            return None
        parts = entry.split(b" ", fields)
        if len(parts) != fields + 1 or not parts[-1]:
            return None
        path = Path(root, os.fsdecode(parts[-1]))
        stamp = file_stamp(path)
        files[str(path)] = digest(str(parts[:-1]) + stamp) if stamp else ""
        if limit is not None and len(files) >= limit:
            break
    return files


def baseline(root: str, *, before: bool) -> dict:
    files = checkout(root, limit=MAX_PATHS + 1) if before else None
    if files is None:
        return {"status": "unavailable", "files": {}}
    captured = {digest(p): stamp for p, stamp in list(files.items())[:MAX_PATHS] if stamp}
    return {"status": "complete" if len(captured) == len(files) else "partial", "files": captured}


def target(root: str, context) -> Path | None:
    """Resolve a translated edit in this worktree only, never a nested checkout."""
    path = Path(context.working_directory or context.project_dir, context.file_path)
    path = path.parent.resolve() / path.name
    if not path.is_relative_to(root) or workspace_dir(root, str(path.parent)) != root:
        return None
    return path


@dataclass
class Scope:
    root: str
    status: str
    files: dict[str, str]
    writes: dict[str, str]

    @classmethod
    def current(cls, root: str, initial: dict, writes: dict[str, str]) -> Scope:
        files = checkout(root)
        if files is None:
            return cls(root, "unavailable", {}, writes)
        labels = {}
        for path, stamp in files.items():
            key = digest(path)
            if key in writes and writes[key] == file_stamp(Path(path)):
                labels[path] = "session"
            elif stamp and initial["files"].get(key) == stamp:
                labels[path] = "preexisting"
            else:
                labels[path] = "unattributed"
        return cls(root, initial["status"], labels, writes)

    def label(self, path: str | None) -> str:
        if not path:
            return "unattributed"
        return self.files.get(os.path.abspath(os.path.join(self.root, path)), "unattributed")

    def counts(self) -> dict:
        return {
            "baseline": self.status,
            "observed_writes": len(self.writes),
            **{
                key: sum(v == key for v in self.files.values())
                for key in ("session", "preexisting", "unattributed")
            },
        }

    def completed_paths(self, touched: list[str]) -> list[str]:
        candidates = set(self.files)
        # Include observed files committed during the session even though Git
        # no longer lists them. A pre-tool attempt or a read is insufficient.
        for name in touched:
            path = os.path.abspath(os.path.join(self.root, name))
            if digest(path) in self.writes and Path(path).is_relative_to(self.root):
                candidates.add(path)
        return sorted(candidates)
