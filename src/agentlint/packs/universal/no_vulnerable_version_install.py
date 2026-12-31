from __future__ import annotations

from agentlint import feeds
from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation
from agentlint.packs.universal.install_operands import install_operands
from agentlint.utils.advisories import matches_any_range as _matches_any_range
from agentlint.utils.advisories import parse_version as _parse_version


def _extract_pinned_installs(command: str) -> list[tuple[str, str, str]]:
    return [entry for entry in install_operands(command) if entry[2] and entry[0] != "Debian"]


class NoVulnerableVersionInstall(Rule):
    """Block install of a pinned package version that's known-vulnerable
    via GHSA.
    """

    id = "no-vulnerable-version-install"
    description = "Blocks pinned versions in a locally cached GHSA advisory."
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

        installs = _extract_pinned_installs(command)
        if not installs:
            return []

        index = feeds.advisory_index(context.analysis.patch)
        violations: list[Violation] = []
        for ecosystem, name, version in installs:
            matches = index.get((ecosystem, name)) or []
            if not matches:
                continue
            parsed_version = _parse_version(version)
            for rec in matches:
                if _matches_any_range(parsed_version, rec.get("vulnerable_versions")):
                    ghsa = rec.get("ghsa_id", "GHSA-?")
                    sev = rec.get("severity") or "UNKNOWN"
                    summary = (rec.get("summary") or "").strip()
                    suffix = f" — {summary}" if summary else ""
                    violations.append(
                        Violation(
                            rule_id=self.id,
                            message=(
                                f"{ecosystem}:{name}@{version} is vulnerable per "
                                f"{ghsa} (severity: {sev}){suffix}"
                            ),
                            severity=self.severity,
                            suggestion=(
                                f"Upgrade {name} to a version outside the affected "
                                f"range. See the GHSA references for the fix version. "
                                f"Override locally with AgentLint's inline-ignore "
                                f"directive if you've reviewed the risk."
                            ),
                        )
                    )
                    break  # one violation per install is enough

        return violations
