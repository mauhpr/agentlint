# CI

Use AgentLint in pull requests to check the resulting files even when a
contributor does not have agent hooks installed. `agentlint ci` uses the
repository's `agentlint.yml` and the same applicable pre- and post-file rules.

Version 3 identifies machine-readable scans with `report_type` set to `ci`
and integer `schema_version` 1. Inspect `status` and the exit code before
using counts. A failed scan can produce zero findings. See the [versioned
report guide](migration-v3.md#report-compatibility).

## Check locally first

From the repository root:

```bash
agentlint ci                              # staged, unstaged and untracked changes
agentlint ci --staged                     # HEAD to index, including a partial stage
agentlint ci --diff origin/main...HEAD    # a pull request's changes
agentlint ci --review-scope --diff origin/parent...HEAD  # a stacked PR
agentlint ci --staged --show-existing     # include unchanged findings in the text report
agentlint ci --staged --require-complete  # fail when analysis cannot finish
agentlint ci --staged --rule-coverage     # see completed checks and reasons for gaps
agentlint ci --format json
```

CI exits `1` for error findings or incomplete required checks and `2` for invalid
policy, including malformed YAML or an unavailable configured pack. Other scans
exit `0`. Binary files are skipped. `agentlint ci-setup` can generate a workflow.

JSON `status` is `passed`, `failed` or `incomplete`. Incomplete scans retain any
findings. Use `--require-complete` to fail on skipped or partial analysis,
unreadable paths and unfinished external checks, including optional checks.
Intentional exclusions, binary files and deletions do not require analysis.

Warnings remain advisory under standard severity. If you choose `severity: strict`,
warning findings become errors in CI too; see [severity modes](configuration.md#severity).

## What a result establishes

Run `agentlint ci --staged --rule-coverage --format json` to inspect the
evidence behind a result. Each finding carries a `certainty` value. Its
`severity` controls the policy response and its `status` describes change
history. Changing severity leaves the evidence unchanged.

| Certainty | Meaning | Example |
| --- | --- | --- |
| `confirmed` | A measured condition or identified operation meets the rule. | An indexed change adds more than the configured number of lines. |
| `possible` | A pattern warrants review. The broader behavior is uncertain. | A callback might hide every row. |
| `unknown` | Required information is missing or cannot be interpreted. | A parser rejected the file, or a shell destination is unresolved. |
| `verified` | The stated, limited condition has positive evidence. | An indexed file stays within both change limits. |

Inspect `analysis_diagnostics` for incomplete checks. With `--rule-coverage`,
`verified_facts` names each supported positive observation and its scope.
A verified list guard describes the source code. Only a test receipt can
demonstrate that a test ran. The absence of a finding supplies neither proof.
An unknown operation can still be denied. Use `--require-complete` to fail
a scan on incomplete analysis.

## What CI covers

For Lefthook, use `run: agentlint ci --staged` in a pre-commit command.
A single revision such as `--diff HEAD` compares tracked working files to the
revision. `--diff A..B` compares the two tips. `--diff A...B` compares their merge
base to B. Both range forms ignore local edits. Choose either a range or
`--staged`. Invalid comparisons fail the command.

CI passes original and resulting file content to the rules. Git supplies actual
additions and removals, even when the total length stays the same. Modified files
use Edit and new paths use Write. Identical findings across phases appear once.

JSON reports `files_changed`, `files_evaluated`, `files_incomplete`, `files_binary`, `files_deleted`,
`files_unreadable`, `lines_added` and `lines_removed`. The compatibility field
`files_scanned` equals `files_evaluated`. Non-regular entries such as symlinks
are counted as unreadable. An evaluated file with one or more incomplete checks
also counts once toward `files_incomplete`. Line totals include text deletions.

### Which checks ran

An evaluated file can be outside a rule's scope. Add `--rule-coverage` to see
completed checks for each suffix. The JSON field `rule_coverage` contains
`files_evaluated` and `checks` per suffix, using `(none)` for extensionless files.
The four counters cover `naming-conventions`, `no-dead-imports`,
`no-error-handling-removal` and `no-large-diff`. Each counts a file at most once,
even when the check finds no issues. No source or paths are included in these counts.

For each rule, add the completed count in `checks` to the reason counts in
`skipped` to get `files_evaluated`. Only nonzero reasons appear. For example,
`no-error-handling-removal 1/3 (1 exempt, 1 no baseline)` means one file was
compared, one matched a test exemption and one had no prior content.

| JSON reason | Meaning |
| --- | --- |
| `unsupported` | The rule has no check for this suffix. For example, the unused import check does not analyze Kotlin or Swift. |
| `exempt` | A filename, test, migration or rule-specific extension exemption applies. |
| `no_baseline` | There is no previous content to compare for removal. |
| `empty_input` | The unused import check has no source to inspect. |
| `not_selected` | The pack, rule or path was outside the active selection, or the rule was disabled. |
| `incomplete` | Analysis failed. Inspect `analysis_diagnostics` for the file and reason. |

This optional report leaves `--require-complete` and exit codes unchanged.
The four counts are independent of project commands and native build or test results.

### What still needs testing

With [project test evidence](approvals-and-evidence.md#test-evidence-for-each-project)
configured, `project_verification` in the JSON report lists the changed paths,
effective packs and rules evaluated per project. Each row names the snapshot,
revision and matching `verified_run`, or explains why verification is missing
and lists any `next_commands`. A checkout pass cannot verify a different
staged version. A range needs evidence for its committed tip at the current HEAD.
Missing test evidence has no effect on CI status or `--require-complete`.

Save the JSON from a committed `--review-scope` scan for
[`impact --ci-report`](impact.md#assemble-a-review-note). Include the same
target and tip. The advisory note can also read selector decisions and
completed jobs without starting a build.

### Review a stacked pull request

Use `--review-scope --diff TARGET...HEAD` with the immediate target of the pull
request. Both refs must be available locally. Run the command again if you
retarget the change. AgentLint resolves the refs without fetching them.

The `review_scope` report groups files, additions and removals by component.
It separates authored files from tests, generated code, schemas, migrations,
lockfiles, support files and mechanical changes such as pure renames.
Project directories take precedence over common repository layouts.
The JSON field `shared_areas` retains matching names. The `groups` field
explains which source files suggest a common outcome, with `evidence` and
`supporting_files` for each group. A group needs a shared feature directory,
matching source names with a new implementation, or matching edits backed by
test names in multiple components. New files such as `TrailStop` and
`TrailStopMap` in the same components form one group. A name like
`NativeStopMap` can join that group when only one feature shares the
`StopMap` suffix. Other related names with the same final word can form
one group. Screen and navigation edits, boards, fixtures and tests provide
context. A supporting path needs a matching name or directory even if there
is only one group. For a multiword feature, match the whole phrase. For
example, a shared `menu` feature can include `menu.test.ts` and
`docs/menu/overview.md`. An unrelated stylesheet stays in `ungrouped_files`.
Ambiguous matches stay ungrouped.

`grouped_count` counts distinct implementation and supporting paths.
The sorted `ungrouped_files` list contains every remaining path, including
unmatched binary and deleted files. Together they account for `total_count`
using the same rename handling as the Git comparison. A path outside the
suggested groups still contributes to the scan totals.

For a separate review by component, inspect `component_reviews`. Every
changed path appears once, including binaries, deletions and paths without a
feature match. The list starts with components that include both source and
test changes. Each entry shows whether the boundary came from a declared
project or a directory, plus path and finding counts. A test file in the
diff gives context only. Verify that the component builds, passes its tests
and can deploy independently before splitting a change. AgentLint never
creates branches from this list.

Review mode expands all findings, including unchanged advice and every
size warning. The full comparison remains the source of policy decisions.
The `immediate_parent` object also shows every path and component in the
tip commit, its first parent, additions and removals. An unavailable
parent is reported explicitly. No rule or external command runs again.

When multiple groups remain, one informational suggestion names possible
review boundaries and shows example paths. These are heuristics. Keep each
outcome with the schema, clients and tests it requires.
This report adds no violations and never changes severity or pass criteria.

For files flagged by `no-large-diff`, compare the full PR range with the
last commit. For example, `range +240 -5 · commit +4 -0` means the tip
commit added four lines and deleted none. JSON
`review_scope.immediate_parent` names the first parent and the selected
tip. Each file has separate `range` and `commit` counts. A zero delta means
the file was unchanged in that commit. A missing parent or non-text delta
is shown as unavailable. This comparison uses only Git statistics.

#### Compare an assembled stack

Supply the intermediate PR tips in order from the target toward HEAD. For
three PRs based on `main`, where `api` comes first and `client` builds on `api`,
run the following command from the third branch.

```bash
agentlint ci --diff origin/main...HEAD \
  --stack-parent origin/api --stack-parent origin/client --format json
```

This includes `--review-scope`. The first range starts at the merge base
of the target and the first PR. Each later range starts at the preceding
tip. Supply distinct intermediate commits in ancestor order. AgentLint
never infers review boundaries or approval from individual commits.

The text report shows each supplied range in order with path counts, line
totals and examples. JSON `review_scope.stack.ranges` lists every repository-relative
path in `files`, with `file_count`, `base_sha`, `tip_sha`, `added`, `removed` and
`renames` (destination to source). `shared_files` maps a path to the one-based
range numbers that touched it. Review those paths together when checking a
dependency or handoff. These ranges stay separate from inferred feature groups.

`distinct_count` counts unique paths across the ranges. A reverted edit can
appear in two ranges and disappear from the combined comparison. A rename
uses the destination path for that range. If an intermediate diff is unavailable,
the affected range has status `unavailable` and the stack has status `incomplete`.
The report omits overlap and distinct counts until every range is available.

For each `no-large-diff` finding, `review_scope.stack.files` shows the largest
nonzero `added` and `removed` counts independently, with `lines`, `base_sha`
and `tip_sha` for each. Git renames are followed across ranges where available.
If the counts cannot be determined, the entry has `status` set to
`unavailable`. Only Git paths and statistics are collected for these ranges. Rules
and external checks run on the combined comparison as usual.

For example, 150 additions followed by 70 can still exceed the 200-line
limit. The report shows the 220-line finding and the largest individual
addition of 150. The cumulative finding retains its configured severity.

### New and existing findings

CI checks complete changed files and lists new findings first. It compares
stateless Python, frontend, React and SEO checks against the original file
using the active policy. An async function counts as unchanged when its
enclosing scope and syntax tree match, even after reformatting or a line shift.
Other comparable rules match messages and the source line when available.
Each previous finding can match only once.

The text report shows errors first, then new advice. It collapses unchanged
advisory findings. Use `--show-existing` to expand them. More than five size
notices for the same rule in one group get a count and three examples.
Use `--show-all` for every location and suggestion.
**Every error stays visible and fails CI**, including an
existing warning promoted to an error under strict policy.

For checkout scans against HEAD, use `--last` or `--session-id SESSION` to add
[session context](session-review.md). JSON adds `session_scope` counts for
the checkout and a `session_origin` on each finding. The origin can be
`session`, `preexisting` or `unattributed`. Only text presentation changes.
The Git comparison, original finding status and exit code remain intact.
Session selection is unavailable for staged or committed snapshots.

The quality pack treats a new basename, including one introduced by a
rename, as new. Content edits and directory moves that keep the basename
retain an existing notice in the full audit. Informational naming advice
for an inherited path stays quiet on ordinary live edits. Configure
`rules.naming-conventions.javascript: kebab-case` for JS, MJS and CJS if
that matches the repository. Without this setting JavaScript continues
to use the `typescript` setting, which defaults to `camelCase`.

The unused-import rule distinguishes a property key and a field read
such as `row.name` from a reference to the local binding `name`. Shorthand
properties, computed keys and expressions inside templates count as uses.

JSON retains every finding in `violations`. Each has a `status` of `new`,
`existing` or `current`. The matching totals are `new_findings`,
`existing_findings` and `current_findings`. A current finding has no reliable
baseline comparison. For example, CI keeps migration warnings visible and
does not replay external commands, session checks or custom policies.

For guard removals and migrations, a finding can include `review_sites`.
Each site identifies its file, line, snapshot and role. Review candidates
help locate moved checks or earlier backfills. They do not prove coverage.

For a JavaScript or TypeScript extraction, compare the old handler, the call
from its previous owner and the candidate handler in the same file. AgentLint
looks for a unique matching protected block and a direct call to a local
helper. It keeps the warning, including under strict policy. Check the
arguments and whether the call still runs on every relevant path.

### Interpreting framework advice

The React pack checks the list that reaches the view. A filter can remove
every item even when the input contains data. Check the resulting list.

```tsx
const visible = items.filter(matchesQuery)
return visible.length ? <ul>{visible.map(renderItem)}</ul> : <Empty />
```

A check on another list, a count displayed as text or a guard before
filtering leaves the result uncertain. The rule recognizes fixed nonempty
arrays, entries of a static object and inline tuples with a required
element. It cannot infer data guarantees from a service or an arbitrary
function call. For headings, opposite tests such as `active` and `!active`
on the same local flag select separate views. An unconditional heading can
still appear alongside a conditional one.

The Python pack checks async method signatures against local protocols.
Direct inheritance or a matching implementation passed to a typed caller
that awaits the method can establish the async requirement. A structural
match on its own keeps the locations and adds a shared caution. Check the
interface and callers before changing a method to synchronous execution.

### Incomplete analysis

AgentLint uses the Python interpreter running the engine to parse Python
files. A project environment can use a different interpreter from a globally
installed hook. For a project using Python 3.14 syntax, run both commands
with Python 3.14. These examples use uv to select the interpreter explicitly.

```bash
uvx --python 3.14 --from agentlint==3.0.1 agentlint ci --staged --require-complete
uvx --python 3.14 --from agentlint==3.0.1 agentlint ci --diff origin/main...HEAD --require-complete
```

If a rule cannot parse a file, CI identifies the rule, path, snapshot, error
type and line when available. JSON includes `python_version` and
`analysis_diagnostics`. A `skipped` check could not evaluate that snapshot.
A `partial` check still ran a fallback, such as scanning an entire migration.
A skipped comparison cannot prove that a guard was removed.
These diagnostics stay separate from violations. CI requires analysis for
workspace-required rules. Use `--require-complete` to require it for all checks.

For syntax errors, AgentLint looks up `[project].requires-python` in
`pyproject.toml` or a numeric `.python-version`, starting in the file's
directory and stopping at the project root. It uses the index for staged
files and the appropriate Git tree and path for each side of a comparison.
When available, `analysis_diagnostics[].python_project` includes `source`,
`requires_python`, `interpreter_matches` and `retry_command`. A mismatch
produces a suggested command to run from the project root. AgentLint never
runs it automatically. If the interpreter matches, check the source syntax.

### External commands

Install tools and dependencies before scanning. External checks run with
[network access denied](offline.md#running-project-code). A host unable
to enforce this restriction cannot provide a complete external result.

A command with `severity: error` requires completion by default. Other commands
are advisory by default. Set `required: true` or `required: false` on the rule or
one command to choose explicitly. The command setting takes precedence
unless the workspace requires `cli-integration`. In that case each applicable
command must complete. Timeouts, termination by signal, launch errors and
unresolved placeholders leave required coverage unknown and block approval. Completed
commands with nonzero exit codes keep their configured finding severity.
Each JSON entry reports `required`, `input`, `status` and any reason.

Set `scope: project` to run a command once per CI invocation. Project checks
match both paths of a Git rename and the former path of a deletion. The default
`Write` trigger covers those path changes. To select only those events, use
`"on": [Rename, Delete]`. If Git reports a move as a deletion and an addition,
the triggers are `Delete` and `Write`. The first matching transition is recorded
as `trigger` and `trigger_path` in its check result. Auto-fix commands require an
explicit trigger to run on a removed path.

A file placeholder such as `{file.path}` always runs per file, even with
`scope: project`. Per-file commands only see surviving text files, using the
new path for a rename. Hooks keep their usual per-event behavior.

```yaml
rules:
  cli-integration:
    commands:
      - name: boundaries
        scope: project
        command: python mobile/check.py
      - name: lint
        command: ruff check {file.path}
        glob: "*.py"
      - name: workflow-checksum
        command: python scripts/check_workflow.py {file.snapshot}
        glob: ".github/workflows/release.yml"
```

Choose the input that the checker accepts.

| Command input | `ci --staged` | `ci --diff A...B` or `A..B` | Working-tree scans and hooks |
| --- | --- | --- | --- |
| `{file.path}` or a hardcoded path | Checkout | Checkout | Checkout |
| `{file.snapshot}` | Index blob | B's blob | Checkout |

Use placeholders as complete arguments. The checker template is trusted shell
code. AgentLint binds input values separately from the program. For a Git
snapshot, AgentLint passes a private, read-only temporary file with the
original basename and exact bytes. The file disappears when the command ends.
The checker must read its file argument. This placeholder requires `mode: check`
and runs once per matching file. Use `{file.path}` for auto-fix commands.

The working directory, policy, scripts and any other files the checker opens
stay in the checkout. For a whole-project check that must see a specific
revision, run in a clean checkout of that revision. AgentLint reports the input
it supplies and cannot trace the files a program actually opens.

CI prints the active engine and policy layers. JSON includes `engine_version`, `python_version`,
`policy_sources`, `snapshot`, `diff` and `external_checks`. Each check lists
its name, file (or null for project scope), input and status. A checkout
mismatch adds a diagnostic and disables `diff_only` filtering for that result.
For commands without a file argument, CI compares the whole project, including
untracked files visible to Git. A glob selects when to run a command. The
command can still depend on files outside the glob. A check using a file path
compares that file alone. Project-wide findings always skip line filtering.

The default scan keeps the checkout result and adds `input_status: mismatch`
or `input_status: unknown` when the comparison fails or cannot be made.
With `--require-complete`, either condition makes the check and scan
`incomplete` and exits 1, even for an optional check. The command still runs
in the checkout. Its result appears under `checkout_status` and findings
remain visible. Use a clean checkout of the intended tree to verify a
project command. The comparison cannot account for ignored files, external
dependencies or the environment.

### Rule coverage


CI can catch issues such as detected secrets and applicable source-file patterns.
It does not reconstruct the shell commands an agent ran, block an earlier action,
or replay session-end checks. Deleted or unreadable files are skipped.
Keep [native hooks](README.md#agents) for checks before a supported tool action,
and branch protection for deciding whether a pull request can merge.

## GitHub Actions

Preview the workflow before committing it.

```sh
agentlint ci-setup github --dry-run
```

Run `agentlint ci-setup github` to create `.github/workflows/agentlint.yml`
in a new project. The installer refuses existing files and linked directories.
If you maintain a custom workflow, merge the preview by hand to preserve
your version pins, permissions and required checks.

The generated job requests read access to repository contents, checks out
the exact pull request head or push tip with full history, and disables
stored checkout credentials. It uses the PR's base commit and a three-dot
comparison to find the merge base. Pushes to `main` compare the previous and
new tip directly. The first push of a branch compares against an empty tree.
A missing comparison commit fails the job. A clean checkout alone cannot
tell you what changed in a push.

The job installs the generating AgentLint version and selects Python 3.14
with uv. Installation requires network access or a populated runner cache.
Review project commands before allowing them to run on pull requests.
Commit `agentlint.yml` with the repository and update pins deliberately.
Add `--require-complete` to reject optional analysis gaps as well.

For another provider, install the package, fetch the comparison base, and run
the same `agentlint ci --diff` command. Use `--format json` when a job needs
structured findings rather than terminal output.

## Smoke tests

- `agentlint test` runs a safe smoke check of the local installation.
- `agentlint test-policy <template>` simulates an organization-policy template
  without running anything risky. Templates: `block-company-domain`,
  `block-curl-sh`, `block-secrets-in-writes`,
  `require-approved-package-managers`, `warn-destructive-shell`.

Continue with [external linter feedback](guides/run-linters.md) or
[sharing required rules across repositories](guides/shared-policy.md).
