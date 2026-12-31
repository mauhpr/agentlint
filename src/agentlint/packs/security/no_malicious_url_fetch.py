from __future__ import annotations

from typing import Any

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.security.fetch_urls import extract_fetch_urls as _extract_fetch_urls
from agentlint.packs.security.fetch_urls import fetch_target

# Process-level memoization. Keep the source list object itself so Python cannot
# reuse a stale object id after an old feed list is garbage-collected.
_index_cache: tuple[list[str], dict[str, list[str]]] | None = None


def _build_index(urls: list[str]) -> dict[str, list[str]]:
    """Bucket the deny-list by lower-cased host so lookups are O(1) on
    host before the prefix-match pass."""
    out: dict[str, list[str]] = {}
    for u in urls:
        target = fetch_target(u)
        if target:
            out.setdefault(target.netloc, []).append(target.geturl().lower())
    return out


def _matches_denylist(url: str, urls: list[str]) -> str | None:
    """Return the matched deny-list entry, or None.

    Lookup proceeds: parse URL → lowercased host → check denylist
    bucket → prefix-match each entry. Returns the matched deny-list
    URL on success.
    """
    global _index_cache
    if not urls:
        return None
    if _index_cache is None or _index_cache[0] is not urls:
        _index_cache = (urls, _build_index(urls))
    index = _index_cache[1]

    target = fetch_target(url)
    if not target:
        return None
    candidates = index.get(target.netloc, [])
    url_lower = target.geturl().lower()
    for entry in candidates:
        if url_lower.startswith(entry):
            return entry
    return None


class NoMaliciousUrlFetch(Rule):
    """Block fetches of URLs on the URLhaus deny-list."""

    id = "no-malicious-url-fetch"
    description = "Blocks URL requests that match the locally cached URLhaus list."
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "security"
    tool_names = ("Bash",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []
        command = context.command or ""
        if not command:
            return []

        urls_in_cmd = _extract_fetch_urls(command)
        if not urls_in_cmd:
            return []

        feed_data: Any = feeds.get("malicious-urls", default={"urls": []})
        if not isinstance(feed_data, dict):
            return []
        denylist: list[str] = feed_data.get("urls") or []
        if not denylist:
            return []

        violations: list[Violation] = []
        for url in urls_in_cmd:
            match = _matches_denylist(url, denylist)
            if match is None:
                continue
            target = fetch_target(match)
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=f"Fetch from {target.hostname if target else 'this host'} blocked by the URLhaus deny-list.",
                    severity=self.severity,
                    suggestion=(
                        "URLhaus has flagged this URL as malicious. "
                        "Verify the source independently. If you've "
                        "verified it's a false positive, report it at "
                        "https://urlhaus.abuse.ch/ and override locally "
                        "with AgentLint's inline-ignore directive."
                    ),
                )
            )

        return violations
