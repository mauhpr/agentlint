---
description: Confirm AgentLint is receiving hooks, diagnose missing protection, preview patches, and inspect effective policy or cloud delivery.
---

# Hook and policy diagnostics

Start with the local question: **is AgentLint receiving tool calls in this project?**
From the project root, run:

```bash
agentlint status
agentlint doctor
```

`status` shows hook configuration, observation, and effective policy.
`doctor` diagnoses common problems and is read-only by default.
Installation alone does not prove protection: restart the agent, trust hooks
where the agent requires it, make one tool call, and check for a recent
observation in the selected project.

## Find the next step

| Symptom | Check |
|---|---|
| Agent is not configured | Run its [setup guide](README.md#agents), then restart or reload it |
| Configured but never observed | Review hook trust, the installed binary path, and the event matcher |
| Observation is old or from another project | Make a tool call in this project and check `status` again |
| Hook points to a removed virtual environment | Read `doctor`, then use `agentlint doctor --fix` to repair |
| A legitimate edit is blocked | Read the rule and policy source, then [choose a narrow adjustment](guides/fix-a-false-positive.md) |
| A linter finding appears after the write | This is post-tool feedback; it cannot undo the write |
| MCP is connected but actions are not blocked | MCP checks are advisory; install native hooks for enforcement |

`doctor --fix` changes configuration to repair supported problems; review its
diagnosis before using it. For a different project, pass `--project-dir /path/to/repo`
to either command. SDK and MCP integrations have their own verification steps;
`status` reports hook-based agents.

## Coverage: configured, enabled, observed

`agentlint status` reports each coding agent at three levels:

- **configured** — an AgentLint hook exists at project scope (`.codex/hooks.json`)
  or user scope (`~/.codex/hooks.json`). Project scope wins. Hook files are parsed
  to list the wired events. A hook that calls a script which delegates to
  AgentLint (for example a workspace routing wrapper) is reported as `wrapper`,
  not `missing`.
- **enabled** — where it can be read locally, e.g. Codex `[features].hooks` in
  `~/.codex/config.toml`. Codex hook *trust* is confirmed in Codex's `/hooks`
  review; AgentLint cannot read it.
- **observed** — every `agentlint check` invocation records a heartbeat in
  `~/.cache/agentlint/heartbeat/<platform>.json` (event, tool type, a project
  fingerprint, version, timestamp; no commands, paths or content). Override the
  directory with `AGENTLINT_HEARTBEAT_DIR`. "never observed" after a tool call
  means the hook is not reaching AgentLint (untrusted, not reloaded, or a
  matcher mismatch).

`doctor --fix` never installs project hooks when a user-scope installation or
wrapper already covers the platform. `status --json` emits the same data,
including the effective policy layers (workspace, repository), the file that
configured each rule, required rules and exception count.

Status marks a configured hook with `!` when its heartbeat is missing, older
than 24 hours, from another project, or its hooks feature is disabled. A recent
heartbeat in another project does not prove coverage in the selected project.
`status --json` exposes this as `agents.<agent>.observation_warning`. This is
observation evidence, not proof that every call in a particular session ran
through the hook. Check trust and reload the agent, make one tool call in the
selected project, and re-run status before relying on coverage.

Status also states whether effective pre-tool errors block and warnings advise.
Pack drift names the selected repository alongside the relative evidence paths.

## Degraded cloud operation

If you use the optional AgentChute service, inspect its cached policy first:

```bash
agentlint policy status
agentlint policy explain
```

`policy status` shows the cached policy version, active cached rule IDs,
whether those rules are enforced, credential presence, and whether connectivity
has been checked. Add `--online` for a read-only connection probe.
A missing key stops refresh and event delivery but does not silently disable
valid cached rules. Cache changes apply on the next hook invocation; restart
the agent after changing environment variables it inherited.

`status` and `doctor` show the AgentChute delivery state as `healthy`, `off` or
`degraded`, with pending count, the age of the oldest undelivered event,
consecutive failures, the next retry time, and the last HTTP status. HTTP 429
and 503 responses honour `Retry-After` (seconds or HTTP date, at most one hour).
More than 10,000 undelivered events or a 50 MB queue file produce a warning;
events are never discarded automatically (`agentlint queue discard-pending`
remains an explicit action).

When AgentChute is off, a retained queue of at least 1,000 pending events is
shown as a separate alert in status and an issue in doctor. Inspect the queue
before deciding whether to retain or discard it. AgentLint never discards it
automatically.

## Verification and file writes

`agentlint status`, `agentlint evidence` and `agentlint ci` report the running
engine's Python version. When parsing fails, hook messages name the affected
file and check. CI also identifies which Git snapshot failed. Compare the
reported versions and [select a compatible interpreter](ci.md#incomplete-analysis)
before treating an empty result as evidence that a check passed.

`max-file-size` previews Write content and deterministic Edit replacements
before the tool runs, keeping the post-tool check for results it could not
preview. It remains a warning in standard mode; strict mode turns it into a
pre-tool error. Existing oversized files remain exempt from threshold-crossing
warnings. Valid JSON data and recognized test filenames are exempt by default.

Requirements installs such as `uv pip install --python .docs-venv/bin/python -r
requirements-docs.txt` are recognized even when options appear before `-r` or
`--requirement`. Each parsed shell operation is checked separately, so a later
ad-hoc install is still reported.

A shell's final exit status does not always describe its test runner. AgentLint
does not create test receipts or clear test drift for background jobs, failure
recovery with `||`, or independent commands following tests. Piped tests require
an explicit successful pipefail setup in the same call:

```sh
set -o pipefail && uv run pytest -q 2>&1 | tee /private/tmp/tests.log
```

Direct output redirection also preserves the test exit status. Unsupported shell
syntax can still be recognized as a test command, but cannot supply reliable
test-result evidence.

## Policy denials and execution failures

A policy denial names an AgentLint rule and its correction. A patch inspection
failure means the proposed patch could not be interpreted safely; fix its order,
syntax, anchors or project boundary before retrying. Neither result is a test
failure.

Hook denials also show the running AgentLint version, adapter and a short
decision ID. Check the version in the denial when the CLI on your path differs
from a project pin. A local diagnostic bundle written during the same call
contains the same ID. A new check receives a new ID. No lookup service or
additional recording is involved.

An interpreter, dependency, cache-permission or sandbox error comes from the
tool's execution environment. Keep that error and exit status when reporting
the result; do not infer that the code failed its tests or that verification
passed. Use the harness's supported approval/retry mechanism for sandbox
restrictions. AgentLint does not grant OS permissions or implement that retry.

### Host activity and pending approvals

`agentlint status` and `agentlint status --json` show worktree-scoped lifecycle
observations across every supported adapter. States are last observed with
timestamps, not a live execution guarantee: `agentlint_blocked`, `awaiting_approval`,
`host_denied`, `tool_failed`, `running`, `completed`, `cancelled`, or `unknown`.
A pre-tool call alone means unknown. Notification prose and generic agent
“running” labels never establish approval or execution state.

| Adapter | Native approval signal | Parent context |
|---|---|---|
| Codex | `PermissionRequest` | Startup/resume, prompt, tool result |
| Claude Code | `PermissionRequest`, typed permission notification | Startup/resume, prompt, tool result |
| Continue | `PermissionRequest`, if emitted by the installed version | Startup/resume, prompt, tool result |
| Gemini | `Notification` with `ToolPermission` | Startup/resume, before-agent, tool result |
| Kimi | `Notification` with `permission_prompt` | Startup/resume, prompt, tool result |
| Cursor | No documented native approval-wait event | Startup/tool-result context; unknown without explicit integration data |
| Grok | No typed native approval notification | Top-level context; unknown without explicit integration data |
| OpenAI Agents SDK, MCP, generic | Application must report normalized events | Shared adapter API, status, MCP `get_activity()` |

After installing the fix, rerun `agentlint setup <adapter>` and reload/trust
changed hooks as required by the host. Policy checks remain in place. Passive
observers also cover results outside the policy matcher and never return an
approval or denial. Native dialogs and execution remain the host's responsibility.

Records contain an action fingerprint and requesting agent/approval owner where
available. Command values, output, notification text and transcripts are not
stored. Missing attribution stays unknown. ID-less requests link only to a
unique unresolved action matching available metadata. Ambiguous or late unmatched
events remain unknown rather than resurrecting a completed wait.

A native request is a passive observation. Check the host before acting.
Only a request the host still shows as pending needs attention. Check
`approval_status` in the JSON history. An earlier observation shows
`observed_only` and `needs_click: null`. After 15 minutes without a change,
the request becomes `stale`. A refresh alone cannot reopen it. A correlated
tool result or continuation shows `resolved` and `needs_click: false`.
A streaming command can return a process handle while its state is `running`.
When a `PostToolUse` event matches the exact tool ID without a conclusive
outcome, the history shows `approval_status: returned` and `state: unknown`.
Routine hooks stop repeating click guidance for that call. A tool return
alone cannot prove that the process succeeded or that permission was granted.
Ambiguous matches and explicit pending states keep the conditional guidance.
The summary retains `observed_blockers` for compatibility. Its entries are
observations, and `confirmed_pending` stays null without a live host signal.

SQLite transactions preserve concurrent child observations. Parent resume reads
existing records and advises keeping the original request rather than interrupting
or resubmitting it. AgentLint preserves observations; it never creates, approves,
cancels or replays a host request. Actual request survival and exactly-once execution
belong to the host. Pending/ambiguous approval observations are retained; other
history is bounded and status JSON reports truncation.

All adapters expose a passive API for hosts without native hooks:

```python
from agentlint.adapters import get_adapter
from agentlint.models import AgentEvent

adapter = get_adapter("openai")  # also mcp, generic, or a native adapter
adapter.observe_activity(
    AgentEvent.PERMISSION_REQUEST,
    {
        "session_id": "parent-session",
        "agent_id": "child-agent",
        "tool_use_id": "original-call",
        "tool_name": "Bash",
        "tool_input": {"command": "pytest -q"},
    },
    project_dir="/workspace/project",
)
observed = adapter.activity_status("/workspace/project", session_id="parent-session")
```

Forward actual host events and eventual results. A guardrail preview or MCP
content check cannot establish that another tool executed. Native references:
[Codex](https://learn.chatgpt.com/docs/hooks),
[Claude Code](https://code.claude.com/docs/en/hooks),
[Cursor](https://cursor.com/docs/hooks),
[Gemini](https://geminicli.com/docs/hooks/reference/),
[Kimi](https://www.kimi-cli.com/en/customization/hooks.html).

For test responses that expose `status: awaiting_approval`, `running`, `unknown`
or a pending `session_id`, AgentLint does not record completed test evidence or
clear the edit counter. Drift warnings show the last recognized test fingerprint,
result and timestamp, plus the files counted in the current session/worktree.
Fingerprints avoid echoing sensitive command arguments. AgentLint cannot infer
tests hidden inside arbitrary orchestration code when nested events are absent.

Python write rejections report the Python source line, column and triggering
callee; argument values are omitted. “Confirmed Python file write” identifies
a recognized filesystem API or write-mode opener. “Cannot classify Python
operation safely” means inspection was inconclusive; it remains blocked and
does not assert a proven write. Unsupported shell syntax may lack an AST
location and is identified explicitly.

Creating disposable files with shell writes to `/tmp/` or `/private/tmp/` is
supported by the file-write guard. `apply_patch` still stays inside the selected
project, including when the OS permits writes elsewhere. A scratch-path boundary
rejection now points to the shell alternative. Python mutations retain their
write checks even when a separate shell log target is temporary.

`status` and `doctor` list what is **still enforced locally**: pack rules,
required workspace rules and the cached organization policy (or an explicit
statement that no organization rules are cached). `doctor` is read-only by
default; it refreshes the cloud policy only with `--online` or `--fix`.

## Patch previews

Codex `apply_patch` denials name the file, hunk number, the first context line
(credential-like values masked) and, for ambiguous hunks, every matching line
number. Preview a patch with the identical validator and rules, without writing
files or touching session, heartbeat, recording or queue state:

```sh
agentlint check-patch change.patch --project-dir . [--cwd subdir] [--json]
```

It exits 1 when the patch would be denied. The MCP server exposes the same
check as `check_patch`.

## Diagnostic bundles

To reproduce a hook result and save a minimized diagnostic bundle, pipe the
original hook input to `agentlint check` with `--diagnostic-bundle`:

```sh
agentlint check --event PostToolUse --adapter codex \
  --diagnostic-bundle /tmp/agentlint-diagnostic.json < hook-input.json
```

The bundle contains adapter and AgentLint versions, event and tool type, input
field names, a redacted command operation and input hash, evaluated and fired
rule IDs, and the Codex output validation result. It omits raw command
arguments, prompts, file contents, paths, rule messages and credentials.
Review the file before sharing it. Diagnostic files are written with
owner-only permissions.

### Reproduce a shell decision

For a Claude or Codex `PreToolUse` shell call, add `--replay-sample` to opt in
to a synthetic example. Keep your original input local. The following commands
use Codex and a private temporary directory. Run them in a trusted checkout
with the policy you want to compare.

```sh
dir="$(mktemp -d)"
agentlint check --event PreToolUse --adapter codex \
  --diagnostic-bundle "$dir/diagnostic.json" --replay-sample < hook-input.json
jq '.replay_sample' "$dir/diagnostic.json"
```

The sample is always labeled `partial` or `unavailable`. Supported operations
include simple AWK, sed, search and output commands. AgentLint constructs a
new example with synthetic values. It can preserve separators, redirections
and some quoting. A different path, operation or argument may change the
decision. Unsupported input has no payload.

Review the sample. Send only its payload back to the hook checker as JSON.
Use `--adapter claude` in both commands for a Claude sample.

```sh
jq -e '.replay_sample.payload // empty' "$dir/diagnostic.json" > "$dir/example.json" &&
  agentlint check --event PreToolUse --adapter codex < "$dir/example.json"
```

Compare the decision and rule IDs with the original before sharing an
example. The checker inspects the sample as data. Never execute the embedded
shell text. A successful process exit can still carry a JSON denial.

New session recordings and AgentChute event summaries likewise omit raw Bash
arguments, prompt text, file paths, search queries, URLs and task descriptions.
Existing recordings made by older versions are **not** rewritten. Review or
delete old files with `agentlint recordings list` and `agentlint recordings clear`.

## Read-only infrastructure checks

Read-only cloud detection accepts only simple allowlisted `gcloud` and `aws`
inspection forms, including literal `env NAME=value` wrappers. PostgreSQL
inspection through `psql -c` or a repository-local `psql -f` file is exempted
from production targeting only when the script explicitly starts with
`BEGIN READ ONLY`, contains only SELECT/SHOW/EXPLAIN SELECT statements, and
ends with COMMIT or ROLLBACK. Unknown syntax remains checked.

See [Configuration](configuration.md#shell-commands) for shell interpretation,
or [Fix a false positive](guides/fix-a-false-positive.md) for a narrow adjustment.
