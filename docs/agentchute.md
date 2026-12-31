---
description: Understand local execution, the offline requirement for project checks, and how to handle legacy AgentChute data.
---

# Local execution and migration

AgentLint 2.20 and later make decisions locally. Hooks, the command line, the
MCP server and the Claude plugin need no account, HTTP service, model, telemetry
or background worker. A repository, environment variable or saved credential
cannot opt you into sending data. The agent or CI service that invokes a hook
receives its result and controls its own logs. Review diagnostics before sharing.

## Running project code

Only enable commands and Python rules you trust. Review configuration and the
executables it selects before running them, especially on pull requests. Install
dependencies separately and use offline tools with pinned versions.

* AgentLint starts external checks, verification commands and Python rule
  imports in a child with direct networking denied. The restriction also
  applies to descendants. Use local fixtures in place of live dependencies.
* On Linux the launcher needs a kernel with seccomp and `libseccomp.so.2`.
  On macOS it needs a working `/usr/bin/sandbox-exec`. Some containers or
  existing sandboxes prohibit nesting. Other systems can still run the built-in
  analysis. If the policy cannot be applied, AgentLint refuses the external
  operation. Inspect the reported reason before counting any verification.
* This boundary restricts direct network access. A trusted check can still
  read files, change the checkout, inherit environment variables or interact
  indirectly with other software. Keep secrets out of the check environment.
  Use a disposable offline machine when that trust is unavailable.
* AgentLint reads local Git objects. Fetch the base and required history
  yourself before running a comparison. Partial clones with missing objects
  can produce incomplete scans.
* For tests that require a service, run them independently in your normal
  environment and supply [evidence](impact.md). AgentLint never executes
  an unrestricted fallback.

## Upgrading from releases with cloud delivery

`agentlint update` now displays the installer command. Review and run the
installer yourself. `onboard` and `doctor --fix` operate locally. Remove
`--online`, `login`, `sync`, `queue flush`, `policy refresh` and
`env install` from automation. Remove obsolete `agentchute:` configuration.
Existing settings cannot start uploads or refresh policy.

```sh
agentlint policy status
agentlint policy explain
agentlint queue status
agentlint queue inspect
```

Locked rules in a valid cache stay active even if the repository excludes
their pack. A rule matching `file_path` or `tool_input.file_path` can use a
project-relative path or the full path. Inline directives and session
preferences cannot hide locked findings. The inspection commands apply the
current project's pack and rule settings to unlocked entries. Per-file
settings can narrow their scope.

Portable decisions, embedded checks and CI require readable regular policy
files. A missing optional cache is fine. A dangling link, unreadable cache
or unsupported active rule source prevents verification. Use a list of
objects for `required_packs`. Give each local distribution a nonempty
`name`. A legacy `cloud_feed` or AgentChute-managed entry may use its
`id` instead. These entries never trigger an installation or network call.

Feed-backed rules use local snapshots when legacy credentials are present. These snapshots can be stale. Without the
data those rules provide no coverage. Confirm policy versions and review any
pending historic queue entries before retiring them. Old queues and credentials
stay on disk until you remove them. An unreadable queue has unknown size.
Inspect file permissions and encoding before retiring any entries. `agentlint env remove` removes the managed
profile block and `agentlint queue discard-pending` retires pending entries
locally. Neither erases all local data.

## What is sent

The engine and plugin have no delivery client. For administrators who choose
to contact an external service, the separate
[manual companion](https://github.com/mauhpr/agentlint/tree/main/integrations/agentchute)
exists only in the source repository. Its instructions describe the destination,
credentials and fields for each operation. It never runs as part of an AgentLint
installation or hook.
