---
description: Attach AgentLint to supported OpenAI Agents SDK function tools using tool input guardrails.
---

# OpenAI Agents SDK

Use the shared [`observe_activity` / `activity_status` API](../diagnostics.md#host-activity-and-pending-approvals) to forward actual application approval and execution events. Tool-input guardrails alone do not observe native host approval waits or prove execution; absent telemetry remains unknown.

The OpenAI Agents SDK has no hook files. You call AgentLint from a tool input guardrail in your own code, using `OpenAIAgentsAdapter.evaluate_tool_call()`.

This is an application integration: attach the guardrail to each supported tool you want checked. It does not automatically inspect every tool exposed by the SDK. An ERROR rejects a guarded call and returns the finding to the model; tools outside that guardrail pipeline remain outside AgentLint's coverage. See [Coverage and limits](../coverage.md).

## Install

Install both packages in the same Python environment.

```bash
python -m pip install agentlint openai-agents
agentlint setup openai --dry-run
```

The setup command prints a wiring example. No project file is required.
Review any existing [policy](../configuration.md) first.

## Exercise a guarded tool locally

Run this script from a fresh directory with the default policy. It sends
two proposals through the guardrail attached to a real SDK function tool.
It requires no API key. The script never starts a runner or calls the tool.

```python
import asyncio
import json
from pathlib import Path

from agents import Agent
from agents.decorators import tool
from agents.tool_context import ToolContext
from agents.tool_guardrails import ToolInputGuardrailData
from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

guard = OpenAIAgentsAdapter().tool_input_guardrail(
    "Write",
    arguments={"file_path": "path", "content": "text"},
    project_dir=str(Path.cwd()),
)


@tool(tool_input_guardrails=[guard])
def write_file(path: str, text: str) -> str:
    """Propose writing text to a project file."""
    raise AssertionError("This example must never dispatch a write")


async def main():
    agent = Agent(name="local-check", tools=[write_file])
    for path in [".env", ".env.example"]:
        context = ToolContext(
            context=None,
            tool_name=write_file.name,
            tool_call_id=f"proposal-{path}",
            tool_arguments=json.dumps({"path": path, "text": "# proposed settings"}),
        )
        request = ToolInputGuardrailData(context=context, agent=agent)
        result = await write_file.tool_input_guardrails[0].run(request)
        print(path, result.behavior["type"])


asyncio.run(main())
```

With `openai-agents` 0.30.0 the expected output is

```text
.env reject_content
.env.example allow
```

In your application, attach the guardrail to the real tool and check that
a rejected call never reaches the write operation. Your SDK runner may
contact a model provider. AgentLint evaluates the proposal locally.

`tool_input_guardrail(tool_name, arguments=None, project_dir=None)` takes what
the tool does in AgentLint terms (`Bash`, `Write` or `Edit`) and, if your tool's
argument names differ, a mapping from AgentLint's keys (`command`, `file_path`,
`content`, `old_string`, `new_string`) to yours. The SDK skips the call if the
check denies it or cannot complete. It returns the reasons to the model
with `ToolGuardrailFunctionOutput.reject_content`. Map each operation to a
supported tool and supply one unambiguous input object. Missing arguments
and conflicting aliases prevent approval.

To write the guardrail yourself, call `agentlint.evaluate_tool_call(...)` inside
your own `@tool_input_guardrail` function. Guardrail APIs belong to the SDK; see
its [guardrails documentation](https://openai.github.io/openai-agents-python/guardrails/).
`as_guardrail()` from earlier versions returned a plain dict the SDK can't use
and is deprecated.

## Check the adapter alone

Call the adapter directly with a proposed environment-file write. This evaluates data; it does not write a file or call an LLM:

```python
from agentlint.adapters.openai_agents import OpenAIAgentsAdapter

result = OpenAIAgentsAdapter().evaluate_tool_call(
    "Write",
    {"file_path": ".env", "content": "# proposed local settings\n"},
)
print(result["tripwire_triggered"])
```

With the default universal rules, this prints `True` because `no-env-commit` blocks the target path. Changing the target to `.env.example` avoids that rule. Other configured rules still apply.

This confirms the adapter's evaluation, not your SDK wiring. Also exercise a call through your guarded function tool and confirm its body is skipped for an ERROR result. `agentlint status` does not cover this integration; it only reports hook-based agents.

## What is checked

`evaluate_tool_call(tool_name, tool_input, project_dir=None)` evaluates one call as a `PreToolUse` event with the project's `agentlint.yml` and returns:

```python
{
    "decision": str,  # allow, deny or incomplete
    "tripwire_triggered": bool,  # True for deny and incomplete
    "violations": [...],  # rule_id, message, severity, file_path, line, suggestion, ...
    "blocked_count": int,
    "warning_count": int,
}
```

An ignored target, unavailable policy or failed rule can leave a check
incomplete even with a zero `blocked_count`. The guardrail holds the action.
Inspect the findings with `certainty` equal to `unknown` before retrying.

Map each tool to the Claude-style name and argument shape that AgentLint rules expect.

| Your tool does | `tool_name` | `tool_input` |
|----------------|-------------|--------------|
| Runs a shell command | `Bash` | `{"command": "..."}` |
| Writes a file | `Write` | `{"file_path": "...", "content": "..."}` |
| Edits a file | `Edit` | `{"file_path": "...", "content": "..."}` |

The adapter's own names `shell`, `file_write` and `file_edit` are translated to these; any other name matches no tool-specific rules.

Tool guardrails only run for function tools and local MCP server tools. Hosted tools and the SDK's built-in shell and apply-patch tools do not go through this pipeline, so AgentLint cannot see those calls.

## Configuration notes

- Project directory: the `project_dir` argument, then `AGENTLINT_PROJECT_DIR`, then `OPENAI_PROJECT_DIR`, then the current directory.
- `evaluate_tool_call` loads config and rules on every call and does not keep session state or record events.
- For a lower-level API, see the Python embedding example in [Generic integration](generic.md#python-embedding).

## Uninstall

Remove the guardrail from your tools. `agentlint uninstall openai` is a no-op.

## Troubleshooting

- **Guardrail never trips:** check that you pass `Bash`, `Write` or `Edit` as `tool_name` with the argument names above.
- **`ModuleNotFoundError: openai.agents`:** import from `agents`, not `openai.agents`.
- General issues: [Diagnostics](../diagnostics.md).
