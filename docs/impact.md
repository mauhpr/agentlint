# Preview change impact

For a first run, [verify a staged change](guides/verify-a-change.md) in a
temporary project with one Python test. It takes you from missing evidence
to a match and shows how a later edit invalidates the result.

From the root of a Git worktree with a commit, choose the snapshot under review.

```bash
agentlint impact
agentlint impact --staged
agentlint impact --diff origin/main...HEAD --worktrees
```

The first command compares the checkout with HEAD, including untracked files.
The second reads the index. The third compares the PR tip with its merge base.
A move can affect both source and destination. The report reads the current
checkout's policy. It runs no suites, external checks, selectors or hosted jobs.
A successful preview means the report was built. Existing CI and approval
rules still apply.

## Read the verification summary

Use `agentlint impact --session-id SESSION --adapter claude --agent-id WORKER`
to separate the latest observed edits by one agent from other activity in the
same checkout. Omit the adapter for an unambiguous session. The agent selection
affects write attribution only. Suite results still cover the selected session.
The summary includes counts of earlier interventions and their human labels.

Use the same selection with `agentlint evidence --explain --session-id SESSION
--adapter claude`. The session filters both passing receipts and later attempts.
An explicit adapter selects only its native session. If an integration supplied
its own `AGENTLINT_SESSION_ID`, omit the adapter to look up that key. When
receipts or local edit history identify multiple hosts, choose the adapter.
A missing edit history does not make two hosts' receipts interchangeable.

A matching completion means a hook saw an edit finish and the file's current
metadata still matches. It cannot establish sole authorship. Preexisting paths
were already dirty at session start. A missing baseline, failed operation,
different snapshot or later edit can leave a path unattributed. The full Git
comparison and every verification requirement stay in scope.

In JSON, `readiness.local_evidence` is `no_changes`, `incomplete` or `matched`.
A match covers configured requirements and at least one suite for each changed
project. Optional alternatives can still be missing. Look at `readiness.risks`
for scan coverage, job history and overlapping edits. An absent report stays
unknown. Every field is advisory. Reviewers still decide whether to merge.

## Declare the checks

Suppose a compiler shares a grammar with a documentation generator.
A quick compiler test and a compatibility test answer different questions.
Keep their definitions and the review criteria in the repository.

```yaml
projects:
  compiler/: {}
  grammar/: {}
  manual/: {}
evidence:
  suites:
    - command: &unit pytest -q compiler/tests
      projects: [compiler]
    - command: &compat python3 -I tools/check_compat.py
      projects: [compiler, grammar]
    - command: &manual npm --prefix manual test
      projects: [manual]
  requirements:
    - name: compiler-tests
      paths: ["compiler/*"]
      commands: [*unit]
    - name: public-syntax
      paths: ["grammar/*", "compiler/parser/*", "examples/*"]
      critical: true
      commands: [*compat, *manual]
      reviews: [language-design]
```

Each requirement needs a unique lowercase name, at least one repository-relative
path pattern and at least one command or review. Use lowercase letters, digits
and hyphens for IDs, starting with a letter, up to 64 characters. A pattern
matches case-sensitively across directories. A match on any path requires
**all** listed checks. Use an exact suite command or a YAML alias as above.
Order suites by the cost of running them. AgentLint suggests the first missing
one when the checkout matches.

A project result says whether a suite for that project passed. Check every
triggered requirement separately. A project pass cannot stand in for another
suite or a human review. The `critical` flag selects requirements for measurement.
It never changes rule severity. Files outside declared projects appear as `.`.

When a changed project has no configured suite, the preview names up to
three affected files. JSON `unmapped_paths` contains the full list. Add the
project directory and its exact suite commands. Use a requirement when
every listed command needs to pass.

## Capture proof

In a trusted checkout, inspect the configured command and its test code first.

```bash
agentlint evidence --explain --command 'pytest -q compiler/tests -k parser'
agentlint verify -- pytest -q compiler/tests
agentlint evidence --explain
```

The first command inspects an invocation. When a wrapper cannot be attributed
to one suite, the explanation identifies the shell construct without echoing
arguments. Inspecting an invocation never runs it or changes the evidence.

The second command runs exactly the supplied
arguments from the project root without a shell. It refuses implicit commands
and extra arguments. Use it only where you would run the suite yourself.
It streams output, keeps up to 8 MiB for assessment and leaves truncated
results unverified. A nonzero command exit propagates. Inconclusive proof
also exits nonzero. Use literal commands without credentials.

A supported hook pair or `verify` captures inputs before and after the run.
A suite needs a trustworthy pass, the same worktree and commit, matching
project contents, matching shared requirement inputs and unexpired evidence.
Changed binary or unreadable inputs can prevent verification. By default
the maximum age is 24 hours. Use `--session-id` to narrow the view.
A later failure or incomplete result can invalidate an earlier pass.
Collection, filtered output and skipped tests leave proof outstanding.
A runner that hides omissions cannot establish what ran inside it.
Make project wrappers propagate failures and report skipped or filtered tests.

The [receipt store](approvals-and-evidence.md#receipts-from-other-tools)
keeps bounded local history. A digest-only observation records an unsuccessful
exact run. A missing observation leaves the cause unknown. A receipt from a
linked tree can explain the gap without transferring the pass.

Compare the receipt store names, IDs and availability in `impact` and
`evidence --explain`. JSON `evidence_sources` identifies the default store,
an `AGENTLINT_RECEIPTS_DIR` override and any additional configured stores.
The ID is a short digest of the directory path. A different ID can explain
why a run disappeared. Check the worktree and store before rerunning an
expensive suite.

In `evidence --explain --json`, each configured suite separates its latest
visible `observation` from the qualifying `proof`. For example, a filtered run
can follow a full pass. The latest run's `scope_reason` explains why the
earlier receipt still supplies the proof. Each record names its own
`receipt_source`. An exact rerun that fails, stops or skips tests leaves
the suite unverified. A runner can pass while its inputs change. In that
case the observation says `passed`, the reason is `changed_inputs` and
`proof` is null.

When an observation matches, the CLI shows the runner, checkout, revision,
UTC time, freshness, exit status and captured inputs. A stopped run may have
only the starting inputs. Missing details stay unknown. Conflicting exit
fields cannot prove success, even when the output includes a passing summary.
A host cancellation, denial or skip takes precedence over a zero exit code.
A known test selector
such as `-k` can be shown without the filter argument. External receipt text
and raw output stay out of this summary. A previous pass can appear alongside
a reason it no longer verifies the selected snapshot. Repeated requirements
share one suite observation. If an outstanding requirement already covers
the project, the suggested next command prioritizes that requirement. Order
the suites by local preference within a priority.

The hooks can recognize a single logged group such as
`(pytest -q compiler/tests) > /tmp/test.log 2>&1`. One status shared by
several test commands leaves the individual results unknown. Run each suite
separately to capture independent results. A log file on disk alone cannot
supply a receipt.

For a manual check, a trusted reviewer or review tool supplies a version 1
`review` receipt with `check` equal to the review ID, `result` equal to
`passed`, the exact absolute `repo`, full `git_sha` and timezone-aware
`created_at`. The checkout must be clean at that tip. Trust only controlled
receipt directories. A review is advisory and cannot grant an approval.

## Supply a CI forecast

Run your own trusted selector separately. Pass its JSON to
`agentlint impact --diff origin/main...HEAD --forecast plan.json`.
With `--forecast -` as the only range input, the preview compares the supplied
base with HEAD. Replace the illustrative IDs below with the full merge base
and tip. Include all changed paths, even paths that select no jobs.

```json
{
  "base": "1111111111111111111111111111111111111111",
  "tip": "2222222222222222222222222222222222222222",
  "paths": ["grammar/number.txt"],
  "fallback": [],
  "jobs": [
    {"name": "lint", "runner": "linux", "draft": true, "paths": [], "reason": "Every PR",
     "estimate": {"runner_seconds": [15, 30], "currency": "USD", "minor_units": [1, 2]}},
    {"name": "compat", "runner": "gpu", "draft": false, "paths": ["grammar/number.txt"], "reason": "Grammar changed"}
  ]
}
```

Use unique job names as reported by the workflow. All listed jobs run on
ready PRs. The draft selection includes only those marked `draft: true`.
List paths that triggered a conservative full build under `fallback`.
An unknown base, a stale tip or a mismatched path list cannot justify a
smaller forecast. Fetch the missing commits and regenerate the plan.
AgentLint checks the inputs. The repository owns selection correctness.

Each job can include an optional `estimate` from the repository's own selector.
Use ordered pairs of nonnegative integers for runner seconds and price in
minor currency units. Supply a three-letter currency code with every price.
The example estimates 1 to 2 US cents for lint. Draft totals and ready totals
are independent. A missing value leaves that total unknown. AgentLint never
combines prices in different currencies, fetches prices or changes the job list.

For a stack, repeat `--stack-parent REF` from oldest to newest between
the target and tip. Pass one forecast per range as a JSON array in that
order. Inspect `review_scope.stack.ranges` for prior touches and requirements.
A shared path suggests review order. It cannot prove a dependency.
Use `--worktrees` to compare current dirty paths in linked trees. Adding
`--session-id SESSION` can identify observed agents in that session and
overlapping edits in the same checkout. Unavailable worktrees are listed.

## Assemble a review note

Save the impact report before pushing. Keep raw exports outside the repository.
Run CI scans only with trusted policy and external checks. Inspect any failed
scan and keep its exit status in the real CI gate.

```bash
umask 077
notes=$(mktemp -d)
agentlint ci --require-complete --review-scope --diff origin/main...HEAD --format json > "$notes/ci.json"
agentlint impact --diff origin/main...HEAD --forecast plan.json --ci-report "$notes/ci.json" --json > "$notes/before.json"
```

The report lists errors, warnings, new and existing findings, missing proof
and the next local check. Each finding has a short ID and a one-based number
in the original CI JSON. The private scorecard keeps the ID. To investigate,
look up that number in the original report.

Supply the same ordered `--stack-parent` values to both commands. Size findings
show the first reviewed boundary above the limit, that review's own change
against its parent, and the combined total. Cumulative counts use the original
base so a replacement or revert does not count twice. A first crossing can
later be reversed. A single touch is only a possible origin for other new
findings. If Git disagrees on a rename or a comparison is unavailable, inspect
the full finding. `review_scope.stack.finding_origins` in CI and
`ci.finding_origins` in impact use the same finding numbers. External check
counts are shown separately and cannot verify a project suite. If a checkout
differed from the selected inputs or the comparison was inconclusive, the
report counts the issue in `ci.external_input_issues` even after the checkout
changes. Such a pass is unverified. A reported failure remains visible.

After one workflow run finishes, export its jobs including all attempts.
The example uses GitHub CLI separately. AgentLint reads files offline.

```bash
gh api --paginate --slurp "repos/$OWNER/$REPO/actions/runs/$RUN/jobs?filter=all&per_page=100" > "$notes/jobs.json"
agentlint impact --diff origin/main...HEAD --forecast plan.json --ci-report "$notes/ci.json" --jobs "$notes/jobs.json"
```

Each job needs a unique ID, a run ID, attempt number, head SHA, name,
conclusion and timezone-aware start and end timestamps. Skipped jobs need
no timestamps. A single jobs response or all pages with `total_count` work.
Use `--draft` for draft results. Jobs must describe the reviewed tip.
If the provider reports a synthetic merge commit, leave the comparison
unknown. Reconcile each PR separately.

The report counts canceled executions and retries. A carried-forward job with
the same name and exact execution window counts once. Skips have no execution
window and are never counted as reused executions. A cancellation alone
cannot establish a timeout. Repeat `--diagnosed JOB_ID` for timeouts a human
investigated **before** retrying. A failed step number helps locate the log.
Inspect `history.attempts` for each job ID and the prior execution it reused.
A carried result adds zero new runner seconds. Runner seconds sum parallel
work and include canceled time. The span from first start to last finish
includes gaps between attempts and excludes time queued before the first
start. These figures cannot establish charges or savings.

## Measure the next ten PRs

Record one reviewed note per PR revision and stage. Supply observed minutes
and mistaken block counts, including explicit zeros. Omit `--jobs` when no
complete export exists. This records an unknown prediction. Use
`--missed-critical N` for sensitive scenarios missing from the policy and
`--avoided-rerun` only for a reviewer-confirmed avoided execution.

```bash
agentlint trial record --pr 42 --impact "$notes/before.json" --jobs "$notes/jobs.json" --review-minutes 19 --investigation-minutes 2 --incorrect-blocks 0
agentlint trial report
agentlint trial label --pr 42 --finding "$FINDING_ID" useful-review
agentlint trial label --pr 42 --finding "$FINDING_ID" confirmed-correction --resolved-by "$FIX_SHA"
agentlint trial report --json
```

A label replaces the previous label for that finding. Other outcomes are
`noise` and `unresolved`. A confirmed correction requires a different full
commit ID available locally. The reviewer establishes the connection. No
warning earns automatic credit.

The local SQLite file `trial.sqlite3` lives under `AGENTLINT_CACHE_DIR`
(default `~/.cache/agentlint/sessions`). Linked worktrees share a trial for
the same repository. Notes keep revision IDs, counts, hashed selections,
finding IDs and reviewer outcomes. Keep raw reports private and separate.
No uploads or automated retries occur.

The first five distinct PRs form the baseline and the next five the follow-up.
Prediction accuracy uses matched and mismatched runs. Inspect unknown and
incomplete runs separately. Critical coverage counts a recorded change only
when every critical requirement has proof and no missed scenario was reported.
Both percentages stay unknown for empty samples.
Compare review minutes and observed runner time only when job selections
match across batches and predictions were reconciled. Unknown or dissimilar
samples need further observation. Missing critical proof, overlooked
scenarios and mistaken blocks deserve review before broader enforcement.
