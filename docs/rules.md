---
description: Explore AgentLint's built-in rules, default severities, triggering examples, corrections, and coverage limits.
---

# Rules

AgentLint ships 77 built-in rules in 8 packs. Start with a rule ID from a finding, or choose the behavior you want to check:

| Protect against | Start here | Default behavior |
|-----------------|------------|------------------|
| Credentials in source | [`no-secrets`](#no-secrets), [`no-env-commit`](#no-env-commit) | Block detected patterns and protected environment-file writes |
| Rewriting shared Git history | [`no-force-push`](#no-force-push) | Block plain force pushes explicitly targeting `main` or `master`; other variants differ |
| Accidental data loss | [`no-destructive-commands`](#no-destructive-commands) | Warn on common destructive commands; block listed catastrophic patterns |
| Unreviewed pipeline changes | [`cicd-pipeline-guard`](#cicd-pipeline-guard) | Block matching pipeline-file edits |
| Weakened tests or growing files | [`no-test-weakening`](#no-test-weakening), [`max-file-size`](#max-file-size) | Warn |
| Infrastructure operations | [`production-guard`](#production-guard), [`cloud-resource-deletion`](#cloud-resource-deletion), [`dry-run-required`](#dry-run-required) | Opt-in, experimental `autopilot` pack |

Every rule has a severity:

- **ERROR** blocks the action before it runs (PreToolUse) or is reported as a failure.
- **WARNING** is fed back to the agent as advice; the action proceeds.
- **INFO** appears in the session report.

Some rules emit more than one severity depending on what they find; their sections say so. `severity: strict` in `agentlint.yml` promotes warnings to errors, and `relaxed` demotes them to info.

These are rule defaults. Blocking requires a matching pre-execution hook or a tool guardrail that honors the result. Post-tool findings arrive after execution, and MCP checks are advisory. See [Coverage and limits](coverage.md).

To turn a rule off or tune it, see [Configuration](configuration.md#rules). To exempt one exact command for a limited time, see [exceptions](configuration.md#exceptions); to approve a class of action, see [approvals](approvals-and-evidence.md).

<!-- BEGIN GENERATED: overview (scripts/gen_docs.py) -->
| Pack | Rules | Activation |
|------|-------|------------|
| [universal](#universal) | 24 | Always active |
| [quality](#quality) | 7 | Always active |
| [python](#python) | 6 | Auto: `pyproject.toml` or `setup.py` |
| [frontend](#frontend) | 8 | Auto: `package.json` |
| [react](#react) | 3 | Auto: `react` in `package.json` dependencies |
| [seo](#seo) | 4 | Auto: an SSR/SSG framework in `package.json` (Next.js, Nuxt, Astro, ...) |
| [security](#security) | 7 | Opt-in |
| [autopilot](#autopilot) | 18 | Opt-in, experimental |
| **Total** | **77** | |
<!-- END GENERATED: overview -->

## Universal

Core safety and hygiene rules for any stack. Always active.

<!-- BEGIN GENERATED: pack-universal (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`cicd-pipeline-guard`](#cicd-pipeline-guard) | ERROR | PreToolUse | Blocks edits to CI/CD pipeline files (.github/workflows, Jenkinsfile, etc.) without approval |
| [`cli-integration`](#cli-integration) | WARNING | PostToolUse | Run external CLI tools on file changes and report violations |
| [`dependency-hygiene`](#dependency-hygiene) | WARNING | PreToolUse | Suggests using lockfile-based tools instead of ad-hoc pip/npm install |
| [`drift-detector`](#drift-detector) | WARNING | PreToolUse, PostToolUse, PostToolUseFailure | Warns when many edits happen without running tests |
| [`file-scope`](#file-scope) | ERROR | PreToolUse | Restricts file access based on allow/deny glob patterns |
| [`git-checkpoint`](#git-checkpoint) | INFO | PreToolUse, Stop | Creates a git safety checkpoint before destructive operations |
| [`max-file-size`](#max-file-size) | WARNING | PreToolUse, PostToolUse | Warns before Write/Edit exceeds a line-count limit, with post-write fallback |
| [`no-compromised-dependency`](#no-compromised-dependency) | ERROR | PreToolUse | Blocks install of packages on the AgentChute cloud-curated compromised-packages deny list. Self-degrades to no-op when AgentChute is not configured |
| [`no-debug-artifacts`](#no-debug-artifacts) | WARNING | Stop | Detects leftover debug statements (console.log, print, debugger, breakpoint) |
| [`no-destructive-commands`](#no-destructive-commands) | WARNING | PreToolUse | Warns on destructive commands like rm -rf, DROP TABLE, git reset --hard |
| [`no-env-commit`](#no-env-commit) | ERROR | PreToolUse | Prevents writing to .env files that may contain secrets |
| [`no-force-push`](#no-force-push) | ERROR | PreToolUse | Prevents force-pushing to main or master branches |
| [`no-nvd-critical-cve-install`](#no-nvd-critical-cve-install) | ERROR | PreToolUse | Blocks explicit package installs or container pulls when AgentChute's cached NVD feed has an exact critical CVE CPE product+version match |
| [`no-push-to-main`](#no-push-to-main) | WARNING | PreToolUse | Warns on direct push to main or master branches |
| [`no-secrets`](#no-secrets) | ERROR | PreToolUse | Prevents writing secrets or credentials into source files |
| [`no-skip-hooks`](#no-skip-hooks) | WARNING | PreToolUse | Warns on git commit --no-verify or --no-gpg-sign |
| [`no-test-weakening`](#no-test-weakening) | WARNING | PreToolUse | Warns when tests are skipped, trivialized, or commented out |
| [`no-todo-left`](#no-todo-left) | INFO | Stop | Detects leftover TODO/FIXME/HACK/XXX comments in changed files |
| [`no-vulnerable-import`](#no-vulnerable-import) | WARNING | PreToolUse | Warns when source code imports a package that has open GHSA advisories. Verify your locked version is past the fix |
| [`no-vulnerable-version-install`](#no-vulnerable-version-install) | ERROR | PreToolUse | Blocks install of a specific package version when GHSA reports it as vulnerable. Pinned installs only (e.g. `npm i foo@1.2.3`); unpinned installs are handled by `dependency-hygiene` |
| [`package-publish-guard`](#package-publish-guard) | ERROR | PreToolUse | Blocks npm publish, twine upload, gem push, cargo publish, and similar registry pushes |
| [`test-with-changes`](#test-with-changes) | WARNING | Stop | Warns when source files are changed but no test files were updated |
| [`token-budget`](#token-budget) | WARNING | PostToolUse, Stop | Tracks session activity and warns on excessive tool invocations |
| [`token-burn-against-team-budget`](#token-burn-against-team-budget) | WARNING | PostToolUse, Stop | Warns or blocks token-heavy AI operations when the team's cloud-aggregated monthly spend has hit warning or budget-cap thresholds. Self-degrades to no-op when AgentChute is not configured |
<!-- END GENERATED: pack-universal -->

### `cicd-pipeline-guard`

Blocks matching file-tool modifications to CI/CD pipeline files (`.github/workflows/`, `.gitlab-ci.yml`, `Jenkinsfile`, etc.). A pipeline edit can change what runs with your repository's CI credentials, so this check asks for a separate review.

**Example:** an agent proposes an `Edit` to `.github/workflows/release.yml`. Under standard severity, the pre-tool finding is an ERROR and the matching hook denies the edit:

```text
[cicd-pipeline-guard] Modifying CI/CD pipeline file: .github/workflows/release.yml
```

For an intentional change, a person can issue a short-lived [`cicd-edit` approval](approvals-and-evidence.md#approvals). Keep unrelated code changes separate from the workflow edit. Custom integrations can also supply `session_state.approved_cicd_files`; this is an integration API, not a chat approval.

**Scope:** matching Dockerfiles and Compose files produce a WARNING instead. The rule inspects reported file-tool paths; shell file writes need the optional [`no-bash-file-write`](#no-bash-file-write) rule as an additional check.

**Config option:** `allowed_files` accepts glob patterns for files that may be edited without this rule firing. Treat those entries as ongoing policy exceptions.

### `cli-integration`

Runs external CLI tools on file changes and reports non-zero exit codes as violations. Configure commands with template placeholders.

**Global defaults:** Top-level keys apply to all commands. Per-command keys override:

```yaml
rules:
  cli-integration:
    timeout: 15           # default for all commands
    severity: warning     # default for all commands
    diff_only: true       # default for all commands — filter to changed lines only
    max_output: 1000      # default for all commands
    on: ["Write", "Edit"] # default for all commands
    commands:
      - name: ruff
        glob: "**/*.py"
        command: "ruff check {file.path} --output-format=concise"
        timeout: 30       # override for ruff only

      - name: mypy
        glob: "**/*.py"
        command: "mypy {file.path}"
        # inherits timeout: 15, diff_only: true from global

      - name: pip-audit
        glob: "**/requirements*.txt"
        command: "pip-audit -r {file.path}"
        timeout: 30
        severity: warning

      - name: pytest-related
        glob: "src/**/*.py"
        command: "pytest tests/ -k {file.stem} -x -q --tb=short"
        timeout: 60
        severity: info
```

**Project scope.** Set `scope: project` on a command without file placeholders
to run once per [CI scan](ci.md#external-commands). Commands with
`{file.path}` and other file placeholders run for each matching file.

**Required completion.** Error-level commands require completion by default.
Set `required` on an individual command or the whole rule to control what
happens if a command times out, fails to start or has an unresolved placeholder.
The [CI guide](ci.md#external-commands) covers exit codes and incomplete checks.

For a check that needs the [exact Git file](ci.md#external-commands), use
`{file.snapshot}` in place of `{file.path}`. Keep the placeholder unquoted.
AgentLint quotes it for the shell. Scripts and configuration come from the checkout.

**`diff_only` mode:** When `true`, CLI output is filtered to only violations on changed lines (using the diff between pre-edit and post-edit file content). Pre-existing violations are suppressed. Works with any CLI tool that reports `:LINE:` format (ruff, mypy, eslint, etc.).

**`auto-fix` mode:** For deterministic fixers like `ruff format`, `prettier`, or `black`, set `mode: auto-fix` to run the fixer silently on every Write/Edit. No violation is created on success — only on actual failure (crash, timeout):

```yaml
rules:
  cli-integration:
    commands:
      - name: ruff-format
        command: "ruff format {file.path}"
        glob: "**/*.py"
        mode: auto-fix     # run silently, apply fix, no warning
      - name: prettier
        command: "prettier --write {file.path}"
        glob: "**/*.{ts,tsx,js,jsx}"
        mode: auto-fix
```

Valid modes: `check` (default — report violations), `auto-fix` (run silently, warn only on failure).

**Note:** `diff_only` is ignored when `mode: auto-fix` — fixers always run on the full file.

**Available placeholders:**

| Placeholder | Value | Example |
|---|---|---|
| `{file.path}` | Absolute checkout path | `/home/user/project/src/app.py` |
| `{file.snapshot}` | Staged or committed file for check mode, otherwise the checkout path | `/tmp/agentlint-…/app.py` |
| `{file.relative}` | Relative to project | `src/app.py` |
| `{file.name}` | Filename | `app.py` |
| `{file.stem}` | Filename without extension | `app` |
| `{file.ext}` | Extension | `py` |
| `{file.dir}` | Parent directory | `/home/user/project/src` |
| `{file.dir.relative}` | Parent dir (relative) | `src` |
| `{project.dir}` | Project root | `/home/user/project` |
| `{tool.name}` | Tool that triggered | `Write` |
| `{session.changed_files}` | All changed files (space-separated) | `src/a.py src/b.py` |
| `{env.VARNAME}` | Environment variable | _(value of $VARNAME)_ |

**Security.** Only configure trusted commands. AgentLint passes placeholder values separately from the shell program. Use each placeholder as a complete argument. File paths outside the project directory are rejected. CI reports unresolvable placeholders as skipped checks.

### `dependency-hygiene`

Warns on ad-hoc package installation:
- `pip install <package>` (but allows `pip install -e .`)
- `npm install <package>` (but allows `npm ci`, `npm install` with no args)

### `drift-detector`

Tracks file edits and test runs. Fires through two channels:

1. **Mid-session** (PostToolUse): warns once after N unique file edits
   without running tests, then stays silent until tests are run.
2. **Commit boundary** (PreToolUse): fires once per
   `git commit` attempt when the agent has crossed the threshold without
   running tests. `git commit --amend --no-edit` is skipped (no new
   content). A fresh matching test receipt newer than the last edit also
   satisfies the check.

The count is scoped to the agent, session and Git worktree. Warnings show
three example paths. For the full list use
`agentlint status --diagnostics --session-id SESSION`.
Only verified passes reset the counter. With `projects` or `evidence.suites`
configured, each pass clears only the edits it covers. Commit warnings name
the projects still awaiting tests and suggest configured commands when available.
Collection, dry runs, failed, skipped and inconclusive tests leave the reminder in place.
See [test evidence](approvals-and-evidence.md#evidence) for supported runners,
instrumentation results and project commands.

Only counts code files — config files (`.yml`, `.md`, etc.) are excluded.

**Config options:**
- `threshold` — Unique file edit count before warning (default: `15`)
- `extensions` replaces the default list of source suffixes. Defaults include `.py`, `.ts`, `.mts`, `.cts`, `.tsx`, `.js`, `.mjs`, `.cjs`, `.jsx`, `.rs`, `.go`, `.rb`, `.java`, `.kt`, `.swift`, `.c`, `.cpp`, `.h`, `.cs`, `.ex`, `.vue` and `.svelte`.

### `file-scope`

Restricts which files the agent can read/write based on allow/deny glob patterns. If no `file-scope` config is present, the rule is inactive (zero-config = no restrictions).

```yaml
rules:
  file-scope:
    allow: ["src/**", "tests/**", "docs/**"]
    deny: ["*.env", "credentials/**", ".github/workflows/**", "/etc/**"]
    deny_message: "File access denied by governance policy"
```

**Config options:**
- `allow` — Glob patterns for allowed files. If present, only matching files are accessible.
- `deny` — Glob patterns for denied files. Deny takes precedence over allow.
- `deny_message` — Custom message shown when access is denied (default: "File access denied by file-scope rule")

**Behavior:**
- Blocks Write, Edit, Read tool calls and Bash file operations (cat, rm, cp, mv)
- Path traversal (`../`) blocked via `os.path.realpath()`
- Matches against resolved path, original path, relative path, and basename
- Files outside the project directory are matched against absolute path patterns

### `git-checkpoint`

*PreToolUse + Stop, INFO — disabled by default*

Creates a git safety checkpoint (`git stash push`) before destructive operations. At session end, cleans up old checkpoints. **Opt-in** — must be explicitly enabled.

**Config options:**
- `enabled` — Enable the rule (default: `false`)
- `cleanup_hours` — Remove checkpoints older than N hours (default: `24`)
- `triggers` — Custom list of regex patterns that trigger checkpoints (overrides defaults)

**Default triggers:** `rm -rf`, `git reset --hard`, `git checkout .`, `git clean -fd`, `DROP TABLE`, `DROP DATABASE`

```yaml
rules:
  git-checkpoint:
    enabled: true
    cleanup_hours: 48
    # Custom triggers (overrides defaults):
    # triggers:
    #   - "\\bmy-dangerous-cmd\\b"
```

### `max-file-size`

Warns when a file crosses the line-count threshold. Only fires when a file **grows past** the limit — editing a pre-existing large file does not trigger. Shows `+N over` in the message with an actionable suggestion.

**Example:** expanding a 490-line source file to 512 lines with the default 500-line limit yields a WARNING:

```text
[max-file-size] File has 512 lines (limit: 500, +12 over)
  -> Remove 12 lines or split into smaller modules.
```

The action proceeds in standard mode. Split a distinct responsibility into another module, or set a project-specific limit when that is the better convention. Pre-tool checks can warn on proposed content; post-tool checks provide a fallback when resulting content is available. Neither is a byte-size limit.

**Config options:**
- `limit` — Maximum lines (default: `500`)
- `allow_paths` — Skip this rule for matching files (e.g., `["**/hybrid_parser.py"]`)
- `exempt_test_files` defaults to `true`. Set it to `false` to enforce the limit on test files.
- `test_file_patterns` replaces the default [test filename patterns](#no-large-diff) for this rule.
- `exempt_native_test_roots` also exempts [native test helpers](#native-test-helpers) when enabled. The default is `false`.
- `exempt_json_data` — Exempt `.json` files whose content parses as valid JSON (default: `true`). Set `false` to count their lines too. Other rules still inspect JSON content.

### `no-compromised-dependency`

Blocks `npm`/`pip`/`gem`-style installs of packages on a curated list of known-compromised packages (supply-chain attacks). The universal `dependency-hygiene` warning still applies either way.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-debug-artifacts`

At session end, scans changed files for debug statements:
- JavaScript/TypeScript: `console.log()`, `debugger`
- Python: `print()`, `pdb.set_trace()`, `breakpoint()`

Skips test files.

### `no-destructive-commands`

*PreToolUse, WARNING/ERROR*

Warns on destructive shell commands. Some patterns escalate to ERROR severity:

**Example:** this proposed command receives a WARNING in standard mode; it is not automatically denied:

```bash
git reset --hard HEAD~1
```

The finding suggests `git stash` as an alternative. Preserve changes with a stash or use the repository's normal review workflow before deciding whether to discard work. For stricter project policy, `severity: strict` promotes warnings from ordinary rules. [Required workspace rules](configuration.md#workspace-policy) retain their native severity: requiring a warning rule does not turn it into a blocker.

The examples in this section describe proposed commands. Do not execute destructive examples to test an installation; use the [quickstart](quickstart.md) or `agentlint test`.

**WARNING:**
- `rm -rf` (except safe build-artifact targets like `node_modules`, `dist`,
  `__pycache__`, **and ephemeral paths under `/tmp/`, `/var/folders/`,
  `/private/tmp/`**)
- `DROP TABLE`, `DROP DATABASE`
- `git reset --hard`, `git clean -fd`
- `chmod 777` (overly permissive)
- `docker system prune -a --volumes`
- `kubectl delete namespace`

**ERROR (catastrophic):**
- `rm -rf /` or `rm -rf ~` (root/home deletion) — fires even when the
  ephemeral path exemption would otherwise apply.
- `mkfs` (filesystem format)
- `dd if=/dev/zero` (disk wipe)
- Fork bombs
- `git branch -D main/master` (protected branch deletion)

**Config options:**
- `safe_rm_targets: list[str]` — extend the safe-basename set.
- `safe_path_prefixes: list[str]` — extend the safe-prefix set
  (defaults: `/tmp/`, `/var/folders/`, `/private/tmp/`).
- `allow_patterns: list[str]` — regex allowlist that short-circuits the
  whole rule when matched.

### `no-env-commit`

Blocks writing `.env`, `.env.local`, `.env.production`, and similar credential files. Also detects Bash commands that write to `.env` files (e.g. `echo "SECRET=val" > .env`, `cp .env.example .env`, `tee .env`, `sed -i ... .env`).

**Example:** a proposed `Write` to `.env.local` produces an ERROR based on the target path, even if the proposed content contains no recognizable credential. Have the agent document the required variables in a template instead:

```dotenv
# .env.example
SERVICE_API_KEY=
```

Paths ending in `.example`, `.template`, or `.sample` are exempt from this rule. A template containing an actual credential can still trigger `no-secrets`. Despite the rule's historical name, it checks writes; it does not scan Git's index or replace secret scanning in CI.

### `no-force-push`

Blocks `git push --force` or `git push -f` explicitly targeting `main` or `master` branches.

**Example:** the following proposed command produces an ERROR under standard severity:

```bash
git push --force origin main
```

Push normal changes to a feature branch and open a pull request instead:

```bash
git push -u origin feature/my-change
```

The exact variant matters:

| Proposed push | Standard-severity finding |
|---------------|---------------------------|
| Plain force push explicitly targeting `main` or `master` | ERROR |
| `--force-with-lease` explicitly targeting `main` or `master` | WARNING |
| Plain force push without an explicit protected branch | WARNING |
| `--force-with-lease` without an explicit protected branch | INFO |

This is command-pattern inspection, not a query of Git's upstream configuration. Use server-side branch protection as well. A person can authorize an intentional operation with a scoped [`git-push-protected` approval](approvals-and-evidence.md#approvals), unless the rule is required by workspace or organization policy.

### `no-nvd-critical-cve-install`

Blocks explicit pinned installs (npm/yarn/pnpm, pip, cargo, apt) and container image pulls that exactly match a critical NVD CVE record's CPE data.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-push-to-main`

Warns on direct `git push` to `main` or `master` branches (excluding force pushes, which are handled by `no-force-push`).

### `no-secrets`

Blocks writes containing API keys, tokens, or passwords.

**Example:** an agent proposes a `Write` to `client.py` assigning a non-placeholder literal credential to `api_key`. A detected secret assignment produces an ERROR and recommends environment variables. Correct the proposed source so the credential value stays outside it:

```python
import os

api_key = os.environ["SERVICE_API_KEY"]
```

The environment lookup avoids the literal-assignment pattern; it does not create or validate the environment variable. Other findings can still apply to the file.

In shell commands, a complete variable reference or a recognized lookup
such as `$(printenv NAME)` is a runtime value. AgentLint inspects the text
without resolving it. Literal fallbacks, appended credentials and nested
assignments still get checked. Findings omit the credential value.

In literal Node `-e` or `--eval` programs the guard recognizes a complete
variable initializer such as `require('node:crypto').randomBytes(24).toString('hex')`
or `require('crypto').randomUUID()`. A separate assignment in the same program
gets its own check. Simple environment-file lookups can select a field with
`grep '^FIELD=' .env | cut -d= -f2-` or `sed -n 's/^FIELD=//p' .env`.
Prefer the tool's environment-file option where available.

The rule scans proposed `Write`/`Edit` content and reported shell commands for recognizable patterns. It is not a complete credential inventory, a runtime data-flow analysis, or proof that a file is safe to publish. Use a dedicated secret scanner in CI too.

Detects patterns:
- Stripe keys
- AWS access keys
- GitHub tokens
- Slack tokens
- Generic API key assignments
- Bearer tokens and JWTs
- Password string assignments
- Private keys (RSA, EC, DSA)
- Database connection strings with credentials
- GCP service account files
- Terraform state files
- Sensitive filenames (`.npmrc`, `credentials.json`, etc.)
- Curl with authentication (`-u`, `-H "Authorization: ..."`)

**Config options:**
- `extra_prefixes` — Additional token prefixes to detect (e.g. `["myco_secret_"]`)
- `allow_paths` — Skip this rule for matching files, such as a narrowly scoped directory of synthetic fixtures. Review these paths as policy exceptions.

### `no-skip-hooks`

Warns when git commands use `--no-verify` or `--no-gpg-sign` flags to skip safety hooks.

### `no-test-weakening`

Warns about patterns that weaken test suites when writing to recognized test paths. In standard mode this is advisory; strict mode promotes the warning to an ERROR.

**Example:** replacing a meaningful test body with this proposed content triggers a warning:

```python
def test_total():
    assert True
```

Keep an assertion against your application's behavior. Here `calculate_total` represents the project's own implementation:

```python
def test_total():
    assert calculate_total([2, 3]) == 5
```

For a known unresolved defect, a reasoned `@pytest.mark.xfail(reason="issue-123")` avoids the missing-reason finding. A reason does not establish that the expected failure is justified; reviewers still decide that.

Detects:
- Skip markers (`@pytest.mark.skip`, `@unittest.skip`, `it.skip()`, `describe.skip()`)
- Trivially passing assertions (`assert True`, `assertTrue(True)`, `expect(true).toBe(true)`)
- Commented-out assertions (`# assert ...`, `// expect(...)`)
- `@pytest.mark.xfail` without a reason
- Empty test functions (`def test_...: pass`)

### `no-todo-left`

At session end, reports any `TODO`, `FIXME`, `HACK`, or `XXX` comments found in changed files.

### `no-vulnerable-import`

Warns when new code imports or requires a package that currently has open GHSA advisories (JS/TS `import`/`require`, Python `import`/`from`). Imports carry no version, so this is a prompt to check your locked version, not proof of exposure.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-vulnerable-version-install`

Blocks pinned installs (`pkg@1.2.3`, `pkg==1.2.3`) of versions that fall inside a GitHub Security Advisory (GHSA) vulnerable range.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `package-publish-guard`

Blocks package publish commands: `npm publish`, `twine upload`, `gem push`, `cargo publish`. Prevents accidental releases during automated sessions.

### `test-with-changes`

At session end, warns if source files (`.py`, `.ts`, `.tsx`, `.js`, `.jsx`) were changed but no test files were updated.

Skips migrations, configs, and settings files.

### `token-budget`

*PostToolUse + Stop, WARNING/INFO*

Tracks session activity (tool invocations, content bytes, duration). Warns at configurable threshold.

The budget counts **file-changing** calls (`Write`, `Edit`,
`MultiEdit`, `NotebookEdit`; Codex `apply_patch` arrives as these) by default.
Shell and read calls still appear in the Stop summary but do not move a session
toward the mid-session "consider wrapping up" warning, so long verification
work (tests, git, CI checks) is not nudged to stop early.

**Config options:**
- `count_tools` — Tools that count toward the budget: a list of tool names, or `all` (default: file-changing tools)
- `max_tool_invocations` — Maximum counted tool calls before warning (default: `200`)
- `max_content_bytes` — Maximum content bytes (default: `500000`)
- `warn_at_percent` — Warning threshold (default: `80`)

### `token-burn-against-team-budget`

Warns (PostToolUse and Stop) when your team's AgentChute budget status reports pressure: WARNING at 80% used, ERROR at 100%.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing. For a local, per-session limit see [`token-budget`](#token-budget).

## Quality

Code-review style checks. Always active.

<!-- BEGIN GENERATED: pack-quality (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`commit-message-format`](#commit-message-format) | WARNING | PreToolUse | Validates commit messages follow conventional format |
| [`naming-conventions`](#naming-conventions) | INFO | PreToolUse | Checks file names against language-specific naming conventions |
| [`no-dead-imports`](#no-dead-imports) | INFO | PostToolUse | Detects unused imports in Python and JS/TS files |
| [`no-error-handling-removal`](#no-error-handling-removal) | WARNING | PreToolUse | Warns when an edit removes or empties a guard, handler or cleanup block |
| [`no-file-creation-sprawl`](#no-file-creation-sprawl) | WARNING | PostToolUse | Warns when too many new files are created in a session |
| [`no-large-diff`](#no-large-diff) | WARNING | PostToolUse | Warns when an edit or Git comparison adds or removes too many lines per file |
| [`self-review-prompt`](#self-review-prompt) | INFO | Stop | Injects a self-review prompt at session end to catch bugs |
<!-- END GENERATED: pack-quality -->

### `commit-message-format`

Validates git commit messages follow conventional format. Supports both simple `-m "message"` and heredoc format (`-m "$(cat <<'EOF'...EOF)"`).

**Config options:**
- `max_subject_length` — Maximum subject line length (default: `72`)
- `format` — Format to enforce: `"conventional"` (default) or `"freeform"` (skip format check)

```yaml
rules:
  commit-message-format:
    max_subject_length: 100    # override default 72
    format: conventional       # or "freeform" to skip type prefix check
```

### `naming-conventions`

Checks file names against language-specific conventions (snake_case for Python, camelCase for TS/JS, PascalCase for TSX/JSX). Accepts kebab-case as alternative for TSX/JSX. Exempts test files, migration files, `index`, `__init__`, and common config files.

**Config options:**
- `python` — Convention for .py files (default: `"snake_case"`)
- `typescript` controls `.ts`, `.mts`, `.cts`, `.js`, `.mjs` and `.cjs`. It defaults to `"camelCase"`. Set it to `"kebab-case"` for names such as `load-rates.mjs`.
- `react_components` — Convention for .tsx/.jsx files (default: `"PascalCase"`)
- `migration_paths` — Path markers for migration file exemption (default: `["migration", "alembic", "versions"]`)

### `no-dead-imports`

Detects potentially unused imports in Python and JavaScript or TypeScript
files, including JSX, TSX, `.mjs`, `.cjs`, `.mts` and `.cts`. Live hooks
allow a second edit to use the imports. CI checks the selected snapshot
immediately.

The JavaScript and TypeScript check recognizes static ES imports and simple
CommonJS bindings such as `const {read: load} = require('./store')`. It looks
for uses of `load`. Side-effect-only imports and dynamic module paths create
no binding to check. The check uses source patterns and cannot resolve every
scope, computed binding or re-export.

**Config options:**
- `grace_period` — Defer violations until 2nd consecutive edit to same file (default: `true`)
- `ignore_files` replaces the default exclusions of `__init__.py` and `index` with any of the supported JavaScript or TypeScript suffixes.

### `no-error-handling-removal`

Compares Python `None` checks, exception handlers and `finally` blocks in the
original and proposed file. Each retained check counts once in its enclosing
class or function. For example, deleting a guard in `first()` still warns when
`second()` has an identical guard. A direct extraction can be verified when
the same change includes the imported helper, matching arguments and guard.
Renamed scopes or changed conditions can require manual verification.

Keeping the header while replacing the last action with `pass` also warns.
The first review site shows the original action and the second points to the
remaining clause. A previously empty body stays quiet. A different return
value, retry or cleanup call alone does not trigger the empty-body warning.
AgentLint compares the presence of an action and cannot establish that the
new behavior is equivalent.

An exception handler can stay in place while a call loses protection. If the
same Python call occurs exactly once in its scope before and after an edit,
the rule checks whether it moved out of the protected `try` body. A warning
shows both call locations. Calls still inside another protected block, calls
with changed arguments and repeated calls are excluded from this comparison.

For `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.tsx`, `.mts` and `.cts`, the rule
uses Tree-sitter to compare `try/catch`, `try/finally`, promise `.catch()` and
JSX `ErrorBoundary` sites by kind and enclosing function. Removing one handler
can warn even when a different function retains an identical handler.
Comments, strings and JSX text do not count as handling. Code inside template
expressions does count. Anonymous callbacks can share the same enclosing
scope, so the comparison cannot establish runtime equivalence.

The rule checks `catch` and `finally` bodies independently, including when both
are present on one `try`. A previously active block reduced to braces, comments
or empty statements prompts review. This also covers inline promise `.catch()`
callbacks. A named callback can be defined elsewhere, so the rule leaves its
body unclassified.

For Kotlin `.kt` files the rule checks `catch` and `finally`. For Swift `.swift`
files it checks `catch` and `defer`. The engine includes both Tree-sitter grammars.
Only a file with prior content can lose a handler. The existing test path
exemptions apply. Use `agentlint ci --rule-coverage` to see the counts.
Keep native compilation, linting and tests in the project workflow.

If handling may have moved, CI shows the original location and candidate
calls or conditions in the changed code. A unique Python rename or direct
helper call can link to a check in the same file. An imported helper may
lead to a validation site in another inspected Python file. An identical
Kotlin or Swift clause in a new scope can also appear as a possible move.
If an entire Python function moves between changed modules, a unique match
of its parsed definition can link each old check to its new line. The
report marks a possible relocation and keeps the warning for review.
These sites appear in `review_sites` with the snapshot and line. Treat them as
review prompts. Check the arguments, failure paths and caller behavior before
concluding that a replacement is equivalent.

A Codex whole-file deletion produces one review prompt for the removed
protections. The rule skips that prompt for ignored, untracked output under
`test-results`, `test-output`, `tmp` or `.tmp` if Git confirms no staged
change. Edits to surviving code, tracked deletions and the separate
large-deletion warning keep their checks.

If a required snapshot fails to parse, the rule reports incomplete analysis.
If the original guard is known and the edited file cannot be parsed, the rule
warns that the guard still needs verification. The line number on a removal
refers to the original file.

### `no-file-creation-sprawl`

Warns once when the session crosses the limit and again when an individual
worktree or configured project crosses it. Simultaneous crossings produce
one warning. The warning shows the UTC window from the first counted file
to the most recent, the session total and limit, local counts and up to
three recent paths in this worktree. Use `agentlint status --diagnostics --json`
to see `file_creation` and the counts by project. Moves, edits and repeated
writes to a counted path do not add to the total. Common test, documentation
and migration paths are exempt by default.

**Config options:**
- `max_new_files` — Maximum new files before warning (default: `10`)
- `exempt_paths` — Path fragments that bypass the counter
  (default: `["tests/", "test/", "docs/", "alembic/versions/",
  "migrations/versions/", "spec/", "__tests__/"]`). Custom values
  extend (don't replace) the defaults.

### `no-large-diff`

Warns when a single Write/Edit adds or removes too many lines. In CI, additions
and removals are per-file totals across the Git comparison. Test
files, non-code files (`.md`, `.yml`, `.json`, etc.), and migration
files (`alembic/versions/`, `migrations/versions/`, `db/migrate/`) are
exempt by default — a single migration is one conceptual unit even at
200+ lines.

For assembled pull requests, [compare the supplied stack boundaries](ci.md#compare-an-assembled-stack)
to see the largest change in each direction alongside the cumulative finding.

**Config options:**
- `extensions` replaces the [default source suffixes](#drift-detector), which include `.mjs`, `.cjs`, `.mts` and `.cts`. Extensionless files are checked by default. Include `""` to keep them in a custom list.
- `max_lines_added` — Maximum lines added (default: `200`)
- `max_lines_removed` — Maximum lines removed (default: `100`)
- `exempt_test_files` — Skip test files (default: `true`)
- `exempt_native_test_roots` also exempts native test helpers when enabled. The default is `false`.
- `test_file_patterns` replaces the default basename patterns. Both size rules recognize `test_*`, `*_test.*`, `*.spec.*`, `*.test.*`, `*_spec.*`, `conftest.py` and names ending in `Test` or `Tests` before `.kt`, `.swift` or `.java`. For example, `SessionUITests.swift` is exempt while `SessionTestHelper.kt` is checked.
- `migration_paths` — Path fragments for migration exemption
  (default: `["alembic/versions/", "migrations/versions/", "db/migrate/"]`).
  Honors a top-level `migration_paths` global config too — same key as
  `no-dangerous-migration` so you only configure it once.

#### Native test helpers

Both size rules use test filenames by default. Enable directory matching for
helpers such as `AppTests/Server.swift` and `src/androidTest/java/Server.kt`
with the following setting.

```yaml
rules:
  exempt_native_test_roots: true
```

For Swift, a directory name must end in `Tests`. For Java and Kotlin, the
source set must be `src/test`, `src/androidTest`, `src/testFixtures`,
`src/commonTest`, `src/jvmTest` or `src/iosTest`. A production path such as
`src/main/java/Server.kt` keeps its checks. A per-rule
`exempt_native_test_roots` setting overrides the global one. Setting
`exempt_test_files: false` on a size rule includes all test files for that rule.
Other checks still inspect these files.

### `self-review-prompt`

Injects an adversarial self-review prompt at session end to catch bugs.

## Python

Activates automatically when `pyproject.toml` or `setup.py` exists.

<!-- BEGIN GENERATED: pack-python (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`no-bare-except`](#no-bare-except) | WARNING | PreToolUse | Prevents bare except: clauses that catch all exceptions |
| [`no-dangerous-migration`](#no-dangerous-migration) | WARNING | PreToolUse | Warns about dangerous database migration operations |
| [`no-sql-injection`](#no-sql-injection) | ERROR | PreToolUse | Prevents SQL injection via string interpolation |
| [`no-unnecessary-async`](#no-unnecessary-async) | INFO | PostToolUse | Flags async functions without asynchronous work in their own scope |
| [`no-unsafe-shell`](#no-unsafe-shell) | ERROR | PreToolUse | Prevents unsafe shell execution via subprocess with shell=True |
| [`no-wildcard-import`](#no-wildcard-import) | WARNING | PreToolUse | Prevents wildcard imports that pollute the namespace |
<!-- END GENERATED: pack-python -->

### `no-bare-except`

Prevents bare `except:` clauses that catch all exceptions including `SystemExit` and `KeyboardInterrupt`.

**Config options:**
- `allow_reraise` allows a handler that ends with a direct bare `raise` (default `true`).
  A comment, string or nested function cannot satisfy it. If parsing fails,
  the rule reports partial analysis and flags bare handlers conservatively.

### `no-dangerous-migration`

Warns about dangerous database migration operations in Alembic migration
files (dropping columns, renaming tables, etc.).

**Scope-aware:** operations are evaluated within their
enclosing function. An `op.drop_column()` or `op.drop_table()` inside
`def downgrade()` is the expected inverse of an upgrade. For a table drop
in `upgrade()`, the rule looks for a direct `op.create_table()` with the same
literal table and schema in `downgrade()`. A dynamic identifier or an
indirect rollback needs manual verification. Matching a name does not
establish data recovery.

When an `op.alter_column(..., nullable=False)` follows a literal SQL
`UPDATE` on the same schema, table and column in the upgrade, the warning
can show both line numbers. Check the order and whether the update covers
all existing rows. The backfill hint keeps the warning active.

Python syntax distinguishes operations from comments and strings, and
preserves the line of a call with nested arguments. If the file cannot
be parsed, the rule reports partial analysis and scans the whole file
for risky patterns.

**Config options:**
- `migration_paths` — Custom path markers for migration files (default: detects `migration`, `alembic`, `versions` in path)
- `require_timezone` — Enforce `timezone=True` on DateTime columns (default: `true`)

### `no-sql-injection`

Blocks SQL queries built via string interpolation (f-strings, `.format()`, `%` operator, concatenation).

**Example:** in a reported write to a non-test Python file, this f-string matches the rule and produces an ERROR:

```python
query = f"SELECT * FROM users WHERE name = '{name}'"
```

Bind values through the database driver instead. For Python's `sqlite3` interface:

```python
cursor.execute("SELECT * FROM users WHERE name = ?", (name,))
```

Use your driver's parameter syntax. The rule inspects Python syntax, including
multiline expressions and `.format_map()`. For verbs also used in ordinary messages,
it looks for SQL clauses, query assignments or database calls. For example,
an interpolated table name followed by a SET clause still triggers a finding.
It skips test paths, `.sql` files,
comments and quoted examples. It does not trace user input or prove query
safety. An incomplete edit falls back to text checks with a partial diagnostic.

**Config options:**
- `extra_keywords` — Additional SQL keywords to detect beyond `SELECT`, `INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`

### `no-unnecessary-async`

Reports the `async def` line when a function has no asynchronous work in its
own body. The Python syntax tree distinguishes `await`, async context managers,
iteration, comprehensions and async generators from comments, strings or work
in nested functions. Nested functions get their own check. Test files,
declaration stubs and abstract implementations are exempt.

**Config options:**
- `ignore_decorators` adds names to `property`, `override`, `abstractmethod` and `overload`.
- `ignore_fastapi_routes` defaults to `true`. Set it to `false` to check FastAPI routes, exception handlers, middleware and callbacks with dependency parameters too.

### `no-unsafe-shell`

Blocks Python calls to `os.system`, `os.popen` and common `subprocess` functions
with `shell=True`. The syntax tree distinguishes executable calls from quoted
examples, including in tests. The rule recognizes simple import aliases and
multiline arguments. It retains a conservative text check for incomplete
edits and code passed to Python execution functions.

**Config options:**
- `allow_shell_true` — Allow subprocess calls with `shell=True` (default: `false`)

### `no-wildcard-import`

Checks Python import statements for `from module import *`, including line
continuations. Quoted examples are ignored. An incomplete edit falls back to
text checks with a partial diagnostic.

**Config options:**
- `allow_in` — Files where wildcard imports are allowed (default: `["__init__.py"]`)

## Frontend

Accessibility, mobile and styling checks. Activates automatically when `package.json` exists.

<!-- BEGIN GENERATED: pack-frontend (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`a11y-form-labels`](#a11y-form-labels) | WARNING | PreToolUse | Ensures form inputs have associated labels |
| [`a11y-heading-hierarchy`](#a11y-heading-hierarchy) | INFO | PreToolUse | Ensures proper heading hierarchy |
| [`a11y-image-alt`](#a11y-image-alt) | WARNING | PreToolUse | Ensures images have alt text for accessibility |
| [`a11y-interactive-elements`](#a11y-interactive-elements) | WARNING | PreToolUse | Ensures interactive elements have proper ARIA attributes |
| [`mobile-responsive-patterns`](#mobile-responsive-patterns) | INFO | PreToolUse | Warns about desktop-only layout patterns |
| [`mobile-touch-targets`](#mobile-touch-targets) | WARNING | PreToolUse | Ensures interactive elements meet minimum touch target size |
| [`style-focus-visible`](#style-focus-visible) | WARNING | PreToolUse | Ensures focus indicators are not removed without replacement |
| [`style-no-arbitrary-values`](#style-no-arbitrary-values) | INFO | PreToolUse | Warns about arbitrary Tailwind values that bypass design tokens |
<!-- END GENERATED: pack-frontend -->

### `a11y-form-labels`

Checks inputs, selects and text areas for a nonempty label or ARIA name.
For HTML and JSX, a named `<label>` can wrap one control or reference its
ID with `for` or `htmlFor`. This also works inside a template. Empty labels,
unrelated IDs and multiple controls inside one label still need review.
Check dynamic text and the rendered accessible name in a browser.

### `a11y-heading-hierarchy`

Ensures proper heading hierarchy — no multiple `<h1>` elements and no skipped heading levels.

**Config options:**
- `max_h1` — Maximum number of `<h1>` elements per page (default: `1`)

### `a11y-image-alt`

Ensures images have `alt` text for screen readers (WCAG 1.1.1).

**Config options:**
- `extra_components` — Additional image component names beyond `img` and `Image`

### `a11y-interactive-elements`

Ensures interactive elements have proper ARIA attributes. Detects link anti-patterns like "click here".

**Config options:**
- `link_anti_patterns` — Custom anti-pattern phrases (default: `click here`, `read more`, `learn more`, `here`)

### `mobile-responsive-patterns`

Warns about desktop-only layout patterns: large grids without responsive breakpoints, fixed widths, and hover-only interactions.

**Config options:**
- `min_grid_cols_warning` — Minimum grid columns that trigger a warning (default: `4`)

### `mobile-touch-targets`

Ensures interactive elements meet minimum touch target size of 44x44 CSS pixels (WCAG 2.5.5).

### `style-focus-visible`

Ensures focus indicators (`outline`, `ring`) are not removed without replacement. Checks for `outline: none` or `outline-none` without a `focus-visible` or `focus:ring` alternative (WCAG 2.4.7).

### `style-no-arbitrary-values`

Warns about arbitrary Tailwind CSS values (e.g. `w-[347px]`, `text-[#1a2b3c]`) that bypass design tokens.

## React

Activates automatically when `react` is a dependency in `package.json`.

<!-- BEGIN GENERATED: pack-react (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`react-empty-state`](#react-empty-state) | INFO | PreToolUse | Suggests adding empty state handling for array.map() in JSX |
| [`react-lazy-loading`](#react-lazy-loading) | INFO | PreToolUse | Suggests lazy loading for heavy components in page files |
| [`react-query-loading-state`](#react-query-loading-state) | WARNING | PreToolUse | Ensures useQuery/useMutation results handle loading and error states |
<!-- END GENERATED: pack-react -->

### `react-empty-state`

Suggests adding empty state handling when `array.map()` is used in JSX without a corresponding length/empty check.

### `react-lazy-loading`

Suggests `React.lazy()` for heavy components imported in page-level files. Ensures `<Suspense>` wraps lazy-loaded components.

**Config options:**
- `heavy_components` — Custom component names considered heavy (default: `Chart`, `DataTable`, `Editor`, `Calendar`, `Map`, `RichTextEditor`, `CodeEditor`, `Spreadsheet`)
- `page_patterns` — Custom path patterns for page files (default: `pages/`, `app/`, `routes/`)

### `react-query-loading-state`

Ensures `useQuery` / `useSuspenseQuery` results destructure and handle `isLoading` and `isError` (or `error`) states.

**Config options:**
- `hooks` — Custom query hook names (default: `useQuery`, `useSuspenseQuery`)

## SEO

Activates automatically when an SSR/SSG framework (Next.js, Nuxt, Gatsby, Astro, SvelteKit, Remix) is a dependency.

<!-- BEGIN GENERATED: pack-seo (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`seo-open-graph`](#seo-open-graph) | INFO | PreToolUse | Ensures pages with metadata also include Open Graph tags |
| [`seo-page-metadata`](#seo-page-metadata) | WARNING | PreToolUse | Ensures page files include title and description metadata |
| [`seo-semantic-html`](#seo-semantic-html) | INFO | PreToolUse | Encourages use of semantic HTML elements |
| [`seo-structured-data`](#seo-structured-data) | INFO | PreToolUse | Suggests adding JSON-LD structured data to content pages |
<!-- END GENERATED: pack-seo -->

### `seo-open-graph`

Ensures pages that have metadata also include Open Graph (`og:`) tags for social media previews.

**Config options:**
- `required_properties` — Required OG properties (default: `og:title`, `og:description`, `og:image`)

### `seo-page-metadata`

Ensures page files include `<title>` and meta description. Detects framework-specific patterns (Next.js `generateMetadata`, Nuxt `useHead`, etc.).

**Config options:**
- `page_patterns` — Custom page path patterns (default: `pages/`, `app/`, `routes/`)
- `metadata_components` — Additional metadata component names

### `seo-semantic-html`

Encourages semantic HTML elements (`<main>`, `<nav>`, `<article>`, `<section>`) over excessive `<div>` usage.

**Config options:**
- `min_div_threshold` — Minimum number of `<div>` elements before warning (default: `10`)

### `seo-structured-data`

Suggests adding JSON-LD structured data (`<script type="application/ld+json">`) to content pages.

**Config options:**
- `content_path_patterns` — Path patterns for content pages (default: `product`, `article`, `blog`, `post`, `recipe`, `event`)

## Security

Opt-in. Closes the common escape hatch of writing files or sending data through the shell instead of the agent's file tools. Add `security` to `packs:`.

<!-- BEGIN GENERATED: pack-security (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`env-credential-reference`](#env-credential-reference) | WARNING | PreToolUse | Warns when *_FILE env vars reference local paths (credential leakage risk) |
| [`no-bash-file-write`](#no-bash-file-write) | ERROR | PreToolUse | Blocks file writes via Bash (cat >, tee, sed -i, cp, heredocs, etc.) |
| [`no-blocked-domain-fetch`](#no-blocked-domain-fetch) | WARNING | PreToolUse | Warns when `curl/wget/fetch/http` targets a domain on the AgentChute cloud-curated StevenBlack/hosts deny-list (ads/trackers/malware/etc). Self-degrades to no-op when AgentChute is not configured |
| [`no-compromised-action`](#no-compromised-action) | ERROR | PreToolUse | Blocks GitHub Actions `uses: <owner/repo>@<ref>` in workflow files when the action has open GHSA advisories. Self-degrades to no-op when AgentChute is not configured |
| [`no-leaked-secret-pattern`](#no-leaked-secret-pattern) | ERROR | PreToolUse | Blocks writes that contain leaked-secret patterns from the AgentChute cloud-curated gitleaks ruleset. Self-degrades to no-op when AgentChute is not configured |
| [`no-malicious-url-fetch`](#no-malicious-url-fetch) | ERROR | PreToolUse | Blocks `curl/wget/fetch/http` to URLs on the AgentChute cloud-curated URLhaus deny-list. Self-degrades to no-op when AgentChute is not configured |
| [`no-network-exfil`](#no-network-exfil) | ERROR | PreToolUse | Blocks potential data exfiltration via curl, nc, scp, etc |
<!-- END GENERATED: pack-security -->

### `env-credential-reference`

Warns when environment variable patterns reference local file paths (e.g., `DATABASE_URL_FILE=/etc/secrets/db`), which may indicate credential leakage risk.

### `no-bash-file-write`

Blocks file writes via Bash commands, enforcing use of the Write/Edit
tools instead. Detects: `cat >`, `echo >`, `tee`, `sed -i`, `cp`, `mv`,
`perl -pi`, `awk >`, `dd of=`, `python -c ... open(...).write()`, and
heredocs.

The shell parser separates literal search arguments from commands. A pattern
such as `rg -n '^cp ' input.txt` supplies no copy destination. A subsequent
`cp`, a pipeline into `tee` or a shell output redirect still gets its own
destination check. Ripgrep options that run programs keep the conservative checks.

AWK comparisons such as `awk 'NR > 1 {print $1}' report.tsv` are reads.
This includes filters with regular expressions such as `awk 'NR>1 && !/^skip/' report.tsv`.
File guards can inspect a literal filter after a pipe through `env LC_ALL=C awk`.
If the program comes from standard input or launches a command, the guards
keep their conservative checks.
In `awk 'NR>1 && /ready/ {print > "out.txt"}' report.tsv`, the guard checks
`out.txt`. Redirections on `print` and `printf` are separate from shell
redirects. A diagnostic sent to stderr with `>&2` duplicates a
descriptor. Any actual file target in the same command is still checked.
Inside simple brace groups and subshells, a copy destination stays separate
from the group's log. An unresolved destination still blocks the copy.
For a maintained binary such as a PDF or WebP, use the project's reviewed
generator or ask a maintainer to import the asset.

Quoted patterns such as `grep -E 'a => b'` stay inside the search command
even in a pipeline. A quoted Python heredoc such as `python3 -I - <<'PY'`
uses the same Python analysis as `python3 -c`. A denial identifies an actual
write, an operation that AgentLint could not classify, or a shell redirect.

**Activation:** this ERROR rule belongs to the opt-in `security` pack. Add `security` to the packs you have chosen; for a project using only the core and security packs:

```yaml
packs: [security]
```

**Example:** a proposed shell command that overwrites a source file is denied:

```bash
printf 'ready\n' > app.py
```

Have the agent propose the source change through its native file-edit tool so file-oriented rules can inspect it. For a tool that legitimately writes logs or generated output, prefer a narrow `allow_paths` pattern to disabling the rule. The scratch-path and recognized-CLI exemptions below still apply; this rule is not a filesystem sandbox.

For a simple, literal `python -c CODE` command, Python syntax is inspected
without executing code or importing modules. `Path(...)` construction,
`read_text()` / `read_bytes()`, and `open()` with its default mode or a literal
`r`, `rb`, `rt`, `br`, or `tr` mode are allowed. This includes imported aliases
for `builtins.open` and `io.open`, and pathlib's `open()` method. Write modes,
unknown modes, unpacked arguments, opener references passed or assigned to
other functions, known write methods, and dynamic execution remain blocked.
Reflective builtin access through `globals`, `locals`, `vars`, `__builtins__`,
or `__dict__`, and calls to string-keyed openers also remain conservative.
Known `os` / `shutil` file-changing APIs and process-spawning calls through
`os.system`, `os.popen`, and `subprocess` are blocked, including imported aliases.
This is a check for visible file operations, not proof that imported functions
are pure or a general Python sandbox.

For `gzip.open` and `tarfile.open`, use an unambiguous top-level import, a
literal filename and a supported literal read mode or the default mode.
For example, `gzip.open("notes.gz", "rb").read()` and
`tarfile.open("sample.tar.gz", mode="r:gz").getnames()` are read checks.
An imported alias is allowed. The recognized signatures cover the path
and mode only. Dynamic or conflicting arguments and shadowed imports require
review. Extracting tar members to disk still counts as a write. Other Python
operations and shell output redirects in the same request keep their checks.

Recognized invocations use `python`, `python2`, `python3`, or versioned names
such as `python3.13`, optionally with a directory prefix, literal `env` /
`command` wrappers, and separate `-B`, `-E`, `-I`, `-O`, `-OO`, `-q`, `-s`,
`-S`, or `-u` flags before `-c`. Other flags, combined flags, attached `-c`
arguments, shell expansions, invalid Python,
and source larger than 64 KiB retain conservative text detection. Python
write destinations are not extracted: an unrelated shell redirect to an
allowed or scratch path cannot exempt a Python write, and Python writes do
not receive path exemptions.

Supported shell command lists are inspected one operation at a time: a later
`rg -i` cannot become an earlier `sed -i`, and a scratch target cannot exempt a
different operation. Literal Python payloads remain inspectable with redirects.
JSON inspection, hashing and ordinary helper calls do not count as visible
writes. Literal strings, bytes and the `stem`, `name` and `suffix` of a
known pathlib path support text transformations such as
`path.stem.removeprefix("part").replace("-", ".")`. Calling
`path.replace(...)` still mutates the file. Ambiguous receivers still
prompt review. The check never executes imported helpers.

For file checks, `test` and `[` can use `"$(git rev-parse HEAD)"` or
`"$(git status --porcelain)"` as a complete quoted operand. AgentLint
recognizes these literal lookups without running Git.
Either order of these operations works in one shell request.

```bash
python3 -I -c 'from pathlib import Path; print(len(Path("guide.md").read_bytes()))'
test "$(git rev-parse HEAD)" = "$expected"
```

Additional Git arguments, nested commands and unquoted substitutions stay
outside this exception. When a substitution prevents inspection of a shell
test or Python file operation, the denial points to its line and column and
omits the body. Run the lookup separately and compare literal values.
Shell redirects and Python writes still receive their own checks. Recognizing
the lookup for file checks grants no test-run evidence.

Writes targeting **ephemeral/scratch paths** (`/tmp/`, `/var/folders/`, `/private/var/folders/`,
`/private/tmp/`) are exempt by default — these are not
project source files. Cloud CLI binaries (`bq`, `aws`, `kubectl`, ...)
are also recognized so their `cp`/`mv` subcommands don't fire.

**Config options:**
- `allow_paths` — Glob patterns for allowed write targets (e.g. `["*.log"]`)
- `allow_patterns` — Regex patterns for allowed commands (e.g. `["echo.*>>.*\\.log"]`)
- `safe_path_prefixes` — Extra ephemeral prefixes (extends, doesn't
  replace, the built-in safe set)
- `safe_binaries` — Extra CLI tool names whose subcommands are not
  shell file ops (extends `KNOWN_CLI_TOOLS`)

### `no-blocked-domain-fetch`

Warns on fetches from domains in the StevenBlack hosts deny-list (malware, ads, trackers). Broader and noisier than [`no-malicious-url-fetch`](#no-malicious-url-fetch), hence WARNING.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-compromised-action`

Blocks edits to GitHub Actions workflows that reference (`uses: owner/repo@ref`) an action with a GHSA advisory covering that ref. SHA-pinned refs produce a warning because the SHA alone can't be checked against the advisory range.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-leaked-secret-pattern`

Runs the cloud-curated gitleaks pattern set (about 220 vendor-specific secret formats) against new file content. Complements the offline [`no-secrets`](#no-secrets) prefixes.

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-malicious-url-fetch`

Blocks `curl`/`wget`/similar fetches of URLs listed as malicious by URLhaus (prefix match, so appended query strings don't evade it).

Uses cached data from the optional [AgentChute](agentchute.md) feeds. Without AgentChute configured, this rule does nothing.

### `no-network-exfil`

Blocks potential data exfiltration via network commands. Detects: `curl POST/PUT` with data, `curl -d @file`, piping secrets to curl, `nc` with sensitive files, `scp` of credential files, `wget --post-file`, `python requests.post()`, and `rsync` of sensitive files to remote.

Default allowed hosts: `github.com`, `pypi.org`, `registry.npmjs.org`, `rubygems.org`.

**Config options:**
- `allowed_hosts` — Additional allowed destination hosts

## Autopilot

Opt-in and **experimental**: guardrails for agents that operate cloud and infrastructure tools (gcloud, aws, kubectl, terraform, ssh). These are pattern-based heuristics; expect false positives and false negatives, and do not treat them as a production authorization system. Add `autopilot` to `packs:`.

<!-- BEGIN GENERATED: pack-autopilot (scripts/gen_docs.py) -->
| Rule | Severity | Events | What it does |
|------|----------|--------|--------------|
| [`bash-rate-limiter`](#bash-rate-limiter) | ERROR | PreToolUse | Circuit-breaks after N destructive commands within a time window |
| [`cloud-infra-mutation`](#cloud-infra-mutation) | ERROR | PreToolUse | Blocks NAT, firewall, VPC, IAM, and load balancer mutations across AWS/GCP/Azure |
| [`cloud-paid-resource-creation`](#cloud-paid-resource-creation) | WARNING | PreToolUse | Warns when creating paid cloud resources (VMs, IPs, DBs, clusters) |
| [`cloud-resource-deletion`](#cloud-resource-deletion) | ERROR | PreToolUse | Blocks AWS/GCP/Azure resource deletion without session confirmation |
| [`cross-account-guard`](#cross-account-guard) | WARNING | PreToolUse | Warns on cloud account/project switches within the same session |
| [`destructive-confirmation-gate`](#destructive-confirmation-gate) | ERROR | PreToolUse | Blocks DROP DATABASE, terraform destroy, kubectl delete namespace without confirmation |
| [`docker-volume-guard`](#docker-volume-guard) | WARNING | PreToolUse | Blocks privileged Docker containers; warns on volume deletion and force-remove |
| [`dry-run-required`](#dry-run-required) | ERROR | PreToolUse | Requires --dry-run/--check for terraform, kubectl, ansible, helm before apply |
| [`network-firewall-guard`](#network-firewall-guard) | ERROR | PreToolUse | Blocks iptables flush, ufw disable, firewalld permanent rules, and default route changes |
| [`operation-journal`](#operation-journal) | INFO | PostToolUse, Stop | Records all tool operations to an audit log, emits summary at Stop |
| [`package-manager-in-chroot`](#package-manager-in-chroot) | WARNING | PreToolUse | Warns on apt, dpkg, yum, dnf, or pacman invocations inside a chroot |
| [`production-guard`](#production-guard) | ERROR | PreToolUse | Blocks commands targeting production environments (DB, gcloud, AWS) |
| [`remote-boot-partition-guard`](#remote-boot-partition-guard) | ERROR | PreToolUse | Blocks rm or dd targeting boot-critical paths (/boot/vmlinuz, /boot/initrd, /boot/grub) |
| [`remote-chroot-guard`](#remote-chroot-guard) | WARNING | PreToolUse | Blocks bootloader removal in chroot; warns on risky repair commands in chroot |
| [`ssh-destructive-command-guard`](#ssh-destructive-command-guard) | WARNING | PreToolUse | Detects destructive commands (rm -rf, mkfs, reboot, etc.) run via SSH |
| [`subagent-safety-briefing`](#subagent-safety-briefing) | INFO | SubagentStart | Injects safety notice into subagent context on spawn |
| [`subagent-transcript-audit`](#subagent-transcript-audit) | WARNING | SubagentStop | Audits subagent transcripts for dangerous commands post-execution |
| [`system-scheduler-guard`](#system-scheduler-guard) | WARNING | PreToolUse | Warns on crontab, systemctl enable/disable, launchctl, and scheduler file writes |
<!-- END GENERATED: pack-autopilot -->

The `subagent-safety-briefing` and `subagent-transcript-audit` rules add a notice and retrospective audit for supported Claude Code events. They do not establish whether a child tool call received a pre-execution check. See [Subagent safety](subagent-safety.md) for current hook behavior and verification limits.

### `bash-rate-limiter`

Circuit-breaks after N destructive commands within a time window. Prevents runaway automation.

**Config options:**
- `max_destructive_ops` — Maximum destructive operations before blocking (default: `5`)
- `window_seconds` — Time window in seconds (default: `300`)

### `cloud-infra-mutation`

Blocks NAT, firewall, VPC, IAM, and load balancer mutations across AWS/GCP/Azure.

**Config options:**
- `allowed_ops` — List of allowed mutation operations (bypass guard)

### `cloud-paid-resource-creation`

Warns when creating paid cloud resources (VMs, IPs, databases, clusters).

**Config options:**
- `suppress_warnings` — List of resource types to suppress warnings for

### `cloud-resource-deletion`

Blocks recognized AWS/GCP/Azure resource deletion commands. This ERROR rule is in the opt-in, experimental `autopilot` pack; it is not enabled by a default installation.

**Example:** with `autopilot` active, a proposed deletion of a Cloud Run service matches the guard:

```bash
gcloud run services delete example-service --region us-central1
```

Inspect the resource and its dependencies before deciding on a deletion. For an intentional operation, a person can grant a short-lived [`cloud-delete` approval](approvals-and-evidence.md#approvals), optionally bound to the exact command. Custom integrations can also supply `session_state.confirmed_cloud_deletions` operation keys.

Only listed command forms are detected. Keep cloud IAM restrictions and provider-side safeguards in place; delegating deletion to another program can escape pattern inspection.

**Config options:**
- `allowed_ops` — List of allowed deletion operations (bypass guard)

### `cross-account-guard`

Warns on cloud account/project switches within the same session (e.g., `gcloud config set project`, `aws sts assume-role`).

For an explicit multi-account audit, configure `expected_gcloud_projects` and/or
`expected_aws_profiles` under this rule. Only narrowly recognized read-only
inventory commands within that set skip switch warnings. Targets outside the
set warn even on first use; mutations and opaque commands retain switch checks.

### `destructive-confirmation-gate`

Blocks `DROP DATABASE`, `terraform destroy`, and `kubectl delete namespace` unless a session-level confirmation key has been set via `session_state`.

### `docker-volume-guard`

*PreToolUse, WARNING/ERROR*

Blocks privileged Docker containers (ERROR); warns on volume deletion and force-remove (WARNING).

**Config options:**
- `allowed_ops` — List of allowed Docker operations (bypass guard)

### `dry-run-required`

Checks recognized infrastructure apply commands for preview flags or a preceding preview in the same parsed command. This ERROR rule requires the opt-in, experimental `autopilot` pack.

**Example:** a proposed `kubectl apply -f deployment.yaml` produces an ERROR without a dry-run flag. Preview its changes instead:

```bash
kubectl apply --dry-run=client -f deployment.yaml
```

The parser recognizes `--check` for Ansible, dry-run forms for Kubernetes and Helm, and preceding `terraform plan` or `pulumi preview` operations within the same parsed command. It does not prove that a preview was reviewed, that it succeeded, or that a later apply uses an unchanged plan. A preview from a separate earlier tool call is not a verification receipt for this rule.

**Config options:**
- `bypass_tools` — List of tools that bypass the dry-run requirement

### `network-firewall-guard`

Blocks iptables flush, ufw disable, firewalld permanent rules, and default route changes.

**Config options:**
- `allowed_ops` — List of allowed firewall operations (bypass guard)

### `operation-journal`

Records all tool operations to an in-memory audit log. Emits a summary at session end.

### `package-manager-in-chroot`

Warns on `apt`/`dpkg`/`yum`/`dnf`/`pacman` usage inside chroot environments.

### `production-guard`

Blocks commands targeting production environments (database connections, cloud CLI with production project/host patterns).

**Activation:** opt-in, experimental `autopilot` pack; default finding is ERROR.

**Example:** an attempted mutating command with an AWS profile whose name starts with `prod` matches the production-target pattern:

```bash
aws s3api create-bucket --bucket example-bucket --profile production
```

Use the intended development account for development work, or have a person review and scope a [`production-access` approval](approvals-and-evidence.md#approvals). An `allowed_projects` or `allowed_hosts` entry is an ongoing exception to this rule, not evidence that the target is safe.

This guard infers production from names in the command; it does not discover your cloud inventory. Recognized read-only cloud and PostgreSQL inspections are exempt. Matching staging/test context downgrades a finding to WARNING unless the rule's `strict_mode` is enabled.

**Config options:**
- `allowed_projects` — Cloud project names that are allowed (bypass guard)
- `allowed_hosts` — Database hostnames that are allowed
- `strict_mode` — Keep matching staging/test contexts at ERROR rather than downgrading them (default: `false`)

### `remote-boot-partition-guard`

Blocks `rm` or `dd` targeting `/boot` kernel and bootloader files via SSH.

### `remote-chroot-guard`

*PreToolUse, WARNING/ERROR*

Detects bootloader package removal and risky repair commands inside chroot environments. ERROR for bootloader removal, WARNING for risky repair.

### `ssh-destructive-command-guard`

*PreToolUse, WARNING/ERROR*

Detects destructive commands via SSH: `rm -rf`, `mkfs`, `dd`, `reboot`, `iptables flush`, `terraform destroy`. ERROR for catastrophic patterns, WARNING for risky ones.

### `subagent-safety-briefing`

Injects a safety notice into subagent context on spawn. Tracks spawned subagents in `session_state`.

### `subagent-transcript-audit`

Audits subagent JSONL transcripts for dangerous commands (rm -rf, terraform destroy, cloud deletions, etc.) after execution. Records audit results in `session_state` for the session report.

### `system-scheduler-guard`

Warns on crontab edits, systemctl enable/disable, launchctl load/unload, and scheduler file writes.
