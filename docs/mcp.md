---
description: Preview file content, commands, and patches through AgentLint's advisory MCP tools before acting.
---

# MCP server

`agentlint-mcp` exposes the AgentLint rule engine over the [Model Context Protocol](https://modelcontextprotocol.io) (stdio transport). An agent can check proposed content, a patch, or an event, then revise its next action using the returned findings.

Install and host configuration (Claude Code, Claude Desktop, Cursor, Gemini CLI, Codex): [MCP hosts](agents/mcp-hosts.md).

## How it relates to hooks

- **Hooks** enforce. They run on every matching tool call whether or not the agent asks.
- **MCP** advises. The agent calls it when it chooses to.

Use both: MCP to pre-check, hooks as the safety net. MCP checks and hook checks run independently; a clean MCP result does not stop a hook from blocking if the content, tool or event differs.

For a first check, use the data-only example in [MCP hosts](agents/mcp-hosts.md#verify). For the full enforcement boundary, read [Coverage and limits](coverage.md).

## Project and session

- Config: `agentlint.yml` from `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the server's working directory.
- Session key (`get_session`, `suppress_rule`, `agentlint://session`): `AGENTLINT_SESSION_ID`, then `MCP_SESSION_ID`, then the parent process ID.

## Tools

All tools return a JSON string.

### `check_content`

Check file content or a Bash command against the active rules.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `content` | string | required | File content, or the command when `tool_name` is `Bash` |
| `file_path` | string | required | Target path, used for rule matching and monorepo pack resolution. Use `""` for Bash. |
| `tool_name` | string | `"Write"` | `Write`, `Edit` or `Bash` |
| `event` | string | `"PreToolUse"` | `PreToolUse` / `PostToolUse`, or the normalized `pre_tool_use` / `post_tool_use` |

Returns an array of findings. `[]` means the evaluated checks returned no findings. For an ignored file, failed rule or unavailable policy, look for `certainty` equal to `unknown` and hold the action until the gap is resolved. An unknown `event` returns `[{"error": "..."}]`.

For the [environment-file proposal](agents/mcp-hosts.md#verify), a default
project at `/project` returns the following finding. Actual paths and policy
sources depend on the server's project directory.

```json
[
  {
    "rule_id": "no-env-commit",
    "message": "Writing to env file is blocked: /project/.env",
    "severity": "error",
    "certainty": "possible",
    "file_path": "/project/.env",
    "line": null,
    "suggestion": "Use .env.example for templates; keep real .env out of version control.",
    "operation": "Write",
    "policy_source": "built-in universal pack; built-in defaults (no policy file)"
  }
]
```

| Field | Type | Description |
|-------|------|-------------|
| `rule_id` | string | Rule identifier |
| `message` | string | What was found |
| `severity` | string | `error` (would block), `warning` or `info` |
| `file_path` | string or null | File, if applicable |
| `line` | int or null | Line, if known |
| `certainty` | string | Strength of the evidence. `unknown` marks incomplete verification. |
| `suggestion` | string or null | How to fix it |
| `operation` | string | Present only when known |
| `policy_source` | string | Which config layer or pack produced the finding; present only when known |

With `projects:` in `agentlint.yml`, packs are resolved from `file_path`, so pass the path relative to the project root.

### `check_patch`

Preview a Codex `apply_patch` payload with the same validator and rules as the Codex hook. Like `agentlint check-patch`, this tool leaves the patch unapplied and the session untouched. Using a matching human approval writes a local audit entry. Trusted project checks may have side effects.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `patch` | string | required | The full patch text (`*** Begin Patch` ... `*** End Patch`) |
| `cwd` | string or null | `null` | Working directory for relative patch paths, relative to the project directory |

Try adding a harmless file in an empty project. Pass this JSON as the tool arguments.

```json
{"patch":"*** Begin Patch\n*** Add File: demo.py\n+value = 1\n*** End Patch"}
```

With default policy, the server leaves `demo.py` absent and returns this result.

```json
{"decision": "allow", "violations": []}
```

Change the target to `.env` to see a `deny` decision with a `no-env-commit`
finding. The preview still leaves the file untouched.

Only `allow` means the preview completed without a blocking violation. `incomplete` indicates a policy or coverage gap. Check `error`, `analysis_diagnostics` and `failed_rule_ids` when present. A blocking violation takes priority and returns `deny`, including when another file could not be checked. An ambiguous or missing hunk produces a violation naming the file, hunk, repeated context and candidate line numbers. See [Codex](agents/codex.md#apply_patch-inspection) for the full rules.

### `check_event`

Use `check_event` for normalized events and custom tools. A pre-tool event with an unrecognized name reports unknown coverage unless an evaluated rule explicitly selects that tool. Use `Write`, `Edit`, `Bash` or `check_patch` for the corresponding built-in checks. Custom rules receive supplied file text on non-shell events. Only file writes and edits can apply inline exceptions.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `event` | string | required | Normalized event name: `pre_tool_use`, `post_tool_use`, `user_prompt`, `stop`, and so on (see [Generic integration](agents/generic.md#input)). Hook names such as `PreToolUse` are also accepted. |
| `tool_name` | string | required | Use `Bash`, `Write` or `Edit` for built-in rules to match |
| `tool_input` | object | required | For example `{"command": "..."}` or `{"file_path": "...", "content": "..."}` |
| `file_content` | string or null | `null` | Current file content, for rules that need it |

Returns the same array as `check_content`. Both tools resolve project packs using the target path.

### `list_rules`

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `pack` | string or null | `null` | Only rules from this pack |

Returns every available rule, not only the active ones: all built-in packs, installed rule plugins, the project's `custom_rules_dir`, and [cached workspace policy](offline.md) rules. Sorted by pack, then id.

```json
[
  {
    "id": "no-secrets",
    "description": "Prevents writing secrets or credentials into source files",
    "severity": "error",
    "events": ["PreToolUse"],
    "pack": "universal"
  }
]
```

Use `get_config` to see which packs are active. See [Rules](rules.md) for the catalogue.

### `get_config`

No parameters. Returns the loaded configuration:

```json
{"severity": "standard", "packs": ["universal", "quality"], "custom_rules_dir": null, "rules": {}}
```

`packs` is the effective list; `universal` and `quality` are always included unless excluded. See [Configuration](configuration.md).

### `get_activity`

No parameters. Read-only JSON with worktree-scoped host activity across adapters:
minimized actions/agents, timestamps, correlation quality and unknown states.
It never approves or repeats a pending request. The host must report lifecycle
events through native hooks or the shared adapter API; this server cannot observe
other tools automatically. See [host activity](diagnostics.md#host-activity-and-pending-approvals).

### `get_session`

No parameters. Returns the session state object for the current session key (suppressed rules, counters, cached file state and similar). `{}` if there is no session yet. The keys are internal and may change.

### `suppress_rule`

Suppress a rule for the rest of the session.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `rule_id` | string | required | Rule to suppress |

Returns:

```json
{"suppressed": "drift-detector", "total_suppressed": 1}
```

ERROR-severity findings are never suppressed: the id is stored, but the engine ignores it for errors. Suppressions affect hooks only if the hooks use the same session key (set `AGENTLINT_SESSION_ID` for both).

## Resources

| URI | Content |
|-----|---------|
| `agentlint://rules` | Same as `list_rules()` with no filter |
| `agentlint://config` | Same as `get_config()` |
| `agentlint://session` | Same as `get_session()` |

## Recipes

**Pre-check a write.** Call `check_content(content=code, file_path="src/app.py")`, address its findings, then re-check the proposal. The native hook still evaluates the actual action independently; its input, session state, or active policy can produce additional findings.

**Pre-check a command.** `check_content(content="docker rm -f $(docker ps -aq)", file_path="", tool_name="Bash")`.

**Preview a Codex patch.** Call `check_patch(patch=patch_text)`. Resolve any denial or incomplete check before proceeding.

**Quiet a noisy warning.** `suppress_rule(rule_id="drift-detector")` after acknowledging it.

## Troubleshooting

- **Server will not start:** install the extra with `pip install "agentlint[mcp]"`.
- **Unexpected rules:** check `get_config`. The server reads `agentlint.yml` from `AGENTLINT_PROJECT_DIR`; set it to an absolute path in the host config.
- **MCP says clean, hook blocks:** compare the `event`, `tool_name` and content with what the agent actually sent. Hooks also see session state that `check_content` does not.
- General issues: [Diagnostics](diagnostics.md).
