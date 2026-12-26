"""Source-free guidance for syntax diagnostics. Never import or run project code."""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import tomllib
from dataclasses import replace
from functools import cache
from pathlib import Path
from platform import python_version

from packaging.specifiers import InvalidSpecifier, SpecifierSet

from agentlint import __version__
from agentlint.ci_changes import CIScan, _git
from agentlint.core.analysis import AnalysisDiagnostic, PythonProject

_MAX_METADATA = 256 * 1024


def _revision(scan: CIScan | None, before: bool) -> str | None:
    """None for the checkout, ':' for the index, or the comparison's Git tree."""
    if not scan:
        return None
    diff = scan.diff or "HEAD"
    if before:
        if "..." in diff:
            base, tip = diff.split("...", 1)
            if base.startswith("-") or tip.startswith("-"):
                raise ValueError("Invalid revision")
            return _git(scan.root, "merge-base", base or "HEAD", tip or "HEAD").decode().strip()
        return diff.partition("..")[0] or "HEAD"
    if scan.staged:
        return ":"
    if scan.snapshot == "commit":
        return diff.rsplit("..", 1)[-1] or "HEAD"
    return None


def _metadata(root: Path, relative: Path, revision: str | None) -> bytes | None:
    if revision is None:
        path = root / relative
        if (
            not path.is_file()
            or path.is_symlink()
            or not path.resolve().is_relative_to(root.resolve())
        ):
            return None
        with path.open("rb") as stream:
            data = stream.read(_MAX_METADATA + 1)
        return data if len(data) <= _MAX_METADATA else None

    if revision.startswith("-"):
        return None
    args = ("ls-files", "--stage") if revision == ":" else ("ls-tree", revision)
    record = _git(str(root), "--literal-pathspecs", *args, "-z", "--", relative.as_posix())
    header, _, filename = record.partition(b"\t")
    if not header.startswith(b"100") or filename != os.fsencode(relative) + b"\0":
        return None
    oid = header.split()[1 if revision == ":" else 2].decode()
    if int(_git(str(root), "cat-file", "-s", oid)) > _MAX_METADATA:
        return None
    return _git(str(root), "cat-file", "blob", oid)


def _requirement(path: Path, data: bytes) -> tuple[str, SpecifierSet] | None:
    text = data.decode("utf-8")
    if path.name == ".python-version":
        pin = text.strip()
        if re.fullmatch(r"3\.\d{1,2}(?:\.\d{1,3})?", pin):
            return pin, SpecifierSet("==" + pin + (".*" if pin.count(".") == 1 else ""))
        return None
    project = tomllib.loads(text).get("project")
    spec = project.get("requires-python") if isinstance(project, dict) else None
    # Never copy arbitrary TOML values into a diagnostic or shell command.
    if isinstance(spec, str) and re.fullmatch(r"[0-9<>=!~*., \t]{1,120}", spec) and spec.strip():
        return spec.strip(), SpecifierSet(spec)
    return None


def python_guidance(
    issues: list[AnalysisDiagnostic],
    root: str,
    scan: CIScan | None = None,
    previous_paths: dict[str, str] | None = None,
) -> list[AnalysisDiagnostic]:
    """Enrich only parser failures. Cache metadata only for this scan or hook."""
    project = Path(root).absolute()

    @cache
    def revision(before: bool) -> str | None:
        return _revision(scan, before)

    @cache
    def lookup(directory: Path, tree: str | None) -> PythonProject | None:
        for name in ("pyproject.toml", ".python-version"):
            path = directory / name
            data = _metadata(project, path, tree)
            if not data or not (requirement := _requirement(path, data)):
                continue
            spec, allowed = requirement
            matches = python_version() in allowed
            retry = None
            if not matches:
                args = [
                    "uvx",
                    "--python",
                    spec,
                    "--from",
                    f"agentlint=={__version__}",
                    "agentlint",
                    "ci",
                ]
                if scan and scan.staged:
                    args.append("--staged")
                if scan and scan.diff:
                    args.extend(["--diff", scan.diff])
                if not scan or scan.require_complete:
                    args.append("--require-complete")
                retry = shlex.join(args)
            return PythonProject(path.as_posix(), spec, matches, retry)
        return None

    def annotate(issue: AnalysisDiagnostic) -> AnalysisDiagnostic:
        if issue.reason not in {"SyntaxError", "IndentationError", "TabError"}:
            return issue
        before = issue.snapshot == "before"
        name = issue.file_path
        if before and previous_paths:
            name = previous_paths.get(name, name)
        try:
            relative = Path(os.path.abspath(project / name)).relative_to(project)
            for directory in relative.parents:
                if hint := lookup(directory, revision(before)):
                    return replace(issue, python_project=hint)
        except (OSError, ValueError, RuntimeError, InvalidSpecifier, subprocess.SubprocessError):
            # The original diagnostic and strict-mode result always survive.
            pass
        return issue

    return [annotate(issue) for issue in issues]
