# CLI reference

Generated from the command definitions by `scripts/gen_docs.py`; do not edit by hand.
Run `agentlint <command> --help` for the same text in your terminal.

## Commands

- [`agentlint agentchute`](#agentlint-agentchute) — Inspect retained queue and cached policy data.
- [`agentlint agentchute policy`](#agentlint-agentchute-policy) — Show cached AgentChute org policy.
- [`agentlint agentchute status`](#agentlint-agentchute-status) — Show local AgentChute queue and policy status.
- [`agentlint approve`](#agentlint-approve) — Typed, expiring approvals issued by a human (docs/approvals-and-evidence.md).
- [`agentlint approve grant`](#agentlint-approve-grant) — Approve one ACTION_CLASS for this repository until the TTL expires.
- [`agentlint approve list`](#agentlint-approve-list) — List active approvals.
- [`agentlint approve revoke`](#agentlint-approve-revoke) — Revoke an approval before it expires.
- [`agentlint check`](#agentlint-check) — Evaluate rules against a tool call from stdin.
- [`agentlint check-patch`](#agentlint-check-patch) — Preview an apply_patch payload against the same validator and rules as the hook.
- [`agentlint ci`](#agentlint-ci) — Scan changed files and report violations for CI pipelines.
- [`agentlint ci-setup`](#agentlint-ci-setup) — Generate CI configuration for AgentLint.
- [`agentlint doctor`](#agentlint-doctor) — Diagnose local configuration and optionally repair it with --fix.
- [`agentlint env`](#agentlint-env) — Inspect or remove legacy AgentChute settings.
- [`agentlint env doctor`](#agentlint-env-doctor) — Check whether AgentChute env vars are available in this shell/profile.
- [`agentlint env remove`](#agentlint-env-remove) — Remove the managed AgentChute env block from the shell profile.
- [`agentlint env show`](#agentlint-env-show) — Report only the presence of legacy credentials.
- [`agentlint evidence`](#agentlint-evidence) — Show verification evidence (test runs, reviews, verified deploys) for this repo.
- [`agentlint feedback`](#agentlint-feedback) — Label a local intervention by ID.
- [`agentlint impact`](#agentlint-impact) — Preview changed components, remaining proof and expected CI without starting jobs.
- [`agentlint import-agents-md`](#agentlint-import-agents-md) — Import conventions from AGENTS.md into AgentLint config.
- [`agentlint init`](#agentlint-init) — Initialize AgentLint config in the project.
- [`agentlint list-rules`](#agentlint-list-rules) — List all available rules.
- [`agentlint observe`](#agentlint-observe) — Passively record native lifecycle state.
- [`agentlint onboard`](#agentlint-onboard) — Create a local configuration, install hooks and run a smoke test.
- [`agentlint policy`](#agentlint-policy) — Inspect the cached workspace policy.
- [`agentlint policy explain`](#agentlint-policy-explain) — Explain effective cached policy behavior.
- [`agentlint policy status`](#agentlint-policy-status) — Show local policy cache status.
- [`agentlint queue`](#agentlint-queue) — Inspect or retire legacy AgentChute queue data locally.
- [`agentlint queue discard-pending`](#agentlint-queue-discard-pending) — Mark pending AgentChute events delivered without uploading them.
- [`agentlint queue inspect`](#agentlint-queue-inspect) — Show privacy-safe queued event summaries.
- [`agentlint queue status`](#agentlint-queue-status) — Show local AgentChute queue status.
- [`agentlint recordings`](#agentlint-recordings) — Manage session recordings.
- [`agentlint recordings clear`](#agentlint-recordings-clear) — Delete recording files.
- [`agentlint recordings list`](#agentlint-recordings-list) — Show all recordings (session key, date, event count).
- [`agentlint recordings show`](#agentlint-recordings-show) — Print formatted timeline for a session.
- [`agentlint recordings stats`](#agentlint-recordings-stats) — Aggregate insights: top tools, top rules fired, patterns.
- [`agentlint report`](#agentlint-report) — Generate session summary report (for Stop event).
- [`agentlint setup`](#agentlint-setup) — Install AgentLint hooks into agent settings.
- [`agentlint setup-agent`](#agentlint-setup-agent) — Detect and add AgentLint hooks for coding agents.
- [`agentlint status`](#agentlint-status) — Show hook coverage, effective policy and local verification status.
- [`agentlint suppress`](#agentlint-suppress) — Suppress a warning rule for the rest of the session.
- [`agentlint test`](#agentlint-test) — Evaluate a synthetic risky write without executing the tool.
- [`agentlint test-policy`](#agentlint-test-policy) — Simulate a cached policy against a named fixture without running the command.
- [`agentlint trial`](#agentlint-trial) — Keep a private PR scorecard in the local cache.
- [`agentlint trial label`](#agentlint-trial-label) — Classify one finding.
- [`agentlint trial record`](#agentlint-trial-record) — Record a reviewed PR revision once, including zero counts.
- [`agentlint trial report`](#agentlint-trial-report) — Review individual outcomes and compare the first five PRs with the next five.
- [`agentlint uninstall`](#agentlint-uninstall) — Remove AgentLint hooks from agent settings.
- [`agentlint update`](#agentlint-update) — Print the installer command for a manual update.
- [`agentlint verify`](#agentlint-verify) — Run one explicitly supplied suite without a shell and record its outcome.

## agentlint agentchute

```text
Usage: agentlint agentchute [OPTIONS] COMMAND [ARGS]...

  Inspect retained queue and cached policy data.

Options:
  --help  Show this message and exit.

Commands:
  policy  Show cached AgentChute org policy.
  status  Show local AgentChute queue and policy status.
```

## agentlint agentchute policy

```text
Usage: agentlint agentchute policy [OPTIONS]

  Show cached AgentChute org policy.

Options:
  --format [text|json]
  --help                Show this message and exit.
```

## agentlint agentchute status

```text
Usage: agentlint agentchute status [OPTIONS]

  Show local AgentChute queue and policy status.

Options:
  --help  Show this message and exit.
```

## agentlint approve

```text
Usage: agentlint approve [OPTIONS] COMMAND [ARGS]...

  Typed, expiring approvals issued by a human (docs/approvals-and-evidence.md).

Options:
  --help  Show this message and exit.

Commands:
  grant   Approve one ACTION_CLASS for this repository until the TTL expires.
  list    List active approvals.
  revoke  Revoke an approval before it expires.
```

## agentlint approve grant

```text
Usage: agentlint approve grant [OPTIONS] ACTION_CLASS

  Approve one ACTION_CLASS for this repository until the TTL expires.

Options:
  --reason TEXT              Why this is approved (recorded)  [required]
  --ttl TEXT                 Lifetime, e.g. 30m, 2h (max 24h)  [default: 1h]
  --operation TEXT           Restrict to one exact literal command
  --project-dir TEXT         Repository the approval is bound to
  --max-bytes INTEGER RANGE  Explicit source size ceiling for a cloud-upload grant
                             [x>=1]
  --file-path TEXT           Exact absolute source file for a secret-finding
  --finding-id TEXT          Exact redacted finding fingerprint
  --rule-id TEXT             Exact secret detector for a secret-finding
  --help                     Show this message and exit.
```

## agentlint approve list

```text
Usage: agentlint approve list [OPTIONS]

  List active approvals.

Options:
  --json  Emit JSON
  --help  Show this message and exit.
```

## agentlint approve revoke

```text
Usage: agentlint approve revoke [OPTIONS] GRANT_ID

  Revoke an approval before it expires.

Options:
  --help  Show this message and exit.
```

## agentlint check

```text
Usage: agentlint check [OPTIONS]

  Evaluate rules against a tool call from stdin.

Options:
  --event TEXT                    Hook event type (e.g. PreToolUse, PostToolUse,
                                  UserPromptSubmit)  [required]
  --project-dir TEXT              Project directory
  --adapter TEXT                  Agent adapter (claude, codex, cursor, gemini,
                                  continue, kimi, grok, generic, ...). Auto-detected if
                                  not set.
  --format [claude_hooks|cursor_hooks|decision]
                                  Native hook override or versioned JSON for a pre-tool
                                  decision.
  --diagnostic-bundle PATH        Write a sanitized hook diagnostic JSON file
  --replay-sample                 Include a synthetic shell example in --diagnostic-
                                  bundle when supported
  --help                          Show this message and exit.
```

## agentlint check-patch

```text
Usage: agentlint check-patch [OPTIONS] [PATCH_FILE]

  Preview an apply_patch payload against the same validator and rules as the hook.

  Never applies the patch or updates the session. Using a matching human approval writes
  a local audit record. Trusted project checks may have side effects. Exit 1 for denial
  or 2 for incomplete analysis.

Options:
  --project-dir TEXT  Project directory (patch paths must stay inside)
  --cwd TEXT          Patch directory, relative to the project root
  --json              Emit machine-readable JSON
  --help              Show this message and exit.
```

## agentlint ci

```text
Usage: agentlint ci [OPTIONS]

  Scan changed files and report violations for CI pipelines.

Options:
  --diff TEXT                     Git revision or range (e.g., origin/main...HEAD)
  --staged                        Scan only the Git index against HEAD
  --show-existing                 Expand unchanged findings in text output
  --show-all                      Expand unchanged findings and repeated size warnings
  --session-id TEXT               Show checkout findings relative to a host session.
  --last                          Use the latest session in this worktree as checkout
                                  context.
  --adapter [claude|cursor|kimi|grok|gemini|codex|continue|openai|mcp|generic]
                                  Disambiguate a host session ID.
  --stack-parent REF              Include review scope and compare explicit intermediate
                                  PR tips, in base-to-tip order.
  --rule-coverage                 Show completed and skipped quality checks by file
                                  suffix
  --review-scope                  Summarize a PR against its immediate target using
                                  --diff TARGET...HEAD
  --require-complete              Fail CI on incomplete analysis or external checks
  --project-dir TEXT              Project directory
  --format [text|json]
  --help                          Show this message and exit.
```

## agentlint ci-setup

```text
Usage: agentlint ci-setup [OPTIONS] [PROVIDER]

  Generate CI configuration for AgentLint.

Options:
  --project-dir TEXT  Project directory
  --dry-run           Print workflow instead of writing it
  --help              Show this message and exit.
```

## agentlint doctor

```text
Usage: agentlint doctor [OPTIONS]

  Diagnose local configuration and optionally repair it with --fix.

Options:
  --project-dir TEXT  Project directory
  --fix               Repair common issues automatically
  --help              Show this message and exit.
```

## agentlint env

```text
Usage: agentlint env [OPTIONS] COMMAND [ARGS]...

  Inspect or remove legacy AgentChute settings.

Options:
  --help  Show this message and exit.

Commands:
  doctor  Check whether AgentChute env vars are available in this shell/profile.
  remove  Remove the managed AgentChute env block from the shell profile.
  show    Report only the presence of legacy credentials.
```

## agentlint env doctor

```text
Usage: agentlint env doctor [OPTIONS]

  Check whether AgentChute env vars are available in this shell/profile.

Options:
  --help  Show this message and exit.
```

## agentlint env remove

```text
Usage: agentlint env remove [OPTIONS]

  Remove the managed AgentChute env block from the shell profile.

Options:
  --profile TEXT  Shell profile to update
  --help          Show this message and exit.
```

## agentlint env show

```text
Usage: agentlint env show [OPTIONS]

  Report only the presence of legacy credentials.

Options:
  --help  Show this message and exit.
```

## agentlint evidence

```text
Usage: agentlint evidence [OPTIONS]

  Show verification evidence (test runs, reviews, verified deploys) for this repo.

Options:
  --project-dir TEXT              Repository to show evidence for
  --json                          Emit JSON
  --session-id TEXT               Limit outcomes and receipts to this session
  --adapter [claude|cursor|kimi|grok|gemini|codex|continue|openai|mcp|generic]
                                  Select the adapter for --session-id.
  --command TEXT                  With --explain, inspect a test command without running
                                  it.
  --explain                       Explain each exact suite, including on a clean commit.
  --help                          Show this message and exit.
```

## agentlint feedback

```text
Usage: agentlint feedback [OPTIONS] IDENTIFIER

  Label a local intervention by ID. This never changes policy or grants approval.

Options:
  --outcome [unreviewed|prevented|applied|false-positive|useful]
                                  [required]
  --seconds INTEGER RANGE         Additional handling time, excluding hook time.  [x>=0]
  --last                          Use the latest session in this worktree.
  --session-id TEXT               Select a host session in this worktree.
  --adapter [claude|cursor|kimi|grok|gemini|codex|continue|openai|mcp|generic]
  --project-dir TEXT              Project directory
  --help                          Show this message and exit.
```

## agentlint impact

```text
Usage: agentlint impact [OPTIONS]

  Preview changed components, remaining proof and expected CI without starting jobs.

Options:
  --project-dir TEXT              Repository root.
  --diff TEXT                     Committed PR comparison BASE...TIP. Defaults to local
                                  edits.
  --staged                        Use only the Git index.
  --stack-parent TEXT             Intermediate commit, oldest first.
  --forecast FILENAME             Repository selector JSON or - for stdin.
  --ci-report FILENAME            AgentLint ci --review-scope JSON.
  --jobs FILENAME                 Completed workflow jobs JSON including all attempts.
  --draft                         Compare the imported jobs with the draft selection.
  --diagnosed INTEGER RANGE       Timed-out job ID investigated before retrying.  [x>=1]
  --session-id TEXT               Restrict proof and agent attribution to this session.
  --adapter [claude|cursor|kimi|grok|gemini|codex|continue|openai|mcp|generic]
                                  Select the adapter for --session-id.
  --agent-id TEXT                 Identify this agent's observed edits. Proof remains
                                  session-wide.
  --worktrees                     Look for overlapping edits in linked worktrees.
  --json
  --help                          Show this message and exit.
```

## agentlint import-agents-md

```text
Usage: agentlint import-agents-md [OPTIONS]

  Import conventions from AGENTS.md into AgentLint config.

Options:
  --project-dir TEXT  Project directory
  --dry-run           Preview config without writing
  --merge             Merge with existing agentlint.yml
  --help              Show this message and exit.
```

## agentlint init

```text
Usage: agentlint init [OPTIONS]

  Initialize AgentLint config in the project.

Options:
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint list-rules

```text
Usage: agentlint list-rules [OPTIONS]

  List all available rules.

Options:
  --pack TEXT         Filter rules by pack name
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint observe

```text
Usage: agentlint observe [OPTIONS]

  Passively record native lifecycle state. Never decide an approval.

Options:
  --event TEXT        [required]
  --adapter TEXT      Supported adapter name  [required]
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint onboard

```text
Usage: agentlint onboard [OPTIONS]

  Create a local configuration, install hooks and run a smoke test.

Options:
  --project-dir TEXT  Project directory
  --platform TEXT     Coding agent to configure. Repeat or use comma list. Use auto/all.
  --dry-run           Show actions without writing files
  --help              Show this message and exit.
```

## agentlint policy

```text
Usage: agentlint policy [OPTIONS] COMMAND [ARGS]...

  Inspect the cached workspace policy.

Options:
  --help  Show this message and exit.

Commands:
  explain  Explain effective cached policy behavior.
  status   Show local policy cache status.
```

## agentlint policy explain

```text
Usage: agentlint policy explain [OPTIONS]

  Explain effective cached policy behavior.

Options:
  --format [text|json]
  --help                Show this message and exit.
```

## agentlint policy status

```text
Usage: agentlint policy status [OPTIONS]

  Show local policy cache status.

Options:
  --help  Show this message and exit.
```

## agentlint queue

```text
Usage: agentlint queue [OPTIONS] COMMAND [ARGS]...

  Inspect or retire legacy AgentChute queue data locally.

Options:
  --help  Show this message and exit.

Commands:
  discard-pending  Mark pending AgentChute events delivered without uploading them.
  inspect          Show privacy-safe queued event summaries.
  status           Show local AgentChute queue status.
```

## agentlint queue discard-pending

```text
Usage: agentlint queue discard-pending [OPTIONS]

  Mark pending AgentChute events delivered without uploading them.

Options:
  --yes   Skip confirmation
  --help  Show this message and exit.
```

## agentlint queue inspect

```text
Usage: agentlint queue inspect [OPTIONS]

  Show privacy-safe queued event summaries.

Options:
  --last INTEGER  Show the last N queued events
  --help          Show this message and exit.
```

## agentlint queue status

```text
Usage: agentlint queue status [OPTIONS]

  Show local AgentChute queue status.

Options:
  --help  Show this message and exit.
```

## agentlint recordings

```text
Usage: agentlint recordings [OPTIONS] COMMAND [ARGS]...

  Manage session recordings.

Options:
  --help  Show this message and exit.

Commands:
  clear  Delete recording files.
  list   Show all recordings (session key, date, event count).
  show   Print formatted timeline for a session.
  stats  Aggregate insights: top tools, top rules fired, patterns.
```

## agentlint recordings clear

```text
Usage: agentlint recordings clear [OPTIONS]

  Delete recording files.

Options:
  --older-than INTEGER  Only delete recordings older than N days
  --yes                 Confirm the action without prompting.
  --help                Show this message and exit.
```

## agentlint recordings list

```text
Usage: agentlint recordings list [OPTIONS]

  Show all recordings (session key, date, event count).

Options:
  --help  Show this message and exit.
```

## agentlint recordings show

```text
Usage: agentlint recordings show [OPTIONS] KEY

  Print formatted timeline for a session.

Options:
  --violations-only  Only show events with violations
  --help             Show this message and exit.
```

## agentlint recordings stats

```text
Usage: agentlint recordings stats [OPTIONS]

  Aggregate insights: top tools, top rules fired, patterns.

Options:
  --last INTEGER  Only include last N sessions
  --help          Show this message and exit.
```

## agentlint report

```text
Usage: agentlint report [OPTIONS]

  Generate session summary report (for Stop event).

Options:
  --project-dir TEXT    Project directory
  --summary             Show cumulative session summary dashboard
  --last                With --summary, show the latest session in this worktree.
  --session-id TEXT     With --summary, select a host session in this worktree.
  --format [text|json]  Output format (only applies with --summary)
  --adapter TEXT        Agent adapter (claude, codex, cursor, gemini, continue, kimi,
                        grok, generic, ...). Auto-detected if not set.
  --help                Show this message and exit.
```

## agentlint setup

```text
Usage: agentlint setup [OPTIONS] [PLATFORM]

  Install AgentLint hooks into agent settings.

Options:
  --global            Install to user settings
  --project           Install to project settings (default)
  --project-dir TEXT  Project directory
  --dry-run           Show what would be written without modifying files
  --help              Show this message and exit.
```

## agentlint setup-agent

```text
Usage: agentlint setup-agent [OPTIONS]

  Detect and add AgentLint hooks for coding agents.

Options:
  --project-dir TEXT  Project directory
  --platform TEXT     Agent to add. Defaults to detected agents.
  --all               Install hooks for all supported coding agents
  --yes               Install without confirmation
  --help              Show this message and exit.
```

## agentlint status

```text
Usage: agentlint status [OPTIONS]

  Show hook coverage, effective policy and local verification status.

Options:
  --project-dir TEXT              Project directory
  --json                          Emit machine-readable JSON
  --history                       Show detailed passive host observation history
  --limit INTEGER RANGE           [default: 100; 1<=x<=1000]
  --offset INTEGER RANGE          History page offset  [x>=0]
  --session-id TEXT               Filter observations to one requesting session
  --conversation TEXT             Alias for --session-id
  --platform TEXT                 Filter observations to one host platform
  --summary                       Compact status and recent host observations
  --section [activity|agents|policy|cloud|local_protections]
                                  Include only these JSON sections (repeatable; requires
                                  --json)
  --diagnostics                   Include full setup, policy and queue diagnostics
  --help                          Show this message and exit.
```

## agentlint suppress

```text
Usage: agentlint suppress [OPTIONS] [RULE_ID]

  Suppress a warning rule for the rest of the session.

Options:
  --list         Show suppressed rules
  --clear        Clear all suppressions
  --remove TEXT  Remove a single suppression
  --help         Show this message and exit.
```

## agentlint test

```text
Usage: agentlint test [OPTIONS]

  Evaluate a synthetic risky write without executing the tool.

Options:
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint test-policy

```text
Usage: agentlint test-policy [OPTIONS] TEMPLATE

  Simulate a cached policy against a named fixture without running the command.

Options:
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint trial

```text
Usage: agentlint trial [OPTIONS] COMMAND [ARGS]...

  Keep a private PR scorecard in the local cache.

Options:
  --help  Show this message and exit.

Commands:
  label   Classify one finding.
  record  Record a reviewed PR revision once, including zero counts.
  report  Review individual outcomes and compare the first five PRs with the next...
```

## agentlint trial label

```text
Usage: agentlint trial label [OPTIONS] {confirmed-correction|useful-
                             review|noise|unresolved}

  Classify one finding. Only confirmed corrections require a resolution.

Options:
  --project-dir TEXT
  --pr INTEGER RANGE  [x>=1; required]
  --finding TEXT      ID from impact or trial report.  [required]
  --resolved-by TEXT  Full Git commit ID of the resolution.
  --help              Show this message and exit.
```

## agentlint trial record

```text
Usage: agentlint trial record [OPTIONS]

  Record a reviewed PR revision once, including zero counts.

Options:
  --project-dir TEXT
  --pr INTEGER RANGE              [x>=1; required]
  --impact FILENAME               Saved pre-push impact JSON.  [required]
  --jobs FILENAME                 Complete workflow jobs export for this tip.
  --draft                         Score the draft forecast.
  --diagnosed INTEGER RANGE       Timeout job ID investigated before retrying.  [x>=1]
  --review-minutes INTEGER RANGE  [x>=0; required]
  --investigation-minutes INTEGER RANGE
                                  Minutes spent on incorrect findings.  [x>=0; required]
  --incorrect-blocks INTEGER RANGE
                                  [x>=0; required]
  --missed-critical INTEGER RANGE
                                  Sensitive scenarios missing from the policy.  [x>=0]
  --avoided-rerun                 Reviewer confirms an unnecessary rerun was avoided.
  --help                          Show this message and exit.
```

## agentlint trial report

```text
Usage: agentlint trial report [OPTIONS]

  Review individual outcomes and compare the first five PRs with the next five.

Options:
  --project-dir TEXT
  --json
  --help              Show this message and exit.
```

## agentlint uninstall

```text
Usage: agentlint uninstall [OPTIONS] [PLATFORM]

  Remove AgentLint hooks from agent settings.

Options:
  --global            Remove from user settings
  --project           Remove from project settings (default)
  --project-dir TEXT  Project directory
  --help              Show this message and exit.
```

## agentlint update

```text
Usage: agentlint update [OPTIONS]

  Print the installer command for a manual update. AgentLint stays offline.

Options:
  --help  Show this message and exit.
```

## agentlint verify

```text
Usage: agentlint verify [OPTIONS] COMMAND...

  Run one explicitly supplied suite without a shell and record its outcome.

Options:
  --project-dir TEXT  Run at this trusted repository root.
  --help              Show this message and exit.
```
