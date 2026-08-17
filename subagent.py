from dataclasses import dataclass
import math
import time
from typing import Any, Iterable

from agent import AgentRunState, agent_loop, latest_response_text
from context import ContextBudget, ConversationContext
from memory_store import isolated_memory_runtime
from tools import TOOL_HANDLERS, TOOLS


SUBAGENT_SYSTEM = (
    "You are a focused subagent. Complete only the task you were given, "
    "keep the work self-contained, and return a concise result."
)

DEFAULT_SUBAGENT_TOOL_NAMES = frozenset({"read_file", "glob", "load_skill"})
TRUSTED_SUBAGENT_TOOL_NAMES = DEFAULT_SUBAGENT_TOOL_NAMES | {"bash"}
FORBIDDEN_SUBAGENT_TOOL_NAMES = frozenset({
    "write_file",
    "edit_file",
    "todo_write",
    "subagent",
    "memory_propose",
    "memory_search",
})
DEFAULT_MAX_ITERATIONS = 20
DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_TASK_CHARS = 12_000
DEFAULT_MAX_OUTPUT_CHARS = 12_000
MAX_ERROR_MESSAGE_CHARS = 1_000

KIND_INSTRUCTIONS = {
    "research": (
        "Research the codebase and report evidence. Do not modify files or state."
    ),
    "implementation_analysis": (
        "Analyze an implementation approach, affected contracts, risks, and tests. "
        "Do not modify files or state."
    ),
    "code_review": (
        "Review code for concrete bugs, regressions, policy violations, and missing "
        "tests. Lead with findings and cite file locations. Do not modify files or state."
    ),
}


@dataclass(frozen=True)
class SubagentExecution:
    status: str
    code: str
    output: str
    retryable: bool = False


def _bound_text(value: object, max_chars: int) -> str:
    text = str(value)
    if len(text) <= max_chars:
        return text
    marker = ""
    available = max_chars
    for _ in range(4):
        omitted = max(0, len(text) - available)
        marker = f"\n[truncated source=subagent omitted={omitted} chars]\n"
        available = max(0, max_chars - len(marker))
    if available == 0:
        return marker[:max_chars]
    head_chars = (available * 2) // 3
    tail_chars = available - head_chars
    tail = text[-tail_chars:] if tail_chars else ""
    return (text[:head_chars] + marker + tail)[:max_chars]


def _bound_error(value: object) -> str:
    text = str(value)
    if len(text) <= MAX_ERROR_MESSAGE_CHARS:
        return text
    return text[:MAX_ERROR_MESSAGE_CHARS - 3] + "..."


def build_subagent_registries(
    allowed_tools: Iterable[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build aligned leaf registries from an explicit safe allowlist."""
    if isinstance(allowed_tools, str):
        raise ValueError("allowed_tools must be a collection of tool names")
    try:
        allowed = frozenset(allowed_tools)
    except TypeError as exc:
        raise ValueError("allowed_tools must be a collection of tool names") from exc
    if any(not isinstance(name, str) or not name for name in allowed):
        raise ValueError("allowed_tools must contain non-empty strings")
    invalid = allowed - TRUSTED_SUBAGENT_TOOL_NAMES
    forbidden = allowed & FORBIDDEN_SUBAGENT_TOOL_NAMES
    if invalid or forbidden:
        names = sorted(invalid | forbidden)
        raise ValueError(f"tools are not allowed for subagents: {', '.join(names)}")

    schemas = [tool for tool in TOOLS if tool.get("name") in allowed]
    handlers = {
        name: TOOL_HANDLERS[name]
        for name in (tool["name"] for tool in schemas)
    }
    schema_names = {tool["name"] for tool in schemas}
    if schema_names != set(handlers) or schema_names != allowed:
        missing = sorted(allowed - schema_names)
        raise ValueError(f"unknown subagent tools: {', '.join(missing)}")
    if schema_names & FORBIDDEN_SUBAGENT_TOOL_NAMES:
        raise ValueError("forbidden tools cannot be registered for a subagent")
    return schemas, handlers


SUBAGENT_TOOLS, SUBAGENT_HANDLERS = build_subagent_registries(
    DEFAULT_SUBAGENT_TOOL_NAMES
)


def _text_response(messages: list[dict[str, Any]]) -> str:
    """Preserve the legacy latest-text adapter used by existing callers."""
    text = latest_response_text(messages)
    return text if text is not None else "(subagent returned no textual response)"


def execute_subagent_task(
    task: str,
    *,
    kind: str = "research",
    allowed_tools: Iterable[str] = DEFAULT_SUBAGENT_TOOL_NAMES,
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    max_task_chars: int = DEFAULT_MAX_TASK_CHARS,
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    deadline: float | None = None,
    audit_log: list[dict[str, object]] | None = None,
    context: ConversationContext | None = None,
    agent_name: str = "subagent",
) -> SubagentExecution:
    """Execute one restricted leaf agent and return bounded terminal metadata."""
    if not isinstance(task, str) or not task.strip():
        return SubagentExecution(
            status="failure",
            code="invalid_request",
            output="task must be a non-empty string",
        )
    task = task.strip()
    if not isinstance(kind, str) or kind not in KIND_INSTRUCTIONS:
        return SubagentExecution(
            status="failure",
            code="invalid_task_kind",
            output="unsupported subtask kind",
        )
    if (
        not isinstance(max_iterations, int)
        or isinstance(max_iterations, bool)
        or max_iterations <= 0
        or max_iterations > DEFAULT_MAX_ITERATIONS
    ):
        return SubagentExecution(
            status="failure",
            code="invalid_policy",
            output=f"max_iterations must be between 1 and {DEFAULT_MAX_ITERATIONS}",
        )
    if (
        not isinstance(max_task_chars, int)
        or isinstance(max_task_chars, bool)
        or max_task_chars <= 0
        or max_task_chars > DEFAULT_MAX_TASK_CHARS
    ):
        return SubagentExecution(
            status="failure",
            code="invalid_policy",
            output=f"max_task_chars must be between 1 and {DEFAULT_MAX_TASK_CHARS}",
        )
    if len(task) > max_task_chars:
        return SubagentExecution(
            status="failure",
            code="task_input_limit",
            output=f"task cannot exceed {max_task_chars} characters",
        )
    if (
        not isinstance(max_output_chars, int)
        or isinstance(max_output_chars, bool)
        or max_output_chars <= 0
        or max_output_chars > DEFAULT_MAX_OUTPUT_CHARS
    ):
        return SubagentExecution(
            status="failure",
            code="invalid_policy",
            output=f"max_output_chars must be between 1 and {DEFAULT_MAX_OUTPUT_CHARS}",
        )
    if deadline is not None and (
        not isinstance(deadline, (int, float))
        or isinstance(deadline, bool)
        or not math.isfinite(deadline)
    ):
        return SubagentExecution(
            status="failure",
            code="invalid_policy",
            output="deadline must be a finite monotonic timestamp",
        )
    now = time.monotonic()
    if deadline is None:
        deadline = now + DEFAULT_TIMEOUT_SECONDS
    elif deadline - now > DEFAULT_TIMEOUT_SECONDS:
        return SubagentExecution(
            status="failure",
            code="invalid_policy",
            output=f"deadline cannot exceed {DEFAULT_TIMEOUT_SECONDS} seconds",
        )
    try:
        tools, handlers = build_subagent_registries(allowed_tools)
    except ValueError as exc:
        return SubagentExecution(
            status="failure",
            code="invalid_tool_policy",
            output=_bound_error(exc),
        )

    leaf_context = context or ConversationContext(
        budget=ContextBudget(max_tool_output_chars=max_output_chars)
    )
    system = f"{SUBAGENT_SYSTEM}\n\nTask kind: {kind}. {KIND_INSTRUCTIONS[kind]}"
    messages: list[dict[str, Any]] = [{"role": "user", "content": task}]
    run_state = AgentRunState()
    try:
        with isolated_memory_runtime(), leaf_context.isolated_memory_context():
            agent_loop(
                messages,
                tools=tools,
                handlers=handlers,
                system=system,
                agent_name=agent_name,
                max_iterations=max_iterations,
                audit_log=audit_log,
                context=leaf_context,
                deadline=deadline,
                run_state=run_state,
            )
    except Exception as exc:
        return SubagentExecution(
            status="failure",
            code="internal_error",
            output=_bound_error(exc),
        )

    if run_state.timed_out or run_state.terminal_code == "timeout":
        return SubagentExecution(
            status="failure",
            code="timeout",
            output=_bound_text(
                run_state.message or "Maximum execution time reached",
                max_output_chars,
            ),
            retryable=True,
        )
    if run_state.terminal_code is not None:
        return SubagentExecution(
            status="failure",
            code=run_state.terminal_code,
            output=_bound_text(
                run_state.message or "Subagent execution stopped",
                max_output_chars,
            ),
        )

    text = latest_response_text(messages)
    if text is None or not text.strip():
        return SubagentExecution(
            status="failure",
            code="empty_response",
            output="subagent returned no textual response",
        )
    return SubagentExecution(
        status="success",
        code="ok",
        output=_bound_text(text, max_output_chars),
    )


def run_subagent_task(
    task: str,
    *,
    context: ConversationContext | None = None,
) -> str:
    """Run one read-only non-recursive subagent and keep the legacy text API."""
    result = execute_subagent_task(
        task,
        kind="research",
        allowed_tools=DEFAULT_SUBAGENT_TOOL_NAMES,
        max_iterations=DEFAULT_MAX_ITERATIONS,
        max_task_chars=DEFAULT_MAX_TASK_CHARS,
        max_output_chars=DEFAULT_MAX_OUTPUT_CHARS,
        deadline=time.monotonic() + DEFAULT_TIMEOUT_SECONDS,
        context=context,
    )
    if result.status == "success":
        return result.output
    return f"Error [{result.code}]: {result.output}"
