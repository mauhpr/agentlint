"""Local readers for legacy AgentChute policy, feeds and queue data."""

from agentlint.agentchute import feeds

# Compatibility for rules using ``from agentlint.agentchute import cloud_feed``.
cloud_feed = feeds

__all__ = ["cloud_feed", "feeds"]
