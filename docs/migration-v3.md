# Move to AgentLint 3

Existing native hooks keep their host protocol. Upgrade the engine first,
then the matching Claude plugin if you use it. Run `agentlint --version`,
`agentlint doctor` and a synthetic denial in a disposable checkout. Check
that your host refuses the action. Leave an active checkout and its policy
alone until the new installation passes the same tests as the old one.

If you used AgentChute, follow [the local migration steps](agentchute.md).
Automatic delivery ended in 2.20. AgentLint 3.0.1 also removed the manual
delivery companion. Check `agentlint policy status` for cached rules
before changing legacy settings. Existing locked rules still apply.

Check the [policy filenames](configuration.md#creating-a-policy) before
rerunning setup, especially when upgrading from 3.0.1. Preview host
changes with `--dry-run`. Keep a copy of host settings and compare the
effective packs after upgrading.

## Check your integration

| Current use | Action |
| --- | --- |
| Native Codex, Claude or another supported host | Keep the installed event names and the default output format. Verify hook coverage with `agentlint status`. Malformed pre-tool JSON and duplicate keys now trigger a native refusal. |
| A custom tool runner | Adopt [versioned decisions](agents/generic.md#portable-pre-tool-decisions) explicitly. Accept an action only on a valid `allow` and exit 0. |
| `check-patch` | Resolve a relative `--cwd` from `--project-dir`. Treat exit 2 as incomplete or invalid input. A partial analysis can no longer grant an allow. An error still takes precedence and exits 1. |
| File tools with relative paths | Pass the real project root and working directory. Directory links resolve before project policy selection. Give portable file proposals the actual file path. A final symlink is ambiguous and an unreadable original prevents a complete preview. |
| MCP tools | Treat an unknown certainty from `check_content` or `check_event` as incomplete. `check_patch` can audit use of a human approval without applying the patch. |
| OpenAI Agents SDK | The guardrail also rejects incomplete checks. Inspect `decision` and `violations` to distinguish missing verification from a policy denial. |
| Saved CI and impact reports | Check `report_type` and `schema_version` before interpreting the data. Fresh report imports verify the scope and snapshot as well. |
| Python rules | Keep the `Rule.evaluate` method. Existing rules can continue handling tool selection inside the rule. The offline worker now preserves declared `tool_names`. Use canonical names and test both matching and unrelated calls. |
| Project commands and cached policy | Read the [offline requirements](offline.md). A missing policy pack, invalid configuration or unreadable cached policy prevents a complete portable decision. |

Inline exceptions and session preferences cannot hide locked policy or approval protections. If a cached policy declares a local distribution, give each `required_packs` entry a nonempty `name`. The portable checker also rejects dangling policy links and unsupported active rule sources.

## Report compatibility

The first versioned format uses integer `schema_version` 1. The report
type is `decision`, `patch`, `ci`, `impact` or `evidence`. The headers include
`engine_version` and `python_version`. A loaded policy contributes an ordered
`policy_sources` list. A configuration error can occur before any policy
is loaded.

Treat unknown types, versions, states and mismatched exit codes as incomplete.
Accept new optional fields. Never treat an empty response as a versioned
approval. A legacy 2.x report with neither version marker can still be
imported by the existing CI and trial readers if its data passes validation.
A partial header or a different version fails validation.

Finding certainty answers how much evidence supports a particular claim.
Decision status answers whether the host can proceed. A confirmed file
write and an unresolved write can both be denied. A verified fact about
one component cannot certify an entire file, test suite or pull request.

## Before switching enforcement

1. Save your current versions, policy and hook configuration. Reproduce a
   harmless read and a prohibited write in a scratch checkout.
2. Compare `agentlint ci --staged --require-complete --format json` on the
   same index with both engines when those flags are supported. Investigate unsupported parsers, missing
   Git objects and project checks that need a matching checkout.
3. Check `agentlint impact --staged` and `agentlint evidence --explain`.
   Verify the worktree, revision, suite and outcome before counting a run.
4. Compare the [hook timings](performance.md) on your own machine. Set your
   host timeout above the measured tail for its actual policy.

To roll back, restore the matching engine and plugin pair and the saved hook
configuration. Re-run the safe and dangerous controls. Keep a copy of frozen
evidence before changing versions. For versions before 2.20, review any old
delivery settings and credentials before restarting a hook.
