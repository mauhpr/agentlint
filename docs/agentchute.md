---
description: Inspect retained AgentChute policies, event queues and shell settings locally.
---

# Migrating from AgentChute

AgentLint 3.0.1 removed the manual delivery companion. Current installations
use [local execution](offline.md). Old commands that would have sent data
exit with an error and direct you to `agentlint policy status`.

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

Native pre-tool hooks, portable decisions, embedded checks and CI require
readable regular policy files. A missing optional cache is fine. A dangling
link, unreadable cache, duplicate rule ID or unsupported active rule source
prevents verification. The native hook denies the request with unknown
certainty. Run `agentlint policy explain` and `agentlint doctor`, then restore
the trusted cache or install the required pack locally before retrying.
Use a list of
objects for `required_packs`. Give each local distribution a nonempty
`name`. A legacy `cloud_feed` or AgentChute-managed entry may use its
`id` instead. These entries never trigger an installation or network call.

## Preserving local protections

Existing paired snapshots stay readable. Legacy cache cleanup leaves the
active snapshot directory alone, including when its path is a symbolic link. Before removing a legacy credential,
copy the snapshots you still need to a trusted directory and follow the
[local snapshot instructions](offline.md#local-snapshots). Check their source,
format and date. Recheck your policy and a representative denied action without
the credential. Cached declarative rules remain independent of pairing.

## Retiring queued events and settings

Inspect the queue before retiring it. `agentlint queue inspect --last 5`
shows summaries without session keys, commands or content. An unreadable file
or invalid cursor makes the pending count unknown. A record longer than
1,000,000 characters, including the line ending, also stops inspection. Preserve a copy and resolve
the error before proceeding. `agentlint queue discard-pending` asks for
confirmation and rechecks the pending content before advancing the local
cursor. It keeps the original events.

Use `agentlint env doctor` to check the shell profile and credential file.
`agentlint env remove` removes complete managed blocks from a regular profile.
It leaves unrelated text intact. Review incomplete markers, custom lines or
linked profiles manually. Restart the host after changing environment variables.
These commands leave credential files, cached policy and backups on disk.

## Running project code

See [offline restrictions](offline.md#running-project-code) for trusted project checks.

## What is sent

AgentLint has no delivery client. The host that invokes a hook receives its result.
