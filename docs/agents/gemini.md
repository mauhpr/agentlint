---
description: Install and verify AgentLint's Gemini CLI hooks for reported shell commands and file changes.
---

# Gemini CLI

[Host activity status](../diagnostics.md#host-activity-and-pending-approvals) recognizes typed `ToolPermission` notifications. Missing action/child identifiers remain unknown.

AgentLint runs as Gemini CLI command hooks in `settings.json` that call `agentlint check --adapter gemini`.

The `BeforeTool` hook can deny matching shell and file actions on ERROR findings. `AfterTool` feedback is retrospective. Restart Gemini and confirm an observed hook call after setup; a settings file alone does not prove enforcement. See [Coverage and limits](../coverage.md) and the [quickstart](../quickstart.md).

## Install

Preview from the project root with `agentlint setup gemini --dry-run`.
Review the [policy filenames](../configuration.md#creating-a-policy) and
the settings locally. Choose one scope to avoid duplicate calls.

| Scope | Install | Settings |
|-------|---------|----------|
| Project | `agentlint setup gemini` | `.gemini/settings.json` |
| User | `agentlint setup gemini --global` | `~/.gemini/settings.json` |

Setup merges AgentLint entries into the `hooks` key, keeps your other hooks and settings, and uses the absolute path of the `agentlint` binary. On a fresh project, project setup also creates `agentlint.yml`.

Start a new Gemini CLI session after installing.

## Verify

```bash
agentlint status
```

The `gemini` line reports configured -> enabled -> observed. Make one tool call in Gemini CLI (for example, ask it to run `ls`), then run `agentlint status` again.

## What is checked

| Event | Matcher | Hook name | Command |
|-------|---------|-----------|---------|
| `BeforeTool` | `write_file\|replace\|run_shell_command\|bash` | `agentlint-pre` | `agentlint check --event BeforeTool --adapter gemini` |
| `AfterTool` | `write_file\|replace\|run_shell_command\|bash` | `agentlint-post` | `agentlint check --event AfterTool --adapter gemini` |
| `BeforeAgent` | all | `agentlint-prompt` | `agentlint check --event BeforeAgent --adapter gemini` |
| `AfterAgent` | `*` | `agentlint-stop` | `agentlint check --event AfterAgent --adapter gemini` |
| `SessionStart` | all | `agentlint-start` | `agentlint check --event SessionStart --adapter gemini` |
| `Notification` | all | `agentlint-activity` | `agentlint observe --event Notification --adapter gemini` |
| `AfterTool` (passive) | all | `agentlint-activity-result` | `agentlint observe --event AfterTool --adapter gemini` |
| `PreCompress` | all | `agentlint-compact` | `agentlint check --event PreCompress --adapter gemini` |

AgentLint maps these to its own events: `BeforeTool` is a pre-tool check, `AfterTool` a post-tool check, `BeforeAgent` a prompt check, `AfterAgent` the end-of-turn (Stop) check, and `PreCompress` a pre-compaction check.

How results reach Gemini CLI:

- **Any ERROR finding:** the hook exits 2.
- **`BeforeTool` with an ERROR:** stdout also carries a deny decision:

  ```json
  {"decision": "deny", "reason": "[no-secrets] ...", "systemMessage": "AgentLint blocked this action."}
  ```

- **Other findings:** `{"hookSpecificOutput": {"hookEventName": "...", "additionalContext": "..."}}`.

## Configuration notes

- Project directory: `--project-dir`, then `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the hook's working directory.
- Session state key: `AGENTLINT_SESSION_ID`, otherwise the parent process ID.
- Gemini's native tool names (`run_shell_command`, `write_file`, `replace`) are translated to the canonical `Bash`/`Write`/`Edit` before rules run, so every built-in shell and file rule applies. Installations made before 2.9.0 don't match `run_shell_command`; re-run `agentlint setup gemini`.

## Uninstall

Use `agentlint uninstall gemini` for project hooks or
`agentlint uninstall gemini --global` for user hooks. Keep the policy if
another integration still uses it.

Only AgentLint entries are removed.

## Troubleshooting

- **Hooks not firing:** confirm `.gemini/settings.json` has a `hooks` key with `agentlint` commands and start a new session. Gemini uses `BeforeTool`/`AfterTool`, not `PreToolUse`/`PostToolUse`.
- See [diagnostics](../diagnostics.md) and [offline requirements](../offline.md).
