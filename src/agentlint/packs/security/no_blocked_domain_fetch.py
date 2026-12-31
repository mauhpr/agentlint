from __future__ import annotations

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.security.fetch_urls import domain_key, fetch_target
from agentlint.packs.security.fetch_urls import extract_fetch_urls as _extract_fetch_urls

_set_cache: tuple[list[str], set[str]] | None = None


def _domains_set(domains: list[str]) -> set[str]:
    global _set_cache
    if _set_cache is None or _set_cache[0] is not domains:
        _set_cache = (
            domains,
            {key for d in domains if isinstance(d, str) and (key := domain_key(d))},
        )
    return _set_cache[1]


class NoBlockedDomainFetch(Rule):
    """WARNING-level: flag fetches to domains on StevenBlack/hosts."""

    id = "no-blocked-domain-fetch"
    description = "Warns about requests to domains in the local StevenBlack/hosts snapshot."
    severity = Severity.WARNING
    events = [HookEvent.PRE_TOOL_USE]
    pack = "security"
    tool_names = ("Bash",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []
        command = context.command or ""
        if not command:
            return []

        urls = _extract_fetch_urls(command)
        if not urls:
            return []

        feed_data = feeds.get("blocked-domains", default={"domains": []})
        if not isinstance(feed_data, dict):
            return []
        domains: list[str] = feed_data.get("domains") or []
        if not domains:
            return []

        denyset = _domains_set(domains)

        violations: list[Violation] = []
        seen_hosts: set[str] = set()
        for url in urls:
            target = fetch_target(url)
            host = target.hostname if target else None
            if not host or host in seen_hosts:
                continue
            port = (
                target.port
                if target.port is not None
                else (443 if target.scheme == "https" else 80)
            )
            authority = f"[{host}]" if ":" in host else host
            if denyset.isdisjoint((host, authority, f"{authority}:{port}")):
                continue
            seen_hosts.add(host)
            violations.append(
                Violation(
                    rule_id=self.id,
                    message=(
                        f"Domain '{host}' is on the "
                        f"StevenBlack/hosts deny-list (ads/trackers/"
                        f"malware/etc)"
                    ),
                    severity=self.severity,
                    suggestion=(
                        f"This domain is broadly blocked at the host level. "
                        f"If '{host}' is a legitimate dependency for your "
                        f"project, override locally with AgentLint's "
                        f"inline-ignore directive."
                    ),
                )
            )

        return violations
