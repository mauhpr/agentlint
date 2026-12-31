"""Utility modules for AgentLint."""


def unique_fields(entries: list[tuple[str, object]]) -> dict[str, object]:
    """Reject ambiguous JSON inputs instead of relying on last-key-wins."""
    fields = dict(entries)
    if len(fields) != len(entries):
        raise ValueError("Duplicate fields in JSON input.")
    return fields
