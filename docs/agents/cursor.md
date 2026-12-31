---
description: Install AgentLint's Cursor hooks and distinguish pre-execution decisions from post-edit feedback.
---

# Cursor

[Host activity status](../diagnostics.md#host-activity-and-pending-approvals) records tool outcomes and child metadata. Cursor has no documented native approval-wait event, so absent state remains unknown. Context uses startup/tool results, not prompt submission.

AgentLint runs as Cursor hooks (`hooks.json`) that call `agentlint check --adapter cursor` on tool calls, shell commands, file edits, prompts and subagents.

Pre-execution hooks can deny matching tool calls on ERROR findings. `afterFileEdit` feedback arrives after the file has changed; it cannot undo the edit. The configured hook matchers below define which calls AgentLint receives. See [Coverage and limits](../coverage.md).

Follow the [quickstart](../quickstart.md) for a first check and correction, then use this page to confirm Cursor's hook coverage.

## Install

Preview from the project root with `agentlint setup cursor --dry-run`.
Review the [policy filenames](../configuration.md#creating-a-policy) and
the settings locally. Choose one scope to avoid duplicate calls.

| Scope | Install | Settings |
|-------|---------|----------|
| Project | `agentlint setup cursor` | `.cursor/hooks.json` |
| User | `agentlint setup cursor --global` | `~/.cursor/hooks.json` |

Setup merges AgentLint entries into `hooks.json` (format `version: 1`), keeps your other hooks, and uses the absolute path of the `agentlint` binary. On a fresh project, project setup also creates `agentlint.yml`.

Reload the Cursor window so it picks up the new hooks.

## Verify

```bash
agentlint status
```

The `cursor` line reports configured -> enabled -> observed. Make one agent tool call in Cursor (for example, run a shell command), then run `agentlint status` again; "observed" comes from a heartbeat written on every hook call.

## What is checked

| Event | Matcher | Command |
|-------|---------|---------|
| `preToolUse` | `Shell\|Write\|Delete` | `agentlint check --event preToolUse --adapter cursor` |
| `postToolUse` | `Shell\|Write\|Delete` | `agentlint check --event postToolUse --adapter cursor` |
| `beforeShellExecution` | all | `agentlint check --event beforeShellExecution --adapter cursor` |
| `afterFileEdit` | all | `agentlint check --event afterFileEdit --adapter cursor` |
| `beforeSubmitPrompt` | all | `agentlint check --event beforeSubmitPrompt --adapter cursor` |
| `subagentStart` | all | `agentlint check --event subagentStart --adapter cursor` |
| `subagentStop` | all | `agentlint check --event subagentStop --adapter cursor` |
| `sessionStart` | all | `agentlint check --event sessionStart --adapter cursor` |
| `postToolUseFailure` | all | `agentlint observe --event postToolUseFailure --adapter cursor` |
| `postToolUse` (passive) | all | `agentlint observe --event postToolUse --adapter cursor` |
| `stop` | all | `agentlint report --adapter cursor` |

How results reach Cursor:

- **Any ERROR finding:** the hook exits 2, which blocks the action.
- **Pre-execution events with an ERROR** (`preToolUse`, `beforeShellExecution`): stdout also carries a deny decision:

  ```json
  {"permission": "deny", "user_message": "AgentLint blocked this action.", "agent_message": "[no-destructive-commands] ..."}
  ```

- **Everything else** (post-edit feedback, warnings, subagent briefings): `{"additional_context": "..."}`.

## Configuration notes

- Project directory: `--project-dir`, then `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the hook's working directory.
- Session state key: `AGENTLINT_SESSION_ID`, then `CURSOR_SESSION_ID`, then the parent process ID.
- Cursor's native tool names (`Shell`, `Write`, `Delete`) are translated to the canonical `Bash`/`Write` before rules run, so shell and file rules apply to them.

## Uninstall

Use `agentlint uninstall cursor` for project hooks or
`agentlint uninstall cursor --global` for user hooks. Keep the policy if
another integration still uses it.

Only AgentLint entries are removed.

## Troubleshooting

- **Hooks not firing:** confirm `.cursor/hooks.json` exists in the opened workspace and reload the window. `agentlint doctor` reports missing or stale installs.
- See [diagnostics](../diagnostics.md) and [offline requirements](../offline.md).
