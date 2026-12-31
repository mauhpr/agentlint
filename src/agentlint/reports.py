"""Version markers for locally exchanged reports. Each consumer validates its own fields."""

from __future__ import annotations

from platform import python_version

from agentlint import __version__

SCHEMA_VERSION = 1
DECISION_EXIT = {"allow": 0, "deny": 1, "incomplete": 2}


def header(kind: str) -> dict:
    return dict(
        report_type=kind,
        schema_version=SCHEMA_VERSION,
        engine_version=__version__,
        python_version=python_version(),
    )


def check_version(data: object, kind: str) -> None:
    """Continue accepting 2.x exports, but never guess at a versioned format."""
    if not isinstance(data, dict):
        raise ValueError(f"Expected an AgentLint {kind} report.")
    if "schema_version" not in data and "report_type" not in data:
        return
    version = data.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION or data.get("report_type") != kind:
        raise ValueError(f"Unsupported AgentLint {kind} report. Regenerate with this engine.")
