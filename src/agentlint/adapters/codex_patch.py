"""Translate Codex apply_patch payloads into per-file rule contexts without writes."""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import replace
from pathlib import Path

from agentlint.adapters.patch_diagnostics import PatchError
from agentlint.adapters.patch_diagnostics import redacted_excerpt as _excerpt
from agentlint.core.analysis import FileAnalysis
from agentlint.core.models import EditCounts, FileMove
from agentlint.models import HookEvent, RuleContext
from agentlint.session import edit_key, remember_edit
from agentlint.utils.git import snapshot_counts
from agentlint.utils.paths import MAX_FILE_BYTES, read_snapshot

MAX_PATCH_BYTES = 2_000_000
MAX_FILES = 200
# A tiny patch can refer to hundreds of large source files.
MAX_EXPANDED_BYTES = 40_000_000


def _path(value: str, root: Path, directory: Path) -> Path:
    path = (directory / value).resolve()
    if not value or not path.is_relative_to(root) or path == root:
        raise PatchError(
            f"Patch path is outside the selected project '{root}'",
            path=str(path),
            reason="boundary",
        )
    return path


def _read(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise PatchError("File exceeds the patch inspection size limit")
        return read_snapshot(path)
    except (OSError, UnicodeError) as exc:
        raise PatchError(
            "Could not read a patch input file", path=str(path), reason="read"
        ) from exc


def _python_anchor_end(before: str, line: int, default: int) -> int:
    """Bound a named Python scope without introducing new patch syntax.

    The native patcher searches forward from an anchor. A unique match inside
    that scope is also its first forward match; repeated matches inside the
    scope remain ambiguous. Invalid/non-Python input keeps the original guard.
    """
    try:
        tree = ast.parse(before)
    except (SyntaxError, ValueError, RecursionError):
        return default
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.lineno == line
            and node.end_lineno is not None
        ):
            return node.end_lineno
    return default


def _update(before: str, body: list[str], path: str | None = None) -> str:
    """Apply exact or trailing-whitespace-normalized, unambiguous hunks in memory."""
    source = before.splitlines()
    cursor = 0
    output: list[str] = []
    i = 0
    hunk = 0
    while i < len(body):
        hunk += 1
        anchor = None
        if body[i].startswith("@@"):
            anchor = body[i][3:].rstrip() if body[i].startswith("@@ ") else body[i][2:].strip()
            i += 1
        old: list[str] = []
        new: list[str] = []
        eof = False
        while i < len(body) and not body[i].startswith("@@"):
            line = body[i]
            i += 1
            if line == "*** End of File":
                eof = True
                if i != len(body):
                    raise PatchError(
                        "Unexpected data after End of File", path=path, hunk=hunk, reason="syntax"
                    )
                break
            if not line or line[0] not in " +-":
                raise PatchError(
                    "Invalid patch hunk line (expected ' ', '+' or '-' prefix)",
                    path=path,
                    hunk=hunk,
                    reason="syntax",
                    excerpt=_excerpt(line) or None,
                )
            if line[0] in " -":
                old.append(line[1:])
            if line[0] in " +":
                new.append(line[1:])
        start = cursor
        end = len(source)
        if anchor:
            matches = []
            # Match the native patcher's anchor search tiers before narrowing
            # to an AST scope; an earlier fuzzy header cannot beat a later exact one.
            for normalize in (str, str.rstrip, str.strip):
                matches = [
                    n
                    for n in range(cursor, len(source))
                    if normalize(source[n]) == normalize(anchor)
                ]
                if matches:
                    break
            if not matches:
                raise PatchError(
                    "Patch anchor does not match the input file",
                    path=path,
                    hunk=hunk,
                    reason="anchor-missing",
                    excerpt=_excerpt(anchor),
                )
            start = matches[0] + 1
            if re.match(r"(?:async\s+def|def|class)\s+", anchor.lstrip()):
                end = _python_anchor_end(before, start, end)
        if not old:
            position = len(source)
        else:
            positions = [
                n
                for n in range(start, len(source) - len(old) + 1)
                if source[n : n + len(old)] == old and (not eof or n + len(old) == len(source))
            ]
            if not positions:
                positions = [
                    n
                    for n in range(start, len(source) - len(old) + 1)
                    if [s.rstrip() for s in source[n : n + len(old)]] == [s.rstrip() for s in old]
                    and (not eof or n + len(old) == len(source))
                ]
            # Preserve native exact-before-normalized matching across the file.
            # A local whitespace match cannot override a later exact match.
            positions = [n for n in positions if n + len(old) <= end]
            if len(positions) != 1:
                first = next((line for line in old if line.strip()), old[0])
                if positions:
                    raise PatchError(
                        f"Patch hunk is ambiguous: its {len(old)}-line context matches "
                        f"{len(positions)} places in the input file",
                        path=path,
                        hunk=hunk,
                        reason="ambiguous",
                        excerpt=_excerpt(first),
                        candidate_lines=[n + 1 for n in positions],
                    )
                raise PatchError(
                    "Patch hunk context was not found in the input file",
                    path=path,
                    hunk=hunk,
                    reason="missing",
                    excerpt=_excerpt(first),
                )
            position = positions[0]
        output.extend(source[cursor:position])
        output.extend(new)
        cursor = position + len(old)
    output.extend(source[cursor:])
    return "\n".join(output) + ("\n" if output else "")


def _hunk_counts(body: list[str]) -> tuple[int, int]:
    return sum(s.startswith("+") for s in body), sum(s.startswith("-") for s in body)


def _update_counts(body: list[str], after: str, matches_preview: bool) -> EditCounts:
    """Use only this patch's changes, even when another edit landed in between."""
    if not matches_preview:
        # A missing pre-event or concurrent edit makes the base unreliable.
        # Check that the reported hunks round-trip against the observed file.
        # Never present the reconstruction as the original to other rules.
        reverse = {"+": "-", "-": "+"}
        inverse = [reverse.get(line[:1], line[:1]) + line[1:] for line in body]
        try:
            candidate = _update(after, inverse)
            if _update(candidate, body) != after:
                return "unknown"
        except PatchError:
            return "unknown"
    return _hunk_counts(body)


def _post_counts(
    action: str,
    path: Path,
    body: list[str],
    before: str | None,
    after: str,
    matches_preview: bool,
) -> EditCounts:
    if action == "update":
        return _update_counts(body, after, matches_preview)
    if action == "add":
        return (len(body), 0) if after.splitlines() == [s[1:] for s in body] else "unknown"
    if before is None or path.exists():
        return "unknown"
    return 0, len(before.splitlines())


def patch_contexts(context: RuleContext, *, pending_edits: dict | None = None) -> list[RuleContext]:
    """Inspect all add/update/delete/rename targets, including both sides of a move."""
    patch = context.tool_input.get("command")
    if not isinstance(patch, str) or "\0" in patch:
        raise PatchError("Expected UTF-8 patch text without NUL characters")
    try:
        size = len(patch.encode())
    except UnicodeError:
        raise PatchError("Expected UTF-8 patch text") from None
    if size > MAX_PATCH_BYTES:
        raise PatchError("Missing or oversized patch")
    lines = patch.strip().splitlines()
    if len(lines) < 3 or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
        raise PatchError("Expected a complete apply_patch envelope")
    root = Path(context.project_dir).resolve()
    directory = Path(context.working_directory or root).resolve()
    if not directory.is_relative_to(root):
        raise PatchError(
            f"Patch working directory is outside the selected project '{root}'",
            path=str(directory),
            reason="boundary",
        )
    pre = context.event == HookEvent.PRE_TOOL_USE
    cache = context.session_state.setdefault("file_cache", {})
    key = edit_key(context, hashlib.sha256(patch.encode()).hexdigest())
    saved = cache.get(key, {})
    pending = {}
    expanded_bytes = 0
    contexts: list[RuleContext] = []
    seen: set[Path] = set()
    i = 1

    def emit(
        path: Path,
        before: str | None,
        after: str,
        action: str,
        counts: EditCounts | None,
        move: FileMove | None = None,
    ) -> None:
        if path in seen:
            raise PatchError("Repeated patch target")
        seen.add(path)
        if len(seen) > MAX_FILES:
            raise PatchError("Patch exceeds the file inspection limit")
        payload = {
            "file_path": str(path),
            "content": after,
            "old_string": before or "",
            "new_string": after,
            "patch_action": action,
        }
        contexts.append(
            replace(
                context,
                project_dir=str(root),
                tool_name="Write" if action == "add" else "Edit",
                tool_input=payload,
                file_content=after,
                file_content_before=before,
                file_move=move,
                edit_counts=counts,
                analysis=FileAnalysis(snapshot=context.analysis.snapshot),
            )
        )

    while i < len(lines) - 1:
        header = lines[i]
        i += 1
        action = next(
            (
                name
                for name in ("Add", "Update", "Delete")
                if header.startswith(f"*** {name} File: ")
            ),
            None,
        )
        if action is None:
            raise PatchError("Unknown patch operation")
        path = _path(header.split(": ", 1)[1], root, directory)
        destination = path
        if action == "Update" and i < len(lines) - 1 and lines[i].startswith("*** Move to: "):
            destination = _path(lines[i].split(": ", 1)[1], root, directory)
            i += 1
        body: list[str] = []
        while i < len(lines) - 1 and not any(
            lines[i].startswith(f"*** {name} File: ") for name in ("Add", "Update", "Delete")
        ):
            body.append(lines[i])
            i += 1
        if action == "Delete" and body:
            raise PatchError("Delete operation cannot contain a hunk")
        if action == "Add" and any(not line.startswith("+") for line in body):
            raise PatchError("Invalid Add File content")
        if pre:
            if action == "Add":
                if path.exists():
                    raise PatchError("Add File would overwrite an existing file")
                before = None
                after = "\n".join(line[1:] for line in body) + ("\n" if body else "")
            else:
                before = _read(path)
                display = path.relative_to(root).as_posix()
                after = "" if action == "Delete" else _update(before, body, display)
            if destination != path and destination.exists():
                raise PatchError("Move would overwrite an existing file")
        else:
            before = saved.get(str(path), {}).get("before")
            after = "" if action == "Delete" else _read(destination)
        # Pair the operation once. A move has two policy targets but only one
        # preview, one result and one set of attributable hunks.
        encoded = after.encode()
        if len(encoded) > MAX_FILE_BYTES:
            raise PatchError("File exceeds the patch inspection size limit", path=str(destination))
        expanded_bytes += len(encoded) + len(before.encode("utf-8") if before else b"")
        if expanded_bytes > MAX_EXPANDED_BYTES:
            raise PatchError(
                f"Combined before and after files exceed the {MAX_EXPANDED_BYTES:,}-byte patch inspection budget",
                path=str(path),
                reason="budget",
            )
        checksum = hashlib.sha256(encoded).hexdigest()
        counts = None
        observed = None
        net_change = None
        moving = destination != path
        previous = saved.get(str(path), {})
        if pre:
            pending[str(path)] = {"before": before, "preview": checksum}
        elif (moving or action == "Delete") and path.exists():
            counts = "unknown"
        elif previous.get("observed") == checksum:
            counts = previous["added"], previous["removed"]
            net_change = previous.get("net_change")
            if "snapshot" in previous:
                observed = tuple(previous["snapshot"])
        else:
            matched = checksum == previous.get("preview")
            counts = _post_counts(action.lower(), path, body, before, after, matched)
            if moving and before is not None and not matched:
                observed = snapshot_counts(before, after)
                if observed is None:
                    net_change = len(after.splitlines()) - len(before.splitlines())
        if context.tool_use_id and isinstance(counts, tuple):
            # Retain only counts and a digest. Re-evaluate all policies on redelivery.
            pending[str(path)] = {
                "observed": checksum,
                "added": counts[0],
                "removed": counts[1],
            }
            if net_change is not None:
                pending[str(path)]["net_change"] = net_change
            if observed:
                pending[str(path)]["snapshot"] = observed

        if moving:
            added, removed = (
                _hunk_counts(body) if pre else counts if isinstance(counts, tuple) else (None, None)
            )
            move = FileMove(
                str(path),
                str(destination),
                before,
                after,
                added,
                removed,
                observed,
                net_change,
            )
            emit(path, before, "", "delete", counts, move)
            emit(destination, None, after, "add", counts, move)
        else:
            emit(path, before, after, action.lower(), counts)
    if pre and pending_edits is not None:
        if pending:
            pending_edits[key] = pending
    elif pending:
        remember_edit(cache, key, pending)
    else:
        cache.pop(key, None)
    related = {item.file_path: item.file_content for item in contexts}
    return [replace(item, related_files=related) for item in contexts]
