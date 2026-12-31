"""Shell proposals for the native and portable pre-tool protocols."""

SHELL_CASES = [
    ("generic", "pre_tool_use", "shell"),
    ("claude", "PreToolUse", "Bash"),
    ("codex", "PreToolUse", "exec_command"),
    ("cursor", "beforeShellExecution", "Shell"),
    ("gemini", "BeforeTool", "run_shell_command"),
    ("kimi", "PreToolUse", "Shell"),
    ("grok", "PreToolUse", "bash"),
    ("mcp", "pre_tool_use", "shell"),
    ("openai", "pre_tool_use", "shell"),
    ("continue", "PreToolUse", "Bash"),
]
