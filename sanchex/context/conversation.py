import hashlib
import json
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .budget import (
    DEFAULT_CONTEXT_CHARS,
    DEFAULT_FILE_EVENTS,
    DEFAULT_MEMORY_CONTEXT_CHARS,
    DEFAULT_SUMMARY_CHARS,
    DEFAULT_TOOL_OUTPUT_CHARS,
    MAX_EVENT_FIELD_CHARS,
    MAX_SUMMARY_ITEM_CHARS,
    ContextBudget,
    ContextReport,
    ContextView,
)
from .safety import (
    bound_tool_output,
    bounded_field as _bounded_field,
    bounded_tail as _bounded_tail,
    redact_sensitive_text,
)


SESSION_CONTEXT_MARKER = "[session-context]"
MEMORY_CONTEXT_MARKER = "[memory-context]"
_CONTEXT_ENVELOPE_CHARS = 128
_FILE_OPERATIONS = {
    "read_file": "read",
    "write_file": "write",
    "edit_file": "edit",
}
_STATE_CHANGING_TOOLS = {"write_file", "edit_file"}
@dataclass(frozen=True)
class _MessageGroup:
    index: int
    start: int
    end: int
    messages: tuple[dict[str, Any], ...]
    tool_names: frozenset[str]
    has_failure: bool
    has_user_prompt: bool

    @property
    def message_count(self) -> int:
        return self.end - self.start


def _block_value(block: object, name: str, default: object = None) -> object:
    if isinstance(block, Mapping):
        return block.get(name, default)
    return getattr(block, name, default)


def _block_type(block: object) -> str | None:
    value = _block_value(block, "type")
    return value if isinstance(value, str) else None


def _message_blocks(message: Mapping[str, Any]) -> list[object]:
    content = message.get("content")
    return list(content) if isinstance(content, list) else []


def _value_size(value: object) -> int:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    if isinstance(value, Mapping):
        return sum(len(str(key)) + _value_size(item) for key, item in value.items())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return sum(_value_size(item) for item in value)
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _value_size(model_dump())
        except Exception:
            pass
    attributes = getattr(value, "__dict__", None)
    if isinstance(attributes, dict):
        return _value_size(attributes)
    return len(str(value))


def _has_block(message: Mapping[str, Any], block_type: str) -> bool:
    return any(_block_type(block) == block_type for block in _message_blocks(message))


def _has_tool_failure(message: Mapping[str, Any]) -> bool:
    for block in _message_blocks(message):
        if _block_type(block) != "tool_result":
            continue
        if _block_value(block, "is_error") is True:
            return True
        content = _block_value(block, "content")
        if not isinstance(content, str):
            continue
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, Mapping) and payload.get("status") == "error":
            return True
    return False


def _has_user_prompt(message: Mapping[str, Any]) -> bool:
    if message.get("role") != "user":
        return False
    content = message.get("content")
    if isinstance(content, str):
        return True
    blocks = _message_blocks(message)
    return any(_block_type(block) != "tool_result" for block in blocks)


def _tool_names(message: Mapping[str, Any]) -> frozenset[str]:
    names = []
    for block in _message_blocks(message):
        if _block_type(block) != "tool_use":
            continue
        name = _block_value(block, "name")
        if isinstance(name, str) and name:
            names.append(name)
    return frozenset(names)


def _tool_use_ids(message: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(
        tool_id
        for block in _message_blocks(message)
        if _block_type(block) == "tool_use"
        for tool_id in [_block_value(block, "id")]
        if isinstance(tool_id, str) and tool_id
    )


def _tool_result_ids(message: Mapping[str, Any]) -> frozenset[str]:
    return frozenset(
        tool_id
        for block in _message_blocks(message)
        if _block_type(block) == "tool_result"
        for tool_id in [_block_value(block, "tool_use_id")]
        if isinstance(tool_id, str) and tool_id
    )


def _group_messages(messages: list[dict[str, Any]]) -> list[_MessageGroup]:
    groups: list[_MessageGroup] = []
    position = 0
    while position < len(messages):
        current = messages[position]
        grouped = [current]
        names = _tool_names(current)
        tool_ids = _tool_use_ids(current)
        if (
            tool_ids
            and position + 1 < len(messages)
            and messages[position + 1].get("role") == "user"
            and _tool_result_ids(messages[position + 1]) == tool_ids
        ):
            grouped.append(messages[position + 1])
        groups.append(_MessageGroup(
            index=len(groups),
            start=position,
            end=position + len(grouped),
            messages=tuple(grouped),
            tool_names=names,
            has_failure=any(_has_tool_failure(message) for message in grouped),
            has_user_prompt=any(_has_user_prompt(message) for message in grouped),
        ))
        position += len(grouped)
    return groups


def _group_size(group: _MessageGroup) -> int:
    return sum(_value_size(message) for message in group.messages)


def _group_priority(group: _MessageGroup, latest_read_index: int | None) -> int:
    if group.has_failure or group.tool_names.intersection(_STATE_CHANGING_TOOLS):
        return 3
    if latest_read_index == group.index:
        return 2
    if group.tool_names:
        return 1
    return 0


def _plain_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _summary_line(message: Mapping[str, Any], item_limit: int) -> list[str]:
    role = str(message.get("role", "message"))
    content = message.get("content")
    if isinstance(content, str):
        compact = " ".join(redact_sensitive_text(content).split())
        return [f"- {role}: {_bounded_field(compact, item_limit)}"] if compact else []

    lines: list[str] = []
    for block in _message_blocks(message):
        block_type = _block_type(block)
        if block_type == "text":
            text = _plain_text(_block_value(block, "text"))
            if text:
                compact = " ".join(redact_sensitive_text(text).split())
                lines.append(f"- {role}: {_bounded_field(compact, item_limit)}")
        elif block_type == "tool_use":
            name = _block_value(block, "name", "unknown")
            lines.append(f"- assistant requested tool {_bounded_field(name, 64)}")
        elif block_type == "tool_result":
            result = _block_value(block, "content", "")
            status = "error" if _block_value(block, "is_error") is True else "ok"
            suffix = " truncated" if "[truncated source=" in str(result) else ""
            lines.append(f"- tool result: {status}{suffix}, {len(str(result))} chars")
    return lines


def _context_blocks(content: object) -> list[object]:
    if isinstance(content, list):
        return list(content)
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if content is None:
        return []
    return [{"type": "text", "text": str(content)}]


def _coalesce_roles(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for message in messages:
        copied = deepcopy(message)
        if result and result[-1].get("role") == copied.get("role"):
            previous = result[-1]
            if isinstance(previous.get("content"), str) and isinstance(copied.get("content"), str):
                previous["content"] = previous["content"] + "\n\n" + copied["content"]
            else:
                previous["content"] = [
                    *_context_blocks(previous.get("content")),
                    *_context_blocks(copied.get("content")),
                ]
            continue
        result.append(copied)
    return result


def _inject_context(
    messages: list[dict[str, Any]],
    context_text: str,
    *,
    coalesce: bool = False,
) -> list[dict[str, Any]]:
    copied = _coalesce_roles(messages) if coalesce else deepcopy(messages)
    if not context_text:
        return copied

    for message in copied:
        if not _has_user_prompt(message):
            continue
        content = message.get("content")
        if isinstance(content, str):
            message["content"] = context_text + "\n\n" + content
        else:
            blocks = _context_blocks(content)
            insertion_index = 0
            while (
                insertion_index < len(blocks)
                and _block_type(blocks[insertion_index]) == "tool_result"
            ):
                insertion_index += 1
            blocks.insert(
                insertion_index,
                {"type": "text", "text": context_text},
            )
            message["content"] = blocks
        return copied

    copied.insert(0, {
        "role": "user",
        "content": [{"type": "text", "text": context_text}],
    })
    return _coalesce_roles(copied)


class ConversationContext:
    """维护可持久化摘要，并为每次模型调用构造预算视图。"""

    def __init__(
        self,
        *,
        budget: ContextBudget | None = None,
        summary: str = "",
        file_events: Sequence[Mapping[str, object]] | None = None,
        workdir: Path | None = None,
    ) -> None:
        self.budget = budget or ContextBudget()
        self.workdir = workdir.resolve() if workdir is not None else None
        self.summary = _bounded_tail(redact_sensitive_text(str(summary)), self.budget.max_summary_chars)
        self._memory_context = ""
        self.file_events = self._load_events(file_events or [])
        self._next_event_seq = max(
            (
                event["seq"]
                for event in self.file_events
                if isinstance(event.get("seq"), int)
                and not isinstance(event.get("seq"), bool)
            ),
            default=0,
        ) + 1
        self._summarized_groups: set[str] = set()
        self.last_report = ContextReport(0, 0, 0, False, False)

    def _load_events(
        self,
        events: Sequence[Mapping[str, object]],
    ) -> list[dict[str, object]]:
        normalized = []
        for event in events[-self.budget.max_file_events:] if self.budget.max_file_events else []:
            if not isinstance(event, Mapping):
                continue
            seq = event.get("seq")
            output_size = event.get("output_size", 0)
            normalized.append({
                "seq": seq if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0 else 0,
                "op": _bounded_field(
                    redact_sensitive_text(str(event.get("op", "unknown"))),
                    16,
                ),
                "path": self._normalize_path(event.get("path", "<unknown>")),
                "detail": _bounded_field(
                    redact_sensitive_text(str(event.get("detail", ""))),
                    self.budget.max_event_field_chars,
                ),
                "status": _bounded_field(
                    redact_sensitive_text(str(event.get("status", "unknown"))),
                    64,
                ),
                "output_size": output_size
                if isinstance(output_size, int)
                and not isinstance(output_size, bool)
                and output_size >= 0
                else 0,
            })
        return normalized

    def _normalize_path(self, value: object) -> str:
        if not isinstance(value, str) or not value.strip():
            return "<unknown>"
        try:
            path = Path(redact_sensitive_text(value.strip()))
            if self.workdir is None:
                if path.is_absolute() or ".." in path.parts:
                    return "<outside-workspace>"
                normalized = path.as_posix()
            else:
                resolved = (self.workdir / path).resolve()
                if not resolved.is_relative_to(self.workdir):
                    return "<outside-workspace>"
                normalized = resolved.relative_to(self.workdir).as_posix()
        except (OSError, RuntimeError, ValueError):
            return "<invalid-path>"
        return _bounded_field(normalized, self.budget.max_event_field_chars)

    def record_tool_event(
        self,
        tool: str | None,
        tool_input: object,
        *,
        status: str,
        output_size: int = 0,
        truncated: bool = False,
    ) -> None:
        """记录文件工具元数据，不保存文件内容或编辑文本。"""
        if tool not in _FILE_OPERATIONS or self.budget.max_file_events == 0:
            return
        values = tool_input if isinstance(tool_input, Mapping) else {}
        operation = _FILE_OPERATIONS[tool]
        if tool == "read_file":
            limit = values.get("limit")
            detail = f"limit={limit}" if isinstance(limit, int) and not isinstance(limit, bool) else "full"
        elif tool == "write_file":
            content = values.get("content")
            detail = f"content_chars={len(content)}" if isinstance(content, str) else "content_chars=unknown"
        else:
            old_text = values.get("old_text")
            new_text = values.get("new_text")
            old_size = len(old_text) if isinstance(old_text, str) else "unknown"
            new_size = len(new_text) if isinstance(new_text, str) else "unknown"
            detail = f"old_chars={old_size},new_chars={new_size}"

        event_status = "truncated" if status == "ok" and truncated else str(status)
        event = {
            "seq": self._next_event_seq,
            "op": operation,
            "path": self._normalize_path(values.get("path")),
            "detail": _bounded_field(detail, self.budget.max_event_field_chars),
            "status": _bounded_field(redact_sensitive_text(event_status), 64),
            "output_size": output_size
            if isinstance(output_size, int)
            and not isinstance(output_size, bool)
            and output_size >= 0
            else 0,
        }
        self._next_event_seq += 1
        self.file_events.append(event)
        del self.file_events[:-self.budget.max_file_events]

    def bound_tool_output(self, tool: str, output: object) -> str:
        return bound_tool_output(
            output,
            source=tool,
            max_chars=self.budget.max_tool_output_chars,
        )

    def export_state(self) -> tuple[str, list[dict[str, object]]]:
        return self.summary, deepcopy(self.file_events)

    def set_memory_context(self, text: object) -> None:
        """Replace the ephemeral memory block used by the next request view."""
        value = redact_sensitive_text(str(text)).strip() if text is not None else ""
        body_limit = max(
            0,
            self.budget.max_memory_chars - len(MEMORY_CONTEXT_MARKER) - 1,
        )
        self._memory_context = value[:body_limit] if body_limit else ""

    @contextmanager
    def isolated_memory_context(self) -> Iterator[None]:
        """Temporarily hide request-scoped memory from a nested execution."""
        previous = self._memory_context
        self._memory_context = ""
        try:
            yield
        finally:
            self._memory_context = previous

    def _append_summary(self, groups: Sequence[_MessageGroup]) -> bool:
        lines: list[str] = []
        for group in groups:
            group_lines = [
                line
                for message in group.messages
                for line in _summary_line(message, self.budget.max_summary_item_chars)
            ]
            digest_input = f"{group.start}:{group.end}:" + "\n".join(group_lines)
            digest = hashlib.sha256(digest_input.encode("utf-8", errors="replace")).hexdigest()
            if digest in self._summarized_groups:
                continue
            self._summarized_groups.add(digest)
            lines.extend(group_lines)
        if not lines or self.budget.max_summary_chars == 0:
            return False
        addition = "\n".join(lines)
        combined = f"{self.summary}\n{addition}".strip() if self.summary else addition
        updated = _bounded_tail(redact_sensitive_text(combined), self.budget.max_summary_chars)
        changed = updated != self.summary
        self.summary = updated
        return changed

    def _render_context(self, max_chars: int | None = None) -> str:
        if not self.summary and not self.file_events:
            return ""
        parts = []
        if self.summary:
            parts.extend(["Conversation summary:", self.summary])
        if self.file_events:
            parts.append("Recent file operations:")
            for event in self.file_events:
                detail = f" {event['detail']}" if event.get("detail") else ""
                parts.append(
                    f"- #{event['seq']} {event['op']} {event['path']}"
                    f" status={event['status']}{detail}"
                )
        body = "\n".join(parts)
        if max_chars is None:
            bounded_body = _bounded_tail(body, self.budget.max_summary_chars)
            return (
                f"{SESSION_CONTEXT_MARKER}\n{bounded_body}"
                if bounded_body
                else SESSION_CONTEXT_MARKER
            )

        limit = max(0, max_chars)
        if limit < len(SESSION_CONTEXT_MARKER):
            return ""
        remaining = limit - len(SESSION_CONTEXT_MARKER) - 1
        bounded_body = _bounded_tail(body, remaining)
        return (
            f"{SESSION_CONTEXT_MARKER}\n{bounded_body}"
            if bounded_body
            else SESSION_CONTEXT_MARKER
        )

    def _render_memory_context(self, max_chars: int | None = None) -> str:
        if not self._memory_context:
            return ""
        limit = self.budget.max_memory_chars
        if max_chars is not None:
            limit = min(limit, max(0, max_chars))
        if limit < len(MEMORY_CONTEXT_MARKER) + 1:
            return ""
        remaining = limit - len(MEMORY_CONTEXT_MARKER) - 1
        body = self._memory_context[:remaining]
        return f"{MEMORY_CONTEXT_MARKER}\n{body}" if body else ""

    @staticmethod
    def _join_context(session_text: str, memory_text: str) -> str:
        return "\n\n".join(
            text for text in (session_text, memory_text) if text
        )

    def build_request(
        self,
        system: str,
        messages: list[dict[str, Any]],
    ) -> ContextView:
        """生成受预算约束的请求副本，保留调用方原始历史。"""
        groups = _group_messages(messages)
        original_chars = len(system) + _value_size(messages)
        memory_context = self._render_memory_context()
        existing_context = self._join_context(
            self._render_context(),
            memory_context,
        )
        full_messages = _inject_context(messages, existing_context)
        full_chars = len(system) + _value_size(full_messages)
        if full_chars <= self.budget.max_chars:
            report = ContextReport(
                original_chars=original_chars,
                request_chars=full_chars,
                dropped_messages=0,
                over_budget=False,
                summary_updated=False,
            )
            self.last_report = report
            return ContextView(system=system, messages=full_messages, report=report)

        if not groups:
            report = ContextReport(
                original_chars=original_chars,
                request_chars=len(system),
                dropped_messages=0,
                over_budget=len(system) > self.budget.max_chars,
                summary_updated=False,
            )
            self.last_report = report
            return ContextView(system=system, messages=[], report=report)

        latest_prompt = next(
            (group.index for group in reversed(groups) if group.has_user_prompt),
            None,
        )
        latest_tool = next(
            (group.index for group in reversed(groups) if group.tool_names),
            None,
        )
        latest_read = next(
            (group.index for group in reversed(groups) if "read_file" in group.tool_names),
            None,
        )
        required = {groups[-1].index}
        if latest_prompt is not None:
            required.add(latest_prompt)
        if latest_tool is not None:
            required.add(latest_tool)

        reserved_context = min(
            self.budget.max_summary_chars
            + len(memory_context)
            + (2 if memory_context else 0)
            + _CONTEXT_ENVELOPE_CHARS,
            max(0, self.budget.max_chars - len(system)),
        )
        message_budget = max(0, self.budget.max_chars - len(system) - reserved_context)
        selected = set(required)
        used = sum(_group_size(groups[index]) for index in selected)
        candidates = sorted(
            (group for group in groups if group.index not in selected),
            key=lambda group: (_group_priority(group, latest_read), group.index),
            reverse=True,
        )
        for group in candidates:
            size = _group_size(group)
            if used + size <= message_budget:
                selected.add(group.index)
                used += size

        dropped = [group for group in groups if group.index not in selected]
        summary_updated = self._append_summary(dropped)
        context_text = self._join_context(
            self._render_context(),
            memory_context,
        )

        def assemble() -> list[dict[str, Any]]:
            chosen = [
                message
                for group in groups
                if group.index in selected
                for message in group.messages
            ]
            return _inject_context(chosen, context_text, coalesce=True)

        request_messages = assemble()
        request_chars = len(system) + _value_size(request_messages)
        removable = sorted(
            (group for group in groups if group.index in selected and group.index not in required),
            key=lambda group: (_group_priority(group, latest_read), group.index),
        )
        while request_chars > self.budget.max_chars and removable:
            group = removable.pop(0)
            selected.remove(group.index)
            dropped.append(group)
            summary_updated = self._append_summary([group]) or summary_updated
            context_text = self._join_context(
                self._render_context(),
                memory_context,
            )
            request_messages = assemble()
            request_chars = len(system) + _value_size(request_messages)

        if request_chars > self.budget.max_chars and context_text:
            without_context = _inject_context(
                [
                    message
                    for group in groups
                    if group.index in selected
                    for message in group.messages
                ],
                "",
                coalesce=True,
            )
            remaining = max(
                0,
                self.budget.max_chars
                - len(system)
                - _value_size(without_context)
                - _CONTEXT_ENVELOPE_CHARS,
            )
            bounded_memory = self._render_memory_context(remaining)
            memory_cost = len(bounded_memory) + (2 if bounded_memory else 0)
            bounded_session = self._render_context(max(0, remaining - memory_cost))
            context_text = self._join_context(bounded_session, bounded_memory)
            request_messages = assemble()
            request_chars = len(system) + _value_size(request_messages)

        dropped_messages = sum(group.message_count for group in groups if group.index not in selected)
        report = ContextReport(
            original_chars=original_chars,
            request_chars=request_chars,
            dropped_messages=dropped_messages,
            over_budget=request_chars > self.budget.max_chars,
            summary_updated=summary_updated,
        )
        self.last_report = report
        return ContextView(system=system, messages=request_messages, report=report)
