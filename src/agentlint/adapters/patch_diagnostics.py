"""Safe diagnostics shared by patch previews and native tool errors."""

from __future__ import annotations

import re

from agentlint.utils.paths import is_safe_path

_SECRETISH_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|token|secret|passw(?:or)?d|bearer|authorization)\b\S*\s*[:=]?\s*\S+"
    r"|[A-Za-z0-9_\-+/]{24,}"
)
_EXCERPT_CHARS = 120
_CREDENTIAL_LABEL_RE = re.compile(
    r"(?i)\b(?:api[_-]?key|token|secret|passw(?:or)?d|bearer|authorization)\b"
)
_GIT_OID = r"(?:[0-9a-f]{64}|[0-9a-f]{40})\b"
_TYPED_GIT_RE = re.compile(
    r"(?i)\b(?:commit(?:[_ -]?(?:sha|hash|id))?|(?:base|head)[_-]?(?:commit|sha)"
    r'|git[_ -]?(?:sha|hash))[\s"\']*[:=]?[\s"\'`]*(' + _GIT_OID + ")"
)
_GIT_COMMAND_RE = re.compile(
    r"(?i)\bgit\s+(?:show|log|diff|rev-parse|cat-file\s+-e)\s+("
    + _GIT_OID
    + r")(?:\.{2,3}("
    + _GIT_OID
    + "))?"
)


def redacted_excerpt(text: str) -> str:
    """Return a short single-line excerpt with credential-like values masked."""
    text = text.strip()
    public_ids = {
        match.span(group)
        for pattern in (_TYPED_GIT_RE, _GIT_COMMAND_RE)
        for match in pattern.finditer(text)
        for group in range(1, len(match.groups()) + 1)
        if match.group(group) is not None
        and not _CREDENTIAL_LABEL_RE.search(text[: match.start(group)])
    }
    text = _SECRETISH_RE.sub(
        lambda match: match.group() if match.span() in public_ids else "[redacted]",
        text,
    )
    if len(text) > _EXCERPT_CHARS:
        text = text[: _EXCERPT_CHARS - 1] + "\u2026"
    return text


class PatchError(ValueError):
    """A patch could not be fully inspected; do not silently allow a partial check.

    Location details are optional so envelope-level failures stay simple, while
    hunk failures can name the file, hunk, repeated context and candidate lines.
    """

    def __init__(
        self,
        message: str,
        *,
        path: str | None = None,
        hunk: int | None = None,
        reason: str | None = None,
        excerpt: str | None = None,
        candidate_lines: list[int] | None = None,
    ):
        super().__init__(message)
        self.message = message
        self.path = path
        self.hunk = hunk
        self.reason = reason
        self.excerpt = excerpt
        self.candidate_lines = candidate_lines or []

    @property
    def line(self) -> int | None:
        return self.candidate_lines[0] if self.candidate_lines else None

    def describe(self) -> str:
        """Human-readable message including every known location detail."""

        if self.reason == "boundary" and self.path and is_safe_path(self.path):
            return (
                "For disposable scratch output use Bash (exec_command), "
                "e.g. `printf '%s' data > /tmp/diagnostic.txt`. "
                f"apply_patch stays inside the checkout. {self.path}: {self.message}"
            )
        if self.path is None:
            return self.message
        where = f"{self.path}" + (f" hunk {self.hunk}" if self.hunk else "")
        text = f"{where}: {self.message}"
        if self.excerpt:
            text += f" (context starts with: `{self.excerpt}`)"
        if len(self.candidate_lines) > 1:
            shown = ", ".join(str(n) for n in self.candidate_lines[:10])
            more = "" if len(self.candidate_lines) <= 10 else ", \u2026"
            text += f"; matches at lines {shown}{more}"
        return text

    def correction(self) -> str:
        if self.reason == "ambiguous":
            return (
                "Use an `@@ def name(...):` or `@@ class Name:` anchor for the containing "
                "Python scope, or add unique surrounding context so the hunk matches once. "
                "Other anchors only skip matches before their anchor line."
            )
        if self.reason == "budget":
            return "Split the patch into smaller groups of files and retry each group."
        if self.reason == "boundary":
            correction = (
                "AgentLint's selected project is an inspection boundary; OS writable roots "
                "do not expand it. Keep the patch inside the named project, or have the human "
                "align the hook's --project-dir with the intended workspace."
            )

            if self.path and is_safe_path(self.path):
                correction += " Use shell redirection for disposable scratch files only."
            return correction
        if self.reason == "read":
            return "Re-read the named input file and check its existence, encoding and read permissions."
        if self.reason in {"missing", "anchor-missing"}:
            return (
                "Re-read the file; the hunk context (or anchor) must match the current "
                "content exactly, in order after any previous hunk."
            )
        return "Use a supported, unambiguous patch; no files were changed by AgentLint."
