from dataclasses import dataclass
from typing import Any


DEFAULT_CONTEXT_CHARS = 32_000
DEFAULT_TOOL_OUTPUT_CHARS = 12_000
DEFAULT_SUMMARY_CHARS = 4_000
DEFAULT_MEMORY_CONTEXT_CHARS = 3_000
DEFAULT_FILE_EVENTS = 64
MAX_EVENT_FIELD_CHARS = 256
MAX_SUMMARY_ITEM_CHARS = 320


def validate_limit(name: str, value: object, *, allow_zero: bool = False) -> None:
    minimum = 0 if allow_zero else 1
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        qualifier = "non-negative" if allow_zero else "positive"
        raise ValueError(f"{name} must be a {qualifier} integer")


@dataclass(frozen=True)
class ContextBudget:
    """Character budgets for request views and persisted context metadata."""

    max_chars: int = DEFAULT_CONTEXT_CHARS
    max_tool_output_chars: int = DEFAULT_TOOL_OUTPUT_CHARS
    max_summary_chars: int = DEFAULT_SUMMARY_CHARS
    max_memory_chars: int = DEFAULT_MEMORY_CONTEXT_CHARS
    max_file_events: int = DEFAULT_FILE_EVENTS
    max_event_field_chars: int = MAX_EVENT_FIELD_CHARS
    max_summary_item_chars: int = MAX_SUMMARY_ITEM_CHARS

    def __post_init__(self) -> None:
        validate_limit("max_chars", self.max_chars)
        validate_limit("max_tool_output_chars", self.max_tool_output_chars)
        validate_limit("max_summary_chars", self.max_summary_chars, allow_zero=True)
        validate_limit("max_memory_chars", self.max_memory_chars, allow_zero=True)
        validate_limit("max_file_events", self.max_file_events, allow_zero=True)
        validate_limit("max_event_field_chars", self.max_event_field_chars)
        validate_limit("max_summary_item_chars", self.max_summary_item_chars)


@dataclass(frozen=True)
class ContextReport:
    """Budget result for the most recent request view."""

    original_chars: int
    request_chars: int
    dropped_messages: int
    over_budget: bool
    summary_updated: bool


@dataclass(frozen=True)
class ContextView:
    """System text and message copy used for one model request."""

    system: str
    messages: list[dict[str, Any]]
    report: ContextReport
