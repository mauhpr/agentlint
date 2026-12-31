from __future__ import annotations

import logging
import re
from functools import lru_cache
from typing import Any

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

logger = logging.getLogger("agentlint.security.no_leaked_secret_pattern")


_MAX_PATTERNS = feeds.MAX_PATTERNS
_MAX_VIOLATIONS_PER_FILE = 5


@lru_cache(maxsize=_MAX_PATTERNS)
def _compile(pattern: str, rule_id: str) -> re.Pattern[str] | None:
    try:
        return re.compile(pattern)
    except re.error as exc:
        logger.debug("invalid regex for %s: %s", rule_id, exc)
        return None


def _advisory(pattern: dict[str, Any]) -> bool:
    return str(pattern.get("severity", "")).upper() in {"LOW", "MEDIUM", "INFO"}


class NoLeakedSecretPattern(Rule):
    """Block Edit/Write of content matching trusted local
    patterns.
    """

    id = "no-leaked-secret-pattern"
    description = "Blocks writes matching locally cached gitleaks patterns."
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

        feed_data = feeds.get(
            "secret-patterns",
            default={"patterns": []},
            patch=context.analysis.patch,
        )
        if not isinstance(feed_data, dict):
            return []
        patterns: list[dict[str, Any]] = feed_data.get("patterns") or []
        if not patterns:
            return []
        if len(patterns) > _MAX_PATTERNS:
            patterns = patterns[:_MAX_PATTERNS]

        file_path = context.tool_input.get("file_path") or context.file_path
        violations: list[Violation] = []

        # A display limit must never hide a denial behind lower-severity matches.
        candidates = (p for p in patterns if isinstance(p, dict))
        for pat in sorted(candidates, key=_advisory):
            rule_id = pat.get("id")
            regex = pat.get("regex")
            if (
                not isinstance(rule_id, str)
                or not rule_id
                or not isinstance(regex, str)
                or not regex
            ):
                continue

            compiled = _compile(regex, rule_id)
            if compiled is None:
                continue

            match = compiled.search(content)
            if match is None:
                continue

            if len(violations) == _MAX_VIOLATIONS_PER_FILE:
                break
            sev = Severity.WARNING if _advisory(pat) else Severity.ERROR
            title = pat.get("title") or rule_id

            violations.append(
                Violation(
                    rule_id=self.id,
                    message=(
                        f"Possible {title} ({rule_id}) detected in content (redacted match: ***)"
                    ),
                    severity=sev,
                    file_path=file_path,
                    suggestion=(
                        "Move the credential to an env var or secrets manager. "
                        "If this is a test fixture, use a clearly-fake value "
                        "(e.g., 'AKIA0000000000EXAMPLE'). Override with "
                        "AgentLint's inline-ignore directive only after review."
                    ),
                )
            )

        else:
            return violations

        violations.append(
            Violation(
                rule_id=self.id,
                message=(
                    f"…additional matches truncated at {_MAX_VIOLATIONS_PER_FILE}; "
                    f"review the full file for further leaks."
                ),
                severity=Severity.WARNING,
                file_path=file_path,
            )
        )

        return violations
