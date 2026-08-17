from collections.abc import Mapping
from dataclasses import dataclass


MEMORY_VERSION = 1
MEMORY_TYPES = frozenset({
    "user_preference",
    "project_fact",
    "technical_decision",
    "workflow_rule",
})
MEMORY_STATUSES = frozenset({"pending", "active", "rejected", "archived"})
MEMORY_SEARCH_STATUSES = frozenset({*MEMORY_STATUSES, "all"})
MEMORY_ACTIONS = frozenset({"proposed", "approved", "rejected", "archived"})
ARCHIVE_REASONS = frozenset({"manual", "expired", "conflict", "superseded"})

MAX_MEMORY_FILE_BYTES = 2 * 1024 * 1024
MAX_MEMORY_EVENT_BYTES = 8 * 1024
MAX_MEMORY_CONTENT_CHARS = 1_000
MAX_MEMORY_FIELD_CHARS = 256
MAX_MEMORY_TAGS = 16
MAX_MEMORY_TAG_CHARS = 64
MAX_MEMORY_QUERY_RESULTS = 20
DEFAULT_MEMORY_PROMPT_CHARS = 3_000
MAX_MEMORY_DIAGNOSTICS = 64
MAX_MEMORY_TOOL_OUTPUT_CHARS = 12_000

MEMORY_ID_PREFIX = "mem-"
EVENT_ID_PREFIX = "evt-"
MODEL_PROPOSAL_SOURCE_KIND = "model_proposal"
CJK_RANGES = (
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xF900, 0xFAFF),
)


@dataclass(frozen=True)
class MemoryEvent:
    version: int
    event_id: str
    seq: int
    action: str
    memory_id: str
    occurred_at: str
    actor: str
    payload: Mapping[str, object]


@dataclass(frozen=True)
class MemoryRecord:
    memory_id: str
    origin_event_id: str
    last_event_id: str
    memory_type: str
    content: str
    tags: tuple[str, ...]
    status: str
    source_kind: str
    source_ref: str
    conflicts_with: tuple[str, ...]
    created_at: str
    updated_at: str
    approved_at: str | None
    rejected_at: str | None
    archived_at: str | None
    expires_at: str | None
    archive_reason: str | None
    review_reason: str | None
    replacement_id: str | None
    last_seq: int


@dataclass(frozen=True)
class MemorySnapshot:
    records: tuple[MemoryRecord, ...]
    events: tuple[MemoryEvent, ...]
    diagnostics: tuple[str, ...]
    last_seq: int = 0
    error: str | None = None

    def find(self, memory_id: str) -> MemoryRecord | None:
        return next(
            (record for record in self.records if record.memory_id == memory_id),
            None,
        )


@dataclass(frozen=True)
class MemoryResult:
    records: tuple[MemoryRecord, ...] = ()
    diagnostics: tuple[str, ...] = ()
    error: str | None = None
    changed: bool = False
