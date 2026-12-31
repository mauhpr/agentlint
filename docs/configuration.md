# Configuration

AgentLint uses the first project policy it finds, in this order.

1. `agentlint.yml`
2. `agentlint.yaml`
3. `.agentlint.yml`

Run `agentlint status` from the project root before changing settings. Edit the
active file. The loader does not combine these three files. A separate
[workspace policy](#workspace-policy) can also supply settings.

## Creating a policy

You can use the defaults without a project file. For a new project,
`agentlint init` saves the packs detected at that moment. The list stays fixed
until you edit or remove `packs`. For ongoing detection, use the example below.

Project hook setup and `agentlint onboard` keep existing project policies.
On a fresh project they create the same file as `init`. Use `--dry-run`
to preview the hook changes. User-scope `setup --global` only installs user
settings. The generic, MCP and OpenAI adapters print instructions.

> **Using 3.0.1?** Skip `init` in an existing project. It can overwrite
> `agentlint.yml`. Even user-scope or instructions-only setup can create
> that file and take precedence over an alternate filename. Check all three
> names before setup. If a previously enabled pack disappears, compare
> the files with version control and restore the intended policy before
> trusting the result. Run `agentlint status` and `agentlint test` again.

Start with stack detection and change only the rules that need tuning:

```yaml
# agentlint.yml
stack: auto
severity: standard

rules:
  max-file-size:
    limit: 400
```

Subsequent checks load configuration again; ordinary policy edits do not require
reinstalling hooks. Run `agentlint status` to see the project and policy layers
in effect, then `agentlint doctor` to check for common mistakes.

For a complete task, use [Fix a false positive](guides/fix-a-false-positive.md),
[Protect main](guides/protect-main.md), [Run linters](guides/run-linters.md), or
[Share a policy](guides/shared-policy.md). This page is the configuration reference;
[Rules](rules.md) explains rule-specific behavior and options.

## Packs

Rules are grouped into packs. `universal` and `quality` are enabled by default;
`exclude_packs` can deliberately remove them.

| Key | Effect |
|-----|--------|
| `packs: [...]` | A nonempty list selects additional packs and disables stack detection. |
| `stack: auto` | Detect packs when `packs` is absent or empty. |
| `exclude_packs: [...]` | Turn a pack off deliberately, including a core pack (`[quality]`). |
| `drift_ignore_packs: [...]` | Don't report the listed packs as [drift](#pack-drift). |

Stack detection enables `python` for `pyproject.toml`/`setup.py`, `frontend` for
`package.json`, `react` when React is a dependency, and `seo` for SSR/SSG
frameworks. An `AGENTS.md` can add packs too (see [AGENTS.md](#agentsmd-import)).
`AGENTS.md` keywords such as `security` or `credentials` can enable the
`security` pack through detection. Enable `autopilot` explicitly.

An explicit pack list is a choice to replace stack detection, not to extend it.
For example, `packs: [python, security]` enables those packs plus the core packs,
but does not automatically add frontend checks when the project also contains
JavaScript. List all intended packs or use per-directory mappings below.

Custom packs work the same way: name the pack in `packs:` and point
`custom_rules_dir` at your rule files. See [Custom rules](custom-rules.md).
`agentlint doctor` reports custom rules whose pack isn't enabled.

### Pack drift

When `packs:` is explicit, `agentlint status` and `agentlint doctor` compare it
with the repository (a bounded scan that skips dependency folders, nested
repositories and worktrees) and report packs the code calls for but the
configuration omits — for example a "Python-only" config in a repository that
contains `ui/package.json` and React components. Nothing is changed for you.
Add the pack, enable it for that directory with [`projects`](#monorepos), or
list it under `drift_ignore_packs`. Workspace baselines are not checked for
drift.

Drift reports name uncovered paths and respect the effective longest-prefix
`projects:` mapping. SEO drift requires page/route evidence under an SSR/SSG
project; a package manifest alone is not evidence that SEO checks are needed.

## Severity

`severity` changes how findings are reported:

| Mode | Effect |
|------|--------|
| `standard` | As each rule defines (default). |
| `strict` | WARNING becomes ERROR, INFO becomes WARNING. |
| `relaxed` | WARNING becomes INFO. |

An ERROR can block a proposed action when the integration provides a pre-tool
enforcement hook. Post-tool findings cannot undo an action, and MCP checks are
advisory. Warnings and info provide feedback; see the [integration guides](README.md#agents)
for each agent's delivery mechanism. Required workspace and organization rules
retain their own severity rather than following this setting.

## Rules

Each key under `rules:` is a rule ID. `enabled: false` turns a rule off; other
keys are rule options (see [Rules](rules.md)).

```yaml
rules:
  no-todo-left:
    enabled: false
  max-file-size:
    limit: 300
  drift-detector:
    threshold: 5
```

Keys placed directly under `rules:` are defaults for every rule that reads them;
a per-rule value overrides the default (lists are replaced, not merged):

```yaml
rules:
  strict_mode: true
  allow_paths: ["*.log"]
  no-secrets:
    strict_mode: false
```

## Exempting files

```yaml
rules:
  ignore_paths:                # skip every rule for these files
    - "**/generated/**"
  max-file-size:
    allow_paths: ["**/legacy_*.py"]   # skip one rule for these files
  no-unnecessary-async:
    ignore_paths: ["app/api/*_routes.py"]
    reason: "FastAPI route consistency"
```

Patterns use `fnmatch` globs and match the full path, the project-relative path
or the file name.

Inside a file:

```python
# agentlint:ignore-file
# agentlint:ignore max-file-size reason="generated parser"
# agentlint:ignore-next-line
```

These directives can suppress optional warnings and errors. Neither inline
directives nor session preferences can silence [required workspace
rules](#workspace-policy) or [locked cached policy rules](offline.md).
A `reason="..."` appears in the session summary (`agentlint report --summary`).

`no-destructive-commands` and `no-bash-file-write` treat `/tmp/`,
`/var/folders/` and `/private/tmp/` as scratch space. Add prefixes with
`safe_path_prefixes` (values containing `$TMPDIR` are expanded).

## Shell commands

AgentLint splits shell commands joined by `&&`, `||`, `;`, `|`, `&` or newlines
into operations and classifies each one:

- **display** — `echo`, `printf`;
- **read-only** — `grep`, `rg`, `cat`, `ls`, `git status/log/diff/show`,
  `gh pr view/list`, `find` without actions, `sed` without `-i`, and a short list
  of cloud and `psql` read commands;
- **state-changing** — everything else.

Operation guards only look at state-changing operations, so
`grep "rm -rf" build.log` is not a destructive command, and
`git push -u origin feat && gh pr create --base main` is not a push to `main`.

Anything AgentLint can't model exactly — `$(...)` and backticks, subshells,
heredocs, unterminated quotes, or data piped into an interpreter (`| bash`,
`| xargs`, `| ssh`) — is checked against the original text, as before.
Credential, file-write, custom and organization rules always see the original
command.

### Allowing specific operations

Use `allow_operations` to allow one kind of operation for a rule. It applies to
the matching operation only; other operations in the same command are still
checked.

```yaml
rules:
  no-destructive-commands:
    allow_operations:
      - binary: rm
        args_prefix: ["-rf", "build"]   # rm -rf build...
      - binary: rm
        args_regex: '-rf dist/\S+'       # full match against the arguments
```

`allow_patterns` (regular expressions over the whole command) still work, but
exempt the entire command when they match; `agentlint doctor` points them out.
Required rules ignore both.

## Exceptions

An exception allows one exact command for one rule in one repository, for at
most seven days. Use an [approval](approvals-and-evidence.md#approvals)
for a class of actions.

This example has expired intentionally. Use the repository's absolute path
and the approved UTC window. Keep the quotes around both timestamps so the
YAML loader reads them as strings.

```yaml
exceptions:
  - id: ticket-123
    rule_id: no-push-to-main
    repository: /absolute/path/to/repository
    operation: git push origin main
    created_at: "2026-10-03T10:00:00Z"
    expires_at: "2026-10-03T12:00:00Z"
    reason: Approved maintenance window
```

Only literal simple commands qualify (no pipes, expansions or compound
commands). Required and organization rules can't be excepted. Each use is
recorded first in `~/.cache/agentlint/exception-audit.jsonl` (a SHA-256 of the
command, not the command); if that write fails, the rule still blocks.

## Repeated warnings

Hide a warning rule for the rest of a session with `agentlint suppress <rule>`
(`--list`, `--remove`, `--clear`), or automatically after N consecutive fires:

```yaml
rules:
  no-dead-imports:
    auto_suppress_after: 2
```

Errors are never suppressed.

### Circuit breaker

If an ERROR rule keeps firing, the circuit breaker lowers it step by step
(`ERROR → WARNING → INFO → off`) so a misfiring rule can't stall a session.
Degraded findings are labelled, a notice explains how to re-enable the rule,
and `agentlint report --summary` shows each rule's history. `no-secrets`,
`no-env-commit`, `no-bash-file-write`, `no-network-exfil`, `no-force-push`,
`package-publish-guard`, `file-scope`, `cicd-pipeline-guard`, required rules and
locked organization rules never degrade. The same protection covers all eight
[security checks backed by local snapshots](offline.md#local-snapshots).
A warning stays a warning unless policy raises its severity.

```yaml
circuit_breaker:
  enabled: true
  degraded_after: 3
  passive_after: 6
  open_after: 10
  reset_after_clean: 5
  reset_after_minutes: 30
  never_degrade: ["my-payment-validator"]
```

Per rule: `rules: {<rule>: {circuit_breaker: {...}}}`.

## Workspace policy

One policy can cover many repositories. Point the agent's environment at it:

```sh
export AGENTLINT_WORKSPACE_CONFIG=/path/to/workspace/agentlint.yml
```

It applies only to projects inside that file's directory and is combined with
each repository's own `agentlint.yml`: packs are added together, mappings merge,
and repository values win for scalars and lists.

```yaml
packs: [security, autopilot]
workspace:
  required_rules: [no-secrets, no-env-commit, no-force-push, cloud-resource-deletion]
```

Required rules stay enabled and retain their native severity even if a repository
disables them, changes severity mode, or uses global or inline ignores. An ERROR
remains blocking on a supported pre-tool hook; requiring a WARNING rule does not
promote it to ERROR. A failure while evaluating a required rule also blocks.
Per-rule path exemptions still apply, so review them as policy decisions.
A missing, invalid or shadowed workspace file fails closed for a project inside
its directory. This is local policy, not a tamper-proof sandbox.

`agentlint status` shows the layers in effect, and each denial names the layer
that made the rule active.

For setup, composition examples, and verification across repositories, follow
[Share a policy across repositories](guides/shared-policy.md).

## Monorepos

`projects` sets packs per directory. The longest matching prefix wins; other
files use the top-level `packs`.

```yaml
projects:
  frontend/:
    packs: [frontend, react]
  backend/api/:
    packs: [python, security]
```

Core packs are added here too. `status` and `list-rules` show the top-level
configuration. Run CLI commands from the root or pass `--project-dir`.

## Evidence and approvals

```yaml
evidence:
  receipts_dirs: [~/.local/state/my-tool/receipts]   # receipts from other tools
  max_age: 24h
```

See [Approvals and evidence](approvals-and-evidence.md). For path-specific
checks and manual reviews, declare [evidence requirements](impact.md#declare-the-checks).

## Local recording and settings

`recording:` controls optional local session recordings. Legacy `agentchute:`
settings cannot enable delivery. Review the [offline requirements](offline.md)
before configuring project commands or Python extensions.

## AGENTS.md import

With automatic detection, [AGENTS.md](https://agents.md/) already supplies
pack hints. To bring rule suggestions into your policy, preview first.

```bash
agentlint import-agents-md --merge --dry-run
```

Review the proposed list of packs and rule settings locally. A preview can
contain private configuration. If you want the merged file, run the command
without `--dry-run`. It keeps existing rule settings, adds missing ones and
writes a fixed pack list. It reserializes YAML, so comments and formatting
can change. To retain comments or automatic detection, copy just the desired
settings by hand. Edit linked policies at their source. Resolve duplicate or
overlapping YAML keys before merging so the rewrite can preserve every setting.

On 3.0.1 use the preview only, especially with an alternate filename.
That version targets `agentlint.yml` even when the active file has another name.

## Environment variables

| Variable | Purpose |
|----------|---------|
| `AGENTLINT_PROJECT_DIR` | Project directory, overriding the agent's |
| `AGENTLINT_WORKSPACE_CONFIG` | [Workspace policy](#workspace-policy) file |
| `AGENTLINT_SESSION_ID` | Session key for state shared between hook calls |
| `AGENTLINT_LOG_LEVEL` | Log level (default `WARNING`) |
| `AGENTLINT_CACHE_DIR` | Session state (default `~/.cache/agentlint/sessions`) |
| `AGENTLINT_HEARTBEAT_DIR` | Hook heartbeats used by `status` |
| `AGENTLINT_RECEIPTS_DIR` | Evidence receipts |
| `AGENTLINT_APPROVALS_FILE`, `AGENTLINT_APPROVAL_AUDIT_FILE` | Approvals and their audit log |
| `AGENTLINT_EXCEPTION_AUDIT_FILE` | Exception audit log |
| `AGENTLINT_RECORDING`, `AGENTLINT_RECORDINGS_DIR` | Local session recordings |
| `AGENTLINT_LOCAL_FEEDS_DIR` | Trusted absolute directory of [local rule snapshots](offline.md#local-snapshots) |
| `AGENTCHUTE_*`, `AGENTLINT_AGENTCHUTE_*`, `AGENTLINT_FEEDS_DIR` | [Legacy settings and local caches](agentchute.md) |

## Complete example

```yaml
severity: standard
packs: [python, security, autopilot]
# exclude_packs: [quality]
# custom_rules_dir: .agentlint/rules/

rules:
  ignore_paths: ["**/generated/**"]
  no-secrets:
    extra_prefixes: ["acme_live_"]
  max-file-size:
    limit: 500
  drift-detector:
    threshold: 15
  token-budget:
    max_tool_invocations: 200
  no-bash-file-write:
    allow_paths: ["*.log"]
  no-network-exfil:
    allowed_hosts: ["internal.example.com"]
  production-guard:
    allowed_projects: ["acme-staging"]
  no-destructive-commands:
    allow_operations:
      - { binary: rm, args_prefix: ["-rf", "build"] }
  cli-integration:
    commands:
      - name: ruff
        on: ["Write", "Edit"]
        glob: "**/*.py"
        command: "ruff check {file.path} --output-format=concise"

projects:
  web/:
    packs: [frontend, react]

evidence:
  max_age: 24h
```
