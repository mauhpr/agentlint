---
description: Understand local execution, the offline requirement for project checks, and how to keep existing protections.
---

# Local execution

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

## Local snapshots

AgentLint 3.0.1 can use operator-maintained JSON files without an account.
Set `AGENTLINT_LOCAL_FEEDS_DIR` to the absolute path of a trusted directory
outside the checkout, then restart the host so the hook inherits it.
A project cannot select a snapshot directory in its configuration.
Keep the files read-only for the coding agent. Verify their source and date,
then replace them atomically when you update them.

For example, create `compromised-packages.json` with this content.

```json
{"packages": ["example-unapproved-package"]}
```

With the universal pack active, ask for a preview. This evaluates the proposed
command without installing a package.

```sh
export AGENTLINT_LOCAL_FEEDS_DIR="$HOME/.config/agentlint/snapshots"
printf '%s\n' '{"tool_name":"Bash","tool_input":{"command":"npm install example-unapproved-package"}}' | \
  agentlint check --adapter claude --event PreToolUse --format decision --project-dir .
```

The decision should include `no-compromised-dependency` and exit with code 1.
Each file holds one UTF-8 JSON object of at most 10 MiB.

| Filename | Contents |
| --- | --- |
| `compromised-packages.json` | `packages` lists lowercase package names. |
| `blocked-domains.json` | `domains` lists hostnames. A hostname matches every port. A `host:port` entry matches only that port, including implicit HTTP and HTTPS defaults. Credentials, case and a final DNS dot do not affect hostname matching. |
| `malicious-urls.json` | `urls` lists full URL prefixes. The rule normalizes default ports and omits credentials, paths and queries from diagnostics. |
| `secret-patterns.json` | `patterns` lists up to 500 trusted Python regular expressions with `id` and `regex`. Optional `severity` accepts `CRITICAL`, `HIGH` (default), `MEDIUM`, `LOW` or `INFO`. Critical and high matches take priority within the five displayed findings. |
| `compromised-actions.json` | `actions` lists records with `repo` and `vulnerable_versions`. |
| `ghsa-vulns.json` | `records` lists advisories with `ecosystem`, `package` and `vulnerable_versions`. Both the import and pinned-install checks read this file. |
| `nvd-cves.json` | `records` lists CVEs with `cve_id`, `severity` and `metadata.cpe_matches`. Use complete CPE 2.3 strings or legacy CPE URIs with a vendor, product and version. The rule checks exact version matches. |
| `team-budget-status.json` | Supply `status` as `ok`, `warning` or `over`, or a nonnegative numeric `percent_used`. |

For a range below 2.0.0, use `"vulnerable_versions": [{"events":[{"introduced":"0"},{"fixed":"2.0.0"}]}]`.
Each `events` array describes a single interval. Use an inclusive `introduced`
bound, an exclusive `fixed` or inclusive `last_affected` bound, or a lower
bound followed by an upper bound. Use separate ranges for disjoint intervals.
Supply versions as strings understood by Python's `packaging.version.Version`.
For example, `2.0.0-rc.1` precedes `2.0.0`. Optional summaries must be text or null.

For a multi-file patch, AgentLint reads each needed snapshot once and checks
it again on the next request. Review trusted patterns for performance.
Confirm the exact dependency and
locked version before acting on an advisory. You own snapshot freshness and
completeness. AgentLint never downloads or refreshes these files.

An absent file falls back to an existing paired cache if available. Without
either source the rule adds no coverage. An unreadable or malformed explicit
file reports unknown certainty. A blocking check denies the proposal and an
optional advisory reports incomplete coverage. An independent denial takes priority.

## Upgrading from releases with cloud delivery

The upload and refresh companion was removed in 3.0.1. Hooks and the plugin
have operated locally since 2.20. Follow the [legacy migration guide](agentchute.md)
to inspect retained data before removing old settings.
