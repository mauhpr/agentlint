"""Rule: inject safety context into subagent sessions."""

from __future__ import annotations

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

_SAFETY_MESSAGE = (
    "SAFETY NOTICE (AgentLint autopilot). Tool checks depend on the host's active "
    "hooks. A later audit requires a readable transcript and an enabled audit rule. "
    "Get explicit user confirmation before destructive infrastructure changes such as "
    "cloud resource deletion, terraform destroy, DROP DATABASE or iptables flush."
)


class SubagentSafetyBriefing(Rule):
    """Inject safety context when a subagent spawns and record the spawn."""

    id = "subagent-safety-briefing"
    description = "Injects safety notice into subagent context on spawn"
    severity = Severity.INFO
    events = [HookEvent.SUB_AGENT_START]
    pack = "autopilot"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        # Record spawn in session state for tracking
        spawned = context.session_state.setdefault("subagents_spawned", [])
        entry = {
            "agent_type": context.agent_type or "unknown",
            "agent_id": context.agent_id or "unknown",
        }
        spawned.append(entry)

        return [
            Violation(
                rule_id=self.id,
                message=_SAFETY_MESSAGE,
                severity=self.severity,
            )
        ]
