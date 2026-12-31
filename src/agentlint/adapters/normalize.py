"""Translate native tool calls into the canonical names built-in rules check.

Built-in rules are written against the canonical tool names `Bash`, `Write` and
`Edit` and their input keys (`command`, `file_path`, `content`, `old_string`,
`new_string`). Agents such as Gemini, Kimi, Grok and Cursor use their own names
(`run_shell_command`, `Shell`, `WriteFile`, ...). Without this translation those
calls matched no built-in rule at all.
"""

from __future__ import annotations

import os

from agentlint.core.models import AgentEvent, HookEvent, NormalizedTool, RuleContext, to_hook_event

_CANONICAL = {
    NormalizedTool.SHELL.value: "Bash",
    NormalizedTool.FILE_WRITE.value: "Write",
    NormalizedTool.FILE_EDIT.value: "Edit",
}

# Canonical input key -> native aliases, tried in order. Only filled in when the
# canonical key is missing; the native keys are kept.
_INPUT_ALIASES = {
    "command": ("cmd", "script", "commandLine", "command_line"),
    "file_path": ("path", "filePath", "absolute_path", "file", "filename", "target_file"),
    "content": ("contents", "text", "file_text", "new_content"),
    "old_string": ("old_str", "oldText", "old_text", "search"),
    "new_string": ("new_str", "newText", "new_text", "replace", "replacement"),
}
_TOOL_FIELDS = {
    "Bash": ("command",),
    "Write": ("file_path", "content"),
    "Edit": ("file_path", "content", "old_string", "new_string"),
}


def native_tool_name(raw: dict) -> str:
    return raw.get("tool_name") or raw.get("function_name") or raw.get("name") or ""


def canonical_tool_call(adapter, tool_name: str, tool_input: dict) -> tuple[str, dict]:
    """Return (canonical tool name, tool input with canonical keys added)."""
    if (
        not isinstance(tool_name, str)
        or not isinstance(tool_input, dict)
        or tool_name == "apply_patch"
    ):
        return tool_name, tool_input
    canonical = tool_name
    if tool_name not in _TOOL_FIELDS:
        try:
            canonical = _CANONICAL.get(adapter.normalize_tool_name(tool_name))
        except Exception:  # noqa: BLE001 - unknown tools keep their native name
            return tool_name, tool_input
        if canonical is None:
            return tool_name, tool_input
    translated = dict(tool_input)
    for key in _TOOL_FIELDS[canonical]:
        if key in translated:
            continue
        for alias in _INPUT_ALIASES[key]:
            value = translated.get(alias)
            if isinstance(value, str):
                translated[key] = value
                break
    return canonical, translated


def exit_status(tool_response: object) -> int | None:
    """Extract an exit status from a hook payload's tool response, if present."""
    if not isinstance(tool_response, dict):
        return None
    return _exit_result(tool_response)[0]


def _exit_result(response: dict) -> tuple[int | None, str | None]:
    """Only consistent integers can prove success. Never invent a code on conflict."""
    keys = ("exit_code", "exitCode", "returncode", "return_code", "exit_status")
    values = [response[k] for k in keys if k in response]
    if not values or all(v is None for v in values):
        return None, None
    codes = {v for v in values if type(v) is int}
    if len(codes) != 1 or any(type(v) is not int for v in values):
        return None, "failed" if any(codes) else "unknown"
    code = codes.pop()
    return code, "failed" if code else "passed"


def outcome(*, failed_event: bool, tool_response: object) -> str:
    """Report observed completion or an explicit pending/unknown host state."""
    if failed_event:
        return "failed"
    result = None
    if isinstance(tool_response, dict):
        _, result = _exit_result(tool_response)
        host_status = tool_response.get("status")
        if (
            result == "failed"
            or host_status
            in ("failed", "cancelled", "canceled", "declined", "interrupted", "timed_out")
            or tool_response.get("error")
            or tool_response.get("isError") is True
            or tool_response.get("is_error") is True
            or tool_response.get("success") is False
            or tool_response.get("interrupted") is True
            or tool_response.get("timed_out") is True
        ):
            return "failed"
        if host_status in ("awaiting_approval", "running", "unknown", "skipped"):
            return host_status
        if result is None and tool_response.get("session_id") is not None:
            return "running"
    return result or "completed"


def activity_payload(
    adapter,
    raw: dict,
    *,
    native_event: str | AgentEvent | None = None,
    observation_only: bool = False,
) -> dict:
    """Normalize documented host lifecycle fields without reading transcripts or messages."""
    import json

    payload = dict(raw)
    payload["agent_id"] = (
        raw.get("agent_id") or raw.get("subagent_id") or os.environ.get("AGENTLINT_AGENT_ID")
    )
    payload["tool_use_id"] = raw.get("tool_use_id") or raw.get("tool_call_id") or raw.get("call_id")
    platform = adapter.platform_name
    if platform == "cursor":
        payload["session_id"] = raw.get("conversation_id") or raw.get("session_id")
        payload["turn_id"] = raw.get("generation_id")
        payload["agent_id"] = raw.get("subagent_id") or payload["agent_id"]
    if platform == "kimi":
        payload["tool_use_id"] = raw.get("tool_call_id") or raw.get("tool_use_id")
    tool = native_tool_name(raw)
    inputs = raw.get("tool_input") or raw.get("arguments") or {}
    if platform == "cursor":
        event = native_event
        if not isinstance(event, str):
            event = raw.get("hook_event_name") or event
        shell = event in ("beforeShellExecution", "afterShellExecution")
        flat = not tool and event in (
            AgentEvent.PRE_TOOL_USE,
            AgentEvent.POST_TOOL_USE,
            "preToolUse",
            "postToolUse",
            "pre_tool_use",
            "post_tool_use",
        )
        if (shell or flat) and isinstance(raw.get("command"), str):
            tool, inputs = "Shell", {"command": raw["command"]}
        elif (
            event in ("afterFileEdit", AgentEvent.POST_TOOL_USE)
            and isinstance(raw.get("file_path"), str)
            and not tool
        ):
            tool, inputs = "Edit", {"file_path": raw["file_path"]}
        payload["agent_type"] = raw.get("agent_type") or raw.get("subagent_type")
        payload["subagent_output"] = raw.get("subagent_output") or raw.get("summary")
    payload["tool_name"], payload["tool_input"] = canonical_tool_call(adapter, tool, inputs)
    if platform in {"cursor", "kimi", "grok"} and "tool_response" not in payload:
        response = raw.get("tool_output")
        # Serialized host data can close a passive observation. Its contents
        # must never provide the authoritative exit status for a shell test.
        if observation_only and isinstance(response, str):
            try:
                response = json.loads(response)
            except ValueError:
                response = None
        payload["tool_response"] = response
    return payload


def tool_directory(payload: dict, project_dir: str, platform: str) -> str | None:
    """Resolve the host and tool directories once for evidence and policy checks."""
    cwd = payload.get("cwd")
    inputs = payload["tool_input"]
    workdir = inputs.get("workdir") or inputs.get("cwd")
    if platform == "codex":
        cwd = cwd or "."
        if not isinstance(cwd, str) or (workdir is not None and not isinstance(workdir, str)):
            raise ValueError("malformed Codex working directory")
    if not isinstance(cwd, str) and not isinstance(workdir, str):
        return None
    return os.path.abspath(
        os.path.join(
            os.path.join(project_dir, cwd) if isinstance(cwd, str) else project_dir,
            workdir if isinstance(workdir, str) else ".",
        )
    )


def host_response(payload: dict) -> dict | None:
    """Share host decisions across activity, drift and verification, even on exit zero."""
    response = payload.get("tool_response")
    if isinstance(response, str) and payload.get("tool_name") == "Bash":
        # A text summary can explain a reminder. It cannot certify a run.
        response = {"output": response, "text_only": True}
    if not isinstance(response, dict):
        response = None
    if payload.get("failure_type") == "permission_denied":
        return {**(response or {}), "status": "declined"}
    if payload.get("is_interrupt") is True and (response or {}).get("status") != "declined":
        return {**(response or {}), "status": "cancelled"}
    return response


def hook_context(platform, event, payload, project_dir, session_state, working_directory):
    """All evaluation paths use the same normalized hook metadata."""
    project_dir = os.path.abspath(project_dir)
    event = to_hook_event(event)
    content = None
    inputs = payload["tool_input"]
    if payload["tool_name"] in ("Write", "Edit", "Read"):
        name = inputs.get("file_path")
        if isinstance(name, str) and name and not os.path.isabs(name):
            base = working_directory or os.path.abspath(project_dir)
            inputs = {**inputs, "file_path": os.path.join(base, name)}
        if event == HookEvent.PRE_TOOL_USE and payload["tool_name"] != "Read":
            content = inputs.get("content")
    return RuleContext(
        event=event,
        tool_name=payload["tool_name"],
        tool_input=inputs,
        file_content=content if isinstance(content, str) else None,
        project_dir=project_dir,
        session_state=session_state,
        prompt=payload.get("prompt"),
        subagent_output=payload.get("last_assistant_message") or payload.get("subagent_output"),
        notification_type=payload.get("notification_type"),
        compact_source=payload.get("compact_source"),
        agent_transcript_path=payload.get("agent_transcript_path"),
        agent_type=payload.get("agent_type"),
        agent_id=payload.get("agent_id"),
        agent_platform=platform,
        tool_use_id=payload.get("tool_use_id"),
        working_directory=working_directory,
        tool_response=host_response(payload),
    )
