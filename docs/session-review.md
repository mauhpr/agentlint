# Review an agent session

Start with the latest session in the current worktree. The summary remains available after the Stop hook clears the live session.

```bash
agentlint report --summary --last
agentlint report --summary --last --format json
agentlint ci --last
```

If several sessions are active, replace `--last` with `--session-id SESSION`. Supply `--adapter codex` or `--adapter claude` if both hosts used the same identifier. The selected summary contains only the local review. Running `agentlint report --summary` without a selector also shows the current integration's live counters, when available.

## Separate new work from a dirty checkout

AgentLint records a baseline on SessionStart, or the first prompt or pre-tool check if that arrives first. It uses Git status and file metadata, including the index and the checked-out file's modification time. A session first seen after a tool runs has no trustworthy starting point. The report marks that baseline unavailable.

| Checkout group | What AgentLint observed |
|---|---|
| Session | A completed Write, Edit or translated patch still matches the file metadata. |
| Pre-existing | A path was already dirty at startup and its metadata and Git status still match. |
| Unattributed | A change cannot be linked to a completed edit. This includes shell writes, other agents' edits and later changes to an observed file. |

These are file-level observations. A file edited by two people may contain both sets of changes. A touch or a change to the index can move a file into the unattributed group. The report also counts distinct completed writes, including paths that have since been committed. It never uses this metadata to verify tests.

The optional Stop advice about test files, debug artifacts and TODOs focuses on observed changes when a baseline is available. Required, strict error and custom checks still receive the full change set. Use [CI](ci.md) to review all paths, including unattributed ones. `agentlint ci --last` collapses unchanged advice from pre-existing files in text. Every file still goes through the regular scan. `--show-all` expands the report.

## Read interventions and label outcomes

One hook with findings is one intervention, even if several rules fired. A blocked action is a pre-tool denial. A security flag means a security rule or a core protection raised a concern. The same intervention can count in both groups.

A clean recheck is reported separately. A comparable rule must run again for the same file and agent, and the completed edit must match the evaluated preview when the check ran before the write. An incomplete check, an ignored finding or a failed edit cannot confirm a fix. A recheck does not establish why the finding disappeared.

Use a decision ID from a denial or the summary to record your assessment.

```bash
agentlint feedback 012345abcdef --last --outcome false-positive --seconds 12
agentlint feedback 012345abcdef --last --outcome unreviewed --seconds 0
```

Choose `prevented` for a mistake you believe the intervention prevented, `applied` for a suggestion you followed, `useful` for helpful information or `false-positive` for an incorrect finding. Use `unreviewed` to clear the label. A new label replaces the previous one. Feedback never grants approval, suppresses findings or changes the policy.

The estimate adds measured hook time for interventions to the extra handling seconds you supply. Omit `--seconds` to leave an existing value unchanged. Missing handling time is unknown. The estimate excludes startup, host waits and unreported work. It cannot establish time saved.

## Test activity and proof

The drift reminder excludes generated edits in `test-results`, `test-output`,
`playwright-report`, `blob-report`, `coverage` and `htmlcov` only when Git
confirms the path is ignored, untracked and free of staged changes in the
same checkout. Tracked files and unverified paths still count. This filter
does not change the scope of any test receipt or grant permission to write.

The report counts passed, failed, skipped and unknown runs. Read the reasons for unknown or skipped results before rerunning a suite. A recognizable passing summary from a text-only host can restart the mid-session reminder for unscoped edits. The run stays unknown and the commit reminder remains. Use [test evidence](approvals-and-evidence.md#evidence) or `agentlint evidence --explain` to check whether a result applies to the current changes.

## Local storage

The review lives in `reviews.sqlite3` under the AgentLint session cache. It contains hashed identities, path and preview fingerprints, rule IDs, fixed outcome reasons, counters and timing. It omits raw paths, file contents, prompts, command lines and tool output. Review records stay local. Other stores such as opt-in recordings and [evidence receipts](approvals-and-evidence.md#evidence) have separate lifecycles.

A review expires after 30 days without activity and expired records are pruned when a new session starts. Baselines and observed writes each track up to 4,096 paths. The report marks partial coverage. It retains the latest 500 interventions for labels and rechecks. The text summary lists ten recent IDs. Use JSON to inspect all retained entries under `session_review.events`.

### If the session volume is full

The live hook writes each snapshot to a temporary file in the session directory, flushes it and replaces the previous file only after the write succeeds. When storage fills up, the hook identifies the affected directory and warns that history may be incomplete. Free space on that volume and retry. A failed save leaves the last valid snapshot in place. Recheck recent work before relying on the history.

The evaluated policy decision still applies. If AgentLint cannot read the live state or obtain a safety decision, the hook denies the proposed action. Check the session directory and permissions, then run `agentlint doctor`.
