# Security Policy

## Supported versions

Security fixes ship on the latest minor release. Run `agentlint update` for
installer instructions and review the [migration guide](docs/offline.md).

## Reporting a vulnerability

**Do not open a public GitHub issue.**

Use GitHub private vulnerability reporting (the repository's **Security** tab →
**Report a vulnerability**), or email **mauricio_perez_r@hotmail.com** with the
subject prefix `[SECURITY][AgentLint]`. Include:

- a description of the vulnerability;
- steps to reproduce, including the agent, the exact tool call or command, and
  your AgentLint version (`agentlint --version`);
- the impact you expect.

Do not include real credentials in the report. Redact paths and secrets.

## Response timeline

- **Acknowledgment**: within 48 hours.
- **Initial assessment**: within 1 week.
- **Fix or mitigation**: as soon as practical, depending on severity.

We will coordinate disclosure with you and credit you in the release notes
unless you prefer otherwise.

## Scope

AgentLint is a guardrail that inspects tool calls from AI coding agents through
their hook systems. Examples of what we treat as vulnerabilities:

- **Bypass of an ERROR rule**: a command or file write that an ERROR rule is
  documented to block, but which AgentLint allows (for example through quoting,
  shell parsing, path handling, or an adapter's payload shape).
- **Bypass of required rules or approvals**: disabling or exempting a required
  workspace rule or locked organization rule, or an agent creating or widening
  an approval.
- **Credential leakage**: secrets or file contents written to logs, session
  state, local recordings or diagnostic bundles outside their documented scope.
- **Unexpected transmission** by the engine or plugin, or an external check
  started without the required network restrictions.
- **Code execution from hook input**: a hook payload, config file or hook file
  that makes AgentLint execute code or commands it should not.
- **Unsafe hook installation**: `setup`, `onboard` or `doctor --fix` writing
  hook or config files that weaken the agent's existing security settings.

## What AgentLint is not

AgentLint is not a sandbox. It only sees what the agent sends to its hooks, and
it cannot stop actions that never pass through a hook: commands the agent's
platform does not report, programs that a permitted command starts, or agents
running without hooks installed. Rules are pattern- and parser-based and can be
evaded; treat AgentLint as one layer alongside OS permissions, scoped
credentials, branch protection and review. Missed detections that are not a
documented guarantee are bugs, not vulnerabilities; report them as normal
issues.

The `security` pack applies stricter checks to shell writes and potential
network exfiltration. It can be enabled explicitly or through `AGENTS.md`
detection. Inspect the effective packs with `agentlint status`. When adding
an explicit list, include the stack packs you still need. For a Python
project this could be

```yaml
packs: [python, security]
```

See [docs/rules.md](docs/rules.md) for what each rule covers.
