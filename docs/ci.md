# CI

Use AgentLint in pull requests to check the resulting files even when a
contributor does not have agent hooks installed. `agentlint ci` uses the
repository's `agentlint.yml` and the same applicable pre- and post-file rules.

## Check locally first

From the repository root:

```bash
agentlint ci                              # staged, unstaged and untracked changes
agentlint ci --staged                     # HEAD to index, including a partial stage
agentlint ci --diff origin/main...HEAD    # a pull request's changes
agentlint ci --format json
```

It exits `1` when there are ERROR findings and `0` otherwise. Binary files are
skipped. `agentlint ci-setup` writes a workflow for you (`--dry-run` prints it).

Warnings remain advisory under standard severity. If you choose `severity: strict`,
warning findings become errors in CI too; see [severity modes](configuration.md#severity).

## What CI covers

For Lefthook, use `run: agentlint ci --staged` in a pre-commit command.
A single revision such as `--diff HEAD` compares tracked working files to the
revision. `--diff A..B` compares the two tips. `--diff A...B` compares their merge
base to B. Both range forms ignore local edits. Choose either a range or
`--staged`. Invalid comparisons fail the command.

CI passes original and resulting file content to the rules. Git supplies actual
additions and removals, even when the total length stays the same. Modified files
use Edit and new paths use Write. Identical findings across phases appear once.

JSON reports `files_changed`, `files_evaluated`, `files_binary`, `files_deleted`,
`files_unreadable`, `lines_added` and `lines_removed`. The compatibility field
`files_scanned` equals `files_evaluated`. Non-regular entries such as symlinks
are counted as unreadable. Line totals include text deletions.

### External commands

Set `scope: project` to run a command once on the first matching text file in a
CI invocation. A file placeholder such as `{file.path}` always runs per file.
The default remains per file. Hooks keep their usual per-event behavior.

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
```

External commands and project configuration use the current checkout. Run them
in a clean checkout of the reviewed revision when they need identical inputs.
Project-wide findings have no single file and skip line filtering.

### Rule coverage


CI can catch issues such as detected secrets and applicable source-file patterns.
It does not reconstruct the shell commands an agent ran, block an earlier action,
or replay session-end checks. Deleted or unreadable files are skipped.
Keep [native hooks](README.md#agents) for checks before a supported tool action,
and branch protection for deciding whether a pull request can merge.

## GitHub Actions

```yaml
name: AgentLint
on: [pull_request]
permissions:
  contents: read
jobs:
  agentlint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - run: pip install agentlint==2.13.0
      - run: agentlint ci --diff origin/${{ github.base_ref }}...HEAD
```

`fetch-depth: 0` makes the base branch history available for the diff.
The package version is pinned for reproducibility; update it deliberately when
adopting a newer release. Commit `agentlint.yml` with the repository so local
hooks and CI use the same project policy.

For another provider, install the package, fetch the comparison base, and run
the same `agentlint ci --diff` command. Use `--format json` when a job needs
structured findings rather than terminal output.

## Smoke tests

- `agentlint test` runs a safe end-to-end check of the local installation (and
  AgentChute, if enabled).
- `agentlint test-policy <template>` simulates an organization-policy template
  without running anything risky. Templates: `block-company-domain`,
  `block-curl-sh`, `block-secrets-in-writes`,
  `require-approved-package-managers`, `warn-destructive-shell`.

Continue with [external linter feedback](guides/run-linters.md) or
[sharing required rules across repositories](guides/shared-policy.md).
