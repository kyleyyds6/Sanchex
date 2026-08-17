import json
from typing import Any, Mapping

from .models import OrchestrationResult, SubtaskSpec
from .policy import (
    MAX_AGGREGATE_CHARS,
    OrchestrationError,
    bound_text,
)


def result_payload(
    result: OrchestrationResult,
    *,
    output_limit: int | None = None,
) -> dict[str, Any]:
    task_results = []
    for item in result.results:
        output = item.output
        if output_limit is not None:
            output = bound_text(output, output_limit, source=item.task_id)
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


def encode_payload(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def serialize_orchestration_result(
    result: OrchestrationResult,
    *,
    max_chars: int = MAX_AGGREGATE_CHARS,
) -> str:
    if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:
        raise ValueError("max_chars must be a positive integer")
    payload = result_payload(result)
    encoded = encode_payload(payload)
    if len(encoded) <= max_chars:
        return encoded

    low = 0
    high = max((len(item.output) for item in result.results), default=0)
    best = encode_payload(result_payload(result, output_limit=0))
    while low <= high:
        middle = (low + high) // 2
        candidate = encode_payload(result_payload(result, output_limit=middle))
        if len(candidate) <= max_chars:
            best = candidate
            low = middle + 1
        else:
            high = middle - 1
    if len(best) <= max_chars:
        return best

    compact_result = OrchestrationResult(
        mode=result.mode,
        status=result.status,
        code=result.code,
        results=result.results,
        message="",
    )
    compact = encode_payload(result_payload(compact_result, output_limit=0))
    if len(compact) > max_chars:
        raise OrchestrationError(
            "output_limit",
            "orchestration metadata exceeds the aggregate output limit",
        )
    return compact


def normalize_tool_tasks(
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
