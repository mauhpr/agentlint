---
description: Connect Kimi Code CLI to AgentLint with TOML hooks and verify the installation before relying on it.
---

# Kimi Code CLI

[Host activity status](../diagnostics.md#host-activity-and-pending-approvals) recognizes typed `permission_prompt` notifications and Kimi tool-call IDs. An agent name is a label, not a unique child ID.

AgentLint runs as Kimi Code CLI hooks, written as `[[hooks]]` entries in Kimi's TOML config, that call `agentlint check --adapter kimi`.

Matching pre-tool hooks can deny shell and file actions on ERROR findings; post-tool findings arrive after execution. Preview setup before changing a config that uses complex TOML: see the preservation limits under [Configuration notes](#configuration-notes). For the broader boundary, read [Coverage and limits](../coverage.md); for a first check and correction, use the [quickstart](../quickstart.md).

## Install

Preview from the project root with `agentlint setup kimi --dry-run`.
Review the [policy filenames](../configuration.md#creating-a-policy) and
the settings locally. Choose one scope to avoid duplicate calls.

| Scope | Install | Settings |
|-------|---------|----------|
| Project | `agentlint setup kimi` | `.kimi/config.toml` |
| User | `agentlint setup kimi --global` | `~/.kimi/config.toml` |

Setup adds one `[[hooks]]` table per event, replaces any earlier AgentLint entries, and uses the absolute path of the `agentlint` binary. On a fresh project, project setup also creates `agentlint.yml`.

## Verify

```bash
agentlint status
```

The `kimi` line reports configured -> enabled -> observed. Make one tool call in Kimi, then run `agentlint status` again.

## What is checked

| Event | Matcher | Command |
|-------|---------|---------|
| `PreToolUse` | `Shell\|WriteFile\|StrReplaceFile` | `agentlint check --event PreToolUse --adapter kimi` |
| `PostToolUse` | `Shell\|WriteFile\|StrReplaceFile` | `agentlint check --event PostToolUse --adapter kimi` |
| `UserPromptSubmit` | all | `agentlint check --event UserPromptSubmit --adapter kimi` |
| `SubagentStart` | all | `agentlint check --event SubagentStart --adapter kimi` |
| `SubagentStop` | all | `agentlint check --event SubagentStop --adapter kimi` |
| `Notification` | all | `agentlint check --event Notification --adapter kimi` |
| `SessionStart` | all | `agentlint check --event SessionStart --adapter kimi` |
| `PostToolUse` / `PostToolUseFailure` (passive) | all | `agentlint observe --event <event> --adapter kimi` |
| `Stop` | all | `agentlint report --adapter kimi` |

Kimi uses the Claude Code output format: a PreToolUse block is exit 0 with `hookSpecificOutput.permissionDecision: "deny"`; PostToolUse findings arrive as `additionalContext` (plus `"decision": "block"` for warnings and errors, and exit 2 for errors); other events with an ERROR exit 2 with a `systemMessage`. See [Claude Code](claude.md#what-is-checked).

## Configuration notes

- Kimi's native tool names (`Shell`, `WriteFile`, `StrReplaceFile`) are translated to the canonical `Bash`/`Write`/`Edit` before rules run, so every built-in shell and file rule applies.
- Review the generated `[[hooks]]` tables with `agentlint setup kimi --dry-run`.
  The installer checks the parsed settings before saving changes and refuses
  layouts it cannot preserve. In that case merge the preview manually.
  **On 3.0.1**, automatic installation and removal can discard comments,
  arrays or nested settings. Keep a backup and edit those tables by hand.
- Project directory: `--project-dir`, then `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the hook's working directory.
- Session state key: `AGENTLINT_SESSION_ID`, otherwise the parent process ID.

## Uninstall

Use `agentlint uninstall kimi` for project hooks or
`agentlint uninstall kimi --global` for user hooks. Keep the policy if
another integration still uses it.

Only AgentLint `[[hooks]]` entries are removed. If the file cannot be parsed, uninstall leaves it untouched.

## Troubleshooting

- **Hooks not firing:** confirm `.kimi/config.toml` (or `~/.kimi/config.toml`) has `[[hooks]]` entries with `agentlint` commands.
- See [diagnostics](../diagnostics.md) and [offline requirements](../offline.md).
