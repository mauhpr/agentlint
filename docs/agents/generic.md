---
description: Integrate AgentLint through JSON on stdin or Python, then enforce its decisions in your own tool runner.
---

# Generic integration

The shared [host activity API](../diagnostics.md#host-activity-and-pending-approvals) accepts normalized lifecycle events. Applications must forward real events and stable session/call identifiers; AgentLint never issues approvals or replays commands.

For an agent framework without a dedicated adapter, pipe a JSON description of each tool call to `agentlint check --adapter generic` and act on the JSON result, or call the rule engine from Python.

Your runner owns enforcement: evaluate the proposed call first, refuse it when the result blocks, and execute only an allowed action. Sending data to AgentLint alone does not intercept a tool or prevent it from running. See [Coverage and limits](../coverage.md).

## Install

Install AgentLint in the environment used by your runner.

```bash
python -m pip install agentlint
agentlint setup generic --dry-run
```

This prints a sample invocation. There is no native hook file. A project
[policy](../configuration.md) is optional. When you control the runner,
use the [explicit decision format](#portable-pre-tool-decisions) below.

## Verify

Evaluate a proposed write to a protected environment file. This sends JSON data to AgentLint; it does not write the file:

```bash
echo '{"tool_name": "Write", "tool_input": {"file_path": ".env", "content": "# proposed local settings"}}' \
  | agentlint check --adapter generic --event pre_tool_use --project-dir .
echo "exit=$?"
```

With the default universal rules, you should see `{"blocked": true, "violations": [...]}` and `exit=1` because `no-env-commit` rejects the target path. Change the target to `.env.example` to avoid that rule; other configured rules still apply. Also verify that your runner skips its real write function for the blocked result.

## Portable pre-tool decisions

For a runner you control, request one explicit decision before dispatch.
The native host formats remain the default.

```sh
echo '{"tool_name":"shell","tool_input":{"command":"wc -l README.md"}}' \
  | agentlint check --adapter generic --event pre_tool_use --project-dir . --format decision
```

| JSON `decision` | Exit | What your runner should do |
| --- | --- | --- |
| `allow` | 0 | Proceed only with this exact proposal under the evaluated policy. Surface advice. |
| `deny` | 1 | Refuse the action and show the blocking rule. |
| `incomplete` | 2 | Hold the action and inspect missing inputs, rule failures or parser diagnostics. |
| No valid decision | Any | Hold the action. Check stderr for input, setup or execution errors. |

Require `report_type` equal to `decision`, integer `schema_version` equal to
1 and a matching exit code. `blocked` is true for a denial. A false value
alone cannot authorize a call. A denial takes precedence over incomplete
analysis. A result with no rules evaluated is incomplete.

The object identifies `engine_version`, `python_version`, `adapter`, `event`
and `policy_sources`. Inspect `violations` for severity and certainty,
`analysis_diagnostics` and `failed_rule_ids` for gaps and `verified_facts`
for specific positive evidence. `rule_ids_evaluated` lists dispatches in
order. A rule can run on more than one file or decide that a file type
is irrelevant. Count dispatches with `rules_evaluated`.

Supply one action per object. Use `Bash` with `command`, `Write` with
`file_path` and full `content`, or `Edit` with a path and either full
content or a complete `old_string` and `new_string` pair. Use a Boolean
`replace_all` for repeated replacements. Codex also supports `apply_patch`
with patch text in `command`. The project directory selects the policy.
The envelope's `cwd` resolves from the project root. Tool-level `workdir`
or `cwd` resolves from there. Use an existing directory inside the project.
Relative file paths resolve from that effective directory. AgentLint resolves
directory links before choosing project policy. For a portable Write or Edit
that names a file symlink, supply the intended target directly. A tool can
either replace the link or follow it, so an ambiguous proposal exits 2.

File comparisons need a regular UTF-8 original. If the original is unreadable,
or if a growing replace-all result would exceed 5,000,000 UTF-8 bytes, the
preview is incomplete. Split large edits or provide the exact proposed file
content. A separate blocking finding still takes priority.

Put the complete operation in the input object. The envelope accepts the tool
name, input, an optional `cwd` and one identifier each for the session, agent
and tool call (`session_id`, `agent_id`, `tool_use_id`). Supply nonempty
UTF-8 text for each identifier. If you include `hook_event_name`, match
`--event` exactly. Strip other host metadata before calling this format.

Reject conflicting fields and omit unrelated tool options. A proposal
with missing or contradictory data can exit 2 without printing JSON. Use
the adapter's own event names and schema for native hooks. Never replace
a native hook's output format with `decision` unless the host implements
this contract.

This mode records the same local state as a hook. To inspect a patch
without a live session, use `agentlint check-patch --json`. Its report
type is `patch` and it uses the same decision and exit codes. A matching
approval can create a local audit entry during the preview. Treat
all reports as private. Diagnostics can include file paths, rule
messages and policy locations.

## What is checked

### Input

`agentlint check --adapter generic --event <event>` reads one JSON object from stdin:

| Field | Used for |
|-------|----------|
| `tool_name` | Use `Bash`, `Write` or `Edit`. The generic adapter also maps `shell`, `file_write` and `file_edit` to those canonical names. |
| `tool_input` | Tool arguments: `{"command": "..."}` for `Bash`; `{"file_path": "...", "content": "..."}` for `Write`/`Edit`. |
| `tool_response` | Optional, post-tool events: the tool result object. |
| `prompt` | Prompt text for `user_prompt`. |
| `subagent_output` or `last_assistant_message` | Subagent output for `sub_agent_stop`. |
| `notification_type`, `compact_source`, `agent_type`, `agent_id`, `agent_transcript_path` | Optional event context. |

`--event` takes AgentLint's normalized event names, either the value or the upper-case name: `pre_tool_use` / `PRE_TOOL_USE`, `post_tool_use`, `post_tool_failure`, `user_prompt`, `session_start`, `session_end`, `sub_agent_start`, `sub_agent_stop`, `notification`, `pre_compact`, `permission_request`, `config_change`, `worktree_create`, `worktree_remove`, `teammate_idle`, `task_completed`, `stop`.

### Default generic output

- No findings: no output, exit 0.
- Findings: one JSON object on stdout.

  ```json
  {
    "blocked": true,
    "violations": [
      {
        "rule_id": "no-env-commit",
        "message": "Writing to env file is blocked: .env",
        "severity": "error",
        "file_path": ".env",
        "line": null,
        "suggestion": "Use .env.example for templates; keep real .env out of version control."
      }
    ]
  }
  ```

  Additional `operation` and `policy_source` fields identify the reported action and active configuration layers when known. Their values depend on the invocation and project policy.
- Exit 1 when any finding has `severity: "error"` (your integration should refuse the action); exit 0 for warnings and info only.
- Exit 2 with a message on stderr for an invalid `agentlint.yml`.

Each call updates the local session state and any enabled recordings, exactly like an agent hook. Run `agentlint report --adapter generic` at the end of a session for the summary.

## Python embedding

For normalized input in a trusted project, call the engine directly.
The following example prints a decision without executing the proposed
command. In the default policy it prints `deny`. Custom Python rules
and external commands can still start isolated subprocesses.

```python
from pathlib import Path

from agentlint.config import load_config
from agentlint.engine import Engine
from agentlint.models import HookEvent, RuleContext
from agentlint.packs import load_checked_rules

project_dir = str(Path.cwd())
config = load_config(project_dir, strict=True)
rules, missing = load_checked_rules(config, project_dir)
if missing:
    raise RuntimeError("Install the required local packs first")
engine = Engine(config=config, rules=rules)

context = RuleContext(
    event=HookEvent.PRE_TOOL_USE,
    tool_name="Bash",
    tool_input={"command": "git push --force origin main"},
    project_dir=project_dir,
    config=config.hook_rules,
)
result = engine.evaluate(context)

print(result.decision)
```

In a real runner, only dispatch if `result.decision == "allow"`. Supply an already normalized `RuleContext` and the relevant file snapshots. Direct engine calls omit the CLI's input validation, patch expansion and session bookkeeping. Prefer the CLI for untrusted envelopes. Import `EvaluationResult` and `Certainty` from `agentlint.core`. Reuse the engine only while policy and dependency versions remain unchanged.

## Configuration notes

- Project directory: `--project-dir`, then `AGENTLINT_PROJECT_DIR`, then `CLAUDE_PROJECT_DIR`, then the current directory.
- Session state key: `AGENTLINT_SESSION_ID`, otherwise the parent process ID. Set `AGENTLINT_SESSION_ID` to one value per agent session so session-scoped rules and suppressions work.
- Use `agentlint setup generic --dry-run` to print an example, including on 3.0.1.
- To ship a reusable integration for a new agent, see [Custom adapters](../custom-adapters.md).

## Uninstall

Remove the `agentlint check` call from your integration. `agentlint uninstall generic` is a no-op.

## Troubleshooting

- If nothing is flagged, check the tool name and the selected policy. Use `--format decision` on a pre-tool call to see the rules that ran.
- **`Unknown generic event`:** use one of the event names listed above.
- General issues: [Diagnostics](../diagnostics.md).
