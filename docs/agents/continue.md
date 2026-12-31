---
description: Connect Continue to AgentLint, verify observed hook calls, and troubleshoot matching tool checks.
---

# Continue

[Host activity status](../diagnostics.md#host-activity-and-pending-approvals) records native approval waits when the installed Continue version emits them; absent telemetry remains unknown.

AgentLint runs as Continue command hooks in `.continue/settings.json`, using the same hook protocol as Claude Code.

Matching pre-tool hooks can deny an action on ERROR findings. Post-tool hooks provide feedback after execution. Verify the actual hook calls in your installation rather than assuming that a saved config means checks are running. See [Coverage and limits](../coverage.md); the [quickstart](../quickstart.md) walks through a first check and correction.

## Install

Preview from the project root with `agentlint setup continue --dry-run`.
Review the [policy filenames](../configuration.md#creating-a-policy) and
the settings locally. Choose one scope to avoid duplicate calls.

| Scope | Install | Settings |
|-------|---------|----------|
| Project | `agentlint setup continue` | `.continue/settings.json` |
| User | `agentlint setup continue --global` | `~/.continue/settings.json` |

Setup merges AgentLint entries into the `hooks` key, keeps your other hooks, and uses the absolute path of the `agentlint` binary. On a fresh project, project setup also creates `agentlint.yml`.

## Verify

```bash
agentlint status
```

The `continue` line reports configured -> enabled -> observed. Make one tool call in Continue, then run `agentlint status` again.

## What is checked

| Event | Matcher | Command |
|-------|---------|---------|
| `PreToolUse` | `Bash\|Edit\|Write` | `agentlint check --event PreToolUse --adapter continue` |
| `PostToolUse` | `Bash\|Edit\|Write` | `agentlint check --event PostToolUse --adapter continue` |
| `UserPromptSubmit` | all | `agentlint check --event UserPromptSubmit --adapter continue` |
| `SubagentStart` | all | `agentlint check --event SubagentStart --adapter continue` |
| `SubagentStop` | all | `agentlint check --event SubagentStop --adapter continue` |
| `Notification` | all | `agentlint check --event Notification --adapter continue` |
| `PermissionRequest` / `PostToolUseFailure` | all | `agentlint observe --event <event> --adapter continue` |
| `SessionStart` | all | `agentlint check --event SessionStart --adapter continue` |
| `PostToolUse` (passive) | all | `agentlint observe --event PostToolUse --adapter continue` |
| `Stop` | all | `agentlint report --adapter continue` |

Output is identical to [Claude Code](claude.md#what-is-checked): a PreToolUse block is exit 0 with `hookSpecificOutput.permissionDecision: "deny"`; PostToolUse findings arrive as `additionalContext` (plus `"decision": "block"` for warnings and errors, and exit 2 for errors); other events with an ERROR exit 2 with a `systemMessage`.

## Configuration notes

- Continue merges hooks from `.continue/settings.json` with `.claude/settings.json`. AgentLint hooks installed for Claude Code in the same project therefore also apply in Continue; check both files if a hook runs unexpectedly.
- Project directory: `--project-dir`, then `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the hook's working directory.
- Session state key: `AGENTLINT_SESSION_ID`, otherwise the parent process ID.

## Uninstall

Use `agentlint uninstall continue` for project hooks or
`agentlint uninstall continue --global` for user hooks. Keep the policy if
another integration still uses it.

Only AgentLint entries are removed.

## Troubleshooting

- **Hooks not firing:** confirm `.continue/settings.json` has a `hooks` key with `agentlint` commands. Check whether `.claude/settings.json` also has AgentLint hooks.
- See [diagnostics](../diagnostics.md) and [offline requirements](../offline.md).
