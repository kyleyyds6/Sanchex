import json
import unicodedata
from collections.abc import Mapping

from ..context.safety import redact_sensitive_text
from .models import MAX_MEMORY_FIELD_CHARS, MemoryRecord


def positive_limit(name: str, value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return value


def bounded(value: object, limit: int, *, collapse: bool = False) -> str:
    text = unicodedata.normalize("NFKC", str(value)).replace("\x00", "")
    text = redact_sensitive_text(text)
    text = " ".join(text.split()) if collapse else text.strip()
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[:limit - 3] + "..."


def markdown_json(value: object) -> str:
    """Render one-line JSON without allowing user text to close a code span."""
    return json.dumps(
        value,
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=isinstance(value, Mapping),
    ).replace("`", "\\u0060")


def record_dict(record: MemoryRecord) -> dict[str, object]:
    return {
        "id": record.memory_id,
        "origin_event_id": record.origin_event_id,
        "last_event_id": record.last_event_id,
        "type": record.memory_type,
        "content": record.content,
        "tags": list(record.tags),
        "status": record.status,
        "source": {"kind": record.source_kind, "ref": record.source_ref},
        "conflicts_with": list(record.conflicts_with),
        "created_at": record.created_at,
        "updated_at": record.updated_at,
        "approved_at": record.approved_at,
        "rejected_at": record.rejected_at,
        "archived_at": record.archived_at,
        "expires_at": record.expires_at,
        "archive_reason": record.archive_reason,
        "review_reason": record.review_reason,
        "replacement_id": record.replacement_id,
        "last_seq": record.last_seq,
    }


def bounded_error(value: object) -> str:
    return bounded(value, MAX_MEMORY_FIELD_CHARS, collapse=True)
