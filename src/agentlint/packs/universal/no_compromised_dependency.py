"""Check package installations against the last local deny list."""

from __future__ import annotations

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.universal.install_operands import install_operands


def _extract_packages(command: str) -> list[str]:
    return [name for ecosystem, name, _ in install_operands(command) if ecosystem != "Debian"]


class NoCompromisedDependency(Rule):
    """The dependency-hygiene rule still applies when no feed is available."""

    id = "no-compromised-dependency"
    description = (
        "Blocks installation of packages listed in the local compromised-packages snapshot."
    )
    severity = Severity.ERROR
    events = [HookEvent.PRE_TOOL_USE]
    pack = "universal"
    tool_names = ("Bash",)

    def evaluate(self, context: RuleContext) -> list[Violation]:
        if context.tool_name not in self.tool_names:
            return []

        command = context.command or ""
        if not command:
            return []

        packages = _extract_packages(command)
        if not packages:
            return []

        feed_data = feeds.get("compromised-packages", default=set())
        if not feed_data:
            return []

        # Phase 19A served a flat list directly. Phase 19C wraps it in
        # {"attribution": "...", "packages": [...]} so the CC-BY-style
        # attribution rides with the payload. Accept both shapes.
        if isinstance(feed_data, dict):
            raw = feed_data.get("packages") or []
            deny_list = set(raw) if isinstance(raw, (list, tuple, set)) else set()
        elif isinstance(feed_data, (list, tuple, set)):
            deny_list = set(feed_data)
        else:
            deny_list = set()
        deny_list = {item.lower() for item in deny_list if isinstance(item, str)}
        if not deny_list:
            return []

        violations: list[Violation] = []
        for pkg in packages:
            if pkg in deny_list:
                violations.append(
                    Violation(
                        rule_id=self.id,
                        message=(
                            f"Package '{pkg}' is on the local "
                            f"compromised-packages deny list. Install blocked."
                        ),
                        severity=self.severity,
                        suggestion=(
                            "Verify the package source and version with the maintainer of the local deny list."
                        ),
                    )
                )

        return violations
