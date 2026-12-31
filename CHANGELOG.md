# Changelog

## Unreleased

## v3.0.2 (2026-12-31) — Safer setup and verified examples

- Keep the active policy across setup, onboarding and repairs. `init` refuses to overwrite any supported policy. Global and instructions-only setup leave project files alone.
- Preview only AgentLint hook entries. Preserve other commands in shared matchers, validate JSON and TOML before replacement, and report unreadable settings during removal.
- Preview `AGENTS.md` imports against the selected policy. Merge keeps existing rule choices and detected packs, refuses duplicate keys and avoids editing shared YAML aliases.
- Explain that subagent checks depend on active host hooks and that a later audit needs a readable transcript. The advisory rule keeps the same severity and scope.
- Fix the example policy and integration snippets. Add a staged verification exercise and check the documentation index against the published guides.

For existing installations, upgrade the engine and keep working hooks in place. Review `agentlint status --summary` before changing policy. Check for an unintended `agentlint.yml` if a previous setup ran beside `agentlint.yaml` or `.agentlint.yml`. Compare both files before merging settings.

## v3.0.1 (2026-12-31) — Local snapshots and policy integrity

- Retire the manual AgentChute companion. Hooks, CLI, MCP and the plugin use local data. Existing locked rules remain active. Native tools stop on a broken cache and report how to inspect it. Old delivery commands fail without sending data.
- Supply trusted JSON files through `AGENTLINT_LOCAL_FEEDS_DIR` to run nine snapshot-backed rules without an account. Review the [local snapshot guide](https://mauhpr.github.io/agentlint/offline/#local-snapshots) for formats, freshness and migration.
- Compare the actual GitHub push or pull request in new `ci-setup` workflows. Pin the engine and actions, limit permissions and keep existing workflows intact.
- Check literal package operands across supported installers, including scoped names and version pins. Validate advisory bounds, summaries, CPEs and pattern severity. Keep private URL parts out of fetch diagnostics.
- Keep security blocks in force on repeated attempts. The circuit breaker respects the configured severity for these rules even after three identical findings.
- Inspect retained queues without exposing session keys. Refuse damaged cursors or concurrent backlog changes. Remove only intact managed shell profile blocks and preserve unrelated content. Policy diagnostics no longer rewrite cache metadata.
- Enforce required external checks through filters, failures and timeouts. Report unsupported tools, missing snapshots and failed rule execution as incomplete across the CLI, MCP and SDK adapters.
- Keep ambiguous completions, interrupted reruns and filtered imported receipts from certifying a full suite. Match concurrent starts by worktree, session, agent and call. Recheck the revision before reporting proof.
- Preserve warnings for lost Python validation and blank React states after alias mutations or conditional rendering. Recognize incremental Python exports and function parameter scope.
- Bound pending edit snapshots, keep them out of custom rule requests and reuse local snapshots and guard summaries within a patch. Release syntax trees between targets. Split Codex patches above 40 MB of expanded source, counting the original and edited text. Count shifted repeated lines accurately and report a comparison gap if the bounded diff cannot finish.
- On a session’s first pre-tool check, overlap the checkout read with local logging after rules finish. Wait for the read before returning. Load version parsing, TOML and Python diff helpers only when needed.

## v3.0.0 (2026-12-30) — Versioned local decisions

- From the project root, pipe one JSON proposal to `agentlint check --adapter generic --event pre_tool_use --project-dir . --format decision`. Require a valid versioned `allow` and exit 0. A denial exits 1. Incomplete input or analysis exits 2. Native hooks keep their host protocols.
- **Migration required for patch consumers.** `check-patch` preserves incomplete targets and exits 2 for a partial analysis unless a denial takes precedence. Resolve a relative `--cwd` from the selected project root. Check the type and version of saved reports before importing them.
- Keep locked policies and approval protections active across inline exceptions. MCP reports unchecked content explicitly, and the OpenAI Agents adapter rejects incomplete checks. Patch previews may record use of a matching human approval locally.
- Review removed Python validation branches that raise directly, including newly empty bodies. A mixed patch no longer sends unrelated documentation or TypeScript to the Python guard parser.
- Compare local hook timings, enforce per-case latency limits on the reference host and replay offline rendering tests in development. Runtime verification needs no browser, model or connected service.
- Review [the migration guide](https://mauhpr.github.io/agentlint/migration-v3/) before switching. It covers the offline boundary added in 2.20, report compatibility and rollback.

## v2.21.0 (2026-12-30) — Verification and review by change

- Use `agentlint impact --session-id SESSION` to see which edits the session observed, which paths were already dirty, and which checks still apply. Narrow write attribution with `--agent-id` and `--adapter`.
- Check the latest observed test outcome separately from proof for the selected snapshot. See the reason for stale or partial evidence and the next outstanding check in repository order.
- Pass `--stack-parent` boundaries to CI and impact to locate the first size threshold crossing. Compare the immediate parent and full range, including findings with uncertain origins. External check totals stay separate from suite evidence.
- See the [impact guide](https://mauhpr.github.io/agentlint/impact/) for an example. This local report is advisory and starts no tests or hosted jobs.

## v2.20.0 (2026-12-30) — Local execution and faster observations

- Keep hooks, the CLI, MCP and the plugin local. Legacy AgentChute settings no longer deliver events or refresh policy. Existing cached policies and unsent data remain on disk.
- **Migration required for connected installations.** Remove cloud commands from automation. The update command now prints installation instructions. See [migration and offline requirements](https://mauhpr.github.io/agentlint/agentchute/).
- Run trusted project checks and Python rule extensions with direct networking denied on supported Linux and macOS systems. If the operating system cannot enforce this boundary, AgentLint refuses the check. These commands retain local file access.
- Read local Git data without fetching missing objects or invoking configured external diff helpers. Passive observations load fewer modules and require just one engine invocation through the matching plugin.

## v2.19.0 (2026-12-30) — Shared analysis and clearer evidence

- Reuse Python syntax trees and JavaScript and TypeScript binding information within each evaluation. Distinguish a reference to an import from a shadowing parameter, and retain uncertainty across mutations and partial parses.
- Normalize tool names, arguments, working directories and lifecycle fields across all ten adapters. A shell's printed JSON cannot certify its own exit code.
- Separate confirmed findings, possible problems, unknown coverage and verified facts from policy severity. Use `agentlint ci --staged --rule-coverage --format json` to inspect the evidence for an individual rule.
- Keep enforcement for unresolved write destinations. A checkout reached through a symlink now uses the same project identity for evidence.

## v2.18.5 (2026-12-30) — Reliable patch counts, guarded lists and Python operations

- Pair live patch events by operation and file. Count insertions and removals separately, even for overlapping updates. A missing baseline no longer turns an existing file into a newly created one.
- Detect ZIP creation and member writes. Recognize read-only ZIP member streams, string replacements on proven text and quoted Git status comparisons inside the current checkout.
- Distinguish forwarded Python parameters and membership predicates from literal credentials. Keep unrecognized values and real literals protected.
- Check hidden React fallbacks and map callbacks. Follow row-preserving transformations and guarded private components only with local evidence.
- Name the checkout-dependent placeholder and show inspection commands when a checker cannot verify the chosen Git snapshot.

## v2.18.4 (2026-12-29) — AWK filters and output files

- Allow read-only AWK filters such as `NR>1 && /ready/` and `NR>1 && !/^skip/`, including in pipelines with a literal `env` wrapper. When a matching action writes a file, report the actual output destination. Appends, computed destinations and shell redirects still receive write checks.

## v2.18.3 (2026-12-29) — Test results and reruns

- Read Node TAP and spec counts through package scripts and recognize skipped and expected failures in Python unittest. A run with no passes earns no receipt. Test names and diagnostic messages can mention skipped rows without cancelling a real pass.
- Require a positive Playwright summary or a valid test report when `--pass-with-no-tests` lets an empty run exit successfully. Hooks and `agentlint verify` use the same decision.
- A failed or skipped rerun invalidates the matching pass and restores the commit reminder for edits that lose coverage. Preserve independent suites, other projects and pending runs.

## v2.18.2 (2026-12-29) — Shell comparisons and test evidence

- Recognize the Java `-cp` classpath option and a quoted, literal `readlink` lookup inside a shell test. Actual copies, redirects and unresolved substitutions still receive write checks.
- Resolve supported `uv` options on either side of `run` when matching tests to a checkout. Honor the child runner's directory and withhold receipts for ambiguous nested launches or missing exit status.
- Keep ignored, untracked files in known test report directories out of the drift count. Tracked paths, pending deletions and edits that Git cannot verify still count.
- Protect concurrent approval observations, session reviews and trial records from competing database writers. Initializing the approval store and recording its first observation now share one transaction.

## v2.18.1 (2026-12-29) — Rendered lists and review context

- Check the collection rendered by a JSX map. A different list or a length check before filtering no longer hides a missing empty state. Recognize nonempty literals, local constants, static object entries and required tuple elements.
- Recognize opposite tests of a local flag in heading outlines. Headings that can appear together still count toward the limit.
- Match supporting paths to a feature even when only one group exists. Unmatched paths remain in the full review and component inventory.
- Relate async Python implementations to local protocols and awaited callers. Standalone functions and uncertain matches still receive advice.
- Point a JavaScript or TypeScript handler warning to a possible called helper when its protected operation and handler match. Preserve the original warning and severity.

## v2.18.0 (2026-12-29) — Session review and test activity

- Use `agentlint report --summary --last` to see completed edits, test outcomes, blocked actions, security flags and measured hook time. Use `agentlint feedback ID --last --outcome false-positive` to label an intervention locally. Applied suggestions and prevented mistakes require explicit feedback. Labels never change policy or approvals.
- Use `agentlint ci --last` or `--session-id SESSION` to separate pre-existing work from observed and unattributed changes. Errors stay visible, repeated size notices get a short summary and `--show-all` expands the full report. JSON retains every finding and its Git status.
- Recognize literal shell and uv wrappers, unittest, Playwright, Cypress and configured browser scripts. A passing text summary can explain test activity while the commit reminder and proof requirements remain in place. Test receipts redact inline environment assignments.
- Inspect read-only Python snippets inside supported launchers and quoted stdin. A separate operation after a heredoc gets its own destination check and location. Binary copy denials recommend a reviewed import or renderer.
- Preserve the previous session snapshot when a write fails. Storage pressure produces one actionable notice. A missing safety decision denies the action.
- Inspect the last observed test by checkout, revision, redacted command and shell status. An ambiguous grouped result explains why it earned no receipt.
- Review every path by component and compare the tip with its first parent alongside the complete range. Keep every finding visible in review mode.
- Check hidden HTML views and mutually exclusive JSX branches independently. Statically hidden fields no longer need a label. Negative tab order alone leaves the label check active.
- Distinguish a Boolean URL rendering option from a literal credential and flag direct logging of unredacted database URLs. Assignment diagnostics give a redacted source span and engine version.
- Identify new and inherited filenames, honor a JavaScript-specific convention, and check JavaScript and TypeScript imports against syntax-aware references.

## v2.17.1 (2026-12-28) — More precise hook decisions and review evidence

- The secret guard recognizes complete Node crypto initializers and narrow field reads from environment files. Pasted values, literal fallbacks and additional assignments still get checked.
- The file-write guard distinguishes string operations on known pathlib attributes from path mutations. Quoted Git status predicates and grouped AWK comparisons are recognized. Copies and stream redirects retain separate destinations, with guidance for binary assets.
- A single named label can wrap one control in HTML, templates or JSX. Empty labels, mismatched IDs and multiple controls still prompt review.
- A unique Python function move can link the old guard to its new line. Possible relocations still warn. For large files, `ci --review-scope` shows the PR totals and the tip commit's first-parent changes.
- Evidence reports identify the receipt stores consulted without printing directory paths. `impact` lists paths without a configured suite. The hooks recognize a single logged test group and explain why a shared result cannot verify multiple suites.

## v2.17.0 (2026-12-28) — Change impact and verification evidence

- Use `agentlint impact` to preview local edits, the index or a committed pull request. Declare path-specific suites and named human reviews in `evidence.requirements`. The report identifies missing proof and suggests a local check when the checkout matches.
- Use `agentlint verify -- COMMAND` to run one explicit, configured suite in a trusted checkout. `agentlint evidence --explain` explains mismatched revisions, linked worktrees, changed inputs, skipped tests and missing observations. Incomplete results stay unverified.
- Import selector JSON, completed job attempts and a scoped CI report without starting jobs. Review shared files across stack boundaries or opt into linked-worktree overlap checks. See retry history and runner time separately from billing.
- Keep a local PR trial with human labels and resolution commits. Compare like job selections and leave unreviewed findings unresolved. No new service, workflow or enforcement setting is required.
- The quality pack recognizes explicit same-name imports at Python module scope as re-exports. It still checks local imports and renamed aliases.

## v2.16.4 (2026-12-28) — Empty protection blocks and native handler checks

- The quality pack warns when a Python `None` guard, exception handler or cleanup block loses its last action. It also detects newly empty JavaScript and TypeScript `catch` and `finally` bodies. Review sites identify the previous action and the remaining clause.
- Handler checks now support Kotlin `catch` and `finally` and Swift `catch` and `defer` through two Tree-sitter grammars included with the engine. Uncertain moves still warn. Reviewers can follow candidate locations for a Python rename, direct helper extraction or unique native clause move.
- The security pack recognizes literal `gzip.open` and `tarfile.open` reads in the Codex and Claude adapters. Positional and keyword modes agree. Ambiguous bindings, writes, tar extraction and shell redirects still prompt review.
- `ci --rule-coverage` explains each gap in the four reported checks. `--stack-parent` adds per-range paths, line totals, renames and overlaps. The supplied boundaries leave inferred groups, aggregate warnings and external check counts unchanged.

## v2.16.3 (2026-12-26) — Shell comparisons and Python file checks

- A literal Python read and a `test "$(git rev-parse HEAD)" = expected` comparison can share one hook call in either order. Each operation keeps its own file checks, including Python writes and shell redirects.
- The Bash file-write rule reports the line and column of an unsupported command substitution in a shell test or a Python file check. It keeps the substitution body out of the diagnostic and asks for review. A preceding trusted CLI cannot exempt that ambiguous check.

## v2.16.2 (2026-12-26) — Handler checks, module coverage and stacked pull requests

- JavaScript and TypeScript checks now cover `.mjs`, `.cjs`, `.mts` and `.cts`. Removed handlers and large changes get the same checks as their `.js` and `.ts` counterparts. Filename conventions, custom extension lists and test and migration exemptions still apply.
- The handler check uses Tree-sitter and its JavaScript and TypeScript grammars to distinguish real handlers from comments, strings and JSX text. A handler in another function no longer hides a removal. Package installers now install the parser dependencies.
- A Python call moved outside its `try` body can trigger a review even when the handler remains. The warning shows both locations for a call that is unchanged and unique within its scope.
- An exact host tool return with unknown outcome stays in history without another click reminder. A process handle reports a running command. Ambiguous and pending requests retain the conditional guidance.
- Literal ripgrep and grep search patterns can include commands such as `cp`. Actual copies and redirects are still checked against their own destinations.
- The unused import check recognizes static ES imports and CommonJS bindings, including aliases. It checks references on the declaration line and skips comments, string examples and side-effect-only imports.
- Use `agentlint ci --rule-coverage` to see how many files of each suffix completed the naming, unused import, handler and size checks.
- `--review-scope` reports grouped and total path counts and lists `ungrouped_files` in JSON. A single shared word no longer assigns a supporting file to a multiword feature.
- Repeat `--stack-parent REF` in base-to-tip order to see the largest additions and removals in the supplied ranges. The combined comparison still determines each finding, severity and CI result.

## v2.16.1 (2026-12-26) — Reliable project checks, shell decisions and test evidence

- With `--require-complete`, an external check that cannot verify its checkout against the staged or committed input marks the scan incomplete and exits 1. JSON retains the checkout result and explains the mismatch. Default scans still report the checkout result.
- Project checks run once when a watched path is deleted or either side of a rename matches. File commands only run on surviving text files. Use explicit `Delete` and `Rename` triggers to select path transitions.
- Python checks distinguish instructions such as updating a preview from unsafe SQL construction using the expression, query clauses and execution context.
- Codex moves count changed lines and compare guards across the move. Whole-file deletions get one guard review prompt, with a narrow exception for ignored, untracked temporary output.
- Review scope groups related source names across platforms and shows the files and evidence behind each group. Split suggestions remain informational.
- Shell checks distinguish quoted search patterns, literal Python input and runtime credential lookups from redirects, file writes and embedded secrets. Ambiguous Python operations name the reason for the denial.
- A test command can save its exit status, show a log tail and return the original status. Output redirects preserve the exact suite selection. Unchecked pipelines and missing instrumentation results still leave a reminder.
- File creation warnings show the session window, worktree and project counts, plus up to three recent paths from that worktree. Each limit crossing produces one warning.
- Python syntax diagnostics use nearby project metadata from the relevant Git snapshot. When the interpreter differs, AgentLint suggests a version-pinned retry. Parsing failures remain visible in strict mode.

## v2.16.0 (2026-12-24) — Project test evidence and review context

- Hook denials identify the engine, adapter and decision ID. Add `--replay-sample` to `check --diagnostic-bundle PATH` to include a synthetic input for supported shell operations.
- Repeated attempts cannot lower the severity of shell write, file scope or workflow guards. Workflow denials point to the human approval process.
- Scope passing tests to changed projects, their Git revision and file contents. Use `evidence.suites` to map exact commands to one or more projects. The CI and evidence reports show which projects still need verification.
- Recognize AWK comparisons and diagnostics sent to stderr as read-only. Keep checks for shell output paths and AWK `print` and `printf` destinations.
- Keep test filename exemptions by default. Set `rules.exempt_native_test_roots: true` to exempt Swift, Kotlin and Java test helpers from both size rules.
- Show the original Python guard and possible new validation sites. Point to an earlier matching backfill before a migration adds a NOT NULL constraint. Both warnings remain when the change needs review.
- Use `agentlint ci --review-scope --diff TARGET...HEAD` to see a local breakdown by component and a single optional suggestion for splitting a large change. This advisory leaves findings and exit codes unchanged.

## v2.15.0 (2026-12-24) — Pack contracts and Python analysis

- Every built-in rule now has a positive example and controls for near misses, disabled rules, project selection and unsupported events. File rules also check equivalent write and edit results. The release checklist runs these cases against the wheel on Python 3.14.
- Python checks parse bare exceptions, wildcard imports and interpolated SQL. Quoted code and comments stay quiet. Unfinished code retains conservative checks with a partial-analysis diagnostic.
- The guard check reports the original line and enclosing scope of each missing Python guard, handler or cleanup block. A guard elsewhere in the file cannot cover the loss. Direct extractions still need a matching helper in the inspected change.
- Python, frontend, React and SEO rules honor per-rule settings before global defaults. Rules that inspect replacement fragments prefer the full proposed file when available.

## v2.14.1 (2026-12-24) — Reliable file checks and CI completion

- Project-specific packs run in their configured directories in live hooks, patch previews and CI. Deterministic native edits and full writes now supply the same proposed file to content rules. Ambiguous edits receive a follow-up check after the tool completes.
- CI retains every error and its severity regardless of source order. Live warning throttling and the unused-import grace period no longer suppress findings in CI.
- CI exits 2 for invalid policy or an unavailable pack. External checks with error severity require completion by default, including timeouts and unresolved placeholders. Use `required` to set this explicitly, and `--require-complete` to require complete analysis across the scan.
- JSON distinguishes passed, failed and incomplete scans.

## v2.14.0 (2026-12-24) — Python analysis and change-aware reports

- CI reports the engine's Python version and names the rule, file, snapshot and line when analysis is skipped or partial. A known guard that cannot be verified still raises a warning. Migration checks retain their whole-file fallback.
- Migration checks distinguish executable calls from comments and strings, inspect nested arguments, and check that a direct rollback recreates the same table and schema.
- The Python shell rule checks actual calls and common import aliases, including nested arguments. Quoted examples no longer trigger a denial. Incomplete edits and dynamically executed Python retain conservative text checks.
- `no-unnecessary-async` uses Python's syntax tree, reports the actual definition line, and recognizes async iteration, context managers, generators, interface stubs and FastAPI callbacks. Comments, strings and nested functions no longer count as awaits in the enclosing function.
- CI puts new findings first and collapses unchanged advisory findings from comparable checks. Use `--show-existing` for details or `--format json` for all findings. Every error remains visible and affects the exit code. External commands run only on the selected input.
- Both size rules recognize Kotlin, Swift and Java test filenames alongside the existing test patterns. Set `exempt_test_files: false` per rule to include test files. Git line counts in size warnings are per-file totals across the comparison.

Use the same Python version for AgentLint locally and in CI. For example, projects using Python 3.14 syntax can run `uvx --python 3.14 --from agentlint==2.14.0 agentlint ci --staged`.

## v2.13.1 (2026-12-24) — External check inputs and clearer diagnostics

- CI identifies the engine, policy sources, Git comparison and input for each external check. When checkout files differ from the scanned snapshot, CI explains the mismatch and keeps all checker findings.
- Use `{file.snapshot}` in a check command to pass the exact staged or committed bytes in a temporary read-only file. Existing commands, configuration and the working directory continue to use the checkout.
- Pass placeholder values separately from shell code, including in compound commands. Use each placeholder as a complete argument in trusted checker templates.
- Keep `sed` options and file destinations within their shell command, including lists with brace arguments. Reading a nearby `.env` or passing `-i` to `grep` no longer triggers a write denial.
- Show why a test run was skipped or inconclusive in `agentlint evidence` and `status --diagnostics`. Host approval history distinguishes earlier observations, stale requests and resolved calls. Only the host can confirm a current prompt.

## v2.13.0 (2026-12-24) — Git snapshots and test evidence

- Use `agentlint ci --staged` in Lefthook to review the index. Two-dot and three-dot ranges read both Git snapshots, including the merge base. CI uses Git additions and removals, checks size thresholds against the original content and reports identical pre/post findings once.
- Distinguish changed, evaluated, binary, deleted and unreadable paths. Set `scope: project` on an external command to run it once per CI scan. File placeholders keep per-file behavior. External programs still run in the current checkout.
- Recognize Gradle unit and connected tasks, Xcode, Swift, Playwright, Node, package-manager options and `evidence.test_commands`. Collection, dry runs and masked shell failures cannot establish success.
- Require a runner result or a structured report for Android instrumentation. A zero ADB exit alone cannot clear drift. Inspect passed, failed, skipped and unknown runs with `agentlint evidence --session-id SESSION`.
- Track drift by session, agent and worktree, including literal directory changes and Git `-C`. Warnings show three paths. Use `agentlint status --diagnostics --session-id SESSION` for the rest.
- Correlate host observations with tool completion, keep stale requests in history and show a shell scratch path in the initial patch denial. The checkout boundary and workflow pins are unchanged.

Upgrade the Python package and Claude Code plugin separately. Hosts that omit exit status and a reliable report now leave the reminder in place.

## v2.12.0 (2026-11-07) — Precise Approval Feedback and Scoped Authorization

Upgrade both the Python engine and the Claude Code plugin to receive these fixes.
Reload or trust native hooks when your host requires it, when it is safe to do
so without interrupting an existing approval request. Existing configuration,
pending host requests and retained delivery events are preserved.

### Added

- Human-issued, expiring `cloud-upload` grants bound to one source SHA-256,
  destination object and explicit size ceiling, with create-only behavior and
  an audit trail. Exact-object grants support GCS JSON API media uploads;
  `gcloud storage cp` destination inference is not treated as an exact-object
  guarantee. Large sources are hashed with bounded memory.
- Human-issued `secret-finding` grants for one reviewed fingerprint, rule and
  file, without excluding the whole file or editing repository policy.
- Compact status with `--summary`, JSON `--section` filters, `--conversation`
  and `--session-id` scoping, and explicit paginated `--history` and
  `--diagnostics` views.

### Fixed

- Deliver unchanged approval observations once per session across concurrent
  check and observer hooks. Emit genuine state changes, including completion,
  while retaining passive history separately from notification delivery.
- Preserve stable action identities across incomplete correlation and legacy
  records. Report requesting sessions, tool-call IDs, correlation confidence,
  observation timestamps and age without inventing live approval ownership.
  Unknown actionability remains unknown; past AgentLint decisions remain
  distinct from observed native approval requests.
- Keep default host history and disabled-cloud backlog output compact. Status
  reads never consume notifications or discard retained events. Command
  arguments remain private; inspect the exact command in the host approval UI.
- Recognize `wag-storage guard` wrappers and classify storage-copy source and
  destination separately. Preserve local-write and redirect checks, including
  cloud downloads and compound commands.
- Allow constrained literal `git cat-file -e` subprocess checks while keeping
  dynamic arguments, execution overrides, shadowed imports and visible
  execution-environment mutations uncertain or blocked.
- Recognize public XBRL axis constants without treating a TOKEN suffix alone
  as a credential. Report full assignment names, line numbers and redacted
  finding fingerprints. Patch checks identify introduced findings; full writes
  and scans retain full secret detection. Preserve npm credential checks while
  accepting bare public detector-prefix literals.
- Preserve typed Git object IDs in patch diagnostics while retaining credential
  redaction and strict ambiguous/mismatched-patch rejection.
- Use Python syntax for removed-handler and guard evidence. Recognize directly
  verified helper extractions within one inspected patch; reject unreachable,
  shadowed or mismatched relocation evidence and describe unverified local moves
  without asserting that handling disappeared globally.
- Resolve monorepo drift against actual paths and effective directory mappings.
  Require page evidence for SEO drift instead of inferring it from a manifest.

### Documentation

- Explain narrow upload and finding grants, native approval ownership, compact
  history inspection and retained event handling.
- Clarify that `.local/` is not automatically scratch space and show narrow
  evidence-file `allow_paths` configuration alongside `/tmp/` guidance.

## v2.11.0 (2026-11-05) — Accurate Diagnostics and Activity Observations

After upgrading, rerun setup for your native integration and reload or trust the
changed hooks where the host requires it. Activity reports last-observed state;
missing host telemetry stays unknown. The Claude marketplace plugin needs its
matching hook update separately; upgrading core alone does not update plugin hooks.

### Fixed

- Observe native approval waits and tool outcomes across all supported adapters,
  with minimized worktree/session-scoped status and parent resume context.
  Preserve pending observations, deduplicate invocation events, and report unknown
  when host state or attribution is unavailable. Passive observers never grant,
  cancel or replay requests. MCP gains the read-only `get_activity` tool.

- Scope shell-write matches and scratch exemptions to individual operations;
  preserve actual writes while allowing compound `sed`/`rg` reads.
- Distinguish Python mutations from inconclusive analysis, with source locations
  and value-redacted expressions; allow literal string replacement and cover
  JSON, hashing and helper-call inspection.
- Skip naming advice for deleted files and describe large file deletions explicitly.
- Parse Python imports with the AST, including multiline router imports.
- Recognize Codex `exec_command` tests, retain pending test states, and explain
  drift accounting with the latest recognized result and counted files.
- Guard shell output redirects independently of read-only programs, retain edits
  after explicit failed test responses, and reset stale outcomes for new ID-less actions.
- Allow literal grant help, recognize resolved macOS temporary paths, and keep
  parent traversal out of scratch exemptions. Expected account sets reduce
  read-only audit noise while preserving mutation checks.

### Documentation

- Rework the README, documentation homepage, and quickstart around a proposed action, actionable feedback, and a corrected proposal.
- Add integration coverage and task guides for branch protection, false positives, external linters, and shared policy.
- Expand rule examples and clarify default warnings, blocking checks, optional packs, SDK/MCP boundaries, and subagent coverage.
- Update supported-version information, package documentation links, and documentation contributor guidance.

## v2.10.1 (2026-10-24) — Command Intent and Verification Health

### Fixed

- Match scheduler commands, cloud account selectors and infrastructure previews
  against actual executables and arguments rather than local workflow flags or
  quoted status text. Preserve checks through supported literal launchers and
  conservative fallback for opaque execution.
- Recognize requirements installs after virtualenv/options flags, including
  quoted paths, without exempting a later ad-hoc install in a command list.
- Stop showing healthy hook coverage for missing, stale, disabled or
  other-project observations. Include observation warnings in status JSON,
  identify the repository in pack drift, and state pre-tool enforcement behavior.
- Alert on at least 1,000 retained queue events when cloud delivery is disabled;
  leave retention and deletion under human control.
- Check deterministic Write/Edit line-limit crossings before execution, with
  post-tool fallback and the existing warning severity by default.
- Do not record passing test evidence or clear drift when a pipeline, detached
  job, failure-recovery operator or later independent command can hide failure.
  Piped tests require a successful explicit pipefail setup in the same call.

## v2.10.0 (2026-10-20) — Precise Verification Guardrails

### Fixed

- Treat literal quoted stdin heredocs as input rather than file writes, while
  checking Python heredoc bodies for writes and keeping unknown syntax conservative.
- Exempt valid JSON data from the code-module line limit by default; allow
  opting back into JSON line checks with `max-file-size.exempt_json_data: false`.
- Scope drift counters and test receipts by session and actual Git worktree.
- Resolve absolute-path edits to their actual worktree, and keep evidence-only
  writes from invalidating tests of unchanged code.
- Suppress summaries of unchanged CLI findings without hiding separate tool errors.
- Preserve CLI stderr and configuration errors with line numbers during diff filtering.
- Label patch inspection errors, name the selected project in boundary failures,
  and use named Python scope anchors to disambiguate repeated hunk context.
- Preserve native exact-before-normalized matching for definition anchors,
  including indented definitions and whitespace variants elsewhere in the file.

### Added

- Human-issued `fixture-copy` approvals for exact, reusable, expiring local
  copies into fixture directories, bound to source SHA-256 and audited on use.

## v2.9.1 (2026-10-08) — Adapter Setup Fixes

### Fixed

- **OpenAI Agents SDK:** new `OpenAIAgentsAdapter.tool_input_guardrail()` returns
  a real SDK tool input guardrail (verified with openai-agents 0.23). The
  snippet printed by `agentlint setup openai` and the module docs now use it;
  they previously imported `openai.agents` and passed `guardrails=` to `Agent`,
  neither of which exists. `evaluate_tool_call()` accepts the adapter's own
  `shell`/`file_write`/`file_edit` names. `as_guardrail()` is deprecated.
- **`agentlint setup mcp`** prints the `agentlint-mcp` server command and an
  absolute project path (it printed the `agentlint` CLI path).
- **`agentlint setup generic`** prints the real `agentlint check --adapter
  generic` usage instead of a non-existent `webhook_url` setting.
- **Gemini:** hook output uses Gemini's event names in `hookEventName`
  (`AfterTool`, not `post_tool_use`).
- **Setup no longer overwrites settings it can't parse.** If an agent's
  settings file exists but isn't valid JSON/TOML (or isn't an object), setup,
  onboarding and `doctor --fix` stop with an error and leave the file untouched.
- `setup` no longer reports "Installed AgentLint hooks" for MCP, generic and
  OpenAI, which only print configuration.

---

## v2.9.0 (2026-10-08) — Precise Operations, Drift, Typed Approvals and Evidence

Follows 2.8.0: makes command checks precise and records human decisions and verification evidence. See [Approvals and evidence](docs/approvals-and-evidence.md).

### Added

- Parsed shell operations: commands are split on `&&`, `||`, `;`, `|`, `&` and
  newlines and classified as display, read-only or state-changing. Built-in
  operation guards see only state-changing operations; unmodelled syntax keeps
  raw-text checks.
- `allow_operations` per-rule allowances that exempt only the matching parsed
  operation (`binary` + `args_prefix` or `args_regex`).
- Pack drift detection in `status`, `status --json` and `doctor` for explicit
  `packs:` lists, with `drift_ignore_packs` for intentional omissions.
- Typed, expiring approvals: `agentlint approve grant|list|revoke`, ten action
  classes, repository- and optionally command-bound, audited, human-only
  (`approval-self-grant` blocks agent attempts).
- Evidence receipts and `agentlint evidence`: test-run receipts for recognized
  test commands (including redirected logs), external `review` /
  `deploy-verified` receipts via `evidence.receipts_dirs`.
- `RuleContext.tool_response` carries the PostToolUse result for exit status.

### Changed

- `no-destructive-commands`, `no-force-push` and `no-push-to-main` evaluate each
  operation separately.
- `drift-detector` recognizes `uv run pytest`, `python -m pytest` and other
  runners by parsed operation, ignores display text such as `echo pytest`, does
  not count runs reported as failed, and accepts fresh receipts at commit time.
- `doctor` notes rules that still use whole-command `allow_patterns`.
- `token-budget` counts only file-changing calls toward its mid-session
  warning by default (`count_tools`, use `all` for the previous behaviour).
  Shell and read calls still appear in the Stop summary. Integrations that send
  Bash post-tool events (Codex, and the Claude plugin from 2.9.0) no longer
  nudge long test/verification sessions to wrap up early.

### Security

- **Built-in rules now apply to Gemini, Kimi, Grok and Cursor shell/file tools.**
  `agentlint check` passed native tool names (`run_shell_command`, `Shell`,
  `WriteFile`, `write`, ...) straight to rules that only recognize `Bash`,
  `Write` and `Edit`, so on those agents most built-in checks — secrets,
  force-push, destructive commands and more — never fired. Native tool calls
  are now translated to the canonical names and input keys before evaluation.
  Claude Code, Codex and Continue were not affected.
- Gemini hooks now also match `run_shell_command`, Gemini CLI's shell tool.
  Re-run `agentlint setup gemini` to update an existing installation.

### Changed (hooks)

- Post-tool hooks installed by `agentlint setup` now include each agent's shell
  tool (`Bash`, `Shell`, `run_shell_command`, `bash`), so completed test runs
  are recognized and recorded as evidence. Re-run `agentlint setup <agent>` to
  update existing installations.

### Fixed

- `universal` and `quality` are now always active, as documented, including
  when `packs:` is listed explicitly or set per directory under `projects:`.
  Previously an explicit list silently dropped the quality pack (and universal,
  if omitted). Turn a core pack off deliberately with `exclude_packs: [quality]`.
- `git push -u origin feat/x && gh pr create --base main` is no longer reported
  as a push to `main`.
- Quoted arguments to read-only commands (`grep "rm -rf" log`,
  `git log --grep "DROP DATABASE"`) no longer trigger mutation guards.

---

## v2.8.0 (2026-10-08) — Coverage Truth and Actionable Diagnostics

Field feedback from Codex workspaces found the rules correct but the reporting
hard to trust. This release makes coverage, degraded operation and denials
explicit. See [Diagnostics](docs/diagnostics.md).

### Added

- `agentlint status` checks project **and user** scope hook files for every
  agent, parses wired events, and recognizes delegating wrapper scripts. Each
  agent is shown as configured -> enabled -> observed.
- Hook heartbeat: every `check` records event, tool type, project fingerprint,
  version and time (no content) so `status` can prove hooks actually run.
- `status --json` with agents, effective policy layers, per-rule origin,
  required rules, exceptions, cloud health and local protections.
- `agentlint check-patch` and MCP `check_patch`: preview a Codex `apply_patch`
  with the hook's exact validator and rules, read-only.
- AgentChute queue health: oldest pending age, size, last outcome and HTTP
  status, last success, next retry, soft-limit warnings (no auto-discard).
- `doctor --online` to refresh the cloud policy explicitly.

### Changed

- Patch denials name the file, hunk, first context line (credentials masked)
  and every candidate line; missing and ambiguous hunks are distinguished, and
  the correction explains what to change.
- Denials show `File: path:line`, and the policy source names the layer:
  built-in vs custom pack, required by workspace policy, configured in a
  repository file, or defaults.
- `doctor` is read-only by default (no policy refresh without `--online` or
  `--fix`), reports never-observed or stale hooks and degraded cloud delivery,
  and lists what is still enforced locally.
- HTTP 429/503 from AgentChute honour `Retry-After` (capped at one hour) and are
  classified separately from auth, client and network errors.
- `destructive-confirmation-gate` no longer suggests a non-existent
  `bypass_ops` setting.

### Fixed

- `doctor --fix` no longer installs a duplicate project-level integration when
  user-scope hooks or a wrapper already cover the platform.

---
## v2.7.1 (2026-10-06) — Python Reads and Advisory Codex Feedback

### Fixed

- Codex post-tool WARNING and INFO feedback stays advisory. Session-activity
  warnings no longer emit a blocking decision; effective ERROR violations
  still block, including warnings promoted by a strict policy.
- Simple, literal Python `-c` commands that construct pathlib paths or read
  files no longer trigger `no-bash-file-write` merely for using `Path` or
  `open`. Inspection parses syntax without executing the submitted code.
- Visible Python writes, unknown open modes, opener aliases and dynamic
  execution remain blocked. Unsupported flags and shell syntax retain
  conservative text detection.
- A redirect to a scratch or otherwise allowed shell path cannot exempt a
  Python write to a different destination.

---

## v2.7.0 (2026-10-03) — Reliable Hook Feedback and Scoped Policy Diagnostics

### Added

- Codex hook output validation and optional sanitized bundles via
  `agentlint check --diagnostic-bundle PATH`.
- `agentlint policy status --online` for a read-only AgentChute connection probe;
  local status now identifies active cached rules and restart guidance.
- Exact-command, repository-bound, seven-day maximum exceptions with a private
  usage audit. Required workspace and organization rules remain protected.
- Block feedback names the operation and policy source and gives a correction
  path, including for cached AgentChute rules.

### Fixed

- Codex post-tool errors return structured block JSON on exit 0, so feedback is
  consumed rather than lost on the exit-2 stderr path.
- Literal `env` wrappers around cloud inspection and quoted display examples
  avoid production/mutation false positives. Explicitly read-only `psql -c`
  transactions and repository-local `psql -f` scripts are recognized.
- New recording and AgentChute summaries omit raw command arguments, prompts,
  paths, URLs, search queries and task descriptions. Older recordings are not
  rewritten; review or clear them before sharing.
- Locked organization rules cannot be degraded by the circuit breaker.

---

## v2.6.1 (2026-10-01) — Codex PostToolUse Hook Output

### Fixed

- Post-tool warnings and errors now use the native `PostToolUse` event name in
  hook output. Codex no longer rejects AgentLint feedback because of the
  normalized `post_tool_use` value.

---

## v2.6.0 (2026-10-01) — Workspace Policy and Codex Patch Coverage

### Added

- Explicit, directory-scoped workspace defaults through `AGENTLINT_WORKSPACE_CONFIG`.
  Packs compose with repository policies; explicit per-rule exemptions remain intact.
- `workspace.required_rules` keeps selected built-in rules enabled through local
  overrides, per-file pack mappings, global ignores, inline ignores and circuit-breaker
  degradation. Required-rule evaluation failures block rather than silently passing.
- Native Codex `apply_patch` inspection of additions, updates, deletions and both sides
  of renames. Every file is checked before the tool runs; unsupported, ambiguous,
  oversized and out-of-project patches are rejected. Post-tool checks read actual files.

### Fixed

- Codex absolute paths now reach workflow and test/error-handling checks correctly.
- Mutation checks distinguish literal echo/printf data from executable syntax. Shell
  substitutions, compound commands, redirects, SSH and interpreter bodies stay checked.
- Production-name detection permits a narrow list of simple cloud inspection commands;
  unknown flags, mutating operations and compound shell forms retain existing checks.
- Native Codex hook input and workspace configuration failures return blocking errors.
- Test runs isolate agent-detection environment variables from the invoking coding agent.

### Migration

- Workspace composition is opt-in; existing project-only installations retain their
  configuration selection. Explicit per-rule exceptions remain policy decisions.
- Rerun `agentlint setup codex` in the intended scope to add the patch matcher, then
  review/trust changed definitions in Codex. Custom scoped wrappers must be updated
  deliberately. Arbitrary MCP mutations are not covered by the patch adapter.
- Organization policies remain separate and inspect the original command input.

---

## v2.5.5 (2026-07-29) — Community and Release Security

This patch release hardens AgentLint's release process and makes its community
reporting paths explicit. It does not intentionally change runtime behavior.

### Changed

- Disables the `setup-uv` cache while building production release artifacts.
- Expands the documented release gate to require a checked lockfile, complete
  Ruff formatting and linting, the full test suite, package builds, and an
  isolated installed-wheel CLI smoke test.
- Replaces the Code of Conduct contact placeholder with a private reporting
  address and `[CONDUCT][AgentLint]` subject prefix, and links that guidance
  from the contributing guide.
- Standardizes private vulnerability reports on the
  `[SECURITY][AgentLint]` subject prefix.

### Compatibility

- Existing rules, adapters, configurations, hook payloads, and CLI behavior
  remain unchanged.

---

## v2.5.4 (2026-07-29) — Quality and Release Hardening

This patch release strengthens AgentLint's development and publishing controls
without intentionally changing its public rule or adapter APIs.

### Changed

- Establishes a repository-wide Ruff formatting and linting baseline and
  enforces it in CI.
- Enables branch-aware coverage with a 95% combined floor; the release suite
  now contains 2,542 tests and reports 96.2% combined coverage.
- Extracts the local AgentChute queue command group from the main CLI module,
  creating the first dedicated boundary for continued CLI decomposition.
- Expands MCP server coverage from 68% to 94%, including generic event checks,
  session tools/resources, and server startup.
- Pins GitHub Actions to immutable commit SHAs, disables checkout credential
  persistence, uses frozen lockfile installs, and smoke-tests the built wheel.
- Verifies source, tests, wheel installation, and trusted-publishing artifacts
  before production releases; adds a manual TestPyPI workflow.
- Adds Dependabot, CODEOWNERS, and regression tests for version consistency,
  immutable workflow actions, and OIDC-only publishing.

### Compatibility

- Existing configurations, rules, adapters, hook payloads, and CLI command
  names remain compatible.
- The legacy `agentlint.setup` re-exports remain available.

---

## v2.5.3 (2026-05-25) — AgentChute Queue Baseline

This patch release fixes AgentChute onboarding for existing AgentLint users
with local event history.

- Fixes `agentlint queue flush`, which could crash because the CLI wrapper did
  not pass the newer queue batch/time-budget arguments.
- Baselines the local AgentChute queue when a machine is paired with a new
  license key, so pre-pairing local history is not uploaded as fresh dashboard
  activity.
- Adds `agentlint queue discard-pending --yes` for support cases where a user
  intentionally wants to advance the local queue cursor without uploading
  pending events.
- Improves `agentlint policy explain` by listing active rule IDs, making policy
  template debugging easier.
- Adds regression coverage for the `block-curl-sh` policy template simulation.

---

## v2.5.2 (2026-05-25) — AgentChute Credential Persistence

This patch release fixes the first-run AgentChute pairing flow so users can run
`agentlint login`, `agentlint onboard --yes`, and `agentlint test --flush` in
the same terminal without manually sourcing their shell profile.

- Adds an AgentLint-owned local AgentChute credentials file with `0600`
  permissions, while keeping environment variables as the highest-precedence
  override for CI and manual setups.
- Teaches AgentChute clients, feeds, policy refresh, `status`, `doctor`,
  `env`, `login`, and `onboard` to resolve credentials consistently from env
  vars first and the local credentials file second.
- Keeps shell-profile persistence for future terminals, but makes the current
  CLI process usable immediately after dashboard pairing.
- Adds regression coverage so tests never read the developer's real local
  AgentChute credentials.

---

## v2.5.1 (2026-05-24) — Stop Hook Report Formatting

This patch release keeps the Stop hook session summary readable in coding-agent
UIs that flatten hook output.

- Keeps the session metrics on one line so reports render as
  `Rules evaluated: 7  |  Passed: 4` instead of `Rules evaluated: 7Passed: 4`.
- Adds regression coverage for the compact session report header.

---

## v2.5.0 (2026-05-23) — Local-First NVD CVE Enforcement

This release aligns AgentLint with AgentChute's NVD ingestion work. AgentLint
can now enforce critical NVD intelligence locally from the cached AgentChute
feed while preserving the invariant that hook evaluation never depends on the
network.

### Added

- Added `no-nvd-critical-cve-install`, a universal hybrid rule that consumes the
  cached AgentChute `nvd-cves` feed with `allow_network=False`.
- Blocks exact CPE product+version matches for CVEs with `CRITICAL` severity or
  CISA KEV metadata when agents run pinned package installs or container pulls.
- Added coverage for npm/yarn/pnpm, pip, cargo, apt/apt-get, and Docker
  artifact extraction plus malformed/stale feed fallback behavior.

### Compatibility

- AgentChute remains optional. If no license, cache, or feed is available, the
  rule self-degrades to no-op.
- Enforcement is intentionally exact-match only for v1 to avoid broad package
  name false positives from CPE data.

---

## v2.4.0 (2026-05-19) — AgentChute Local-First Onboarding

This release aligns AgentLint with the AgentChute pilot experience: local-first
policy enforcement, automatic durable event delivery, and one-command setup
flows that do not require users to understand hook files or queue internals.

### Added

- Added `agentlint onboard` for updating/installing AgentLint, detecting coding
  agents, installing or repairing hooks, saving AgentChute environment values,
  validating connectivity, and running a safe verification event.
- Added `agentlint login` for AgentChute dashboard pairing, plus `agentlint
  setup-agent` for adding or repairing Codex, Claude Code, Cursor, Gemini,
  Kimi, Grok, and Continue hook integrations.
- Added `agentlint status`, `agentlint doctor --fix`, `agentlint test`,
  `agentlint test-policy`, `agentlint queue ...`, `agentlint env ...`, and
  `agentlint policy ...` commands for supportable first-run diagnostics.
- Added declarative AgentChute policy cache support with local-only hook
  evaluation, strict schema validation, safe predicates, and self-degrading
  behavior when cloud policy is missing or invalid.
- Added durable AgentChute event queueing and automatic background flushing so
  API outages do not block hooks and normal users do not need to run manual
  sync commands.
- Added a repo-local dogfood `agentlint.yml` so AgentLint uses its own rules in
  development without enabling paid AgentChute upload by default.

### Changed

- Changed the default AgentChute API origin to `https://api.agentchute.com/v1`
  to match the deployed AgentChute product and dashboard docs.
- Changed Codex setup to write `[features].hooks = true` and remove deprecated
  or misplaced `codex_hooks` keys from `~/.codex/config.toml`.
- Kept `agentlint sync` available as a support/debug flush command, while the
  primary delivery path is now local spool plus automatic background upload.

### Compatibility

- Existing local AgentLint rules and hook integrations remain valid.
- AgentChute policy and upload behavior remain opt-in through
  `AGENTCHUTE_ENABLED=true` plus a license key.
- Cloud policies are declarative JSON only; AgentLint never executes
  cloud-provided Python or JavaScript.

---

## v2.3.1 (2026-05-15) — AgentChute Onboarding Polish

This release applies first-run AgentChute setup feedback from local Codex
dogfooding. It makes the install path less ambiguous and keeps diagnostics from
mutating or crashing on the local sync queue.

### Changed

- `agentlint init --team-key ...` now prints `AGENTCHUTE_API_URL` alongside the
  license key and enable flag, so local AgentChute tests keep targeting the
  local API instead of silently falling back to production defaults.
- `agentlint setup codex` now enables `codex_hooks = true` under `[features]` in
  `~/.codex/config.toml`, and repairs stale root or nested `codex_hooks` keys
  that can make Codex fail to load its config.
- Codex, Claude Code, and Cursor setup docs now include AgentChute local testing
  env vars and restart/reload guidance.
- `agentlint sync --dry-run` now counts queued events without acquiring the
  flush lock or advancing the delivery cursor.
- AgentChute queue flushing now treats lock acquisition failures as a locked
  queue instead of crashing.

### Compatibility

- Existing hook files and AgentLint configs remain valid.
- Codex users must still restart Codex after enabling hooks; Codex loads hooks
  when the session starts.

---

## v2.3.0 (2026-05-14) — CI Signal Polish

This release applies real-world Codex and AgentLint dogfooding feedback. It
keeps CI adoption safe by preserving INFO-as-non-blocking behavior while
reducing repeated output and avoiding framework-convention false positives.

### Changed

- `no-unnecessary-async` is now FastAPI-aware and skips route handlers such as
  `@router.get(...)` and `@app.post(...)` by default.
- `agentlint ci --format text` now groups repeated findings by file, rule, and
  severity while leaving JSON output unchanged.
- Added per-rule `ignore_paths` as an accepted-pattern alias for documented
  local conventions.
- Documented `ignore_fastapi_routes`, per-rule `ignore_paths`, and `reason`
  examples in the sample config and README.

### Compatibility

- INFO findings still do not fail CI by default.
- Teams that want strict async-route checks can set
  `rules.no-unnecessary-async.ignore_fastapi_routes: false`.
- Existing `allow_paths` behavior is unchanged.

---

## v2.2.1 (2026-05-10) — Install Experience Polish

This release removes the last extra-step surprise from AgentChute setup.
`pip install agentlint` now includes the HTTP client dependency needed for
team sync, so users do not need to know about an optional extra before their
first event can reach AgentChute.

### Changed

- Added `agentlint --version` for quick install verification.
- Made `requests>=2.31` a base dependency so AgentChute policy, feed, and event
  sync work from the default install.
- Removed the obsolete `agentchute` optional extra.

### Compatibility

- Existing local rules, MCP usage through `agentlint[mcp]`, and all platform
  adapters remain unchanged.
- `pip install agentlint[agentchute]` is no longer supported.

---

## v2.2.0 (2026-05-10) — Public Docs Cleanup

This release cleans the public repository after the AgentChute-ready 2.1.0
release. It keeps user-facing setup and reference docs, removes internal
planning/release artifacts, and makes the main README less Claude-centric.

### Changed

- Core README now presents platform setup through a neutral platform matrix and
  links to per-platform setup guides instead of embedding a long Claude manual
  hook configuration.
- Added `docs/README.md` as a public docs index.
- Removed internal implementation plans, release checklists, and unpublished
  pack specs from the public docs tree.

### Compatibility

- No runtime behavior changes.
- Existing Claude Code, Cursor, Codex, Gemini, Kimi, Grok, Continue, OpenAI
  Agents SDK, MCP, and generic integrations are unchanged.

---

## v2.0.0 (2026-05-01) — Multi-Platform Agent Guardrails

AgentLint is now agent-agnostic. What started as Claude Code guardrails now
supports **10 AI coding agent platforms** with a unified adapter architecture.

### New Platform Adapters

- **Kimi** (Moonshot AI) — Hooks via `~/.kimi/config.toml`. 13 lifecycle events.
  TOML config, stdin JSON protocol, `permissionDecision: "deny"` blocking.
- **Grok** (xAI) — Hooks via `~/.grok/user-settings.json`. 16 lifecycle events.
  Claude-compatible JSON protocol.
- **Gemini** (Google) — Hooks via `.gemini/settings.json`. 11 lifecycle events.
  Unique event taxonomy (BeforeTool/AfterTool/BeforeAgent/AfterAgent).
  Custom `GeminiHookFormatter` with `decision: "deny"` blocking format.
- **Codex** (OpenAI) — Hooks via `~/.codex/hooks.json`. 6 lifecycle events.
  Bash-only PreToolUse coverage (apply_patch/MCP gaps documented).
  Supports both modern `permissionDecision` and legacy `decision: "block"`.
- **Continue.dev** — Hooks via `.continue/settings.json`. 17 Claude-compatible
  lifecycle events. Merges with `.claude/settings.json` natively.

### Architecture

- **Generic `AgentEvent` taxonomy** — 17 lowercase normalized events
  (`pre_tool_use`, `post_tool_use`, `stop`, etc.) abstract across all platforms.
- **`NormalizedTool` enum** — Cross-platform tool categories (`file_write`,
  `shell`, `sub_agent`, etc.) so rules work everywhere without per-platform
  rewrites.
- **`AgentAdapter` ABC** — Every platform implements event translation,
  tool normalization, config file read/write/merge/remove, and output formatting.
- **`OutputFormatter` protocol** — Platform-specific formatters translate
  violations into the native hook protocol (JSON deny, exit codes, etc.).
- **Auto-detection** — CLI `--adapter` flag or env vars (`KIMI_SESSION_ID`,
  `GROK_SESSION_ID`, `GEMINI_SESSION_ID`, `CODEX_SESSION_ID`,
  `CONTINUE_SESSION_ID`, etc.) automatically select the right adapter.
- **Backward compatibility** — `HookEvent` aliases preserved. Existing Claude
  Code setups work unchanged. `CLAUDE_PROJECT_DIR` / `CLAUDE_SESSION_ID` still
  recognized with generic `AGENTLINT_*` vars taking precedence.

### Existing Adapters (unchanged)

- **Claude Code** — `.claude/settings.json` (17 events)
- **Cursor** — `.cursor/hooks.json` (16 events)
- **OpenAI Agents SDK** — Guardrail-based (`evaluate_tool_call`, `as_guardrail`)
- **MCP** — FastMCP server + local evaluation mode
- **Generic** — HTTP/webhook for custom frameworks

### Internal

- `core/models.py` — `_PLATFORM_TOOL_MAPS` registry maps each platform's
  native tool names to `NormalizedTool`. `RuleContext.normalized_tool` now
  looks up the correct map based on `agent_platform`.
- `cli.py` — `_resolve_adapter()` expanded to 10 platforms with env-based
  auto-detection priority chain.
- `formats/gemini_hooks.py` — New formatter for Gemini CLI's unique
  `decision: "deny"` + `hookSpecificOutput` protocol.

### Documentation

- `README.md` — Updated to agent-agnostic positioning
- `docs/adapters.md` — Guide for writing custom adapters
- `docs/migration-v2.md` — Migration guide from v1.x
- `docs/setup-claude.md`, `docs/setup-cursor.md`, `docs/setup-kimi.md`,
  `docs/setup-grok.md`, `docs/setup-gemini.md`, `docs/setup-codex.md`,
  `docs/setup-continue.md`, `docs/setup-openai.md`, `docs/setup-mcp.md`,
  `docs/setup-generic.md` — Per-platform setup guides

### Tests

+127 net new adapter tests. Total: 2064 tests, 97% coverage.

---

## v1.10.0 (2026-04-26) — FP Tuning, Visibility & a Real Bug Fix

User feedback after v1.9.x heavy sessions said "keep all the rules, fix the
over-firing." This release does that: ephemeral-path exemptions for noisy
file-write/destructive rules, migration-aware diff and sprawl checks, and a
real bug fix in `no-dangerous-migration`. It also makes the circuit breaker
visible — degradation is no longer silent — and adds `reason="..."`
auditability to inline ignore directives.

### Features

- **Shared `is_safe_path` utility** (`agentlint.utils.paths`) — central
  `/tmp/`, `/var/folders/`, `/private/tmp/` recognition with `$TMPDIR`
  resolution. Single source of truth across rules.
- **Ephemeral path exemptions** — `rm -rf /tmp/foo`, `echo > /tmp/x.txt`,
  `tee /tmp/y.log` and similar redirects/copies to scratch directories no
  longer fire `no-destructive-commands` or `no-bash-file-write`. Both
  rules accept a per-rule `safe_path_prefixes` list to add custom paths.
- **`no-file-creation-sprawl` exempt_paths** — `tests/`, `docs/`,
  `alembic/versions/`, `migrations/versions/`, `spec/`, `__tests__/` are
  exempt by default so test/doc proliferation no longer pushes agents to
  cram unrelated logic into one file to dodge the cap. Configurable via
  `exempt_paths`.
- **`no-large-diff` migration exemption** — Alembic, Rails `db/migrate/`,
  and `migrations/versions/` files are recognized as single conceptual
  units; the diff cap no longer fires on a 220-line migration. Honors
  the shared `migration_paths` config used by `no-dangerous-migration`.
- **`drift-detector` commit-boundary firing** — additive PRE_TOOL_USE
  warning fires once when an agent attempts `git commit` after editing
  more files than the threshold without running tests. Mid-session
  warning unchanged. `--no-edit` and `--amend --no-edit` are skipped.
- **Circuit breaker visibility** — degraded violations now show a
  compact `[degraded after N fires — see summary]` prefix. When a rule
  transitions to OPEN, a one-time agent-visible notice is queued via
  `session_state["circuit_breaker_pending_notices"]`. Per-rule
  transition history surfaces in the session summary.
- **`circuit_breaker.never_degrade` config** — extend the built-in
  security set (`no-secrets`, `no-env-commit`) with project-specific
  rules you want treated as real signals that must not be silently
  de-escalated.
- **Inline ignore reasons** — `# agentlint:ignore <rule-id> reason="..."`
  is now supported (single or double quotes). Reasons surface in the
  session summary so suppressions are auditable rather than anonymous.
- **Session summary** — three new fields: `inline_ignores`,
  `circuit_breaker_per_rule` (with full transitions), and
  `rule_fire_rates`. All additive — old downstream parsers unaffected.

### Fixes

- **`no-dangerous-migration` AST-scoped detection** (TRUE BUG FIX) —
  Operations are now evaluated within their enclosing function. An
  `op.drop_column()` or `op.drop_table()` inside `def downgrade()` is
  the expected inverse of an upgrade and no longer fires. The rule
  also now correctly requires `op.create_table()` *in downgrade()* to
  declare a `drop_table` reversible (was: anywhere in the file — a real
  false-negative). Falls back to whole-file scanning on `SyntaxError`
  so malformed migrations still get best-effort checks.
- **`no-destructive-commands` shell quoting** — paths with spaces
  (`rm -rf '/tmp/path with spaces'`) are now correctly tokenized via
  `shlex` for safe-path detection, instead of split on whitespace.

### Internal

- New `agentlint.utils.paths` module with `is_safe_path()` and
  `SAFE_PATH_PREFIXES` constant.
- `filter_inline_ignores()` gained `file_path` and `session_state`
  kwargs to record overrides for reporting. Existing call site in
  `cli.py` updated.

### Tests

+95 net new tests. Total: 1877 tests, 97% coverage.

## v1.9.1 (2026-04-14) — CLI Tool Awareness

### Fixes

- **Cloud CLI tool awareness** — `bq cp`, `aws s3 cp`, `kubectl cp`, `gsutil cp` and other cloud CLI subcommands no longer trigger `no-bash-file-write`. Known CLI tools recognized by binary name. Configurable via `safe_binaries`.
- **`no-destructive-commands` strip + CLI skip** — `bq query "DROP TABLE foo"` no longer fires. Quoted SQL is stripped, and known CLI tools skip SQL patterns. Shell-destructive patterns (rm -rf) still always fire.
- **`--force-with-lease` differentiated** — `--force` to main = ERROR, `--force-with-lease` to main = WARNING, `--force-with-lease` to feature = INFO.
- **`commit-message-format` skips `--no-edit`** — `git commit --amend --no-edit` no longer lints the preserved message.
- **`dependency-hygiene` message improved** — Suggestion now mentions global dev tools can be ignored.

### Tests

27 new tests. Total: 1782 tests, 97% coverage.

## v1.9.0 (2026-04-14) — Brownfield Noise Reduction

Major release addressing the #1 user complaint: noise on established codebases with large pre-existing files.

### Features

- **Global `ignore_paths`** — Skip all rules for matching files: `rules: { ignore_paths: ["**/legacy/**"] }`. Uses fnmatch glob patterns.
- **Per-rule `allow_paths`** — Skip specific rules for matching files: `rules: { max-file-size: { allow_paths: ["**/big.py"] } }`. Works with `get_rule_setting` cascade.
- **Inline ignore directives** — `# agentlint:ignore-file`, `# agentlint:ignore <rule-id>`, `# agentlint:ignore-next-line`. Suppresses both WARNING and ERROR violations (explicit user intent).
- **Hook timing info** — `agentlint report --summary` shows total evaluation time and average per hook call. Helps diagnose slow sessions.

### Fixes

- **`max-file-size` only fires when crossing threshold** — Editing a pre-existing 1600-line file no longer triggers. Only fires when a file grows past the limit (new file or existing file that crosses).
- **`no-large-diff` exempts non-code files** — `.md`, `.yml`, `.json`, `.txt` files are exempt by default. Skill/prompt files no longer trigger.
- **`no-dead-imports` `__future__` fix** — `from __future__ import annotations` no longer flagged as unused.

### Tests

121 new tests. Total: 1755 tests, 97% coverage.

## v1.8.1 (2026-04-13) — Alembic Migration Exemption

### Fixes

- **`naming-conventions` exempts migration files** — Alembic revision filenames like `92cd48a3c5f4_change_merged_from_.py` no longer trigger false positives. Files in paths containing `alembic`, `migrations`, or `versions` are exempt by default. Configurable via `migration_paths`.

### Documentation

- **`auto_suppress_after` safety guarantee documented** — ERROR-severity rules are NEVER auto-suppressed, regardless of config. Per-rule pattern documented as recommended best practice.

### Tests

4 new tests. Total: 1634 tests, 97% coverage.

## v1.8.0 (2026-04-12) — Monorepo Fix + False Positive Elimination

User feedback from real monorepo migrations. Fixes config discovery from subdirectories, eliminates false positives on quoted string arguments, and adds setup preview.

### Fixes

- **`CLAUDE_PROJECT_DIR` consistency** — All 10 CLI commands now respect `$CLAUDE_PROJECT_DIR`. Previously 6 commands (`ci`, `init`, `setup`, `doctor`, `uninstall`, `import-agents-md`) only used `os.getcwd()`, causing config-not-found errors when running from subdirectories.
- **False positive on quoted string arguments** — `dependency-hygiene` and `no-bash-file-write` no longer match patterns inside double-quoted strings. `gh pr create --body "verify pip install works"` no longer triggers. Content inside `$(...)` command substitutions is preserved.
- **`list-rules` event display** — Now shows all events per rule (was only showing the first). Multi-event rules display correctly (e.g., `PreToolUse, PostToolUse`).

### Features

- **`setup --dry-run`** — Preview what `agentlint setup` would write to settings.json without modifying files.

### Tests

19 new tests. Total: 1629 tests, 97% coverage.

## v1.7.3 (2026-04-10) — drift-detector Fire Once

### Fixes

- **`drift-detector` fires once, not repeatedly** — Previously fired on every edit after the threshold was crossed (35 times for a 28-file feature). Now fires once when the threshold is crossed, then stays silent until tests are run. Resets after test run.
- **`drift-detector` default threshold raised to 15** (was 10) — Modern layered architectures routinely require 12-20 files per feature. Configurable via `threshold: N`.

### Tests

2 new tests. Total: 1610 tests, 97% coverage.

## v1.7.2 (2026-04-09) — Actionable Warnings

### Fixes

- **`max-file-size` shows delta** — Message now shows `+N over` and suggestion says exactly how many lines to remove. Before: `File has 401 lines (limit: 400)`. After: `File has 401 lines (limit: 400, +1 over)` with suggestion `Remove 1 line or split into smaller modules.`
- **`no-dead-imports` grace period** — No longer fires prematurely when imports are added before the code that uses them. Violations are deferred until a subsequent edit to the same file confirms the imports are still unused. Disable with `grace_period: false` for immediate feedback.

### Tests

8 new tests. Total: 1608 tests, 97% coverage.

## v1.7.1 (2026-04-09) — Test File Exemption for no-large-diff

### Fix

- **`no-large-diff` exempts test files by default** — Test files (`test_*`, `*_test.*`, `*.spec.*`, `*.test.*`, `*_spec.*`, `conftest.py`) are no longer penalized for large diffs. Comprehensive tests are inherently verbose and should not be discouraged by a quality tool. Configurable via `exempt_test_files` (default `true`) and `test_file_patterns`.

### Tests

5 new tests. Total: 1600 tests, 97% coverage.

## v1.7.0 (2026-04-08) — Session Summary + MCP Documentation

Two features: session-wide violation tracking with a dashboard CLI, and comprehensive MCP server documentation.

### Features

- **Session summary dashboard** — `agentlint report --summary` shows cumulative violations, top rules, files touched, suppressed rules, circuit breaker state, and subagent activity. `--format json` for structured output.
- **Violation log tracking** — Every `check` invocation accumulates violation counts in `session_state["violation_log"]`. The Stop report now includes cumulative totals and top 5 rules when the log has data.
- **MCP server documentation** — New `docs/mcp.md` guide: value proposition (pre-validate to avoid block-retry loops), quickstart, full tool reference with parameter tables and return schemas, workflow recipes, troubleshooting.
- **MCP schema contract test** — Verifies that `check_content` violation dicts always contain all 6 documented fields (`rule_id`, `message`, `severity`, `file_path`, `line`, `suggestion`).
- **Cross-references** — README MCP section expanded with `suppress_rule` tool and link to full guide. `docs/configuration.md` MCP section links to the new guide.

### Tests

~22 new tests. Total: ~1593 tests, 96% coverage.

## v1.6.0 (2026-04-08) — Production Feedback Mega Release

Real-world feedback from production monorepo usage. Global config defaults, warning suppression, diff-only CLI integration, and drift detector extension filtering.

### Features

- **Global config defaults** — Set `strict_mode`, `allow_paths`, or any key at the top level of `rules:` and it cascades to all rules. Per-rule overrides still win. New `get_rule_setting()` function.
- **Warning acknowledgment** — `agentlint suppress <rule-id>` silences a warning for the rest of the session. `--list` and `--clear` flags. MCP `suppress_rule` tool. ERRORs are never suppressed (safety invariant).
- **Auto-suppress** — Set `auto_suppress_after: N` in config to auto-suppress rules after N consecutive fires. Per-rule override supported. Resets when rule stops firing.
- **CLI integration global defaults** — Top-level `timeout`, `severity`, `diff_only`, `max_output`, `on` in `cli-integration` config apply to all commands. Per-command overrides still win.
- **CLI integration `diff_only` mode** — When `diff_only: true`, CLI output is filtered to only violations on changed lines. Pre-existing violations are suppressed.
- **Drift detector extension filter** — Only code files (`.py`, `.ts`, `.go`, etc.) count toward drift threshold. Config files and docs no longer inflate the count. Configurable via `extensions` list.
- **Status per-project packs** — `agentlint status` now also displays monorepo project→pack mappings (extends v1.5.0 monorepo support).
- **CLI integration `auto-fix` mode** — Set `mode: auto-fix` for deterministic fixers (ruff format, prettier, black). Runs silently on every Write/Edit — no violation on success, only on actual failure.
- **Doctor tool recipes expanded** — Adds prettier, tsc, biome, golangci-lint, rubocop to existing ruff/mypy/black recipes. Ruff now suggests both check + format commands.
- **Suppress `--remove`** — Unsuppress a single rule without clearing all (`agentlint suppress --remove RULE_ID`).

### Tests

~35 new tests. Total: ~1555 tests, 96% coverage.

## v1.5.1 (2026-04-08) — Heredoc Commit Message Fix + Quality Docs

### Fixes

- **`commit-message-format` heredoc parsing** — Commits using heredoc format (`git commit -m "$(cat <<'EOF'...EOF)"`) were silently skipped. Now parsed and validated.
- **Quality rules documentation** — All 7 quality rules now have full config reference in `docs/configuration.md`. Previously `max_subject_length` and `format` options were undocumented, causing users to guess wrong config keys.

### Tests

1519 tests, 96% coverage.

## v1.5.0 (2026-04-08) — Monorepo Support

### The change

Different subdirectories can now use different rule packs:

```yaml
projects:
  frontend/:
    packs: [universal, frontend, react]
  backend/:
    packs: [universal, python]
  infra/:
    packs: [universal, security, autopilot]
```

Files outside any project prefix fall back to the global `packs:` list. Longest prefix wins for nested projects.

### Design

Zero changes to the engine. Project resolution happens in config — `resolve_packs_for_file()` finds the matching project, `with_packs()` creates a config copy with the right packs. The engine just sees packs, same as always.

### Tests

1511 tests, 96% coverage.

## v1.4.0 (2026-04-08) — MCP Server

### The change

AgentLint is now an MCP server. Claude (and any MCP client) can query rules, check content, and read configuration programmatically.

### Tools

- **`check_content(content, file_path, event?)`** — Pre-validate code against rules before writing. Avoids the block-then-retry loop from PreToolUse hooks.
- **`list_rules(pack?)`** — List all rules, optionally filtered by pack.
- **`get_config()`** — Read current configuration.

### Resources

- **`agentlint://rules`** — All rules as structured data
- **`agentlint://config`** — Current effective configuration

### Install

```bash
pip install agentlint[mcp]    # includes fastmcp
agentlint-mcp                 # run via stdio
```

### Tests

1498 tests, 96% coverage.

## v1.3.0 (2026-04-07) — CI Mode + Doctor Recipes

### CI Mode

New `agentlint ci` command scans changed files and reports violations for CI pipelines:

```bash
agentlint ci                              # scan uncommitted changes
agentlint ci --diff origin/main...HEAD    # scan PR diff
agentlint ci --format json                # machine-readable output
```

Exit 0 = clean or warnings only. Exit 1 = ERROR violations found. Same rules, same config, different trigger.

### Doctor CLI Recipes

`agentlint doctor` now detects ruff, mypy, pytest, and black in PATH and suggests CLI integration config when no commands are configured.

### Tests

1483 tests, 96% coverage.

## v1.2.0 (2026-04-07) — Quality Rules from Community Research

### The change

Three new quality pack rules addressing top pain points from the Claude Code and AI coding communities.

### New rules

- **`no-large-diff`** (PostToolUse, WARNING) — Warns when a single Write/Edit adds >200 or removes >100 lines. Forces smaller, reviewable changes. Inspired by: "I don't trust any commit over 1k lines."
- **`no-file-creation-sprawl`** (PostToolUse, WARNING) — Tracks new files per session. Warns after 10+ new files. Inspired by: "Why vibe coded projects fail" (8278 upvotes on Reddit).
- **`naming-conventions`** (PreToolUse, INFO) — Checks file names against language conventions (snake_case for Python, camelCase for TS/JS, PascalCase for TSX/JSX). Accepts kebab-case for React components. Exempts index, test files, and common config files. Inspired by: "2500 lines of perfect code but named a directory wrong" (1740 upvotes).

### Tests

1467 tests, 96% coverage.

## v1.1.0 (2026-04-07) — File-Scope Governance

### The change

New PreToolUse rule that restricts which files the agent can read/write based on configurable allow/deny glob patterns. Addresses the #1 safety gap reported by the community — agents deleting files, overwriting archives, and accessing sensitive paths.

```yaml
rules:
  file-scope:
    allow: ["src/**", "tests/**", "docs/**"]
    deny: ["*.env", "credentials/**", "/etc/**", "/boot/**"]
```

### Design

- **Deny wins over allow** — if a file matches both, it's blocked
- **Zero-config = inactive** — rule does nothing without explicit config
- **Blocks Write, Edit, Read, Bash** — extracts file paths from Bash commands (cat, rm, cp, mv)
- **Path traversal blocked** — `os.path.realpath()` prevents `../` attacks
- **macOS symlink handling** — matches against resolved, original, relative, and basename paths

### Tests

1432 tests, 96% coverage. 100% coverage on file_scope.py.

## v1.0.0 (2026-04-07) — CLI Integration

### The change

AgentLint becomes a platform. The new `cli-integration` rule runs any command-line tool as a PostToolUse check — linters, scanners, test runners, custom scripts. One rule replaces three roadmap items.

```yaml
rules:
  cli-integration:
    commands:
      - name: ruff
        on: ["Write", "Edit"]
        glob: "**/*.py"
        command: "ruff check {file.path} --output-format=concise"
        timeout: 10
        severity: warning
```

### Placeholders

Template placeholders (`{file.path}`, `{file.stem}`, `{file.dir}`, `{project.dir}`, `{tool.name}`, `{session.changed_files}`, `{env.VARNAME}`) resolve from the hook context. All values are **shell-escaped via `shlex.quote()`** to prevent injection from adversarial file names. File paths outside the project directory are rejected.

### Doctor

`agentlint doctor` now validates CLI integration commands — warns if configured binaries aren't in PATH.

### Tests

1412 tests, 96% coverage.

## v0.9.10 (2026-04-02) — Status Count Fix

### Fix

- **`status` active rule count** — Was counting orphaned custom rules (pack not in `packs:` list) as "active". Now only counts rules the engine will actually evaluate.
- **README example consistency** — Custom rule example now uses `pack = "myproject"` matching the activation config below it.

### Tests

1357 tests, 96% coverage.

## v0.9.9 (2026-04-02) — First-Class Custom Packs

### The change

Custom packs are now first-class citizens. Add your custom pack name to `packs:` and it works everywhere:

- `list-rules --pack fintech` shows your custom rules
- `doctor` warns when custom rules have orphaned packs (pack not in `packs:`)
- `init` template hints at custom pack usage
- Config no longer warns about "unknown pack" when `custom_rules_dir` is set

### Fixes

- **`list-rules` now shows custom rules** — previously only showed built-in packs
- **`list-rules --pack <name>` works for custom packs** — `--pack fintech` filters to fintech rules only
- **`list-rules --pack universal` includes custom rules with `pack = "universal"`** — was silently hiding them
- **`doctor` validates `custom_rules_dir`** — warns if directory missing, empty, or packs orphaned
- **reporter.py docstring updated** — accurately reflects additionalContext usage

### Tests

1356 tests, 96% coverage.

## v0.9.8 (2026-03-31) — Advisory Output Now Influences Agent Behavior

### The problem

PostToolUse and PreToolUse advisory violations (WARNING/INFO) were delivered via `systemMessage`, which is a user-facing notification only. The agent saw the text but had no protocol-level reason to act on it — explaining why rules like `no-unnecessary-async` were routinely ignored.

### Fix

Advisory output now uses the correct Claude Code hook protocol channels:

- **PreToolUse advisory** (WARNING/INFO, no errors): `hookSpecificOutput.additionalContext` — injected into agent context before tool runs
- **PostToolUse WARNING**: `decision: "block"` + `reason` + `additionalContext` — strongest advisory signal
- **PostToolUse INFO**: `hookSpecificOutput.additionalContext` — agent sees it in reasoning context
- **Other events** (Stop, Notification): `systemMessage` unchanged

### Tests

1345 tests, 96% coverage.

## v0.9.7 (2026-03-30) — Git mv/cp False Positive Fix

### Fixes

- **`no-bash-file-write` false positive on `git mv`** — The `mv` and `cp` regex patterns matched `git mv` and `git cp`, flagging VCS renames as file writes. Fix: negative lookbehind excludes `git ` prefix from both write patterns and target path extractors.

### Tests

1340 tests, 96% coverage.

## v0.9.6 (2026-03-30) — Cross-Account Guard Fix

### Fixes

- **`cross-account-guard` false positive** — `\S+` regex captured trailing shell metacharacters (`)`, `;`, `|`, `&`) from subshell expressions like `$(gcloud --project=foo)`, causing the same project ID to look like two different projects. Fix: strip trailing shell syntax from extracted project/profile names.

### Tests

1337 tests, 96% coverage.

## v0.9.0 (2026-03-05) — Remote Server Safety

### The problem

SSH and chroot operations on remote servers have extreme blast radius — no physical access for recovery. Existing autopilot rules covered cloud APIs but not raw shell-level server operations.

### New rules (4 autopilot)

- **`ssh-destructive-command-guard`** (WARNING/ERROR) — Detects destructive commands via SSH: `rm -rf`, `mkfs`, `dd`, `reboot`, `iptables flush`, `terraform destroy`. ERROR for catastrophic patterns, WARNING for risky ones.
- **`remote-boot-partition-guard`** (ERROR) — Blocks `rm` or `dd` targeting `/boot` kernel and bootloader files via SSH.
- **`remote-chroot-guard`** (WARNING/ERROR) — Detects bootloader package removal and risky repair commands inside chroot environments. ERROR for bootloader removal, WARNING for risky repair.
- **`package-manager-in-chroot`** (WARNING) — Warns on `apt`/`dpkg`/`yum`/`dnf`/`pacman` usage inside chroot environments.

### Fixes

- **`allowed_ops` consistency** — All autopilot rules now use `allowed_ops` config key consistently.
- **Per-pattern severity** — Individual `Violation` instances can override `Rule.severity` for mixed WARNING/ERROR rules.
- **`rm --recursive` detection** — Long-form `--recursive` flag now detected alongside `-rf`.
- **`apt-get` detection** — Package manager rules now detect `apt-get` in addition to `apt`.

### Rule count

63 rules across 8 packs (was 59/8). 18 autopilot rules (was 14).

### Tests

1229 tests, 96% coverage.

## v0.8.0 (2026-03-02) — Subagent Safety

### The problem

Claude Code's hooks fire on the **parent session only**. When a subagent spawns (via the Agent tool), its Bash/Write/Edit calls do not trigger parent PreToolUse hooks. AgentLint's blocking rules had zero protection for subagent actions.

### New: Subagent safety (2 autopilot rules)

- **`subagent-safety-briefing`** (INFO, SubagentStart) — Injects a safety notice into the subagent's context via `additionalContext`, warning it about the lack of real-time guardrails and advising against destructive infrastructure commands.
- **`subagent-transcript-audit`** (WARNING, SubagentStop) — Reads the subagent's JSONL transcript and scans all Bash commands against dangerous patterns (destructive ops, cloud deletions, firewall mutations, production DB access, git force push). Findings appear in the session Stop report.

### New: Plugin agent frontmatter hooks

- AgentLint's own plugin agents (`doctor`, `fix`, `security-audit`) now include `PreToolUse` frontmatter hooks for **real-time blocking** protection inside the subagent context.

### Fixes

- **SubagentStop field mapping** — Fixed `subagent_output` to read from `last_assistant_message` (correct Claude Code protocol field name). Falls back to `subagent_output` for backward compatibility.
- **RuleContext fields** — Added `agent_transcript_path`, `agent_type`, `agent_id` fields to `RuleContext`. All propagated through CLI context re-creation blocks.

### Infrastructure

- **SubagentStart hook registered** — `agentlint setup` and the plugin now register the SubagentStart hook event (was missing).
- **Reporter** — New `format_subagent_start_output()` method for SubagentStart additionalContext injection. Session report includes "Subagent Activity" section with spawn and audit data.
- **CLI routing** — SubagentStart events routed to the new format method instead of generic `format_hook_output()`.

### Documentation

- New [docs/subagent-safety.md](docs/subagent-safety.md) — explains the limitation, what AgentLint does, how to protect your own subagents, and known limitations.
- README updated with subagent safety note in autopilot pack section.

### Rule count

59 rules across 8 packs (was 57/8). 14 autopilot rules (was 12).

### Tests

1128 tests, 96% coverage.

## v0.7.1 (2026-03-02) — Vision & framing

- README: expanded tagline to "code quality, security, and infrastructure safety"
- README: added Vision section explaining the short-term (code quality) and longer-term (autonomous agent infrastructure safety) goals; honest about what's solved vs. what's still an open problem

## v0.7.0 (2026-03-02) — Autopilot Safety Pack

### New: `autopilot` pack (12 rules, opt-in, ⚠️ alpha)

> **Experimental.** Regex-based heuristics for cloud and infrastructure safety. Expect false positives. A mature framework for autonomous agent guardrails doesn't exist yet — this is an early experiment, not a production-hardened solution. Use at your own risk and report what breaks.

Add to `agentlint.yml` to enable:
```yaml
packs:
  - universal
  - autopilot
```

- **`production-guard`** — Blocks Bash commands targeting production databases (psql/mysql with prod host/db name), gcloud projects, or AWS accounts. Configurable `allowed_projects` and `allowed_hosts` allowlists.
- **`destructive-confirmation-gate`** — Blocks DROP DATABASE, DROP TABLE, terraform destroy, kubectl delete namespace, and gcloud/heroku project deletion unless `session_state['confirmed_destructive_ops']` contains an explicit acknowledgment key.
- **`dry-run-required`** — Requires --dry-run/--check/plan preview before terraform apply, kubectl apply, ansible-playbook, helm upgrade/install, and pulumi up.
- **`bash-rate-limiter`** — Circuit-breaks after N destructive commands within a time window (default: 5 ops / 300s), preventing runaway autonomous loops.
- **`cross-account-guard`** — Warns when the agent switches between gcloud projects or AWS profiles mid-session.
- **`operation-journal`** — Records every Bash and file-write operation to an in-session audit log; emits a summary at Stop.
- **`cloud-resource-deletion`** — Blocks AWS/GCP/Azure resource deletion without session confirmation.
- **`cloud-infra-mutation`** — Blocks NAT, firewall, VPC, IAM, and load balancer mutations across AWS/GCP/Azure.
- **`cloud-paid-resource-creation`** — Warns when creating paid cloud resources (VMs, DBs, static IPs).
- **`system-scheduler-guard`** — Warns on crontab, systemctl enable, launchctl, and scheduler file writes.
- **`network-firewall-guard`** — Blocks iptables flush, ufw disable, firewalld permanent rules, and default route changes.
- **`docker-volume-guard`** — Blocks privileged containers (ERROR); warns on volume deletion and force-remove (WARNING).

### Bug fixes
- `env-credential-reference`: Secret Manager references (`Secret:`, `secretmanager:`) no longer trigger false positive on Pattern 1.
- `env-credential-reference`: Quoted Cloud Run `--set-env-vars` values now correctly matched by Pattern 3.
- `system-scheduler-guard`: `crontab -u myuser` (read-only) no longer triggers a false positive; `-r` (remove) now correctly warns.

### UX improvements
- `docker-volume-guard`: Added `allowed_ops` config bypass.
- `network-firewall-guard`: Added `allowed_ops` config bypass.
- `cloud-infra-mutation`: Renamed `allowed_operations` → `allowed_ops` for consistency.

### Rule count
57 rules across 8 packs (was 42/7).

### Tests
1061 tests, 96% coverage.

## 0.6.0 (2026-02-24) — "Progressive Trust"

Automatic circuit breaker prevents buggy rules from locking agents in a loop.

### New: Circuit Breaker (ON by default)

- **Automatic degradation** — When a blocking rule (ERROR) fires 3+ times in a session, it degrades to WARNING (advisory). Fires 6+ times → INFO. Fires 10+ times → suppressed. Prevents false positive loops from blocking agents.
- **Security-critical rules exempt** — `no-secrets` and `no-env-commit` never degrade by default. All other rules can opt-out via per-rule config.
- **Auto-reset** — 5 consecutive clean evaluations or 30 minutes without fire resets the circuit breaker to ACTIVE.
- **Session report transparency** — Stop report includes "Circuit Breaker" section showing which rules were degraded and their fire counts.
- **Fully configurable** — Global thresholds in `circuit_breaker:` config block. Per-rule overrides via `rules: <rule-id>: circuit_breaker:`.

### Configuration

```yaml
# Global defaults (can be overridden)
circuit_breaker:
  enabled: true          # ON by default
  degraded_after: 3      # ERROR → WARNING
  passive_after: 6       # → INFO
  open_after: 10         # → suppressed
  reset_after_clean: 5   # reset after 5 clean evals
  reset_after_minutes: 30

# Per-rule override
rules:
  no-secrets:
    circuit_breaker: { enabled: false }  # never degrade (default)
```

### Tests

- 812 tests, 96% coverage

## 0.5.3 (2026-02-24) — "Actually Blocks Now"

Critical fix: PreToolUse blocking now actually works. Plus fork bomb false positive fix.

### Fixes

- **PreToolUse blocking protocol** — AgentLint was outputting `{"systemMessage": "BLOCKED: ..."}` with exit code 2, but Claude Code ignores JSON on exit 2. Now uses the correct `hookSpecificOutput` deny protocol: exit 0 + `{"hookSpecificOutput": {"permissionDecision": "deny", "permissionDecisionReason": "..."}}`. **This means blocking rules (no-secrets, no-force-push, no-env-commit, security pack) now actually prevent tool execution.**
- **Fork bomb false positive** — The `no-destructive-commands` regex for fork bombs included `/dev/null\s*\|` which matched any command using `2>/dev/null | pipe` — one of the most common shell idioms. Commands like `printenv | grep 2>/dev/null | head` and `gcloud sql instances list 2>/dev/null | head` were incorrectly flagged. Removed the overly broad pattern.

### Tests

- 759 tests (12 new), 96% coverage

## 0.5.2 (2026-02-24) — "Self-Audit Fix"

Fixes two issues found by auditing AgentLint's own behavior in a real session.

### Fixes

- **`no-bash-file-write` heredoc false positive** — Commands using `$(cat <<'EOF' ...)` for passing multi-line strings (e.g. `git commit -m`, `gh pr create --body`) are no longer flagged as file writes. Real heredoc file writes (`cat << EOF > file.txt`) are still blocked.
- **Session report "Files changed: 0"** — The Stop report now tracks files touched during the session (accumulated from PreToolUse/PostToolUse events) instead of relying solely on `git diff --name-only HEAD`, which returns nothing after a commit.

### Tests

- 747 tests (6 new), 96% coverage

## 0.5.1 (2026-02-22) — "It Just Works"

Fix installation UX so `pip install agentlint` + plugin install works with zero manual PATH hacking.

### Fixes

- **Add `__main__.py`** — `python -m agentlint` now works, fixing the broken fallback in `_resolve_command()`
- **Robust binary resolution** — `_resolve_command()` now probes 5 locations: `shutil.which()`, `~/.local/bin/` (pipx), `~/.local/share/uv/tools/` (uv), `sysconfig.get_path("scripts")` (pip console_scripts), and `sys.executable -m agentlint`. The sysconfig probe is the key fix for macOS Framework Python installs (e.g. `/Library/Frameworks/Python.framework/Versions/3.13/bin/`)
- **Sync plugin directory** — `plugin/hooks/hooks.json` now uses `resolve-and-run.sh` instead of bare `agentlint`, and includes all 6 events (was missing UserPromptSubmit, SubagentStop, Notification)
- **Add `plugin/bin/resolve-and-run.sh`** — binary resolver script with sysconfig probe, matching the agentlint-plugin repo

## 0.5.0 (2026-02-22) — "The Standards Release"

AgentLint aligns with the AGENTS.md industry standard, adds git safety checkpoints, and ships plugin agent definitions.

### New: AGENTS.md Compatibility

- **`agentlint import-agents-md`** — New CLI command that reads AGENTS.md from project root, extracts conventions, and generates/merges agentlint.yml config
- `--dry-run` flag to preview without writing
- `--merge` flag to merge with existing agentlint.yml
- Stack auto-detection now uses AGENTS.md hints to discover additional packs
- Conservative mapping: inferred rules use INFO severity

### New: Git Auto-Checkpoint

- **`git-checkpoint`** (INFO) — Creates a `git stash` safety checkpoint before destructive operations (`rm -rf`, `git reset --hard`, `git checkout .`, `git clean -fd`, `DROP TABLE/DATABASE`)
- **Disabled by default** — opt in with `git-checkpoint: { enabled: true }` in config
- Configurable trigger patterns and cleanup schedule
- Automatic cleanup of old checkpoints (default: 24h) on session Stop
- First guardrail tool to offer automatic pre-destructive recovery points

### New: Plugin Agent Definitions

- **`/agentlint:security-audit`** — Comprehensive security audit agent that scans for secrets, unsafe patterns, and env file issues
- **`/agentlint:doctor`** — Diagnostic agent for configuration and hook installation issues
- **`/agentlint:fix`** — Auto-fix agent for common violations (debug artifacts, accessibility, dead imports)

### Tests

- 729 tests (90 new), 96% coverage

## 0.4.0 (2026-02-22) — "The Platform Release"

### Full lifecycle coverage — 17 hook events

AgentLint now supports all 17 Claude Code hook events (up from 4), making it the first guardrail tool with complete lifecycle coverage:
- **New events**: SessionEnd, UserPromptSubmit, SubagentStart, SubagentStop, Notification, PreCompact, PostToolUseFailure, PermissionRequest, ConfigChange, WorktreeCreate, WorktreeRemove, TeammateIdle, TaskCompleted
- Events without dedicated rules pass through gracefully (exit 0)

### New: Quality pack (always-active)

- **`commit-message-format`** (WARNING) — Validates git commit messages follow conventional commits format. Configurable `max_subject_length` and `format` (conventional/freeform).
- **`no-dead-imports`** (INFO) — Detects unused imports in Python and JS/TS files. Skips `__init__.py`, `index.ts`, and configurable ignore list.
- **`no-error-handling-removal`** (WARNING) — Warns when error handling patterns (try/except, .catch, ErrorBoundary) are completely removed from code. Uses file content caching for diff-based detection.
- **`self-review-prompt`** (INFO) — Injects an adversarial self-review prompt at session end to catch bugs. Customizable via `custom_prompt` config.

### New universal rule

- **`token-budget`** (WARNING/INFO) — Tracks session activity (tool invocations, content bytes, duration). Warns at configurable threshold (default: 80% of 200 calls). Reports session activity summary at Stop.

### New CLI commands

- **`agentlint status`** — Shows version, severity mode, active packs, rule count, and session activity
- **`agentlint doctor`** — Diagnoses common misconfigurations: config file, hooks installation, Python version, session cache

### Engine enhancements

- **File content caching** — PreToolUse for Write/Edit now caches current file content in session state. PostToolUse provides `file_content_before` for diff-based rules.
- **Extended RuleContext** — New fields: `prompt` (UserPromptSubmit), `subagent_output` (SubagentStop), `notification_type` (Notification), `compact_source` (PreCompact), `file_content_before` (diff support).

### Hook registration

- `agentlint setup` now registers hooks for UserPromptSubmit, SubagentStop, and Notification events in addition to PreToolUse, PostToolUse, and Stop.

### Tests

- 639 tests (82 new), 96% coverage

## 0.3.0 (2026-02-22) — "The Security Release"

### New: Security pack (opt-in)

- **`no-bash-file-write`** (ERROR) — Blocks file writes via Bash that bypass Write/Edit guardrails: `cat >`, `tee`, `echo >`, `sed -i`, `printf >`, `cp`, `mv`, `perl -pi -e`, `awk >`, `dd of=`, heredocs, `python -c`. Configurable `allow_patterns` and `allow_paths`.
- **`no-network-exfil`** (ERROR) — Blocks potential data exfiltration via `curl POST`, `curl -d @file`, `nc`, `scp`, `wget --post-file`, `python requests.post()`, `rsync` with sensitive files. Configurable `allowed_hosts`.

### New universal rules

- **`no-push-to-main`** (WARNING) — Warns on direct `git push origin main/master`
- **`no-skip-hooks`** (WARNING) — Warns on `git commit --no-verify` or `--no-gpg-sign`
- **`no-test-weakening`** (WARNING) — Detects patterns that weaken test suites: `@pytest.mark.skip`, `assert True`, commented-out assertions, empty test functions, `@pytest.mark.xfail` without reason

### Enhanced existing rules

- **`no-secrets`** — New patterns: Slack tokens (`xoxb-`, `xoxp-`, `xoxs-`), private keys (`-----BEGIN...PRIVATE KEY-----`), GCP service accounts, database connection strings, JWT tokens, `.npmrc` auth tokens, Terraform state, `curl` with embedded credentials, `github_pat_` prefix. New `extra_prefixes` config option.
- **`no-destructive-commands`** — New patterns: `chmod 777`, `mkfs`, `dd if=/dev/zero`, fork bombs, `docker system prune -a --volumes`, `kubectl delete namespace`, `git branch -D` on protected branches. Per-pattern severity: catastrophic patterns (`rm -rf /`, `mkfs`, fork bombs) now return ERROR instead of WARNING.
- **`no-env-commit`** — Now detects `.env` writes via Bash (`echo > .env`, `cat > .env`, `tee .env`, `cp`, `sed -i`, heredocs)

### New CLI command

- **`agentlint list-rules`** — Lists all available rules with pack, event, severity, and description. Supports `--pack` filter.

### Tests

- 547 tests (118 new), 95% coverage

## 0.2.1 (2026-02-20)

### Fixes

- `agentlint setup` now resolves the absolute path to the `agentlint` binary at install time, fixing `command not found` errors when Claude Code runs hooks via `/bin/sh` with a minimal PATH
- Fallback chain: `shutil.which("agentlint")` → `sys.executable -m agentlint` → bare `agentlint`
- Works with all installation methods: pip, pipx, uv tool, uv pip (venv), poetry, system Python

### Tests

- 429 tests (19 new), 95% coverage

## 0.2.0 (2026-02-20)

### New packs — 21 new rules

- **Python** (6 rules): `no-bare-except`, `no-unsafe-shell`, `no-dangerous-migration`, `no-wildcard-import`, `no-unnecessary-async`, `no-sql-injection`
- **Frontend** (8 rules): `a11y-image-alt`, `a11y-form-labels`, `a11y-interactive-elements`, `a11y-heading-hierarchy`, `mobile-touch-targets`, `mobile-responsive-patterns`, `style-no-arbitrary-values`, `style-focus-visible`
- **React** (3 rules): `react-query-loading-state`, `react-empty-state`, `react-lazy-loading`
- **SEO** (4 rules): `seo-page-metadata`, `seo-open-graph`, `seo-semantic-html`, `seo-structured-data`

### Infrastructure

- Stack auto-detection: packs activate based on project files (`pyproject.toml`, `package.json`, SSR/SSG framework dependencies)
- Shared `_helpers.py` modules for frontend and SEO file type detection
- All packs registered in `PACK_MODULES` with lazy detection functions

### Tests

- 410 tests (172 new), 95% coverage

## 0.1.1 (2026-02-19)

### Fixes

- Handle `EOFError` on empty stdin in `check` and `report` commands
- Catch YAML parse errors in config loading — invalid YAML now logs a warning and uses defaults
- Move inline `import os` to module level in `no_secrets` rule
- Detect `pip3 install` in addition to `pip install` in `dependency-hygiene` rule

### Tests

- Add 9 new tests (238 total, 96% coverage): empty stdin, YAML errors, env var fallback, path traversal, custom thresholds, nested `.env` paths, case-insensitive branch names, `pip3`

### Documentation

- Add FAQ section to README
- Add example output to Quick Start showing what blocking looks like
- Add YAML cheat sheet to configuration reference
- Add rule discovery and debugging tips to custom rules guide
- Add "First timer? Start here" section to CONTRIBUTING.md
- Add PyPI classifiers and keywords to pyproject.toml

## 0.1.0 (2026-02-17)

Initial release.

### Features

- Core engine with rule evaluation, severity overrides, and session state
- 10 universal rules: no-secrets, no-env-commit, no-force-push, no-destructive-commands, dependency-hygiene, max-file-size, drift-detector, no-debug-artifacts, test-with-changes, no-todo-left
- CLI commands: `agentlint check`, `agentlint init`, `agentlint report`, `agentlint setup`, `agentlint uninstall`
- `agentlint setup` — one-command hook installation into Claude Code settings
- `agentlint uninstall` — clean removal of AgentLint hooks from Claude Code settings
- YAML configuration with auto-detection fallback
- Claude Code plugin with PreToolUse, PostToolUse, and Stop hooks
- Claude Code marketplace support — install via `/plugin marketplace add mauhpr/agentlint`
- Custom rules directory support
- Session state persistence across hook invocations
- Three severity modes: strict, standard, relaxed
