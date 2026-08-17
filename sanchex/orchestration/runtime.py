from __future__ import annotations

import time
from contextvars import ContextVar
from typing import Sequence

from ..agents.subagent.runtime import (
    Subagent,
    SubagentExecution,
    SubagentTask,
    execute_subagent_task,
)
from .adapter import (
    encode_payload as _encode_payload,
    normalize_tool_tasks as _normalize_tool_tasks,
    result_payload as _result_payload,
    serialize_orchestration_result,
)
from .models import (
    OrchestrationMode,
    OrchestrationResult,
    SubtaskKind,
    SubtaskResult,
    SubtaskSpec,
)
from .policy import (
    DEFAULT_ALLOWED_TOOLS,
    FORBIDDEN_TOOLS,
    MAX_AGGREGATE_CHARS,
    MAX_AUDIT_FIELD_CHARS,
    MAX_CONCURRENCY,
    MAX_DEPTH,
    MAX_ERROR_MESSAGE_CHARS,
    MAX_ITERATIONS,
    MAX_OUTPUT_CHARS,
    MAX_TASK_CHARS,
    MAX_TASK_ID_CHARS,
    MAX_TASKS,
    MAX_TIMEOUT_SECONDS,
    SUPPORTED_KINDS,
    SUPPORTED_MODES,
    TRUSTED_ALLOWED_TOOLS,
    OrchestrationError,
    OrchestrationPolicy,
    bound_error as _bound_error,
    bound_field as _bound_field,
    bound_text as _bound_text,
    normalize_allowed_tools as _normalize_allowed_tools,
    validate_policy_limit as _validate_policy_limit,
)

_ORCHESTRATION_DEPTH: ContextVar[int] = ContextVar(
    "orchestration_depth",
    default=0,
)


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
        leaf = Subagent(executor=execute_subagent_task).run(SubagentTask(
            task=leaf_task,
            kind=task.kind,
            allowed_tools=policy.allowed_tools,
            max_iterations=policy.max_iterations,
            max_task_chars=policy.max_task_chars,
            max_output_chars=policy.max_output_chars,
            deadline=deadline,
            audit_log=audit_log,
            agent_name=f"subagent-{index + 1}",
        ))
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
