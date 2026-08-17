import hashlib
import json
import math
import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from ..context.conversation import DEFAULT_TOOL_OUTPUT_CHARS, bound_tool_output


MAX_TOOL_SCHEMA_CHARS = 20_000
MAX_TOOL_DESCRIPTION_CHARS = 1_000
MAX_PUBLIC_TOOL_NAME_CHARS = 64
MAX_DIAGNOSTIC_CHARS = 1_000
MAX_RESULT_BLOCKS = 128
MAX_STRUCTURED_DEPTH = 12
MAX_STRUCTURED_ITEMS = 64
MAX_STRUCTURED_NODES = 256
MAX_STRUCTURED_STRING_CHARS = 4_000


def bound(value: object, limit: int = MAX_DIAGNOSTIC_CHARS) -> str:
    text = str(value).replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    return text[:limit - 3] + "..."


def _field(value: object, name: str, default: object = None) -> object:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _normalized_component(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    normalized = re.sub(r"[^A-Za-z0-9_-]+", "_", ascii_value).strip("_")
    return normalized or "tool"


def public_tool_name(server_id: str, wire_name: str) -> str:
    candidate = f"mcp__{_normalized_component(server_id)}__{_normalized_component(wire_name)}"
    if len(candidate) <= MAX_PUBLIC_TOOL_NAME_CHARS:
        return candidate
    digest = hashlib.sha256(f"{server_id}\0{wire_name}".encode("utf-8")).hexdigest()[:8]
    keep = MAX_PUBLIC_TOOL_NAME_CHARS - len(digest) - 2
    return f"{candidate[:keep]}__{digest}"


def tool_schema(tool: object) -> tuple[str, dict[str, Any], str]:
    wire_name = _field(tool, "name")
    schema = _field(tool, "input_schema")
    description = _field(tool, "description", "")
    if not isinstance(wire_name, str) or not wire_name:
        raise ValueError("invalid tool name")
    if not isinstance(schema, Mapping):
        raise ValueError("invalid tool schema")
    try:
        serialized = json.dumps(
            schema,
            allow_nan=False,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        normalized_schema = json.loads(serialized)
    except (TypeError, ValueError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("invalid tool schema") from exc
    if len(serialized) > MAX_TOOL_SCHEMA_CHARS:
        raise ValueError("tool schema too large")
    if normalized_schema.get("type") not in (None, "object"):
        raise ValueError("tool input must be an object")
    normalized_schema.setdefault("type", "object")
    normalized_schema.setdefault("properties", {})
    if not isinstance(normalized_schema["properties"], dict):
        raise ValueError("invalid tool properties")
    required = normalized_schema.get("required", [])
    if (
        not isinstance(required, list)
        or any(not isinstance(name, str) or not name for name in required)
        or any(name not in normalized_schema["properties"] for name in required)
    ):
        raise ValueError("invalid required fields")
    if description is None:
        description = ""
    if not isinstance(description, str):
        raise ValueError("invalid tool description")
    return wire_name, normalized_schema, bound(description, MAX_TOOL_DESCRIPTION_CHARS)


def _block_text(block: object) -> str:
    block_type = _field(block, "type", "unknown")
    if block_type == "text":
        text = _field(block, "text", "")
        return text if isinstance(text, str) else "[invalid MCP text content omitted]"
    if block_type == "resource":
        resource = _field(block, "resource")
        text = _field(resource, "text")
        if isinstance(text, str):
            return text
        uri = _field(resource, "uri", "unknown")
        return f"[embedded resource omitted uri={bound(uri, 200)}]"
    if block_type == "resource_link":
        uri = _field(block, "uri", "unknown")
        name = _field(block, "name", "resource")
        return f"[resource link name={bound(name, 100)} uri={bound(uri, 200)}]"
    if block_type in ("image", "audio"):
        mime_type = _field(block, "mime_type", "unknown")
        return f"[{block_type} content omitted mime_type={bound(mime_type, 100)}]"
    return f"[MCP content type {bound(block_type, 50)} omitted]"


def _bounded_content_text(content: list[object], max_chars: int) -> str:
    marker = "\n[MCP result truncated]"
    chunks: list[str] = []
    used = 0
    truncated = len(content) > MAX_RESULT_BLOCKS
    for block in content[:MAX_RESULT_BLOCKS]:
        piece = _block_text(block)
        if not piece:
            continue
        separator = "\n" if chunks else ""
        available = max_chars - used - len(separator)
        if available <= 0:
            truncated = True
            break
        chunks.append(separator)
        if len(piece) > available:
            chunks.append(piece[:available])
            used = max_chars
            truncated = True
            break
        chunks.append(piece)
        used += len(separator) + len(piece)
    text = "".join(chunks)
    if truncated:
        available = max(0, max_chars - len(marker))
        text = text[:available] + marker[:max_chars]
    return text.strip()


def _normalize_structured(
    value: object,
    state: list[int],
    depth: int = 0,
) -> object:
    if depth > MAX_STRUCTURED_DEPTH or state[0] >= MAX_STRUCTURED_NODES:
        return "[MCP value omitted]"
    state[0] += 1
    if value is None or isinstance(value, (bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("non-finite structured value")
        return value
    if isinstance(value, str):
        if len(value) <= MAX_STRUCTURED_STRING_CHARS:
            return value
        return value[:MAX_STRUCTURED_STRING_CHARS - 3] + "..."
    if isinstance(value, Mapping):
        normalized: dict[str, object] = {}
        truncated = False
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_STRUCTURED_ITEMS:
                truncated = True
                break
            if not isinstance(key, str):
                raise TypeError("structured keys must be strings")
            safe_key = key if len(key) <= 256 else key[:253] + "..."
            normalized[safe_key] = _normalize_structured(item, state, depth + 1)
        if truncated:
            normalized["__mcp_truncated__"] = True
        return normalized
    if isinstance(value, (list, tuple)):
        normalized_items = [
            _normalize_structured(item, state, depth + 1)
            for item in value[:MAX_STRUCTURED_ITEMS]
        ]
        if len(value) > MAX_STRUCTURED_ITEMS:
            normalized_items.append("[additional MCP values omitted]")
        return normalized_items
    raise TypeError("unsupported structured value")


def _bounded_structured_text(value: object, max_chars: int) -> str:
    marker = "\n[MCP structured result truncated]"
    try:
        normalized = _normalize_structured(value, [0])
        encoder = json.JSONEncoder(
            allow_nan=False,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        chunks: list[str] = []
        used = 0
        truncated = False
        for chunk in encoder.iterencode(normalized):
            available = max_chars - used
            if len(chunk) > available:
                chunks.append(chunk[:max(0, available)])
                truncated = True
                break
            chunks.append(chunk)
            used += len(chunk)
    except (TypeError, ValueError, RecursionError):
        return "[structured MCP result omitted]"
    text = "".join(chunks)
    if truncated:
        available = max(0, max_chars - len(marker))
        text = text[:available] + marker[:max_chars]
    return text


def result_text(result: object, source: str) -> tuple[str, bool]:
    is_error = bool(_field(result, "is_error", False))
    content = _field(result, "content", [])
    max_chars = MAX_DIAGNOSTIC_CHARS if is_error else DEFAULT_TOOL_OUTPUT_CHARS
    text = ""
    if isinstance(content, list):
        text = _bounded_content_text(content, max_chars)
    if not text:
        structured = _field(result, "structured_content")
        if structured is not None:
            text = _bounded_structured_text(structured, max_chars)
    text = text.strip() or "(no output)"
    if is_error:
        return bound(text), True
    return bound_tool_output(
        text,
        source=source,
        max_chars=DEFAULT_TOOL_OUTPUT_CHARS,
    ), False
