"""AgentLint MCP server — expose rules and checking via Model Context Protocol.

Install with: pip install agentlint[mcp]
Run with: agentlint-mcp (stdio transport)
"""

from __future__ import annotations

import json

from agentlint.adapters.mcp import MCPAdapter
from agentlint.session import load_session, save_session

try:
    from fastmcp import FastMCP
except ImportError as exc:
    raise ImportError(
        "FastMCP is required for the MCP server. Install with: pip install agentlint[mcp]"
    ) from exc

mcp = FastMCP("agentlint")
_adapter = MCPAdapter()


@mcp.tool
def check_content(
    content: str,
    file_path: str,
    tool_name: str = "Write",
    event: str = "PreToolUse",
) -> str:
    """Check content against agentlint rules. Returns JSON list of violations.

    Use this to pre-validate code before writing it, avoiding the
    block-then-retry loop from PreToolUse hooks. Set tool_name="Bash"
    and pass the command as content to pre-check Bash commands.
    An unknown certainty marks an incomplete check.
    """
    violations = _adapter.check_content(content, file_path, tool_name, event)
    return json.dumps(violations)


@mcp.tool
def check_patch(patch: str, cwd: str | None = None) -> str:
    """Preview a Codex apply_patch payload with the same validator and rules as the hook.

    Only allow means the preview completed. The patch is never applied and the
    session is untouched. Using a matching human approval writes a local audit
    record. Trusted project checks may have side effects. Ambiguous or missing
    hunks identify the file, hunk, context and candidate lines.
    """
    from agentlint.proposals import ProposalError, preview_patch

    try:
        _, result = preview_patch(patch, _adapter.resolve_project_dir(), cwd)
    except ProposalError as exc:
        return json.dumps({"decision": "incomplete", "error": str(exc), "violations": []})

    data = result.to_dict()
    # Retain the compact MCP response, including gaps even when a denial takes priority.
    return json.dumps(
        {
            "decision": data["decision"],
            "violations": data["violations"],
            **{k: data[k] for k in ("analysis_diagnostics", "failed_rule_ids") if data[k]},
        }
    )


@mcp.tool
def check_event(
    event: str,
    tool_name: str,
    tool_input: dict,
    file_content: str | None = None,
) -> str:
    """Check a generic event against agentlint rules. Returns JSON list of violations.

    Supports normalized event names (pre_tool_use, post_tool_use, etc.)
    and native aliases. An unknown certainty marks an incomplete check.
    """
    return json.dumps(_adapter.check_event(event, tool_name, tool_input, file_content))


@mcp.tool
def list_rules(pack: str | None = None) -> str:
    """List all available agentlint rules, optionally filtered by pack. Returns JSON."""
    rules = _adapter.list_rules(pack)
    return json.dumps(rules)


@mcp.tool
def get_config() -> str:
    """Get the current agentlint configuration. Returns JSON."""
    config = _adapter.get_config()
    return json.dumps(config)


@mcp.tool
def get_session() -> str:
    """Get the current agentlint session state. Returns JSON."""
    session_state = load_session(key=_adapter.resolve_session_key())
    return json.dumps(session_state)


@mcp.tool
def get_activity() -> str:
    """Read minimized host activity across adapters in this workspace.

    States are last observed, not proof of current execution. Missing host
    telemetry is unknown. This never approves, retries or cancels a request.
    """
    from agentlint.activity import snapshot

    return json.dumps(snapshot(_adapter.resolve_project_dir()))


@mcp.tool
def suppress_rule(rule_id: str) -> str:
    """Suppress a warning rule for the rest of the session.

    ERRORs are accepted but silently ignored at evaluation time —
    the engine never suppresses ERROR-severity violations regardless
    of the suppressed_rules list.
    """
    session_state = load_session(key=_adapter.resolve_session_key())
    suppressed = session_state.setdefault("suppressed_rules", [])
    if rule_id not in suppressed:
        suppressed.append(rule_id)
    save_session(session_state, key=_adapter.resolve_session_key())
    return json.dumps({"suppressed": rule_id, "total_suppressed": len(suppressed)})


@mcp.resource("agentlint://rules")
def rules_resource() -> str:
    """All agentlint rules with metadata."""
    return list_rules()


@mcp.resource("agentlint://config")
def config_resource() -> str:
    """Current agentlint configuration."""
    return get_config()


@mcp.resource("agentlint://session")
def session_resource() -> str:
    """Current agentlint session state."""
    return get_session()


def run():
    """Entry point for agentlint-mcp script."""
    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    run()
