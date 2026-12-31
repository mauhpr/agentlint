"""Check GitHub Actions references against a local advisory snapshot.

Version tags are compared against advisory ranges. A pinned commit alone
does not establish which versions are affected, so it produces a warning."""

from __future__ import annotations

import re
from typing import Any

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.utils.advisories import matches_any_range as _matches_any_range
from agentlint.utils.advisories import parse_version as _parse_version

# Match `uses: owner/repo@ref` lines in YAML. Owner+repo allow letters,
# digits, dashes, dots, underscores; ref can be a tag, branch, or SHA.
# Action references can also be local (``./.github/actions/foo``) or
# Docker (``docker://image``) — we skip those.
_USES_RE = re.compile(
    r"""\buses\s*:\s*(?:["']?)([a-zA-Z0-9][\w\-\.]*\/[a-zA-Z0-9][\w\-\.]*)(?:@([\w\-\.\/]+))?(?:["']?)""",
    re.MULTILINE,
)


def _looks_like_workflow(file_path: str | None, content: str) -> bool:
    """Best-effort: is this an Actions workflow file?"""
    if file_path:
        path_lower = file_path.lower()
        if ".github/workflows/" in path_lower:
            return True
        if path_lower.endswith((".yml", ".yaml")) and "uses:" in content:
            return True
    # No path? Heuristic: presence of GitHub-specific top-level keys
    return bool("uses:" in content and ("on:" in content or "jobs:" in content))


def _extract_uses(content: str) -> list[tuple[str, str | None]]:
    """Return ``[(owner/repo, ref_or_None), ...]`` extracted from the
    content. Skips local (./...) and docker:// refs implicitly because
    they don't match the regex's owner/repo shape."""
    out: list[tuple[str, str | None]] = []
    seen: set[tuple[str, str | None]] = set()
    for match in _USES_RE.finditer(content):
        repo = match.group(1)
        ref = match.group(2)
        # Defensive: skip relative-path style refs (e.g. ``./local``)
        if "/" not in repo or repo.startswith("./") or repo.startswith("../"):
            continue
        # Cap on length defensively
        if len(repo) > 200:
            continue
        key = (repo, ref)
        if key in seen:
            continue
        seen.add(key)
        out.append(key)
    return out


def _ref_looks_like_sha(ref: str) -> bool:
    """40-char hex string = git SHA (full pin). Workflow authors who
    use SHA pins typically did so deliberately — we still WARN on
    advisories that affect the action overall."""
    return bool(ref) and len(ref) == 40 and all(c in "0123456789abcdef" for c in ref.lower())


class NoCompromisedAction(Rule):
    """Block GitHub Actions ``uses:`` of an action with active GHSA
    advisories.
    """

    id = "no-compromised-action"
    description = (
        "Checks GitHub Actions workflow references against locally cached GHSA advisories."
    )
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "security"
    tool_names = ("Edit", "Write")

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        content = context.content_or_fragment
        if not content:
            return []

        file_path = context.tool_input.get("file_path") or context.file_path
        if not _looks_like_workflow(file_path, content):
            return []

        uses_list = _extract_uses(content)
        if not uses_list:
            return []

        feed_data = feeds.get(
            "compromised-actions", default={"actions": []}, patch=context.analysis.patch
        )
        if not isinstance(feed_data, dict):
            return []
        actions: list[dict[str, Any]] = feed_data.get("actions") or []
        if not actions:
            return []

        # Index by repo (lowercased) for O(1) lookup
        index: dict[str, list[dict[str, Any]]] = {}
        for rec in actions:
            if not isinstance(rec, dict):
                continue
            repo = (rec.get("repo") or "").lower()
            if not repo:
                continue
            index.setdefault(repo, []).append(rec)

        violations: list[Violation] = []
        for repo, ref in uses_list:
            advisories = index.get(repo.lower())
            if not advisories:
                continue

            sha_pin = bool(ref) and _ref_looks_like_sha(ref)

            # If we can't compute a tuple version (SHA pin or no ref),
            # still surface the most-severe advisory as a violation.
            # The user might have intentionally pinned to a known-safe
            # SHA, but the alert is still actionable.
            if sha_pin or not ref:
                best = advisories[0]
            else:
                version = _parse_version(ref)
                # Find a matching advisory by version range
                hit = None
                for rec in advisories:
                    if _matches_any_range(version, rec.get("vulnerable_versions")):
                        hit = rec
                        break
                if hit is None:
                    # ref is past the fix range — safe, skip
                    continue
                best = hit

            ghsa = best.get("ghsa_id", "GHSA-?")
            sev = best.get("severity") or "UNKNOWN"
            summary = (best.get("summary") or "").strip()
            suffix = f" — {summary}" if summary else ""
            ref_label = ref if ref else "(no ref)"
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=(
                        f"GitHub Actions `uses: {repo}@{ref_label}` — open "
                        f"advisory {ghsa} (severity: {sev}){suffix}"
                    ),
                    severity=self.severity,
                    file_path=file_path,
                    suggestion=(
                        f"Upgrade {repo} to a version outside the affected "
                        f"range, or pin to a SHA you've verified is past "
                        f"the fix. See the GHSA references for the fix "
                        f"version."
                    ),
                )
            )

        return violations
