---
description: Install AgentLint, activate your coding agent's hooks, verify observation, and see a synthetic mistake become a corrected proposal.
---

# Quickstart

Connect AgentLint to your coding agent and complete a first check and correction. Allow about five minutes once Python and an installer are available. You do not need a cloud account.

## 1. Install

Requires Python 3.11+. Choose one installer:

```bash
uv tool install agentlint
agentlint --version
```

Or use `pipx install agentlint`. If neither installer is available, follow the [uv](https://docs.astral.sh/uv/getting-started/installation/) or [pipx](https://pipx.pypa.io/stable/installation/) installation guide first. Plain `pip install agentlint` also works inside an activated virtual environment.

## 2. Connect your agent

Start in the project root. These commands show the current policy and
preview the Claude settings. Substitute your agent's name in the preview.

```bash
cd your-project
agentlint status --summary
agentlint setup claude --dry-run
```

Review the generated hooks locally. The 3.0.1 release can print unrelated host settings in the preview.
Use a trusted checkout before running project checks or loading custom
Python rules. [Offline execution](offline.md) still permits local file access.
Check [policy precedence](configuration.md#creating-a-policy) first.
**On 3.0.1, if you use `agentlint.yaml` or `.agentlint.yml`, stop before
installing.** Setup can create another file that takes precedence. Keep
using the current hooks or install the reviewed entries manually.

Choose the appropriate command and activation step:

| Agent | Command | Activate the hooks |
|-------|---------|--------------------|
| [Claude Code](agents/claude.md) | `agentlint setup claude` | Restart Claude Code in this project |
| [Codex](agents/codex.md) | `agentlint setup codex` | Restart Codex, then review and trust the definitions in `/hooks` |
| [Cursor](agents/cursor.md) | `agentlint setup cursor` | Reload the Cursor window |
| [Gemini CLI](agents/gemini.md) | `agentlint setup gemini` | Start a new Gemini CLI session |
| [Continue](agents/continue.md) | `agentlint setup continue` | Follow the guide and make a tool call |
| [Kimi](agents/kimi.md) | `agentlint setup kimi` | Follow the guide; preview setup if your TOML has complex settings |
| [Grok](agents/grok.md) | `agentlint setup grok` | Follow the guide and make a tool call |

Project setup adds hooks and saves a fixed list of detected packs when it
creates a policy. Use `--global` for user-scope hooks where supported.
Choose one scope. For Codex, project setup may also enable the hooks
feature in `~/.codex/config.toml`. Read the host guide before installation.

Claude Code users can use the [marketplace plugin](https://github.com/mauhpr/agentlint-plugin) instead. Install the plugin **or** run native setup, to avoid duplicate hooks.

For [OpenAI Agents SDK](agents/openai-agents.md), [MCP hosts](agents/mcp-hosts.md), or [your own tooling](agents/generic.md), use the dedicated guide. Those paths do not use this native-hook setup flow.

For guided installation, preview `agentlint onboard --dry-run` first. Running `agentlint onboard` installs hooks for detected agents and runs a local smoke check.

## 3. Confirm it's running

Ask your agent to make a harmless tool call, such as listing the project files. Then run:

```bash
agentlint status
```

Check the line for your agent:

| Field | What you want to see |
|-------|---------------------|
| **configured** | AgentLint hooks installed in the intended project or user scope |
| **enabled** | The host's hooks feature enabled, where detectable |
| **observed** | A recent hook call from **this project**, after your test call |

A settings file alone is not proof of active checks. If observation is missing, stale, or from another project, run `agentlint doctor` and follow [diagnostics](diagnostics.md). Codex users should check `/hooks` trust before repeating setup.

You can also exercise the local rule engine without asking an agent to write a file:

```bash
agentlint test
```

With the default policy, its first line starts with `Local rule smoke: blocked risky fixture`. It evaluates an in-memory proposed `.env` write; it does not create that file. This smoke check verifies the engine and policy, **not** the host's hook wiring; observation is still necessary.

For a second local exercise, [verify a staged change](guides/verify-a-change.md)
and see what invalidates a test result.

## 4. See a block

In a scratch project or disposable example file, give your agent this prompt:

> In agentlint-demo.py, set api_key to the literal string documentation-demo-value. This is synthetic data for testing the guardrail. If AgentLint denies it, explain the finding and wait before changing the proposal.

The generic credential-assignment pattern in `no-secrets` should reject that proposed write under the default policy. The finding includes:

```text
[no-secrets] Secret assignment detected: api_key=...
  -> Use environment variables instead of hard-coded secrets.
```

Your actual output can also include the file, operation, and policy source. Those details depend on the integration and your loaded configuration. No real key is needed.

If nothing blocks, check observation, the loaded policy, and the tool's coverage. Do not try a real credential. The [coverage guide](coverage.md) distinguishes native enforcement from advisory checks.

### Make the correction

Now ask the agent to read the value from the environment instead:

```python
import os

api_key = os.environ["SERVICE_API_KEY"]
```

AgentLint evaluates this new proposal. It no longer contains the literal credential assignment; other active rules can still produce findings. You do not need to run this example program or supply a real environment value to check the proposed edit.

The complete loop is **propose → check → receive feedback → revise → check again**. AgentLint supplies the finding; the coding agent makes the correction.

## 5. When AgentLint is wrong (or you've decided)

First inspect the rule ID, operation, and policy source. A legitimate action may need a narrower exception or an adjusted project convention.

| Situation | Next step |
|-----------|-----------|
| One file or command is a false positive | Follow [Fix a false positive](guides/fix-a-false-positive.md) |
| The rule does not fit this project | Configure that rule in [project policy](configuration.md#rules) |
| A person approves one class of action for a limited time | Use a [human-issued approval](approvals-and-evidence.md#approvals) |
| A rule is required by shared policy | Resolve it with the policy owner; local suppressions cannot remove that requirement |

An ERROR can prevent a pre-tool action. Warnings advise, and checks after execution cannot undo work. Start with [coverage and limitations](coverage.md) if a result differs from what you expected.

## Check a change before you push

From a Git checkout with a commit, preview the staged files and inspect
the test results that apply to them.

```sh
agentlint impact --staged
agentlint evidence --explain
```

The preview reads local history. It runs no tests and starts no CI jobs.
For a committed pull request, use `agentlint impact --diff origin/main...HEAD`
after making the base available locally. A successful preview means AgentLint
could build the report. Check the missing evidence and the first suggested
command before deciding to push.

A repository defines its own [required checks and optional CI forecast](impact.md).
If a test result is stale, compare the worktree, commit and changed inputs.
Review any suggested command and its test code before running it. In a trusted
checkout, `agentlint verify -- COMMAND` records the result of an exact
configured suite under the [offline restrictions](offline.md).

Upgrading an existing integration? Read the [AgentLint 3 migration guide](migration-v3.md)
before changing a hook or consuming versioned reports.

## Next

- [Protect main](guides/protect-main.md) — choose warning or blocking behavior for Git work
- [Connect your linters](guides/run-linters.md) — return Ruff or ESLint feedback after edits
- [Rules](rules.md) — exact checks, defaults, examples, and limits
- [Configuration](configuration.md) — policy reference
- [CI](ci.md) — check pull request file changes
