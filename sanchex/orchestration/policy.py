from dataclasses import dataclass, field
from typing import Iterable


SUPPORTED_MODES = frozenset({"single", "parallel", "chain"})
SUPPORTED_KINDS = frozenset({
    "research",
    "implementation_analysis",
    "code_review",
})
DEFAULT_ALLOWED_TOOLS = frozenset({"read_file", "glob", "load_skill"})
TRUSTED_ALLOWED_TOOLS = DEFAULT_ALLOWED_TOOLS | {"bash"}
FORBIDDEN_TOOLS = frozenset({"write_file", "edit_file", "todo_write", "subagent"})

MAX_DEPTH = 1
MAX_ITERATIONS = 20
MAX_TIMEOUT_SECONDS = 120
MAX_TASKS = 6
MAX_CONCURRENCY = 1
MAX_TASK_CHARS = 12_000
MAX_OUTPUT_CHARS = 12_000
MAX_AGGREGATE_CHARS = 12_000
MAX_TASK_ID_CHARS = 256
MAX_ERROR_MESSAGE_CHARS = 1_000
MAX_AUDIT_FIELD_CHARS = 256


class OrchestrationError(ValueError):
    """A bounded validation error that is safe to expose as metadata."""

    def __init__(self, code: str, message: object) -> None:
        super().__init__(str(message))
        self.code = code
        self.message = bound_error(message)


def bound_error(message: object) -> str:
    text = str(message)
    if len(text) <= MAX_ERROR_MESSAGE_CHARS:
        return text
    return text[:MAX_ERROR_MESSAGE_CHARS - 3] + "..."


def bound_field(value: object) -> str:
    text = str(value)
    if len(text) <= MAX_AUDIT_FIELD_CHARS:
        return text
    return text[:MAX_AUDIT_FIELD_CHARS - 3] + "..."


def bound_text(text: object, max_chars: int, *, source: str) -> str:
    value = str(text)
    if len(value) <= max_chars:
        return value
    if max_chars <= 0:
        return ""
    marker = ""
    available = max_chars
    safe_source = bound_field(source).replace("\n", " ")
    for _ in range(4):
        omitted = max(0, len(value) - available)
        marker = f"\n[truncated source={safe_source} omitted={omitted} chars]\n"
        available = max(0, max_chars - len(marker))
    if available == 0:
        return marker[:max_chars]
    head_chars = (available * 2) // 3
    tail_chars = available - head_chars
    tail = value[-tail_chars:] if tail_chars else ""
    return (value[:head_chars] + marker + tail)[:max_chars]


def validate_policy_limit(name: str, value: object, hard_cap: int) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise OrchestrationError(
            "invalid_policy",
            f"{name} must be a positive integer",
        )
    if value > hard_cap:
        raise OrchestrationError(
            "policy_limit_exceeded",
            f"{name} cannot exceed {hard_cap}",
        )


def normalize_allowed_tools(allowed_tools: Iterable[object]) -> frozenset[str]:
    if isinstance(allowed_tools, str):
        raise OrchestrationError(
            "invalid_tool_policy",
            "allowed_tools must be a collection of tool names",
        )
    normalized_names: set[str] = set()
    try:
        for name in allowed_tools:
            if not isinstance(name, str) or not name:
                raise OrchestrationError(
                    "invalid_tool_policy",
                    "allowed_tools must contain non-empty strings",
                )
            normalized_names.add(name)
    except TypeError as exc:
        raise OrchestrationError(
            "invalid_tool_policy",
            "allowed_tools must be a collection of tool names",
        ) from exc
    normalized = frozenset(normalized_names)
    unknown = normalized - TRUSTED_ALLOWED_TOOLS
    forbidden = normalized & FORBIDDEN_TOOLS
    if unknown or forbidden:
        names = sorted(unknown | forbidden)
        raise OrchestrationError(
            "invalid_tool_policy",
            f"tools are not allowed for subagents: {', '.join(names)}",
        )
    return normalized


@dataclass(frozen=True)
class OrchestrationPolicy:
    allowed_tools: frozenset[str] = field(
        default_factory=lambda: DEFAULT_ALLOWED_TOOLS
    )
    max_depth: int = MAX_DEPTH
    max_iterations: int = MAX_ITERATIONS
    timeout_seconds: int = MAX_TIMEOUT_SECONDS
    max_tasks: int = MAX_TASKS
    max_concurrency: int = MAX_CONCURRENCY
    max_task_chars: int = MAX_TASK_CHARS
    max_output_chars: int = MAX_OUTPUT_CHARS

    def __post_init__(self) -> None:
        allowed_tools = normalize_allowed_tools(self.allowed_tools)
        object.__setattr__(self, "allowed_tools", allowed_tools)
        validate_policy_limit("max_depth", self.max_depth, MAX_DEPTH)
        validate_policy_limit(
            "max_iterations",
            self.max_iterations,
            MAX_ITERATIONS,
        )
        validate_policy_limit(
            "timeout_seconds",
            self.timeout_seconds,
            MAX_TIMEOUT_SECONDS,
        )
        validate_policy_limit("max_tasks", self.max_tasks, MAX_TASKS)
        validate_policy_limit(
            "max_concurrency",
            self.max_concurrency,
            MAX_CONCURRENCY,
        )
        validate_policy_limit(
            "max_task_chars",
            self.max_task_chars,
            MAX_TASK_CHARS,
        )
        validate_policy_limit(
            "max_output_chars",
            self.max_output_chars,
            MAX_OUTPUT_CHARS,
        )
