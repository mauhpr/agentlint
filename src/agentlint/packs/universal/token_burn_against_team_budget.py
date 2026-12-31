"""Report the last known team budget. The token-budget rule tracks local usage."""

from __future__ import annotations

import contextlib

from agentlint.models import HookEvent, Rule, RuleContext, Severity, Violation

# Severity escalation thresholds. ``status`` from the feed takes precedence;
# these are local fallback heuristics if the feed only sends percent_used.
_PERCENT_WARN = 80.0
_PERCENT_BLOCK = 100.0


class TokenBurnAgainstTeamBudget(Rule):
    """The snapshot may be out of date. Do not infer charges from this warning."""

    id = "token-burn-against-team-budget"
    description = "Reports budget thresholds from the last local team budget snapshot."
    severity = Severity.WARNING
    # Fire on PostToolUse so we have just-completed-tool context, and on
    # Stop for end-of-session summary. NOT PreToolUse — we don't want to
    # block agent productivity on stale budget data.
    events = [HookEvent.POST_TOOL_USE, HookEvent.STOP]
    pack = "universal"

    def evaluate(self, context: RuleContext) -> list[Violation]:
        # context is accepted for the standard Rule signature; this rule's
        # decision is purely a function of the cloud-aggregated team budget,
        # not the per-event context.
        del context
        # Lazy import: avoid loading the agentchute module on cold-start for
        # OSS users who don't use AgentChute.
        try:
            from agentlint.agentchute import cloud_feed
        except ImportError:
            return []

        # Fetch budget feed. default=None means "no information" → no-op.
        budget = cloud_feed.get("team-budget-status", default=None, allow_network=False)
        if not budget or not isinstance(budget, dict):
            return []

        status = (budget.get("status") or "").lower()
        percent_used = self._coerce_percent(budget.get("percent_used"))

        # Decision: prefer explicit ``status`` field (authoritative) over
        # locally-derived percent thresholds. When status is set to ANY
        # known value, it overrides the percent fallback entirely — the
        # cloud may apply business logic (grace period, custom caps, etc.)
        # that the client doesn't see.
        if status in ("ok", "warning", "over"):
            if status == "over":
                return [self._build_violation(budget, severity=Severity.ERROR, over=True)]
            if status == "warning":
                return [self._build_violation(budget, severity=Severity.WARNING, over=False)]
            return []  # status == "ok"

        # Status not provided — fall back to percent thresholds.
        if percent_used is not None and percent_used >= _PERCENT_BLOCK:
            return [self._build_violation(budget, severity=Severity.ERROR, over=True)]
        if percent_used is not None and percent_used >= _PERCENT_WARN:
            return [self._build_violation(budget, severity=Severity.WARNING, over=False)]

        return []

    @staticmethod
    def _coerce_percent(raw) -> float | None:
        """Parse percent_used regardless of int/float/string shape."""
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _build_violation(self, budget: dict, *, severity: Severity, over: bool) -> Violation:
        spend = budget.get("monthly_spend_usd")
        cap = budget.get("monthly_budget_usd")
        pct = budget.get("percent_used")
        days_left = budget.get("days_remaining_in_period")

        # Build a numeric breadcrumb only from fields the feed actually
        # provided — avoids "the team has burned $None of $None" copy.
        bits = []
        if spend is not None and cap is not None:
            bits.append(f"${spend:.0f} of ${cap:.0f}")
        if pct is not None:
            with contextlib.suppress(TypeError, ValueError):
                bits.append(f"{float(pct):.1f}% used")
        if days_left is not None:
            bits.append(f"{days_left} days left in period")
        breadcrumb = " · ".join(bits) if bits else "team budget data unavailable"

        status = "exceeded" if over else "is approaching"
        message = f"Cached team report: monthly AI spend {status} its budget ({breadcrumb})."
        suggestion = (
            "Verify the snapshot date and current spend with your team before continuing. "
            "For a hosted account you can check app.agentchute.com/dashboard."
        )

        return Violation(
            rule_id=self.id,
            message=message,
            severity=severity,
            suggestion=suggestion,
        )
