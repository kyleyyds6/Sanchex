import re

from .budget import DEFAULT_TOOL_OUTPUT_CHARS, validate_limit


_SECRET_NAME_PATTERN = r"(?:api[_-]?key|auth(?:orization)?|password|secret|token)"
_SECRET_DOUBLE_QUOTED_ASSIGNMENT = re.compile(
    rf"(?i)(?<![A-Za-z0-9_])([\"']?{_SECRET_NAME_PATTERN}[\"']?\s*[:=]\s*)"
    r'"(?:\\.|[^"\\\r\n])*"'
)
_SECRET_SINGLE_QUOTED_ASSIGNMENT = re.compile(
    rf"(?i)(?<![A-Za-z0-9_])([\"']?{_SECRET_NAME_PATTERN}[\"']?\s*[:=]\s*)"
    r"'(?:\\.|[^'\\\r\n])*'"
)
_SECRET_ASSIGNMENT = re.compile(
    rf"(?i)(?<![A-Za-z0-9_])([\"']?{_SECRET_NAME_PATTERN}[\"']?)"
    r"(\s*[:=]\s*)((?![\"'])[^\s,;]+)"
)
_AUTH_BEARER_TOKEN = re.compile(
    r"(?i)(\b(?:auth(?:orization)?)\s*[:=]\s*)"
    r"Bearer\s+[A-Za-z0-9._~+/=-]{8,}"
)
_BEARER_TOKEN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}")
_SECRET_TOKEN = re.compile(r"\b(?:sk-ant-|sk-)[A-Za-z0-9_-]{12,}\b")


def bounded_field(value: object, limit: int) -> str:
    text = str(value).replace("\x00", "").strip()
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return text[:max(0, limit - 3)] + "..."


def bounded_tail(text: str, limit: int) -> str:
    if limit <= 0:
        return ""
    if len(text) <= limit:
        return text
    marker = "[earlier context omitted]\n"
    if len(marker) >= limit:
        return text[-limit:]
    return marker + text[-(limit - len(marker)):]


def redact_sensitive_text(text: str) -> str:
    """Remove common credential assignments and API token shapes."""
    text = _AUTH_BEARER_TOKEN.sub(
        lambda match: f'{match.group(1)}"[redacted]"',
        text,
    )
    text = _BEARER_TOKEN.sub("Bearer [redacted]", text)
    text = _SECRET_DOUBLE_QUOTED_ASSIGNMENT.sub(
        lambda match: f'{match.group(1)}"[redacted]"',
        text,
    )
    text = _SECRET_SINGLE_QUOTED_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}'[redacted]'",
        text,
    )
    text = _SECRET_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[redacted]",
        text,
    )
    return _SECRET_TOKEN.sub("[redacted-token]", text)


def _safe_source(source: object) -> str:
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(source))[:48]
    return value or "tool"


def bound_tool_output(
    output: object,
    *,
    source: str,
    max_chars: int = DEFAULT_TOOL_OUTPUT_CHARS,
) -> str:
    """Bound successful tool text while retaining its head, tail, and source."""
    validate_limit("max_chars", max_chars)
    text = str(output)
    if text.startswith("Error:") or len(text) <= max_chars:
        return text

    safe_source = _safe_source(source)
    marker = ""
    available = max_chars
    for _ in range(4):
        omitted = max(0, len(text) - available)
        marker = f"\n[truncated source={safe_source} omitted={omitted} chars]\n"
        available = max(0, max_chars - len(marker))
    if available == 0:
        return marker[:max_chars]

    head_chars = (available * 2) // 3
    tail_chars = available - head_chars
    tail = text[-tail_chars:] if tail_chars else ""
    return (text[:head_chars] + marker + tail)[:max_chars]
