# Approvals and evidence

Approvals record what a person has allowed. Evidence records what a tool has
verified. They answer different questions, and a passing test never grants
permission to perform a blocked action.

| You need to record | Use | Effect |
|---|---|---|
| A person allows an action class temporarily | An approval | Matching built-in rules can warn instead of block |
| One reviewed command is allowed for one rule | A configuration [exception](configuration.md#exceptions) | The exact matching finding is excepted until expiry |
| Tests, review, or deployment verification completed | An evidence receipt | Visible verification context; never unblocks an ERROR |

For everyday rule tuning, start with [Fix a false positive](guides/fix-a-false-positive.md).

## Approvals

An approval lets a person allow one **class of action** in one repository for a
limited time. While it's active, rules in that class report a warning that cites
the approval instead of blocking.

Run grants from your own interactive terminal after reviewing the operation.
Check `agentlint approve list` first so an existing grant can be reused.

```bash
agentlint approve grant git-push-protected --reason "hotfix 4.2.1" --ttl 30m
agentlint approve grant destructive-op --reason "reset sandbox DB" \
  --operation "dropdb sandbox"            # only this exact command
agentlint approve list
agentlint approve revoke apr_1a2b3c4d
```

| Class | Rules it covers |
|-------|-----------------|
| `git-push-protected` | `no-push-to-main`, `no-force-push` |
| `git-merge` | Merging into a protected branch (reserved; no built-in rule yet) |
| `infra-apply` | `dry-run-required`, `cloud-infra-mutation` |
| `cloud-delete` | `cloud-resource-deletion` |
| `cloud-paid-create` | `cloud-paid-resource-creation` |
| `destructive-op` | `destructive-confirmation-gate`, `no-destructive-commands` |
| `cicd-edit` | `cicd-pipeline-guard` |
| `package-publish` | `package-publish-guard` |
| `production-access` | `production-guard` |
| `model-spend` | `token-budget`, `token-burn-against-team-budget` |
| `fixture-copy` | `no-bash-file-write`, only for an exact, hash-bound fixture copy |
| `cloud-upload` | `no-network-exfil`, only for one hash-bound, create-only GCS upload |
| `secret-finding` | One fingerprint from `no-secrets` in one file |

How approvals are scoped:

- **One class only.** An approval never covers another class: "the PR is
  merged" (`git-merge`) does not approve spending (`model-spend`).
- **One repository**, and optionally one exact command (`--operation`).
- **Expiring.** `--ttl` defaults to `1h`; the maximum is `24h`.
- **Audited.** Each use is logged to `~/.cache/agentlint/approval-audit.jsonl`
  before the rule is relaxed; if logging fails, the rule still blocks.
- **Never for required or organization rules.**
- **People only.** `grant` requires an interactive terminal and confirmation.
  If an agent tries to run `agentlint approve grant` or edit the approvals file,
  the call is blocked (`approval-self-grant`).
  The literal `agentlint approve grant --help` command remains available.
  Required/locked rules remain non-overridable, and there is no Docker-specific
  grant class. Unsupported Docker cleanup needs the human's reviewed terminal
  workflow; a generic approval does not bypass required policy.

For a single reviewed command in configuration, see
[exceptions](configuration.md#exceptions).

### Scoped uploads and reviewed findings

Temporary grants live in the local approvals store, outside repository policy.
They expire automatically, can be revoked, and log each use before allowing it.
They never approve a native host request or relax another rule.

For a large video, a person can run this in their interactive terminal:

```bash
agentlint approve grant cloud-upload --project-dir /abs/repo --ttl 30m \
  --reason "Reviewed private video upload" --max-bytes 2000000000 \
  --operation "curl --disable --request POST --upload-file /abs/video.mp4 --header @/abs/gcs.headers 'https://storage.googleapis.com/upload/storage/v1/b/private-bucket/o?uploadType=media&name=video.mp4&ifGenerationMatch=0'"
```

This implementation supports one absolute regular source file and one explicit
GCS JSON API object name. Use an existing protected header file containing only
`Authorization: Bearer ...` and optionally `Content-Type: video/mp4`; credentials
are never copied into the grant. `--disable` prevents curl configuration from
adding hidden operations. Extra curl flags, redirects and URL globs are rejected.
The grant streams the SHA-256 calculation, binds
the file size and explicit ceiling, and rechecks them on every use. It rejects
wildcards, symlinks, recursive copies, compound commands and missing create-only
preconditions. Changed bytes, destinations or commands need a new grant. The
cloud service enforces create-only behavior through `ifGenerationMatch=0`.
See [objects.insert](https://docs.cloud.google.com/storage/docs/json_api/v1/objects/insert).
`gcloud storage cp` is classified as a transfer, but cannot receive an exact-object
grant because its [folder inference](https://docs.cloud.google.com/storage/docs/objects)
can change the final name. Ordinary nonsensitive uploads do not require this grant.
The destination's access policy remains the human reviewer's responsibility.
As with all pre-tool checks, files must remain unchanged between inspection and
execution; a hook cannot hold the source file open for the host's later upload.

For one false secret finding, use its redacted fingerprint, exact file and rule:

```bash
agentlint approve grant secret-finding --project-dir /abs/repo --ttl 30m \
  --reason "Reviewed public identifier" --rule-id no-secrets \
  --file-path /abs/repo/symbols.py --finding-id FULL_64_CHARACTER_FINGERPRINT
```

Another finding in that file is still checked. Required and organization rules
remain non-overridable. No file-wide exclusion or policy restoration is needed.

### Bounded fixture copies

A person can approve a retained fixture without allowing arbitrary shell writes:

```bash
agentlint approve grant fixture-copy --project-dir /abs/repo --ttl 30m \
  --reason "Retained HTML for the parser regression" \
  --operation "cp /abs/repo/retained.html /abs/repo/tests/fixtures/page.html"
```

Both paths must be absolute and resolve inside that worktree. The destination
must be in `fixtures/` or `testdata/`, its parent must already exist, and the
source must be a regular file no larger than 5 MB. Direct symlinks, recursive
copies, flags, compound commands, and overwriting different content are rejected.
The source SHA-256 and resolved paths are bound to the approval and included in
each use's audit record. A changed source or retargeted path no longer matches.
The same approved operation can be reused until expiry or revocation, including
an idempotent copy over identical content. Other rules still apply.

This is an audited hook check, not an atomic filesystem transaction: it does not
prevent a concurrent process changing a file after inspection. Use the OS sandbox
and repository review for those boundaries.

Existing grants remain active across hook invocations. Check `agentlint approve
list` before requesting a new grant. Chat acknowledgments and OS tool approvals
are separate from AgentLint grants; AgentLint does not infer or create them.

## Evidence

AgentLint records **receipts**: small JSON files saying what was verified, in
which repository, at which commit.

AgentLint recognizes pytest, Vitest, Jest, Go, Cargo, Gradle unit and connected
tests, Xcode test actions, `swift test`, `npx playwright test`, `node --test` and
package scripts such as `npm --prefix docs/design test`. Add project-specific
commands as literal argument prefixes. Include the interpreter when you use one.

```yaml
evidence:
  test_commands: ["mobile/check.py", "python mobile/check.py", "uv run --frozen python smoke.py"]
```

Literal `uv run`, environment assignments and single shell wrappers such as
`bash -lc 'uv run --frozen python -m pytest -q'` work with standard runners.
The parser also recognizes `python -m unittest`, `npx playwright test` and
`npx cypress run`. Register custom browser scripts explicitly. A name like
`smoke.py` or `make smoke` alone gives a configuration hint. A registered
suite still requires its exact command, including the launcher.

For example, `uv --directory ui run --quiet npx playwright test` runs in
`ui`. AgentLint uses the checkout containing that directory and records
its revision and the reported exit status. `uv --project ui` selects the
Python project without changing the working directory. A child option such
as `npm --prefix docs` is relative to the launch directory. A second nested
`uv run`, an unknown option or a missing exit status cannot establish proof.

Only a confirmed pass can write a test receipt or clear the commit reminder. Collection,
listing and dry runs are excluded. Display commands, background jobs, recovery
such as `pytest || true` and pipelines without verified pipefail cannot prove
success. A host reporting only completion leaves the result unknown.
An unambiguous passing summary from pytest, unittest or Playwright counts
as observed activity for the unscoped mid-session nudge. Text alone cannot
verify a suite. The [session report](session-review.md) shows the distinction.
When a test invocation includes an inline environment assignment, its receipt
uses a command fingerprint and a redacted display value.

Node's TAP and spec summaries include counts for passes, skips and TODOs.
AgentLint reads those counts even through package scripts such as `npm test`.
Python's `unittest` can report `OK (skipped=1)` after running one test.
If every case was skipped, marked TODO or expected to fail, the run earns no
receipt. A declared suite also needs a complete run without skipped cases.
Test names and ordinary log messages do not count as runner summaries.

With Playwright's `--pass-with-no-tests`, exit zero can mean the runner found
nothing. Provide a positive terminal summary such as `1 passed (561ms)`
with the successful exit status, or a structured test report. If the output
is missing or inconclusive, AgentLint keeps the reminder and reports why.

You can save the runner's exit code immediately, show the end of a log,
and return that exact code from a shell script.

```bash
npm --prefix docs/design test > /private/tmp/design-test.log 2>&1
rc=$?
tail -n 20 /private/tmp/design-test.log
exit "$rc"
```

The runner's arguments must still match the configured suite. Reassigning
the variable, returning a different status or piping directly to an unchecked
`tail` leaves the result unverified. Displayed log text alone cannot verify
instrumentation.

For `adb shell am instrument`, an explicit positive `OK (N tests)` runner
summary or a structured result is required. Failure markers override exit zero.
Connected Gradle runs also require a test summary or structured result.
A host can supply `tool_response.test_report` with nonnegative integer counts
for `passed`, `failed`, `skipped` and `unknown`. At least one pass, no failures
and no unknown results are required. An all-skipped suite preserves the reminder.

`agentlint evidence --session-id SESSION` shows counts of observed runs for the
selected active session alongside repository receipts. Skipped and unknown
outcomes include a reason such as a Gradle task restored from cache, an empty
report or a missing instrumentation summary. JSON groups the counts by reason
in `session_test_reasons`. These counts omit raw runner logs. Use
`agentlint status --diagnostics --session-id SESSION` for per-agent outcomes
and all counted paths in this worktree. Compact warnings show three examples.
Native agent IDs take precedence over the optional `AGENTLINT_AGENT_ID`
fallback. Without an ID, attribution remains unknown. A literal `cd`, Git
`-C`, a tool working directory or a package-manager directory option can
select another worktree.

The latest observation for each actor is in `session_last_tests`. It includes
the matched worktree, observed revision, command label, fingerprint, shell
exit code and result. Ordinary runner flags are visible. Other arguments
and selectors are redacted. An unknown exit code stays unknown. A run in
another checkout can explain a missing match without sharing its files or
transferring credit.

A single group such as `(cd api && uv run pytest -q) >run.log 2>&1`
preserves the runner's status. If a log reader follows, return the saved
status to the host.

```sh
(cd api && uv run pytest -q) >run.log 2>&1
rc=$?
tail -n 10 run.log
exit "$rc"
```

Run each suite in its own invocation. When multiple groups share an exit
status or a later command masks the result, the first recognized group
can explain an unknown observation. It earns no receipt. A subsequent
status read cannot complete or replace the test.

A passing receipt must match the session, agent, worktree and current commit
and be newer than the last edit to satisfy the drift check. Sessionless external
receipts remain visible through `agentlint evidence`.
Absolute-path edits are attributed to the file's actual Git worktree, even when
the selected project is a parent directory. Saving evidence or other non-code
files does not advance the last code-edit timestamp.

If a rerun fails or skips the tests, the previous pass for that command and
project no longer counts on this revision. Edits that lose their last
matching pass count toward the reminder again. Another valid suite can still
cover them. A running process or a pending approval leaves earlier evidence
intact until a result arrives.

### Test evidence for each project

When a repository declares `projects`, a passing docs test clears only the
docs edits. A literal directory such as `cd api && pytest` or
`npm --prefix docs/design test` can identify a declared project. The longest
matching project directory owns each changed file. A bare root command has
unknown scope until you declare what it covers.

Use `evidence.suites` for commands run from the repository root. Each command
is a single literal invocation. List every project it covers on the same
entry. Use `.` for files outside the named projects.

```yaml
projects:
  api/: {packs: [python]}
  docs/design/: {packs: [frontend]}
  shared/: {}
evidence:
  suites:
    - command: uv run --directory api --locked pytest -q
      projects: [api]
    - command: python3 -I tools/check.py
      projects: [api, shared]
```

In this example either command can verify `api`. Only the second verifies
`shared`. A project listed in a suite requires an exact command match.
Selecting only some tests leaves that project unverified even when a
receipt is imported. This includes Go `-run` and `-skip`, unittest `-k`, and
pytest selectors such as `--ignore`, `--ignore-glob` and `-qk` inside a
recognized wrapper. An explanation names the selector without printing
its argument. The
`test_commands` prefixes above identify runners but do not assign coverage.
Without `projects` or `suites`, the original worktree-wide reminder applies.

AgentLint fingerprints each project's changes against HEAD, including file
modes, untracked files, deletions and both paths of a rename. When both hook
events are available, the start and completion fingerprints must agree.
Native hooks pair starts and completions in the local `pending-tests.sqlite3`
cache, keyed by session, checkout and agent. Overlapping calls without
distinct host IDs cannot establish a match. An ambiguous completion can
invalidate earlier proof at each candidate revision and project scope.
When `agentlint verify` receives an interrupt or standard termination
signal, it stops the suite's process group and records the cancellation.
An uncatchable signal such as SIGKILL cannot run this cleanup.

A completion-only observation is labeled `completion`. A missing revision,
unreadable change or binary change leaves that project unverified.

Use `agentlint evidence --session-id SESSION --json` to see the latest
observed results in `session_project_tests` and the changed projects in
`project_verification`. The latter reports the matching run or a reason
and the configured commands to try. The CLI never runs those suggestions.
An older receipt without a project fingerprint remains visible. It cannot
clear a project reminder. These local records are advisory and rely on
trusted hosts, receipt directories and project configuration.

Use `agentlint evidence --explain` on a clean commit to see every exact
suite. Use `agentlint evidence --explain --command 'pytest -k smoke'`
to inspect a proposed invocation without running it. For a stricter
start-and-completion requirement, read [Change impact](impact.md).
Run an explicit reviewed command with `agentlint verify --` from the root.
The preview cannot start a test.

### Local logs and JSON evidence

The file-write guard already permits scratch log destinations:

```bash
set -o pipefail && uv run pytest -q 2>&1 | tee /private/tmp/test-evidence.log
```

A standalone `cat <<'EOF'` with one quoted delimiter is stdin data, not a
file write. `python3 - <<'PY'` uses the Python syntax checker for its literal
body. Shell operations after the closing delimiter, unknown interpreter syntax,
writes and opaque Python operations do not gain a read-only exemption.

The shell guard recognizes `java -cp . -version` as a classpath check.
In a `test` or `[ ... ]` comparison it accepts a single quoted lookup such as
`test "$(readlink link)" = "file.txt"` with a literal path. Variables, nested
commands and redirects inside the lookup remain unsupported. A separate copy
or output redirect still receives its own write check.

For a project-local evidence directory, configure narrow `no-bash-file-write`
`allow_paths` globs rather than disabling the rule or whitelisting an entire
compound command. Other guards continue to evaluate the command. Valid `.json`
data is exempt from `max-file-size` by default, so pretty-printing a receipt
does not trigger a code-module line limit. Set `exempt_json_data: false` under
that rule to retain line-count checks on JSON. Content/security checks still run.

With `cli-integration.diff_only: true`, only located findings on changed lines
are retained. When all such findings are removed, their summary no longer emits
a warning by itself. Unlocated tool failures remain visible. The configured
linter interprets its suppression comments, including `# noqa: F401`; AgentLint
does not strip these comments or override the linter's suppression policy.
Both stdout and stderr are retained. Tool/configuration errors are not treated
as source diagnostics merely because their messages contain a line number.

```bash
agentlint evidence            # latest local tests, review, verified deploy
agentlint evidence --json
```

Evidence never unblocks an ERROR.

### Receipts from other tools

Any tool can contribute receipts. Write one JSON object per file into a
directory and list it in `agentlint.yml`:

```yaml
evidence:
  receipts_dirs: [~/.local/state/my-tool/receipts]
  max_age: 24h          # default
```

```json
{
  "v": 1,
  "kind": "deploy-verified",
  "command": "smoke-test production",
  "exit_code": 0,
  "repo": "/abs/path/to/repo",
  "git_sha": "3f1c9e0...",
  "created_at": "2026-10-08T16:00:00+00:00",
  "producer": "my-tool"
}
```

| Field | Meaning |
|-------|---------|
| `kind` | `test-run`, `review` or `deploy-verified` |
| `exit_code` | `0` for success; `null` if unknown; non-zero receipts are ignored |
| `repo` | Absolute repository path, matched exactly |
| `git_sha` | Optional; if present it must equal the repository's current `HEAD` |
| `created_at` | ISO 8601 with time zone; older than `max_age` is ignored |
| `agent_id` | Match the initiating agent for drift reuse when the host provides an ID |
| `session_id` | Session key; required for reuse by `drift-detector`, optional for evidence display |

AgentLint's own receipts live in `~/.cache/agentlint/receipts`
(`AGENTLINT_RECEIPTS_DIR`).
