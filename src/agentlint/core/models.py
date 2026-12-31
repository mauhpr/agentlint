"""Core models for AgentLint."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from agentlint.core.analysis import AnalysisDiagnostic, Certainty, FileAnalysis, VerifiedFact

if TYPE_CHECKING:
    from agentlint.ci_changes import CIScan
    from agentlint.verification import ScopedRun


class Severity(Enum):
    """Rule violation severity levels."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"

    @property
    def is_blocking(self) -> bool:
        return self == Severity.ERROR


class AgentEvent(Enum):
    """Generic agent lifecycle events.

    Normalized taxonomy that abstracts across Claude Code, Cursor, OpenAI
    Agents SDK, MCP hosts, and custom agent frameworks.
    """

    PRE_TOOL_USE = "pre_tool_use"
    POST_TOOL_USE = "post_tool_use"
    POST_TOOL_FAILURE = "post_tool_failure"
    USER_PROMPT = "user_prompt"
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    SUB_AGENT_START = "sub_agent_start"
    SUB_AGENT_STOP = "sub_agent_stop"
    NOTIFICATION = "notification"
    PRE_COMPACT = "pre_compact"
    PERMISSION_REQUEST = "permission_request"
    CONFIG_CHANGE = "config_change"
    WORKTREE_CREATE = "worktree_create"
    WORKTREE_REMOVE = "worktree_remove"
    TEAMMATE_IDLE = "teammate_idle"
    TASK_COMPLETED = "task_completed"
    STOP = "stop"

    @classmethod
    def from_string(cls, value: str) -> AgentEvent:
        for member in cls:
            if member.value == value:
                return member
        raise ValueError(f"Unknown agent event: {value}")


class HookEvent(Enum):
    """Hook lifecycle events.

    These are the canonical event names used by AgentLint's rule engine.
    For backward compatibility, the string values match the original
    Claude Code hook event names. New code should prefer AgentEvent.
    """

    PRE_TOOL_USE = "PreToolUse"
    POST_TOOL_USE = "PostToolUse"
    STOP = "Stop"
    SESSION_START = "SessionStart"
    SESSION_END = "SessionEnd"
    USER_PROMPT_SUBMIT = "UserPromptSubmit"
    SUB_AGENT_START = "SubagentStart"
    SUB_AGENT_STOP = "SubagentStop"
    NOTIFICATION = "Notification"
    PRE_COMPACT = "PreCompact"
    POST_TOOL_USE_FAILURE = "PostToolUseFailure"
    PERMISSION_REQUEST = "PermissionRequest"
    CONFIG_CHANGE = "ConfigChange"
    WORKTREE_CREATE = "WorktreeCreate"
    WORKTREE_REMOVE = "WorktreeRemove"
    TEAMMATE_IDLE = "TeammateIdle"
    TASK_COMPLETED = "TaskCompleted"

    @classmethod
    def from_string(cls, value: str) -> HookEvent:
        for member in cls:
            if member.value == value:
                return member
        raise ValueError(f"Unknown hook event: {value}")


# Mapping between generic AgentEvent and legacy HookEvent
_AGENT_EVENT_TO_HOOK_EVENT: dict[AgentEvent, HookEvent] = {
    AgentEvent.PRE_TOOL_USE: HookEvent.PRE_TOOL_USE,
    AgentEvent.POST_TOOL_USE: HookEvent.POST_TOOL_USE,
    AgentEvent.POST_TOOL_FAILURE: HookEvent.POST_TOOL_USE_FAILURE,
    AgentEvent.USER_PROMPT: HookEvent.USER_PROMPT_SUBMIT,
    AgentEvent.SESSION_START: HookEvent.SESSION_START,
    AgentEvent.SESSION_END: HookEvent.SESSION_END,
    AgentEvent.SUB_AGENT_START: HookEvent.SUB_AGENT_START,
    AgentEvent.SUB_AGENT_STOP: HookEvent.SUB_AGENT_STOP,
    AgentEvent.NOTIFICATION: HookEvent.NOTIFICATION,
    AgentEvent.PRE_COMPACT: HookEvent.PRE_COMPACT,
    AgentEvent.PERMISSION_REQUEST: HookEvent.PERMISSION_REQUEST,
    AgentEvent.CONFIG_CHANGE: HookEvent.CONFIG_CHANGE,
    AgentEvent.WORKTREE_CREATE: HookEvent.WORKTREE_CREATE,
    AgentEvent.WORKTREE_REMOVE: HookEvent.WORKTREE_REMOVE,
    AgentEvent.TEAMMATE_IDLE: HookEvent.TEAMMATE_IDLE,
    AgentEvent.TASK_COMPLETED: HookEvent.TASK_COMPLETED,
    AgentEvent.STOP: HookEvent.STOP,
}

_HOOK_EVENT_TO_AGENT_EVENT: dict[HookEvent, AgentEvent] = {
    v: k for k, v in _AGENT_EVENT_TO_HOOK_EVENT.items()
}


def to_hook_event(event: AgentEvent | HookEvent | str) -> HookEvent:
    """Convert an AgentEvent or string to its HookEvent equivalent."""
    if isinstance(event, HookEvent):
        return event
    if isinstance(event, str):
        try:
            return HookEvent.from_string(event)
        except ValueError:
            pass
        try:
            return _AGENT_EVENT_TO_HOOK_EVENT[AgentEvent.from_string(event)]
        except ValueError:
            pass
        raise ValueError(f"No HookEvent mapping for string: {event}")
    try:
        return _AGENT_EVENT_TO_HOOK_EVENT[event]
    except KeyError as exc:
        raise ValueError(f"No HookEvent mapping for {event}") from exc


def to_agent_event(event: HookEvent | AgentEvent) -> AgentEvent:
    """Convert a HookEvent to its AgentEvent equivalent."""
    if isinstance(event, AgentEvent):
        return event
    try:
        return _HOOK_EVENT_TO_AGENT_EVENT[event]
    except KeyError as exc:
        raise ValueError(f"No AgentEvent mapping for {event}") from exc


class NormalizedTool(Enum):
    """Normalized tool taxonomy across agent platforms.

    Adapters map vendor-specific tool names to this taxonomy so that
    rules can be written once and work everywhere.
    """

    FILE_WRITE = "file_write"
    FILE_EDIT = "file_edit"
    SHELL = "shell"
    FILE_READ = "file_read"
    SEARCH = "search"
    WEB_FETCH = "web_fetch"
    WEB_SEARCH = "web_search"
    SUB_AGENT = "sub_agent"
    NOTEBOOK = "notebook"
    UNKNOWN = "unknown"


# Claude Code tool name mappings
_CLAUDE_TOOL_MAP: dict[str, NormalizedTool] = {
    "Write": NormalizedTool.FILE_WRITE,
    "Edit": NormalizedTool.FILE_EDIT,
    "Bash": NormalizedTool.SHELL,
    "Read": NormalizedTool.FILE_READ,
    "Glob": NormalizedTool.SEARCH,
    "Grep": NormalizedTool.SEARCH,
    "Agent": NormalizedTool.SUB_AGENT,
    "Task": NormalizedTool.SUB_AGENT,
    "WebFetch": NormalizedTool.WEB_FETCH,
    "WebSearch": NormalizedTool.WEB_SEARCH,
    "NotebookEdit": NormalizedTool.NOTEBOOK,
    "MultiEdit": NormalizedTool.FILE_EDIT,
}

# Kimi tool name mappings
_KIMI_TOOL_MAP: dict[str, NormalizedTool] = {
    "Shell": NormalizedTool.SHELL,
    "WriteFile": NormalizedTool.FILE_WRITE,
    "StrReplaceFile": NormalizedTool.FILE_EDIT,
    "ReadFile": NormalizedTool.FILE_READ,
    "Grep": NormalizedTool.SEARCH,
    "Glob": NormalizedTool.SEARCH,
    "Task": NormalizedTool.SUB_AGENT,
    "Agent": NormalizedTool.SUB_AGENT,
    "WebFetch": NormalizedTool.WEB_FETCH,
    "WebSearch": NormalizedTool.WEB_SEARCH,
}

# Grok tool name mappings
_GROK_TOOL_MAP: dict[str, NormalizedTool] = {
    "bash": NormalizedTool.SHELL,
    "write": NormalizedTool.FILE_WRITE,
    "edit": NormalizedTool.FILE_EDIT,
    "read": NormalizedTool.FILE_READ,
    "grep": NormalizedTool.SEARCH,
    "glob": NormalizedTool.SEARCH,
    "task": NormalizedTool.SUB_AGENT,
    "delegate": NormalizedTool.SUB_AGENT,
    "web_fetch": NormalizedTool.WEB_FETCH,
    "web_search": NormalizedTool.WEB_SEARCH,
    "search_x": NormalizedTool.WEB_SEARCH,
    "search_web": NormalizedTool.WEB_SEARCH,
    "generate_image": NormalizedTool.NOTEBOOK,
    "generate_video": NormalizedTool.NOTEBOOK,
}

# Gemini tool name mappings
_GEMINI_TOOL_MAP: dict[str, NormalizedTool] = {
    "run_shell_command": NormalizedTool.SHELL,
    "bash": NormalizedTool.SHELL,
    "write_file": NormalizedTool.FILE_WRITE,
    "replace": NormalizedTool.FILE_EDIT,
    "read_file": NormalizedTool.FILE_READ,
    "grep": NormalizedTool.SEARCH,
    "glob": NormalizedTool.SEARCH,
    "web_search": NormalizedTool.WEB_SEARCH,
    "web_fetch": NormalizedTool.WEB_FETCH,
}

# Codex tool name mappings
_CODEX_TOOL_MAP: dict[str, NormalizedTool] = {
    "Bash": NormalizedTool.SHELL,
    "apply_patch": NormalizedTool.FILE_EDIT,
    "Read": NormalizedTool.FILE_READ,
    "WebSearch": NormalizedTool.WEB_SEARCH,
    "WebFetch": NormalizedTool.WEB_FETCH,
}

# Continue.dev tool name mappings (same as Claude)
_CONTINUE_TOOL_MAP: dict[str, NormalizedTool] = dict(_CLAUDE_TOOL_MAP)

# Platform → tool map registry
_PLATFORM_TOOL_MAPS: dict[str, dict[str, NormalizedTool]] = {
    "claude": _CLAUDE_TOOL_MAP,
    "kimi": _KIMI_TOOL_MAP,
    "grok": _GROK_TOOL_MAP,
    "gemini": _GEMINI_TOOL_MAP,
    "codex": _CODEX_TOOL_MAP,
    "continue": _CONTINUE_TOOL_MAP,
}


@dataclass(frozen=True)
class SizeMeasurement:
    """The actual count and effective policy limit used by a size rule."""

    metric: Literal["lines", "added", "removed"]
    total: int
    limit: int


@dataclass
class Violation:
    """A single rule violation."""

    rule_id: str
    message: str
    severity: Severity
    file_path: str | None = None
    line: int | None = None
    suggestion: str | None = None
    operation: str | None = None
    policy_source: str | None = None
    finding_id: str | None = None
    # CI compares independent file snapshots without changing rule identity or approvals.
    comparison_key: str | None = field(default=None, repr=False, compare=False)
    status: str | None = field(default=None, compare=False)
    # Additional source locations are review hints only. They never change a decision.
    review_sites: list[dict] = field(default_factory=list, compare=False)
    certainty: Certainty = field(default=Certainty.POSSIBLE, compare=False)
    size: SizeMeasurement | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        result = {
            "rule_id": self.rule_id,
            "message": self.message,
            "severity": self.severity.value,
            "certainty": self.certainty.value,
            "file_path": self.file_path,
            "line": self.line,
            "suggestion": self.suggestion,
        }
        if self.finding_id is not None:
            result["finding_id"] = self.finding_id
        if self.operation is not None:
            result["operation"] = self.operation
        if self.policy_source is not None:
            result["policy_source"] = self.policy_source
        if self.status is not None:
            result["status"] = self.status
        if self.review_sites:
            result["review_sites"] = self.review_sites
        return result


@dataclass
class EvaluationResult:
    """Result of evaluating rules against a context."""

    violations: list[Violation] = field(default_factory=list)
    rules_evaluated: int = 0
    rule_ids_evaluated: list[str] = field(default_factory=list)
    analysis_diagnostics: list[AnalysisDiagnostic] = field(default_factory=list)
    verified_facts: list[VerifiedFact] = field(default_factory=list)
    failed_rule_ids: list[str] = field(default_factory=list)

    @property
    def is_blocking(self) -> bool:
        return any(v.severity == Severity.ERROR for v in self.violations)

    @property
    def decision(self) -> Literal["deny", "incomplete", "allow"]:
        """A denial wins even if another applicable check could not finish."""
        if self.is_blocking:
            return "deny"
        if (
            self.analysis_diagnostics
            or self.failed_rule_ids
            or not self.rules_evaluated
            or any(v.certainty == Certainty.UNKNOWN for v in self.violations)
        ):
            return "incomplete"
        return "allow"

    def to_dict(self) -> dict:
        """Return the decision without native hook formatting or process timing."""
        decision = self.decision
        return dict(
            decision=decision,
            blocked=decision == "deny",
            rules_evaluated=self.rules_evaluated,
            rule_ids_evaluated=self.rule_ids_evaluated,
            failed_rule_ids=self.failed_rule_ids,
            analysis_diagnostics=[asdict(d) for d in self.analysis_diagnostics],
            verified_facts=[asdict(f) for f in self.verified_facts],
            violations=[v.to_dict() for v in self.violations],
        )


@dataclass(frozen=True)
class FileMove:
    """One inspected move, shared by the separate source and destination checks."""

    source: str
    destination: str
    before: str | None
    after: str
    added: int | None
    removed: int | None
    # A changed destination can also contain edits outside this patch.
    snapshot_counts: tuple[int, int] | None = None


# None on RuleContext means the rule can derive the change from two snapshots.
# "unknown" explicitly forbids treating a missing pre-event as an empty file.
EditCounts = tuple[int, int] | Literal["unknown"]


@dataclass
class RuleContext:
    """Context passed to rules during evaluation."""

    event: HookEvent
    tool_name: str
    tool_input: dict
    project_dir: str
    file_content: str | None = None
    config: dict = field(default_factory=dict)
    session_state: dict = field(default_factory=dict)
    # v0.4.0 — additional context for new hook events
    prompt: str | None = None  # UserPromptSubmit
    subagent_output: str | None = None  # SubagentStop
    notification_type: str | None = None  # Notification
    compact_source: str | None = None  # PreCompact (manual/auto)
    file_content_before: str | None = None  # PostToolUse diff support
    # v0.8.0 — subagent context fields
    agent_transcript_path: str | None = None  # SubagentStop — path to JSONL transcript
    agent_type: str | None = None  # SubagentStart/SubagentStop — agent type name
    agent_id: str | None = None  # SubagentStart/SubagentStop — unique ID
    # v2.0.0 — agent-agnostic platform identification
    agent_platform: str = "unknown"  # "claude", "cursor", "openai", "mcp", etc.
    working_directory: str | None = None  # Native tool cwd; may be below project_dir.
    # v2.9.0 — PostToolUse tool result (used only for exit status / evidence).
    tool_response: dict | None = None
    related_files: dict[str, str] = field(
        default_factory=dict
    )  # Inspected files in this operation.

    # Live hooks isolate named agents without partitioning shared policy state.
    drift_state: dict | None = None
    # Only set by CI. Shared across matching files for one scan.
    ci_project_commands: set[tuple[str, str]] | None = None
    diff_counts: tuple[int, int] | None = None
    ci_scan: CIScan | None = None
    ci_snapshot_bytes: bytes | None = None
    analysis: FileAnalysis = field(default_factory=FileAnalysis, repr=False, compare=False)
    # A native edit could not be previewed exactly. Check the observed file after the tool.
    deferred_edit: bool = False
    scoped_run: ScopedRun | None = None
    file_move: FileMove | None = field(default=None, repr=False)
    tool_use_id: str | None = field(default=None, repr=False)
    edit_counts: EditCounts | None = None
    # Canonical name awaiting tool preparation. None on per-rule contexts.
    rule_tool_name: str | None = field(default=None, repr=False)

    @property
    def file_path(self) -> str | None:
        # File exemptions never apply to a shell's log or other path metadata.
        if (self.rule_tool_name or self.tool_name) == "Bash":
            return None
        return self.tool_input.get("file_path")

    @property
    def proposed_content(self) -> str | None:
        """Full file text for a content rule, including deterministic Edit previews."""
        if self.file_content is not None:
            return self.file_content
        value = self.tool_input.get("content")
        return value if isinstance(value, str) else None

    @property
    def content_or_fragment(self) -> str:
        """For rules that can also inspect a replacement when no full preview is available."""
        content = self.proposed_content
        if content is not None:
            return content
        fragment = self.tool_input.get("new_string")
        return fragment if isinstance(fragment, str) else ""

    @property
    def relative_file_path(self) -> str | None:
        """Project-relative path for rule matching, without altering the I/O path."""
        if self.file_path is None:
            return None
        path = Path(self.file_path)
        try:
            return (
                path.relative_to(Path(self.project_dir)).as_posix()
                if path.is_absolute()
                else self.file_path
            )
        except ValueError:
            return self.file_path

    @property
    def command(self) -> str | None:
        return self.tool_input.get("command")

    @property
    def normalized_tool(self) -> NormalizedTool:
        """Return the normalized tool type for this context.

        Falls back to UNKNOWN if the agent platform is not recognized
        or the tool name has no mapping.
        """
        tool_map = _PLATFORM_TOOL_MAPS.get(self.agent_platform, _CLAUDE_TOOL_MAP)
        name = self.rule_tool_name or self.tool_name
        if name in ("Write", "Edit", "Bash"):
            return _CLAUDE_TOOL_MAP[name]
        return tool_map.get(name, NormalizedTool.UNKNOWN)


class Rule(ABC):
    """Base class for all AgentLint rules."""

    id: str
    description: str
    severity: Severity
    events: list[HookEvent]
    pack: str
    # An empty tuple leaves selection to the rule, including lifecycle and custom rules.
    tool_names: tuple[str, ...] = ()
    # Opt in only for stateless rules that read a single file and have no side effects.
    compare_snapshots = False

    @abstractmethod
    def evaluate(self, context: RuleContext) -> list[Violation]:
        """Evaluate this rule against the given context."""

    def matches_event(self, event: HookEvent | AgentEvent) -> bool:
        """Check if this rule should run for the given event.

        Accepts both HookEvent (legacy) and AgentEvent (generic) for
        backward compatibility during the v2 migration.
        """
        hook_event = to_hook_event(event) if isinstance(event, AgentEvent) else event
        return hook_event in self.events
