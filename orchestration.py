from __future__ import annotations

import json
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterable, Literal, Mapping, Sequence

from subagent import SubagentExecution, execute_subagent_task


OrchestrationMode = Literal["single", "parallel", "chain"]
SubtaskKind = Literal["research", "implementation_analysis", "code_review"]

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

_ORCHESTRATION_DEPTH: ContextVar[int] = ContextVar(
    "orchestration_depth",
    default=0,
)


class OrchestrationError(ValueError):
    """A bounded validation error that is safe to expose as metadata."""

    def __init__(self, code: str, message: object) -> None:
        super().__init__(str(message))
        self.code = code
        self.message = _bound_error(message)


@dataclass(frozen=True)
class SubtaskSpec:
    task_id: str
    task: str
    kind: str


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
        allowed_tools = _normalize_allowed_tools(self.allowed_tools)
        object.__setattr__(self, "allowed_tools", allowed_tools)
        _validate_policy_limit("max_depth", self.max_depth, MAX_DEPTH)
        _validate_policy_limit(
            "max_iterations",
            self.max_iterations,
            MAX_ITERATIONS,
        )
        _validate_policy_limit(
            "timeout_seconds",
            self.timeout_seconds,
            MAX_TIMEOUT_SECONDS,
        )
        _validate_policy_limit("max_tasks", self.max_tasks, MAX_TASKS)
        _validate_policy_limit(
            "max_concurrency",
            self.max_concurrency,
            MAX_CONCURRENCY,
        )
        _validate_policy_limit(
            "max_task_chars",
            self.max_task_chars,
            MAX_TASK_CHARS,
        )
        _validate_policy_limit(
            "max_output_chars",
            self.max_output_chars,
            MAX_OUTPUT_CHARS,
        )


@dataclass(frozen=True)
class SubtaskResult:
    task_id: str
    kind: str
    status: str
    code: str
    output: str
    retryable: bool = False
    cause_task_id: str | None = None
    cause_code: str | None = None


@dataclass(frozen=True)
class OrchestrationResult:
    mode: str
    status: str
    code: str
    results: tuple[SubtaskResult, ...] = ()
    message: str = ""


def _bound_error(message: object) -> str:
    text = str(message)
    if len(text) <= MAX_ERROR_MESSAGE_CHARS:
        return text
    return text[:MAX_ERROR_MESSAGE_CHARS - 3] + "..."


def _bound_field(value: object) -> str:
    text = str(value)
    if len(text) <= MAX_AUDIT_FIELD_CHARS:
        return text
    return text[:MAX_AUDIT_FIELD_CHARS - 3] + "..."


def _bound_text(text: object, max_chars: int, *, source: str) -> str:
    value = str(text)
    if len(value) <= max_chars:
        return value
    if max_chars <= 0:
        return ""
    marker = ""
    available = max_chars
    safe_source = _bound_field(source).replace("\n", " ")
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


def _validate_policy_limit(name: str, value: object, hard_cap: int) -> None:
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


def _normalize_allowed_tools(allowed_tools: Iterable[object]) -> frozenset[str]:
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


def _rejected(mode: object, code: str, message: object) -> OrchestrationResult:
    safe_mode = _bound_field(mode) if isinstance(mode, str) else "invalid"
    return OrchestrationResult(
        mode=safe_mode,
        status="policy_rejected",
        code=code,
        message=_bound_error(message),
    )


def _validate_tasks(
    mode: object,
    tasks: object,
    policy: OrchestrationPolicy,
) -> tuple[str, list[SubtaskSpec]]:
    if not isinstance(mode, str) or mode not in SUPPORTED_MODES:
        raise OrchestrationError(
            "invalid_request",
            "mode must be one of: single, parallel, chain",
        )
    if not isinstance(tasks, list):
        raise OrchestrationError("invalid_request", "tasks must be a list")
    if not tasks:
        raise OrchestrationError("invalid_request", "at least one task is required")
    if len(tasks) > policy.max_tasks:
        raise OrchestrationError(
            "task_limit",
            f"task count cannot exceed {policy.max_tasks}",
        )
    if mode == "single" and len(tasks) != 1:
        raise OrchestrationError(
            "invalid_request",
            "single mode requires exactly one task",
        )

    normalized: list[SubtaskSpec] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(tasks):
        if not isinstance(item, SubtaskSpec):
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}] must be a SubtaskSpec",
            )
        if not isinstance(item.task_id, str):
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].task_id must be a string",
            )
        task_id = item.task_id.strip()
        if not task_id:
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].task_id must not be empty",
            )
        if len(task_id) > MAX_TASK_ID_CHARS:
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].task_id cannot exceed {MAX_TASK_ID_CHARS} characters",
            )
        if task_id in seen_ids:
            raise OrchestrationError(
                "invalid_request",
                f"duplicate task id: {task_id}",
            )
        seen_ids.add(task_id)

        if not isinstance(item.task, str):
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].task must be a string",
            )
        task = item.task.strip()
        if not task:
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].task must not be empty",
            )
        if len(task) > policy.max_task_chars:
            raise OrchestrationError(
                "task_input_limit",
                f"tasks[{index}].task cannot exceed {policy.max_task_chars} characters",
            )
        if not isinstance(item.kind, str) or item.kind not in SUPPORTED_KINDS:
            raise OrchestrationError(
                "invalid_task_kind",
                f"tasks[{index}].kind is not supported",
            )
        normalized.append(SubtaskSpec(task_id=task_id, task=task, kind=item.kind))
    return mode, normalized


def _chain_input(task: str, previous_output: str, max_chars: int) -> str:
    prefix = "\n\nPrevious successful subtask result:\n"
    available = max_chars - len(task) - len(prefix)
    if available <= 0:
        return task
    previous = _bound_text(previous_output, available, source="chain_previous")
    return task + prefix + previous


def _annotate_audit(
    audit_log: list[dict[str, object]] | None,
    start: int,
    *,
    task: SubtaskSpec,
    mode: str,
    result: SubtaskResult,
) -> None:
    if audit_log is None:
        return
    metadata = {
        "task_id": _bound_field(task.task_id),
        "kind": _bound_field(task.kind),
        "mode": _bound_field(mode),
    }
    for entry in audit_log[start:]:
        if isinstance(entry, dict):
            entry.update(metadata)
    audit_log.append({
        "agent": "orchestrator",
        "event": "subtask_complete",
        "decision": _bound_field(result.status),
        "code": _bound_field(result.code),
        **metadata,
    })


def _run_task(
    task: SubtaskSpec,
    *,
    mode: str,
    policy: OrchestrationPolicy,
    audit_log: list[dict[str, object]] | None,
    index: int,
    previous_output: str | None = None,
) -> SubtaskResult:
    leaf_task = task.task
    if previous_output is not None:
        leaf_task = _chain_input(
            leaf_task,
            previous_output,
            policy.max_task_chars,
        )
    audit_start = len(audit_log) if audit_log is not None else 0
    deadline = time.monotonic() + policy.timeout_seconds
    try:
        leaf = execute_subagent_task(
            leaf_task,
            kind=task.kind,
            allowed_tools=policy.allowed_tools,
            max_iterations=policy.max_iterations,
            max_task_chars=policy.max_task_chars,
            max_output_chars=policy.max_output_chars,
            deadline=deadline,
            audit_log=audit_log,
            agent_name=f"subagent-{index + 1}",
        )
    except Exception as exc:
        leaf = SubagentExecution(
            status="failure",
            code="internal_error",
            output=_bound_error(exc),
            retryable=False,
        )
    result = SubtaskResult(
        task_id=task.task_id,
        kind=task.kind,
        status=leaf.status,
        code=leaf.code,
        output=_bound_text(
            leaf.output,
            policy.max_output_chars,
            source=task.task_id,
        ),
        retryable=leaf.retryable,
    )
    _annotate_audit(
        audit_log,
        audit_start,
        task=task,
        mode=mode,
        result=result,
    )
    return result


def _aggregate(mode: str, results: Sequence[SubtaskResult]) -> OrchestrationResult:
    succeeded = sum(result.status == "success" for result in results)
    if succeeded == len(results):
        status = "success"
        code = "ok"
    elif mode == "parallel" and succeeded:
        status = "partial"
        code = "partial_failure"
    else:
        status = "failure"
        code = next(
            (result.code for result in results if result.status != "success"),
            "subtask_failed",
        )
    return OrchestrationResult(
        mode=mode,
        status=status,
        code=code,
        results=tuple(results),
    )


def orchestrate_subtasks(
    mode: str,
    tasks: list[SubtaskSpec],
    *,
    policy: OrchestrationPolicy | None = None,
    audit_log: list[dict[str, object]] | None = None,
) -> OrchestrationResult:
    """Run bounded leaf agents using deterministic synchronous scheduling."""
    if policy is None:
        policy = OrchestrationPolicy()
    elif not isinstance(policy, OrchestrationPolicy):
        return _rejected(mode, "invalid_policy", "policy must be an OrchestrationPolicy")
    if audit_log is not None and not isinstance(audit_log, list):
        return _rejected(mode, "invalid_request", "audit_log must be a list")

    if _ORCHESTRATION_DEPTH.get() >= policy.max_depth:
        return _rejected(
            mode,
            "recursion_limit",
            "nested subtask orchestration is not allowed",
        )
    try:
        normalized_mode, normalized_tasks = _validate_tasks(mode, tasks, policy)
    except OrchestrationError as exc:
        return _rejected(mode, exc.code, exc.message)

    token = _ORCHESTRATION_DEPTH.set(_ORCHESTRATION_DEPTH.get() + 1)
    try:
        results: list[SubtaskResult] = []
        previous_output: str | None = None
        for index, task in enumerate(normalized_tasks):
            result = _run_task(
                task,
                mode=normalized_mode,
                policy=policy,
                audit_log=audit_log,
                index=index,
                previous_output=previous_output if normalized_mode == "chain" else None,
            )
            results.append(result)
            if normalized_mode == "chain":
                if result.status != "success":
                    for blocked in normalized_tasks[index + 1:]:
                        results.append(SubtaskResult(
                            task_id=blocked.task_id,
                            kind=blocked.kind,
                            status="blocked",
                            code="chain_blocked",
                            output="",
                            cause_task_id=result.task_id,
                            cause_code=result.code,
                        ))
                    break
                previous_output = result.output
        return _aggregate(normalized_mode, results)
    finally:
        _ORCHESTRATION_DEPTH.reset(token)


def _result_payload(
    result: OrchestrationResult,
    *,
    output_limit: int | None = None,
) -> dict[str, Any]:
    task_results = []
    for item in result.results:
        output = item.output
        if output_limit is not None:
            output = _bound_text(output, output_limit, source=item.task_id)
        task_results.append({
            "id": item.task_id,
            "kind": item.kind,
            "status": item.status,
            "code": item.code,
            "output": output,
            "retryable": item.retryable,
            "cause_task_id": item.cause_task_id,
            "cause_code": item.cause_code,
        })
    return {
        "mode": result.mode,
        "status": result.status,
        "code": result.code,
        "message": result.message,
        "results": task_results,
    }


def _encode_payload(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def serialize_orchestration_result(
    result: OrchestrationResult,
    *,
    max_chars: int = MAX_AGGREGATE_CHARS,
) -> str:
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer")
    payload = _result_payload(result)
    encoded = _encode_payload(payload)
    if len(encoded) <= max_chars:
        return encoded

    low = 0
    high = max((len(item.output) for item in result.results), default=0)
    best = _encode_payload(_result_payload(result, output_limit=0))
    while low <= high:
        middle = (low + high) // 2
        candidate = _encode_payload(_result_payload(result, output_limit=middle))
        if len(candidate) <= max_chars:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    if len(best) <= max_chars:
        return best

    # With six bounded IDs the metadata-only form fits the hard aggregate cap.
    compact_result = OrchestrationResult(
        mode=result.mode,
        status=result.status,
        code=result.code,
        results=result.results,
        message="",
    )
    compact = _encode_payload(_result_payload(compact_result, output_limit=0))
    if len(compact) > max_chars:
        raise OrchestrationError(
            "output_limit",
            "orchestration metadata exceeds the aggregate output limit",
        )
    return compact


def _normalize_tool_tasks(
    task: object,
    mode: object,
    tasks: object,
) -> tuple[str, list[SubtaskSpec]]:
    if not isinstance(mode, str):
        raise OrchestrationError(
            "invalid_request",
            "mode must be one of: single, parallel, chain",
        )
    if task is not None and tasks is not None:
        raise OrchestrationError(
            "invalid_request",
            "task and tasks cannot be supplied together",
        )
    if tasks is None:
        if mode != "single":
            raise OrchestrationError(
                "invalid_request",
                "legacy task input only supports single mode",
            )
        if not isinstance(task, str):
            raise OrchestrationError(
                "invalid_request",
                "task must be a string",
            )
        return "single", [
            SubtaskSpec(task_id="task-1", task=task, kind="research")
        ]
    if task is not None:
        raise OrchestrationError(
            "invalid_request",
            "task and tasks cannot be supplied together",
        )
    if not isinstance(tasks, list):
        raise OrchestrationError("invalid_request", "tasks must be a list")

    normalized: list[SubtaskSpec] = []
    expected_keys = {"id", "task", "kind"}
    for index, item in enumerate(tasks):
        if not isinstance(item, dict):
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}] must be an object",
            )
        unknown = set(item) - expected_keys
        missing = expected_keys - set(item)
        if missing:
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}] is missing: {', '.join(sorted(missing))}",
            )
        if unknown:
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}] has unknown fields: {', '.join(sorted(unknown))}",
            )
        task_id = item["id"]
        task_text = item["task"]
        kind = item["kind"]
        if not isinstance(task_id, str) or not isinstance(task_text, str):
            raise OrchestrationError(
                "invalid_request",
                f"tasks[{index}].id and task must be strings",
            )
        if not isinstance(kind, str):
            raise OrchestrationError(
                "invalid_task_kind",
                f"tasks[{index}].kind is not supported",
            )
        normalized.append(SubtaskSpec(
            task_id=task_id,
            task=task_text,
            kind=kind,
        ))
    return mode, normalized


def run_subagent_request(
    task: str | None = None,
    mode: str = "single",
    tasks: list[dict[str, object]] | None = None,
) -> str:
    """Normalize model tool input and always return compact bounded JSON."""
    try:
        normalized_mode, normalized_tasks = _normalize_tool_tasks(task, mode, tasks)
        result = orchestrate_subtasks(normalized_mode, normalized_tasks)
        return serialize_orchestration_result(result)
    except OrchestrationError as exc:
        result = _rejected(mode, exc.code, exc.message)
    except Exception as exc:
        result = _rejected(mode, "invalid_request", exc)
    return serialize_orchestration_result(result)
