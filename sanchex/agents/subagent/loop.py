import json
import math
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from ... import config
from ...context.conversation import ConversationContext
from ...hooks.runtime import (
    HookBlock,
    agent_context,
    current_agent_name,
    run_setup_hooks,
    trigger_hooks,
)


DEFAULT_MAX_ITERATIONS = 20
MAX_ERROR_MESSAGE_CHARS = 1000
MAX_AUDIT_FIELD_CHARS = 256
_TIMEOUT_ERROR = "Error: Timeout (120s)"
_TIMEOUT_ERROR_PATTERN = re.compile(
    r"^Error: Timeout \((?P<seconds>(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?)s\)$"
)
_DEADLINE_MESSAGE = "Maximum execution time reached"


def _is_timeout_error(output: str) -> bool:
    """识别工具层的正数有限超时结果。"""
    match = _TIMEOUT_ERROR_PATTERN.fullmatch(output)
    if match is None:
        return False
    seconds = float(match.group("seconds"))
    return math.isfinite(seconds) and seconds > 0


@dataclass
class SubagentRunState:
    """Subagent 调用方持有的有界终态元数据。"""

    terminal_code: str | None = None
    message: str = ""
    iteration: int = 0
    timed_out: bool = False


@dataclass(frozen=True)
class _Failure:
    code: str
    tool: str | None
    tool_use_id: str | None
    message: str
    iteration: int
    retryable: bool = False
    cause_tool_use_id: str | None = None
    cause_code: str | None = None


def _bounded_message(message: object) -> str:
    text = str(message)
    if len(text) <= MAX_ERROR_MESSAGE_CHARS:
        return text
    return text[:MAX_ERROR_MESSAGE_CHARS - 3] + "..."


def _bounded_audit_field(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    if len(text) <= MAX_AUDIT_FIELD_CHARS:
        return text
    return text[:MAX_AUDIT_FIELD_CHARS - 3] + "..."


def _failure_payload(failure: _Failure) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "error",
        "code": failure.code,
        "tool": failure.tool,
        "tool_use_id": failure.tool_use_id,
        "message": _bounded_message(failure.message),
        "retryable": failure.retryable,
        "iteration": failure.iteration,
    }
    if failure.cause_tool_use_id is not None:
        payload["cause_tool_use_id"] = failure.cause_tool_use_id
    if failure.cause_code is not None:
        payload["cause_code"] = failure.cause_code
    return payload


def _failure_json(failure: _Failure) -> str:
    return json.dumps(
        _failure_payload(failure),
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )


def _failure_tool_result(failure: _Failure) -> dict[str, Any]:
    return {
        "type": "tool_result",
        "tool_use_id": failure.tool_use_id,
        "content": _failure_json(failure),
        "is_error": True,
    }


def _append_terminal_event(
    messages: list[dict[str, Any]],
    failure: _Failure,
    **extra: object,
) -> None:
    payload = _failure_payload(failure)
    payload.update(extra)
    messages.append({
        "role": "user",
        "content": [{
            "type": "text",
            "text": json.dumps(
                payload,
                ensure_ascii=True,
                separators=(",", ":"),
                sort_keys=True,
            ),
        }],
    })


def _set_run_state(
    run_state: SubagentRunState | None,
    failure: _Failure,
    *,
    timed_out: bool,
) -> None:
    if run_state is None:
        return
    run_state.terminal_code = failure.code
    run_state.message = _bounded_message(failure.message)
    run_state.iteration = failure.iteration
    run_state.timed_out = timed_out


def _block_type(block: object) -> str | None:
    value = _block_value(block, "type")
    return value if isinstance(value, str) else None


def _block_value(block: object, name: str, default: object = None) -> object:
    if isinstance(block, Mapping):
        return block.get(name, default)
    return getattr(block, name, default)


def _block_text(block: object) -> str | None:
    value = _block_value(block, "text")
    return value if isinstance(value, str) else None


def _block_name(block: object) -> str:
    value = _block_value(block, "name", "")
    return value if isinstance(value, str) else ""


def _block_id(block: object) -> str | None:
    value = _block_value(block, "id")
    return value if isinstance(value, str) else None


def latest_response_text(messages: list[dict[str, Any]]) -> str | None:
    """返回最新助手文本，或循环终止事件的用户可见消息。"""
    if messages:
        last = messages[-1]
        content = last.get("content")
        if last.get("role") == "user" and isinstance(content, list):
            for block in content:
                if _block_type(block) != "text":
                    continue
                text = _block_text(block)
                if text is None:
                    continue
                try:
                    payload = json.loads(text)
                except (TypeError, json.JSONDecodeError):
                    continue
                if (
                    isinstance(payload, dict)
                    and payload.get("status") == "error"
                    and payload.get("code") in {"loop_limit", "timeout"}
                ):
                    return _bounded_message(payload.get("message", "Agent execution stopped"))

    for message in reversed(messages):
        if message.get("role") != "assistant":
            continue
        content = message.get("content", [])
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            continue
        text_blocks = [
            text
            for block in content
            if _block_type(block) == "text"
            for text in [_block_text(block)]
            if text is not None
        ]
        if text_blocks:
            return "\n".join(text_blocks)
    return None


def _matches_type(value: object, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return False


def _validate_schema(value: object, schema: object, path: str = "input") -> str | None:
    if not isinstance(schema, Mapping):
        return "Tool schema is invalid"

    expected = schema.get("type")
    if isinstance(expected, str) and not _matches_type(value, expected):
        return f"{path} must be {expected}"

    enum = schema.get("enum")
    if isinstance(enum, list) and value not in enum:
        return f"{path} must be one of the allowed values"

    if expected == "object" and isinstance(value, Mapping):
        properties = schema.get("properties", {})
        if not isinstance(properties, Mapping):
            return "Tool schema properties are invalid"
        required = schema.get("required", [])
        if not isinstance(required, list):
            return "Tool schema required fields are invalid"
        for name in required:
            if name not in value:
                return f"Missing required argument: {name}"
        for name in value:
            if name not in properties:
                return f"Unexpected argument: {name}"
        for name, item in value.items():
            nested_error = _validate_schema(item, properties[name], f"{path}.{name}")
            if nested_error:
                return nested_error

    if expected == "array" and isinstance(value, list):
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(value):
                nested_error = _validate_schema(item, item_schema, f"{path}[{index}]")
                if nested_error:
                    return nested_error

    return None


def _canonical_input(value: object) -> str | None:
    try:
        return json.dumps(
            value,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        )
    except (TypeError, ValueError):
        return None


class _SubagentExecutionState:
    def __init__(
        self,
        tools: list[dict[str, Any]],
        handlers: Mapping[str, Callable[..., str]],
        audit_log: list[dict[str, Any]] | None,
        context: ConversationContext | None,
        deadline: float | None,
        run_state: SubagentRunState | None,
    ) -> None:
        self.schemas = {
            tool["name"]: tool.get("input_schema", {})
            for tool in tools
            if isinstance(tool, Mapping) and isinstance(tool.get("name"), str)
        }
        self.handlers = handlers
        self.audit_log = audit_log
        self.context = context
        self.deadline = deadline
        self.run_state = run_state
        self.seen_ids: set[str] = set()
        self.attempts: dict[tuple[str, str], tuple[int, bool]] = {}

    def deadline_expired(self) -> bool:
        return self.deadline is not None and time.monotonic() >= self.deadline

    def mark_deadline(self, iteration: int) -> _Failure:
        failure = _Failure(
            code="timeout",
            tool=None,
            tool_use_id=None,
            message=_DEADLINE_MESSAGE,
            iteration=iteration,
        )
        _set_run_state(self.run_state, failure, timed_out=True)
        return failure

    def _audit(
        self,
        *,
        iteration: int,
        batch_index: int | None,
        tool: str | None,
        tool_use_id: str | None,
        phases: list[str],
        decision: str,
        code: str,
        retryable: bool,
        output_size: int,
    ) -> None:
        if self.audit_log is None:
            return
        self.audit_log.append({
            "agent": _bounded_audit_field(current_agent_name()),
            "iteration": iteration,
            "batch_index": batch_index,
            "tool": _bounded_audit_field(tool),
            "tool_use_id": _bounded_audit_field(tool_use_id),
            "phases": list(phases),
            "decision": _bounded_audit_field(decision),
            "code": _bounded_audit_field(code),
            "retryable": retryable,
            "output_size": output_size,
        })

    def record_terminal(self, failure: _Failure) -> None:
        self._audit(
            iteration=failure.iteration,
            batch_index=None,
            tool=None,
            tool_use_id=None,
            phases=["limit_checked", "returned"],
            decision="terminated",
            code=failure.code,
            retryable=False,
            output_size=0,
        )

    def execute_batch(self, blocks: list[object], iteration: int) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cause: _Failure | None = None
        for batch_index, block in enumerate(blocks):
            if cause is not None:
                tool = _block_name(block)
                tool_use_id = _block_id(block)
                if tool_use_id is not None:
                    self.seen_ids.add(tool_use_id)
                failure = _Failure(
                    code="batch_aborted",
                    tool=tool,
                    tool_use_id=tool_use_id,
                    message="Skipped because an earlier tool call failed",
                    iteration=iteration,
                    cause_tool_use_id=cause.tool_use_id,
                    cause_code=cause.code,
                )
                results.append(_failure_tool_result(failure))
                self._audit(
                    iteration=iteration,
                    batch_index=batch_index,
                    tool=tool,
                    tool_use_id=tool_use_id,
                    phases=["identified", "returned"],
                    decision="aborted",
                    code=failure.code,
                    retryable=False,
                    output_size=0,
                )
                self._record_context_event(
                    block,
                    status=failure.code,
                    output_size=0,
                )
                continue

            result, failure = self._execute_one(block, iteration, batch_index)
            results.append(result)
            if failure is not None:
                cause = failure
        return results

    def _deadline_result(
        self,
        block: object,
        iteration: int,
        batch_index: int,
        phases: list[str],
        signature: tuple[str, str] | None = None,
        attempt_number: int | None = None,
        *,
        output_size: int = 0,
    ) -> tuple[dict[str, Any], _Failure]:
        failure = _Failure(
            code="timeout",
            tool=_block_name(block),
            tool_use_id=_block_id(block),
            message=_DEADLINE_MESSAGE,
            iteration=iteration,
        )
        _set_run_state(self.run_state, failure, timed_out=True)
        return self._failed(
            block,
            failure,
            phases,
            batch_index,
            signature,
            attempt_number,
            decision="terminated",
            output_size=output_size,
        )

    def _execute_one(
        self,
        block: object,
        iteration: int,
        batch_index: int,
    ) -> tuple[dict[str, Any], _Failure | None]:
        tool = _block_name(block)
        tool_use_id = _block_id(block)
        raw_input = _block_value(block, "input")
        phases = ["identified"]

        if tool_use_id is None:
            failure = _Failure(
                code="invalid_params",
                tool=tool,
                tool_use_id=None,
                message="Tool call id must be a string",
                iteration=iteration,
            )
            return self._failed(block, failure, phases, batch_index)

        if tool_use_id in self.seen_ids:
            failure = _Failure(
                code="duplicate_call",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Duplicate tool_use_id",
                iteration=iteration,
            )
            return self._failed(block, failure, phases, batch_index)
        self.seen_ids.add(tool_use_id)

        canonical = _canonical_input(raw_input)
        if canonical is None:
            failure = _Failure(
                code="invalid_params",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Tool input must be JSON serializable",
                iteration=iteration,
            )
            return self._failed(block, failure, phases, batch_index)

        signature = (tool, canonical)
        previous = self.attempts.get(signature)
        if previous is None:
            attempt_number = 1
        elif previous == (1, True):
            attempt_number = 2
        else:
            failure = _Failure(
                code="duplicate_call",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Repeated tool call is not retryable",
                iteration=iteration,
            )
            return self._failed(block, failure, phases, batch_index)
        phases.append("duplicate_checked")

        if tool not in self.schemas:
            failure = _Failure(
                code="unknown_tool",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Tool is not registered",
                iteration=iteration,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number
            )

        handler = self.handlers.get(tool)
        if handler is None:
            failure = _Failure(
                code="handler_missing",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Tool handler is not registered",
                iteration=iteration,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number
            )

        if not isinstance(raw_input, Mapping):
            validation_error = "Tool input must be an object"
        else:
            validation_error = _validate_schema(raw_input, self.schemas[tool])
        if validation_error:
            failure = _Failure(
                code="invalid_params",
                tool=tool,
                tool_use_id=tool_use_id,
                message=validation_error,
                iteration=iteration,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number
            )
        phases.append("validated")

        if self.deadline_expired():
            return self._deadline_result(
                block, iteration, batch_index, phases, signature, attempt_number
            )

        try:
            blocked = trigger_hooks("PreToolUse", block)
        except Exception:
            failure = _Failure(
                code="pre_hook_error",
                tool=tool,
                tool_use_id=tool_use_id,
                message="PreToolUse hook failed",
                iteration=iteration,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number
            )
        if blocked is not None:
            if isinstance(blocked, HookBlock):
                code = blocked.code
                message = blocked.message
                retryable = blocked.retryable if isinstance(blocked.retryable, bool) else False
            else:
                code = "hook_blocked"
                message = str(blocked)
                retryable = False
            failure = _Failure(
                code=code,
                tool=tool,
                tool_use_id=tool_use_id,
                message=message,
                iteration=iteration,
                retryable=retryable,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number,
                decision="blocked",
            )
        phases.append("authorized")

        if self.deadline_expired():
            return self._deadline_result(
                block, iteration, batch_index, phases, signature, attempt_number
            )

        try:
            output = str(handler(**dict(raw_input)))
        except Exception:
            failure = _Failure(
                code="handler_exception",
                tool=tool,
                tool_use_id=tool_use_id,
                message="Tool handler raised an exception",
                iteration=iteration,
            )
            return self._failed(
                block, failure, phases, batch_index, signature, attempt_number
            )
        phases.append("executed")

        if self.deadline_expired():
            return self._deadline_result(
                block,
                iteration,
                batch_index,
                phases,
                signature,
                attempt_number,
                output_size=len(output),
            )

        try:
            trigger_hooks("PostToolUse", block, output)
        except Exception:
            failure = _Failure(
                code="post_hook_error",
                tool=tool,
                tool_use_id=tool_use_id,
                message="PostToolUse hook failed after execution",
                iteration=iteration,
            )
            return self._failed(
                block,
                failure,
                phases,
                batch_index,
                signature,
                attempt_number,
                output_size=len(output),
            )
        phases.append("post_hook")

        if self.deadline_expired():
            return self._deadline_result(
                block,
                iteration,
                batch_index,
                phases,
                signature,
                attempt_number,
                output_size=len(output),
            )

        if output.startswith("Error:"):
            is_timeout = _is_timeout_error(output)
            failure = _Failure(
                code="timeout" if is_timeout else "tool_error",
                tool=tool,
                tool_use_id=tool_use_id,
                message=output,
                iteration=iteration,
                retryable=is_timeout,
            )
            return self._failed(
                block,
                failure,
                phases,
                batch_index,
                signature,
                attempt_number,
                output_size=len(output),
            )

        self._remember_attempt(signature, attempt_number, False)
        visible_output = (
            self.context.bound_tool_output(tool, output)
            if self.context is not None
            else output
        )
        phases.append("returned")
        self._audit(
            iteration=iteration,
            batch_index=batch_index,
            tool=tool,
            tool_use_id=tool_use_id,
            phases=phases,
            decision="allowed",
            code="ok",
            retryable=False,
            output_size=len(output),
        )
        self._record_context_event(
            block,
            status="ok",
            output_size=len(output),
            truncated=(
                visible_output != output
                or "[truncated source=" in output
            ),
        )
        return ({
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": visible_output,
        }, None)

    def _failed(
        self,
        block: object,
        failure: _Failure,
        phases: list[str],
        batch_index: int,
        signature: tuple[str, str] | None = None,
        attempt_number: int | None = None,
        *,
        decision: str = "rejected",
        output_size: int = 0,
    ) -> tuple[dict[str, Any], _Failure]:
        if signature is not None and attempt_number is not None:
            retryable = failure.retryable if attempt_number == 1 else False
            self._remember_attempt(signature, attempt_number, retryable)
            if failure.retryable != retryable:
                failure = replace(failure, retryable=retryable)
        phases = [*phases, "returned"]
        self._audit(
            iteration=failure.iteration,
            batch_index=batch_index,
            tool=failure.tool,
            tool_use_id=failure.tool_use_id,
            phases=phases,
            decision=decision,
            code=failure.code,
            retryable=failure.retryable,
            output_size=output_size,
        )
        self._record_context_event(
            block,
            status=failure.code,
            output_size=output_size,
        )
        return _failure_tool_result(failure), failure

    def _record_context_event(
        self,
        block: object,
        *,
        status: str,
        output_size: int,
        truncated: bool = False,
    ) -> None:
        if self.context is None:
            return
        self.context.record_tool_event(
            _block_name(block),
            _block_value(block, "input"),
            status=status,
            output_size=output_size,
            truncated=truncated,
        )

    def _remember_attempt(
        self,
        signature: tuple[str, str],
        attempt_number: int,
        retryable: bool,
    ) -> None:
        self.attempts[signature] = (attempt_number, retryable)


def subagent_loop(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    handlers: Mapping[str, Callable[..., str]],
    system: str | None = None,
    model: str | None = None,
    max_tokens: int = 8000,
    agent_name: str = "main",
    max_iterations: int = DEFAULT_MAX_ITERATIONS,
    audit_log: list[dict[str, Any]] | None = None,
    context: ConversationContext | None = None,
    deadline: float | None = None,
    run_state: SubagentRunState | None = None,
) -> list[dict[str, Any]]:
    """运行代理，直到它产生非工具响应或达到迭代预算。"""
    if (
        not isinstance(max_iterations, int)
        or isinstance(max_iterations, bool)
        or max_iterations <= 0
    ):
        raise ValueError("max_iterations must be a positive integer")
    if (
        deadline is not None
        and (
            not isinstance(deadline, (int, float))
            or isinstance(deadline, bool)
            or not math.isfinite(deadline)
        )
    ):
        raise ValueError("deadline must be a finite number or None")
    if run_state is not None and not isinstance(run_state, SubagentRunState):
        raise TypeError("run_state must be a SubagentRunState or None")
    if run_state is not None:
        run_state.terminal_code = None
        run_state.message = ""
        run_state.iteration = 0
        run_state.timed_out = False

    run_setup_hooks()
    if system is None:
        system = config.SYSTEM
    if model is None:
        model = config.MODEL

    with agent_context(agent_name):
        return _subagent_loop(
            messages,
            tools=tools,
            handlers=handlers,
            system=system,
            model=model,
            max_tokens=max_tokens,
            max_iterations=max_iterations,
            audit_log=audit_log,
            context=context,
            deadline=float(deadline) if deadline is not None else None,
            run_state=run_state,
        )


def _subagent_loop(
    messages: list[dict[str, Any]],
    *,
    tools: list[dict[str, Any]],
    handlers: Mapping[str, Callable[..., str]],
    system: str,
    model: str,
    max_tokens: int,
    max_iterations: int,
    audit_log: list[dict[str, Any]] | None,
    context: ConversationContext | None,
    deadline: float | None,
    run_state: SubagentRunState | None,
) -> list[dict[str, Any]]:
    """驱动模型响应和工具调用，直到收到最终响应或达到预算。"""
    state = _SubagentExecutionState(
        tools,
        handlers,
        audit_log,
        context,
        deadline,
        run_state,
    )
    iteration = 0

    while True:
        if state.deadline_expired():
            failure = state.mark_deadline(iteration)
            _append_terminal_event(messages, failure)
            state.record_terminal(failure)
            return messages

        if iteration >= max_iterations:
            failure = _Failure(
                code="loop_limit",
                tool=None,
                tool_use_id=None,
                message="Maximum model iterations reached",
                iteration=iteration,
            )
            _set_run_state(run_state, failure, timed_out=False)
            _append_terminal_event(
                messages,
                failure,
                max_iterations=max_iterations,
            )
            state.record_terminal(failure)
            return messages

        iteration += 1
        if run_state is not None:
            run_state.iteration = iteration
        if context is None:
            request_system = system
            request_messages = messages
        else:
            request = context.build_request(system, messages)
            request_system = request.system
            request_messages = request.messages

        if state.deadline_expired():
            failure = state.mark_deadline(iteration)
            _append_terminal_event(messages, failure)
            state.record_terminal(failure)
            return messages

        response = config.client.messages.create(
            model=model,
            system=request_system,
            messages=request_messages,
            tools=tools,
            max_tokens=max_tokens,
        )
        messages.append({"role": "assistant", "content": response.content})

        if state.deadline_expired():
            if response.stop_reason == "tool_use":
                tool_blocks = [
                    block
                    for block in response.content
                    if _block_type(block) == "tool_use"
                ]
                results = state.execute_batch(tool_blocks, iteration)
                messages.append({"role": "user", "content": results})
            failure = state.mark_deadline(iteration)
            _append_terminal_event(messages, failure)
            state.record_terminal(failure)
            return messages

        if response.stop_reason != "tool_use":
            force = trigger_hooks("Stop", messages)
            if state.deadline_expired():
                failure = state.mark_deadline(iteration)
                _append_terminal_event(messages, failure)
                state.record_terminal(failure)
                return messages
            if force:
                messages.append({"role": "user", "content": force})
                continue
            return messages

        tool_blocks = [
            block for block in response.content if _block_type(block) == "tool_use"
        ]
        results = state.execute_batch(tool_blocks, iteration)
        messages.append({"role": "user", "content": results})
        if run_state is not None and run_state.timed_out:
            failure = _Failure(
                code="timeout",
                tool=None,
                tool_use_id=None,
                message=run_state.message or _DEADLINE_MESSAGE,
                iteration=iteration,
            )
            _append_terminal_event(messages, failure)
            state.record_terminal(failure)
            return messages
